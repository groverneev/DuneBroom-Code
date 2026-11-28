#!/usr/bin/env python3
"""Drive straight for a set time while saving locked camera frames + odometry.

MOVES THE MOTORS: the user must confirm (and say where the rover is) first.

    python3 tools/drive_capture.py --seconds 20             speed from config, 5 fps
    python3 tools/drive_capture.py --seconds 2 --speed 60 --label slow

Records 1 s standing still before and after the drive. Output goes to
data/captures/<date-time>-<label>/ like tools/capture.py; make contact
sheets with tools/contact_sheet.py to look through the frames.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from rover import Rover  # noqa: E402
from rover.camera import Camera  # noqa: E402
from rover.capture import Recorder, new_capture_dir  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=float, required=True, help="driving time")
    parser.add_argument("--speed", type=int, default=None, help="PWM %% for both tracks (default: config drive_speed)")
    parser.add_argument("--fps", type=float, default=5)
    parser.add_argument("--label", default="")
    args = parser.parse_args()
    if not 0 < args.seconds <= 120:
        parser.error("--seconds must be in (0, 120]")

    out = new_capture_dir(args.label or f"drive{args.seconds:g}s")
    with Camera() as cam:
        s = cam.settings
        print(f"camera locked: exposure={s.exposure} gain={s.gain} brightness={s.brightness}", flush=True)
        rover = Rover().open()
        try:
            speed = args.speed or rover.config.drive_speed
            print(f"{rover.ping()}, battery {rover.battery_mv()} mV, speed {speed}", flush=True)
            rec = Recorder(cam, out, args.fps, lambda: rover.encoders()[1:]).start()
            time.sleep(1)
            rover.run_for(speed, speed, args.seconds)
            time.sleep(1)
            n = rec.stop()
            _, left, right = rover.encoders()
        finally:
            rover.stop()
            rover.close()
    mm = (left + right) / 2 / rover.config.ticks_per_mm if rover.config.ticks_per_mm else float("nan")
    print(f"encoders left={left} right={right} (left-right {left - right}), ~{mm:.0f} mm")
    print(f"saved {n} frames in {out}")


if __name__ == "__main__":
    main()
