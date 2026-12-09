#!/usr/bin/env python3
"""A survey recorded the real way (SurveyRunner + Recorder + a camera), then analysed.

The camera is fake: it renders the simulated beach from the simulated
rover's true pose, so frames.csv comes from the real Recorder in the real
format and the analysis has to read that.

    python3 tests/test_survey_camera.py
"""

from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import rover.heading as heading_mod  # noqa: E402
from dataclasses import asdict  # noqa: E402
from rover.analysis import Geometry, analyze, load_analysis_settings, load_frames  # noqa: E402
from rover.camera_model import CameraModel  # noqa: E402
from rover.heading import HeadingControl  # noqa: E402
from rover.survey import SurveyRunner, load_survey_settings, make_plan  # noqa: E402
from rover.synth import Beach, FilmingRover, Renderer  # noqa: E402

heading_mod.SETTLE_S = 0


class RenderCamera:
    """Camera API used by the Recorder and the survey, drawing the beach."""

    def __init__(self, renderer, sim):
        self.ren, self.sim = renderer, sim
        self.settings = None
        self.relevels = 0

    def read(self):
        time.sleep(0.01)
        return time.time(), self.ren.frame((self.sim.x, self.sim.y, self.sim.yaw))

    def encode_jpeg(self, frame):
        return cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 85])[1].tobytes()

    def settings_dict(self):
        return {"fake": True}

    def relevel(self):
        self.relevels += 1
        return None


def test_real_recorder_survey_analyses():
    model = CameraModel.load()
    settings = load_analysis_settings()
    plan = make_plan(700, 900, load_survey_settings())
    beach = Beach(plan.width_mm, plan.length_mm, res=1.0, seed=3)
    beach.scatter(8, 0)
    sim = FilmingRover(seed=3)
    sim.on_frame = lambda moving: time.sleep(0.12)      # let the 5 fps recorder see the rover move
    geo = Geometry(model, asdict(plan), settings.image_forward)
    cam = RenderCamera(Renderer(beach, geo, np.random.default_rng(3)), sim)
    with tempfile.TemporaryDirectory() as d:
        folder = Path(d) / "survey"
        folder.mkdir()                                   # as new_survey_dir: no frames/ yet
        summary = SurveyRunner(plan, sim, sim, HeadingControl(sim, sim), folder, camera=cam).run()
        assert summary["status"] == "complete" and summary["frames"] > 20, summary
        frames = load_frames(folder)
        assert len(frames) == summary["frames"] and {f.phase for f in frames} >= {"lane"}
        assert cam.relevels > 0
        res = analyze(folder, detections={f.stem: {"detections": []} for f in frames}, log=lambda *a: None)
        assert res.summary["coverage"] > 0.8, res.summary
        assert (folder / "camera.json").exists() and json.loads((folder / "camera.json").read_text())["fake"]


def test_camera_failure_stops_the_survey():
    """The camera dies early: the survey stops at the next move instead of
    driving the whole plot blind, and still writes summary.json."""
    class DyingCamera(RenderCamera):
        def __init__(self):
            self.calls = 0
            self.settings = None

        def read(self):
            self.calls += 1
            if self.calls > 3:
                raise RuntimeError("camera read failed")
            time.sleep(0.01)
            return time.time(), np.zeros((8, 8, 3), np.uint8)

        def relevel(self):
            return None

    plan = make_plan(1000, 3000, load_survey_settings())
    sim = FilmingRover(seed=1)
    sim.on_frame = lambda moving: time.sleep(0.02)
    with tempfile.TemporaryDirectory() as d:
        folder = Path(d)
        summary = SurveyRunner(plan, sim, sim, HeadingControl(sim, sim), folder, camera=DyingCamera()).run()
        assert summary["status"].startswith("aborted: recording stopped"), summary["status"]
        assert summary["lanes_done"] == 0 and (folder / "summary.json").exists()


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
