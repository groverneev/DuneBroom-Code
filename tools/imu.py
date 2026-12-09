#!/usr/bin/env python3
"""LSM9DS1 checks and gyro-corrected turns (see rover/imu.py for wiring).

    python3 tools/imu.py watch [--seconds 30]   live yaw, rate, bias (no motors);
                                                still = drift, hand turns = sign check
    python3 tools/imu.py turn --deg 90          MOVES MOTORS: turn by heading, report each step
"""

from __future__ import annotations

import argparse
import math
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from rover.imu import LSM9DS1, ImuError  # noqa: E402


def cmd_watch(args) -> None:
    with LSM9DS1() as imu:
        ax, ay, az = imu.accel()
        tilt = math.degrees(math.acos(min(1.0, abs(az) / math.sqrt(ax * ax + ay * ay + az * az))))
        print(f"LSM9DS1 found; chip {'up' if imu.sign < 0 else 'down'}, tilt {tilt:.1f} deg. "
              f"Calibrating, keep it still...")
        imu.start_tracking()
        print(f"bias {imu.bias:+.2f} deg/s; turning clockwise (from above) should raise yaw")
        start = time.monotonic()
        end = start + args.seconds
        while time.monotonic() < end:
            time.sleep(0.5)
            print(f"{time.monotonic() - start:5.1f} s  yaw {imu.yaw:+8.2f}  rate {imu.rate:+7.2f}  "
                  f"bias {imu.bias:+6.2f}  read errors {imu.read_errors}")
        mins = (time.monotonic() - start) / 60
        print(f"yaw {imu.yaw:+.2f} deg after {mins:.1f} min ({imu.yaw / mins:+.2f} deg/min if kept still); "
              f"bias updated {imu.bias_updates} times; {imu.read_errors} read errors")


def cmd_turn(args) -> None:
    from rover import Rover
    from rover.heading import HeadingControl
    with LSM9DS1() as imu, Rover() as rover:
        imu.start_tracking()      # calibrates: rover must be still
        hc = HeadingControl(rover, imu)
        rep = hc.turn_by(args.deg, args.speed)
        for cmd, moved in rep.steps:
            print(f"  commanded {cmd:+7.2f} deg  measured {moved:+7.2f} deg")
        print(f"target {rep.target:.2f}, ended {rep.final:.2f} (error {rep.error:+.2f}); "
              f"learned ratio {hc.ratio:.3f}; imu read errors {imu.read_errors}")


def main() -> None:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    w = sub.add_parser("watch")
    w.add_argument("--seconds", type=float, default=30)
    t = sub.add_parser("turn")
    t.add_argument("--deg", type=float, required=True)
    t.add_argument("--speed", type=int, default=None)
    args = parser.parse_args()
    try:
        {"watch": cmd_watch, "turn": cmd_turn}[args.cmd](args)
    except ImuError as e:
        sys.exit(f"IMU: {e}")


if __name__ == "__main__":
    main()
