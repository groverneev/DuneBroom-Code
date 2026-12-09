#!/usr/bin/env python3
"""Camera exposure metering and relevel, on a simulated camera (no hardware).

    python3 tests/test_camera.py
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from rover.camera import Camera, CameraConfig  # noqa: E402

CFG = CameraConfig(device="fake", width=64, height=36, fps=30, settle_s=0, exposure_max=20,
                   target_brightness=120, focus=45, jpeg_quality=90)


class FakeCamera(Camera):
    """Brightness = scene light x exposure x gain factor, clipped; controls via _set/_get."""

    def __init__(self, light: float):
        super().__init__(CFG)
        self.light = light
        self.ctl = {"exposure_time_absolute": 20, "gain": 0, "focus_absolute": 45,
                    "white_balance_temperature": 4500}
        self._cap = object()          # "open"
        self.sets = 0

    def _set(self, **controls):
        self.sets += 1
        self.ctl.update(controls)

    def _get(self, *names):
        return {n: self.ctl[n] for n in names}

    def _grab(self):
        with self._io:
            v = self.light * self.ctl["exposure_time_absolute"] * (1 + self.ctl["gain"] / 32)
            return np.full((CFG.height, CFG.width, 3), min(255.0, v), np.uint8)


def test_lock_meters_to_target():
    for light in (1.0, 2.0, 6.0, 40.0):
        cam = FakeCamera(light)
        st = cam.lock()
        assert abs(st.brightness - 120) < 12, (light, st)
        assert st.exposure <= CFG.exposure_max
    st = FakeCamera(0.3).lock()                   # too dark even at full gain: as bright as it gets
    assert st.exposure == CFG.exposure_max and st.gain >= 254, st


def test_relevel_only_when_light_changes():
    cam = FakeCamera(2.0)
    cam.lock()
    assert cam.relevel() is None                  # same light: nothing to do
    cam.light *= 1.2                              # 20 % brighter: within tolerance
    assert cam.relevel() is None
    cam.light *= 3                                # into the sun
    before = cam.read()[1].mean()
    st = cam.relevel()
    assert before > 200 and st is not None and abs(st.brightness - 120) < 12, (before, st)
    assert cam.settings.focus == 45 and cam.settings.white_balance == 4500
    cam.light /= 8                                # into shade
    st = cam.relevel()
    assert st is not None and abs(st.brightness - 120) < 12, st


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print(f"{name}: ok")
