#!/usr/bin/env python3
"""Ground shift on synthetic sand: frames rendered from known camera moves.

    python3 tests/test_ground_shift.py
"""

from __future__ import annotations

import dataclasses
import math
import sys
import time
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from rover.camera_model import CALIBRATION_PATH, CameraModel  # noqa: E402
from rover.ground_shift import GroundTracker, Pose, ShiftEstimator  # noqa: E402

TEX_MM_PER_PX = 0.1


def sand(size_px: int = 9000, seed: int = 0) -> np.ndarray:
    """Grainy multi-scale noise, a rough stand-in for dry sand. 0.1 mm/px."""
    rng = np.random.default_rng(seed)
    small = size_px // 4
    tex = np.zeros((small, small), np.float32)
    for sigma, amp in ((0.7, 1.0), (2, 0.8), (6, 0.6), (20, 0.5)):
        tex += amp * cv2.GaussianBlur(rng.standard_normal((small, small)).astype(np.float32), (0, 0), sigma)
    tex = cv2.resize(tex, (size_px, size_px), interpolation=cv2.INTER_CUBIC)
    return cv2.normalize(tex, None, 0, 255, cv2.NORM_MINMAX).astype(np.uint8)


def model() -> CameraModel:
    m = CameraModel.load(CALIBRATION_PATH)
    return dataclasses.replace(m, dist=[0.0] * 5)   # synthetic frames are rendered distortion-free


def render(tex: np.ndarray, m: CameraModel, pose: Pose) -> np.ndarray:
    """What the camera sees at pose (world mm: x right, y up; heading clockwise)."""
    mmpp = m.ground.mm_per_px
    cx, cy = m.K[0][2], m.K[1][2]
    u, v = np.meshgrid(np.arange(m.width, dtype=np.float32), np.arange(m.height, dtype=np.float32))
    right, up = (u - cx) * mmpp, (cy - v) * mmpp
    h = math.radians(pose.heading_deg)
    wx = pose.x_mm + right * math.cos(h) + up * math.sin(h)
    wy = pose.y_mm - right * math.sin(h) + up * math.cos(h)
    c = tex.shape[0] / 2
    return cv2.remap(tex, (c + wx / TEX_MM_PER_PX).astype(np.float32), (c - wy / TEX_MM_PER_PX).astype(np.float32),
                     cv2.INTER_LINEAR)


def test_pairs():
    m, tex = model(), sand()
    est = ShiftEstimator(m)
    a = est.prepare(render(tex, m, Pose()))
    worst_mm = worst_deg = 0.0
    for x, y, rot in ((0, 0, 0), (20, -35, 0), (0, 60, 0), (-45, 0, 0), (10, 5, 8),
                      (-30, 40, -20), (0, 0, 25), (15, -50, 12), (0, 0, -60)):
        t = time.perf_counter()
        s = est.estimate(a, est.prepare(render(tex, m, Pose(x, y, rot))))
        ms = (time.perf_counter() - t) * 1000
        err_mm, err_deg = math.hypot(s.x_mm - x, s.y_mm - y), abs(s.rot_deg - rot)
        print(f"  true ({x:4}, {y:4}) mm {rot:4} deg -> ({s.x_mm:7.2f}, {s.y_mm:7.2f}) {s.rot_deg:7.2f} deg"
              f"  resp {s.response:.2f}  {ms:.0f} ms")
        worst_mm, worst_deg = max(worst_mm, err_mm), max(worst_deg, err_deg)
    print(f"  worst error {worst_mm:.2f} mm, {worst_deg:.2f} deg")
    assert worst_mm < 1.0 and worst_deg < 0.3, (worst_mm, worst_deg)


def test_blank_is_weak():
    m = model()
    est = ShiftEstimator(m)
    flat = np.full((m.height, m.width), 128, np.uint8)
    noise = lambda seed: cv2.add(flat, np.random.default_rng(seed).integers(0, 3, flat.shape, dtype=np.uint8))
    s = est.estimate_frames(noise(1), noise(2))
    print(f"  blank floor: response {s.response:.3f}")
    assert s.response < 0.05


def test_track_drive_and_turn():
    """A lane: 400 mm forward in 56 mm steps (5 fps at 280 mm/s), a 90 deg turn
    in 15 deg steps, then 200 mm along the new heading; and standing still."""
    m, tex = model(), sand(seed=1)
    trk = GroundTracker(ShiftEstimator(m))
    poses = [Pose(0, 0, 0)] * 5                                  # standing still
    poses += [Pose(0, d, 0) for d in np.arange(56, 401, 56)]
    poses += [Pose(0, 392, a) for a in range(15, 91, 15)]
    poses += [Pose(d, 392, 90) for d in range(50, 201, 50)]
    for p in poses:
        trk.add(render(tex, m, p))
    truth, got = poses[-1], trk.pose
    err = math.hypot(got.x_mm - truth.x_mm, got.y_mm - truth.y_mm)
    print(f"  end: true ({truth.x_mm:.0f}, {truth.y_mm:.0f}) {truth.heading_deg:.0f} deg -> "
          f"({got.x_mm:.1f}, {got.y_mm:.1f}) {got.heading_deg:.2f} deg; error {err:.1f} mm, weak {trk.weak}")
    assert err < 5 and abs(got.heading_deg - truth.heading_deg) < 1 and trk.weak == 0


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            print(name)
            fn()
    print("ok")
