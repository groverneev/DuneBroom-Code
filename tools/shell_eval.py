#!/usr/bin/env python3
"""How often does a detector call a shell trash?

    python tools/shell_eval.py SHELLTEST data/models/a.pt data/models/b.pt [--device cpu]

SHELLTEST comes from `shell_paste.py paste --split test`: held-out shells
(never trained on) pasted onto zoomed-BePLi test crops, their boxes in
shells.json. A detection at or above the threshold whose centre falls on a
shell, or that overlaps one by IoU >= 0.3, is a shell taken for trash.
Prints, per model and threshold, the share of shells taken for trash.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

THRESHOLDS = (0.3, 0.5)


def iou(a, b) -> float:
    x0, y0, x1, y1 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    inter = max(0, x1 - x0) * max(0, y1 - y0)
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union else 0.0


def on_shell(det, shell) -> bool:
    cx, cy = (det[0] + det[2]) / 2, (det[1] + det[3]) / 2
    return (shell[0] <= cx <= shell[2] and shell[1] <= cy <= shell[3]) or iou(det, shell) >= 0.3


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("shelltest", type=Path)
    ap.add_argument("weights", nargs="+", type=Path)
    ap.add_argument("--imgsz", type=int, default=640)
    ap.add_argument("--device", default=None)
    a = ap.parse_args()
    from ultralytics import YOLO
    shells = json.loads((a.shelltest / "shells.json").read_text())
    n = sum(len(v) for v in shells.values())
    print(f"{n} held-out shells on {len(shells)} images")
    for w in a.weights:
        model = YOLO(str(w))
        hits = {t: 0 for t in THRESHOLDS}
        for name, boxes in shells.items():
            r = model.predict(str(a.shelltest / "images" / "test" / f"{name}.jpg"), imgsz=a.imgsz,
                              conf=min(THRESHOLDS), verbose=False, device=a.device)[0]
            dets = [(b.tolist(), float(c)) for b, c in zip(r.boxes.xyxy, r.boxes.conf)]
            for t in THRESHOLDS:
                hits[t] += sum(any(on_shell(d, s) for d, c in dets if c >= t) for s in boxes)
        print(f"{w.stem:32s} " + "  ".join(f"at {t}: {hits[t] / n:5.1%} of shells taken for trash"
                                           for t in THRESHOLDS), flush=True)


if __name__ == "__main__":
    main()
