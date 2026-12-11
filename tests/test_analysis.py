#!/usr/bin/env python3
"""Survey analysis: geometry, grouping, and a small synthetic survey counted end to end.

    python3 tests/test_analysis.py
"""

from __future__ import annotations

import json
import sys
import tempfile
from dataclasses import asdict
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from rover.analysis import Frame, Geometry, Sighting, analyze, group, load_analysis_settings, load_frames, save  # noqa: E402
from rover.camera_model import CameraModel  # noqa: E402
from rover.survey import load_survey_settings, make_plan  # noqa: E402
from rover.synth import Beach, film_survey, plot_to_pixels  # noqa: E402
from tools.survey_eval import evaluate  # noqa: E402

MODEL = CameraModel.load()


def geometry(forward="top", width=1000, length=1500):
    return Geometry(MODEL, asdict(make_plan(width, length, load_survey_settings())), forward)


def test_round_trip():
    """plot -> pixels -> plot comes back, for every mounting and some poses."""
    px = np.array([[100.0, 80.0], [960, 540], [1800, 1000], [30, 1050]])
    for forward in ("top", "bottom", "left", "right"):
        geo = geometry(forward)
        for pose in [(0, 0, 0), (300, 800, 180), (-50, 20, 93.5)]:
            back = plot_to_pixels(geo, geo.pixels_to_plot(px, pose), pose)
            assert np.abs(back - px).max() < 0.05, (forward, pose, back)


def test_axes():
    """Image top is forward: at the start the view's top edge is further
    along the plot; the right edge is toward the lanes' side; the centre is
    lane 0's line, half a footprint into the plot."""
    geo = geometry("top")
    w, h = geo.size
    c = geo.pixels_to_plot(np.array([[w / 2, h / 2]]), (0, 0, 0))[0]
    top = geo.pixels_to_plot(np.array([[w / 2, 0]]), (0, 0, 0))[0]
    right = geo.pixels_to_plot(np.array([[w - 1, h / 2]]), (0, 0, 0))[0]
    assert top[1] > c[1] + 90 and abs(top[0] - c[0]) < 3
    assert right[0] > c[0] + 170
    s = load_survey_settings()
    assert abs(c[0] - s.footprint_across_mm / 2) < 3 and abs(c[1] - s.footprint_along_mm / 2) < 3, c
    # Turned around (lane 1), the same pixel lands behind and to the left.
    back = geo.pixels_to_plot(np.array([[w / 2, 0]]), (0, 0, 180))[0]
    assert back[1] < c[1] - 90


def _sighting(frame_idx, x, y, size=30):
    f = Frame(frame_idx, f"frames/{frame_idx:06d}.jpg", (0, 0, 0), "lane", 0)
    corners = np.array([[x - size / 2, y - size / 2], [x + size / 2, y - size / 2],
                        [x + size / 2, y + size / 2], [x - size / 2, y + size / 2]])
    return Sighting(f, "trash", 0.9, [0, 0, 1, 1], np.array([x, y]), corners, size, True)


def test_group():
    # One item seen in three frames, a second one nearby, and two boxes in
    # one frame that must stay separate even when a third frame bridges them.
    ss = [_sighting(1, 100, 100), _sighting(2, 104, 98), _sighting(3, 99, 103),
          _sighting(1, 300, 300), _sighting(2, 302, 301),
          _sighting(5, 500, 500), _sighting(5, 520, 500), _sighting(6, 510, 500)]
    groups = sorted(sorted(s.centre[0] for s in g) for g in group(ss, match_mm=30))
    assert len(groups) == 4, groups
    assert [len(g) for g in groups] == [3, 2, 2, 1] or [len(g) for g in groups] == [3, 2, 1, 2], groups
    # A box cut by the frame edge (small, inside the whole one) joins it even if its centre is off.
    whole, cut = _sighting(1, 100, 100, size=80), _sighting(2, 130, 100, size=20)
    assert len(group([whole, cut], match_mm=10)) == 1


