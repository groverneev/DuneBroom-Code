#!/usr/bin/env python3
"""Track the camera over the ground from the images alone (motors never move).

    python3 tools/ground_shift.py live --seconds 30    push the rover by hand; prints where
                                                       the camera is vs where it started
    python3 tools/ground_shift.py pair A.jpg B.jpg     shift between two frames
    python3 tools/ground_shift.py replay DIR           saved capture/survey folder (frames.csv):
                                                       writes DIR/ground_shift.csv

Positions are in the first frame's image axes seen from above (mm): x toward
the image's right edge, y toward its top edge; heading clockwise +.
"""

from __future__ import annotations

import argparse
import csv
import sys
import time
from pathlib import Path

import cv2

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from rover.camera_model import CameraModel  # noqa: E402
from rover.ground_shift import GroundTracker, ShiftEstimator  # noqa: E402


def fmt(p, weak: int) -> str:
    return f"x {p.x_mm:7.1f} mm   y {p.y_mm:7.1f} mm   heading {p.heading_deg:6.1f} deg" + (
        f"   ({weak} weak frames)" if weak else "")


def live(args, est: ShiftEstimator) -> None:
    from rover.camera import Camera
    trk = GroundTracker(est)
    with Camera() as cam:
        print("tracking; slide/turn the rover by hand" + (f" for {args.seconds:.0f} s" if args.seconds else
                                                         " (Ctrl+C to stop)"), flush=True)
        end = time.monotonic() + args.seconds if args.seconds else float("inf")
        next_print = 0.0
        try:
            while time.monotonic() < end:
                _, frame = cam.read()
                trk.add(frame)
                if time.monotonic() >= next_print:
                    print(fmt(trk.pose, trk.weak), flush=True)
                    next_print = time.monotonic() + args.every
        except KeyboardInterrupt:
            pass
    print("final: " + fmt(trk.pose, trk.weak))


def pair(args, est: ShiftEstimator) -> None:
    a, b = (cv2.imread(p) for p in (args.a, args.b))
    if a is None or b is None:
        sys.exit("cannot read an image")
    s = est.estimate_frames(a, b)
    print(f"camera moved x {s.x_mm:.1f} mm, y {s.y_mm:.1f} mm ({s.dist_mm:.1f} mm), "
          f"turned {s.rot_deg:.2f} deg clockwise; response {s.response:.2f}")


def replay(args, est: ShiftEstimator) -> None:
    folder = Path(args.dir)
    with open(folder / "frames.csv", newline="") as f:
        rows = list(csv.DictReader(f))
    trk = GroundTracker(est)
    out = folder / "ground_shift.csv"
    t0 = time.monotonic()
    with open(out, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["index", "file", "x_mm", "y_mm", "heading_deg", "step_mm", "step_deg", "response"])
        for r in rows:
            frame = cv2.imread(str(folder / r["file"]))
            s = trk.add(frame)
            p = trk.pose
            w.writerow([r["index"], r["file"], f"{p.x_mm:.1f}", f"{p.y_mm:.1f}", f"{p.heading_deg:.2f}",
                        f"{s.dist_mm:.1f}" if s else "", f"{s.rot_deg:.2f}" if s else "",
                        f"{s.response:.3f}" if s else ""])
    print(f"{len(rows)} frames in {time.monotonic() - t0:.1f} s -> {out}")
    print("end: " + fmt(trk.pose, trk.weak))


def main() -> None:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("live")
    p.add_argument("--seconds", type=float, default=0, help="0 = until Ctrl+C")
    p.add_argument("--every", type=float, default=1.0, help="print interval (s)")
    p = sub.add_parser("pair")
    p.add_argument("a")
    p.add_argument("b")
    p = sub.add_parser("replay")
    p.add_argument("dir")
    args = parser.parse_args()
    est = ShiftEstimator(CameraModel.load())
    {"live": live, "pair": pair, "replay": replay}[args.cmd](args, est)


if __name__ == "__main__":
    main()
