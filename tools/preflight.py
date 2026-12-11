#!/usr/bin/env python3
"""Checks before a survey run (motors never move).

    python3 tools/preflight.py

Arduino link and encoders, both batteries, camera lock and exposure, whether
the ground has texture the image tracking can follow, Pi temperature, disk
space and the gyro (bias while still). Saves the camera's view to data/preflight.jpg.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import cv2

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from rover import Rover, RoverError  # noqa: E402
from rover.camera import Camera, CameraError  # noqa: E402
from rover.camera_model import CameraModel  # noqa: E402
from rover.ground_shift import ShiftEstimator  # noqa: E402
from rover.imu import LSM9DS1, ImuError  # noqa: E402
from rover.power import load_power_limits, read_status  # noqa: E402

failed = []


def report(ok: bool, name: str, detail: str) -> None:
    print(f"{'ok  ' if ok else 'FAIL'}  {name:10} {detail}")
    if not ok:
        failed.append(name)


def main() -> None:
    rover = None
    try:
        rover = Rover().open()
        _, left, right = rover.encoders()
        report(True, "arduino", f"answering; encoders {left} / {right}")
    except RoverError as e:
        report(False, "arduino", str(e))
    try:
        status = read_status(rover)
    finally:
        if rover:
            rover.close()
    problems = status.problems(load_power_limits())
    pi = "?" if status.pi_percent is None else f"{status.pi_percent}%"
    motor = "?" if status.motor_mv is None else f"{status.motor_mv / 1000:.2f} V"
    report(not problems, "batteries", f"Pi {pi}{' (charging)' if status.pi_plugged_in else ''}, "
                                      f"motors {motor}" + (" - " + "; ".join(problems) if problems else ""))

    try:
        with Camera() as cam:
            s = cam.settings
            _, a = cam.read()
            _, b = cam.read()
        cv2.imwrite(str(ROOT / "data" / "preflight.jpg"), b)
        gray = cv2.cvtColor(b, cv2.COLOR_BGR2GRAY)
        mean, clipped = float(gray.mean()), float((gray >= 250).mean())
        exposure_ok = 40 <= mean <= 210 and clipped < 0.05
        report(exposure_ok, "camera", f"exposure {s.exposure} (auto wanted {s.auto_exposure}), gain {s.gain} (locked at brightness {s.brightness:.0f}), "
                                      f"brightness {mean:.0f}/255, {clipped:.0%} blown out; view in data/preflight.jpg")
        shift = ShiftEstimator(CameraModel.load()).estimate_frames(a, b)
        report(shift.response >= 0.1, "texture", f"frame-to-frame match {shift.response:.2f} "
                                                 "(under 0.1: too plain for image tracking)")
    except (CameraError, OSError) as e:
        report(False, "camera", str(e))

    temp = subprocess.run(["vcgencmd", "measure_temp"], capture_output=True, text=True).stdout.strip()
    throttled = subprocess.run(["vcgencmd", "get_throttled"], capture_output=True, text=True).stdout.strip()
    report("0x0" in throttled, "pi", f"{temp}, {throttled}")
    free_gb = shutil.disk_usage(ROOT).free / 1e9
    report(free_gb > 2, "disk", f"{free_gb:.0f} GB free (a 6-min survey is ~0.5 GB)")
    try:
        with LSM9DS1() as imu:
            bias = imu.calibrate(1.0)
        # Measured -0.2 deg/s (2026-12-10); a bias far off means it moved while
        # calibrating, or the chip is failing.
        report(abs(bias) < 3 and imu.read_errors == 0, "gyro",
               f"bias {bias:+.2f} deg/s, {imu.read_errors} read errors (keep the rover still)")
    except ImuError as e:
        report(False, "gyro", f"{e} (or survey with --no-gyro)")
    print("\nREADY" if not failed else f"\nNOT READY: {', '.join(failed)}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