def test_synthetic_survey():
    """Film a small plot with known trash, count it from the true boxes."""
    plan = make_plan(800, 1200, load_survey_settings())
    beach = Beach(plan.width_mm, plan.length_mm, res=1.0, seed=4)
    beach.scatter(15, 10)
    with tempfile.TemporaryDirectory() as d:
        folder = Path(d)
        film_survey(folder, beach, plan, MODEL, load_analysis_settings().image_forward, seed=4, log=lambda *a: None)
        oracle = json.loads((folder / "oracle.json").read_text())
        res = analyze(folder, detections=oracle, log=lambda *a: None)
        save(res, folder / "analysis")
        r = evaluate(folder)
        assert res.summary["coverage"] > 0.9, res.summary
        lane_frames = sum(f.phase == "lane" for f in load_frames(folder))
        assert len(res.picked) < 0.6 * lane_frames, (len(res.picked), lane_frames)
        # Odometry drifts (sim drives are +-2 %), more with camera_ahead_mm
        # 310: lane ends drive 2 x 620 mm extra, ~20 mm sd by the last lane.
        # So one item may land just past the 40 mm match (a miss + a false).
        assert abs(r["count_error"]) <= 1 and r["false"] <= 1, r
        assert r["position_error_mm"] < 25, r
        for name in ("summary.json", "items.csv", "sightings.csv", "map.png", "items.jpg", "coverage.png"):
            assert (folder / "analysis" / name).exists(), name


def test_hybrid_heading_without_gyro():
    """No gyro: odometry's heading is off by the turn scatter; image
    rotation between frames gets the true heading back."""
    import dataclasses
    plan = make_plan(800, 1000, load_survey_settings())
    settings = dataclasses.replace(load_analysis_settings(), pose="hybrid")
    # Only a run whose turns really scattered tests anything: take the first
    # seed whose odometry heading ends > 4 deg off (most do).
    for seed in range(3, 13):
        beach = Beach(plan.width_mm, plan.length_mm, res=1.0, seed=seed)
        beach.scatter(10, 10)
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d)
            film_survey(folder, beach, plan, MODEL, settings.image_forward, gyro=False, seed=seed, log=lambda *a: None)
            true_yaw = json.loads((folder / "truth.json").read_text())["true_poses"][-1][2]
            odo_yaw = load_frames(folder)[-1].pose[2]
            if abs(odo_yaw - true_yaw) <= 4:
                continue
            res = analyze(folder, detections=json.loads((folder / "oracle.json").read_text()), settings=settings,
                          log=lambda *a: None)
            assert abs(res.summary["end_pose"][2] - true_yaw) < 1.5, (seed, res.summary["end_pose"], true_yaw)
            return
    raise AssertionError("no seed scattered the turns")


def test_visual_poses_check_mount_and_slip():
    """Camera actually mounted with forward = image right, config says top,
    tracks slipping 10%: the image check reports both, and visual poses
    (with the mount fixed) place items where they are."""
    import dataclasses
    plan = make_plan(700, 1000, load_survey_settings())
    beach = Beach(plan.width_mm, plan.length_mm, res=1.0, seed=8)
    beach.scatter(12, 0)
    with tempfile.TemporaryDirectory() as d:
        folder = Path(d)
        film_survey(folder, beach, plan, MODEL, "right", seed=8, slip=0.1, log=lambda *a: None)
        oracle = json.loads((folder / "oracle.json").read_text())
        wrong = dataclasses.replace(load_analysis_settings(), pose="hybrid", image_forward="top")
        check = analyze(folder, detections=oracle, settings=wrong, log=lambda *a: None).summary["image_check"]
        assert check["forward_edge"] == "right", check
        assert abs(check["distance_ratio"] - 0.9) < 0.03, check
        fixed = dataclasses.replace(wrong, pose="visual", image_forward="right")
        save(analyze(folder, detections=oracle, settings=fixed, log=lambda *a: None), folder / "analysis")
        r = evaluate(folder)
        assert r["position_error_mm"] < 20 and abs(r["count_error"]) <= 1, r


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print(f"{name}: ok")
