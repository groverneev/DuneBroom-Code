#!/usr/bin/env python3
"""Count the trash in a saved survey and report its density (rover/analysis.py).

    python3 tools/analyze.py data/surveys/<run>                      detector: data/models/trash.pt
    python3 tools/analyze.py data/surveys/<run> --detections FILE    boxes from an earlier run
                                                                     (e.g. analysis/detections.json, oracle.json)
    python3 tools/analyze.py ... --model yoloe --thresh 0.1          any detect_trial.py model
    python3 tools/analyze.py ... --pose hybrid                       surveys without the gyro: headings
                                                                     from image rotation (ground shift)
    python3 tools/analyze.py ... --pose visual                       distances from the images too (slip)

The detector needs the ML venv (Pi: ~/dbml/bin/python). Writes
<run>/analysis/: summary.json (count, area seen, density), items.csv (one
row per item, plot mm), sightings.csv (every box), detections.json (reuse
with --detections to re-count without detecting again), map.png, items.jpg.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from rover.analysis import analyze, load_analysis_settings, save  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("survey", type=Path)
    ap.add_argument("--detections", type=Path, help="detections json (path, or a name inside the survey folder)")
    ap.add_argument("--model", default="yolo", help="detect_trial.py model name (default yolo = our own)")
    ap.add_argument("--weights", help="weights for --model yolo (default data/models/trash.pt)")
    ap.add_argument("--imgsz", type=int)
    ap.add_argument("--thresh", type=float, help="score threshold (default: config [analysis] thresh)")
    ap.add_argument("--pose", choices=["odometry", "hybrid", "visual"],
                    help="hybrid: heading from image rotation (surveys without the gyro); visual: also distance "
                         "(track slip on sand); default: config")
    ap.add_argument("--owner", choices=["auto", "band", "first"],
                    help="which lane counts ground two lanes saw (default: config; auto = band, or first with hybrid)")
    ap.add_argument("--all-frames", action="store_true", help="detect on every lane frame, not just picked ones")
    ap.add_argument("--out", default="analysis", help="output folder name inside the survey")
    args = ap.parse_args()

    settings = load_analysis_settings()
    if args.thresh is not None:
        settings = dataclasses.replace(settings, thresh=args.thresh)
    if args.pose:
        settings = dataclasses.replace(settings, pose=args.pose)
    if args.owner:
        settings = dataclasses.replace(settings, owner=args.owner)
    detections, detector, name = None, None, args.model
    if args.detections:
        p = args.detections if args.detections.exists() else args.survey / args.detections
        detections = json.loads(p.read_text())
        name = p.name
    else:
        from tools.detect_trial import MODELS, is_trash
        kw = {}
        if args.imgsz:
            kw["imgsz"] = args.imgsz
        if args.weights:
            kw["weights"] = args.weights
        run = MODELS[args.model](**kw)
        detector = lambda bgr: [d for d in run(bgr, settings.thresh) if is_trash(d[0])]
    res = analyze(args.survey, detector, detections, settings, all_frames=args.all_frames, model_name=name)
    save(res, args.survey / args.out)
    s = res.summary
    print(f"{s['items']} items in {s['area_m2']:.2f} m^2 seen ({s['coverage']:.0%} of the plot): "
          f"{s['density_per_m2']} items/m^2")
    print(f"saved {args.survey / args.out}")


if __name__ == "__main__":
    main()
