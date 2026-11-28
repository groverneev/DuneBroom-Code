#!/usr/bin/env python3
"""Contact sheets of a capture, for looking through it by eye (e.g. counting trash).

    python3 tools/contact_sheet.py data/captures/<run>            every 2nd frame
    python3 tools/contact_sheet.py data/captures/<run> --every 1 --from 20 --to 30

Writes <run>/sheets/sheet_NN.jpg, 8 frames per sheet (2 x 4, 640x360 each),
each labelled with frame number, distance driven (encoder mean) and the
left-right tick gap (grows when the rover curves). Prints mean brightness per
frame so washed-out or dark stretches stand out. Driving forward, the ground
slides from the top of the frame to the bottom; one frame spans ~210 mm of
travel, so at 5 fps and speed 70 an item stays in view for ~4 frames.
"""

from __future__ import annotations

import argparse
import csv
import tomllib
from pathlib import Path

import cv2
import numpy as np

# Read the config directly: importing rover needs pyserial, which a laptop may lack.
CONFIG = Path(__file__).resolve().parent.parent / "config" / "rover.toml"
TILE = (640, 360)
PER_SHEET = 8


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("capture", type=Path)
    parser.add_argument("--every", type=int, default=2)
    parser.add_argument("--from", dest="first", type=int, default=1)
    parser.add_argument("--to", dest="last", type=int, default=None)
    args = parser.parse_args()

    rows = list(csv.DictReader(open(args.capture / "frames.csv")))
    last = min(args.last or len(rows), len(rows))
    picks = rows[args.first - 1:last:args.every]
    ticks_per_mm = tomllib.loads(CONFIG.read_text())["calibration"]["ticks_per_mm"] or 1.0
    out = args.capture / "sheets"
    out.mkdir(exist_ok=True)
    for old in out.glob("sheet_*.jpg"):
        old.unlink()

    tiles, sheets = [], []
    for r in picks:
        img = cv2.imread(str(args.capture / r["file"]))
        left, right = int(r.get("left_ticks") or 0), int(r.get("right_ticks") or 0)
        m = (left + right) / 2 / ticks_per_mm / 1000
        tile = cv2.resize(img, TILE)
        label = f"#{int(r['index'])}  {m:.2f} m  L-R {left - right}"
        cv2.putText(tile, label, (8, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 0, 0), 4)
        cv2.putText(tile, label, (8, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 0, 255), 2)
        tiles.append(tile)
        print(f"#{int(r['index']):4d}  {m:5.2f} m  brightness {cv2.cvtColor(img, cv2.COLOR_BGR2GRAY).mean():5.1f}")
    for k in range(0, len(tiles), PER_SHEET):
        group = tiles[k:k + PER_SHEET]
        group += [np.zeros_like(tiles[0])] * (PER_SHEET - len(group))
        sheet = np.vstack([np.hstack(group[j:j + 2]) for j in range(0, PER_SHEET, 2)])
        path = out / f"sheet_{k // PER_SHEET:02d}.jpg"
        cv2.imwrite(str(path), sheet, [cv2.IMWRITE_JPEG_QUALITY, 85])
        sheets.append(path)
    print("\n".join(str(p) for p in sheets))


if __name__ == "__main__":
    main()
