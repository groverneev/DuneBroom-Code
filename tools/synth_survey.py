#!/usr/bin/env python3
"""Make a synthetic survey: the simulated rover films a painted beach plot (rover/synth.py).

    python3 tools/synth_survey.py --width 1 --length 1.5 --trash 30 --natural 30
    python3 tools/synth_survey.py ... --no-gyro          heading from encoders (odometry drifts)
    python3 tools/synth_survey.py ... --bepli BEPLI_DIR --bepli-names data/bepli/test_gt.json
                                     paste real BePLi plastic (only images in that COCO file)

Writes data/surveys/<date-time>-synth[-label]/ like a real survey, plus
truth.json (true item positions) and oracle.json (true boxes per frame, as
detections). Then:

    python3 tools/analyze.py data/surveys/<run> --detections oracle.json    counting only
    python3 tools/analyze.py data/surveys/<run>                             with the detector
    python3 tools/survey_eval.py data/surveys/<run>                         score vs truth.json
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cv2  # noqa: E402

from rover.analysis import load_analysis_settings  # noqa: E402
from rover.camera_model import CameraModel  # noqa: E402
from rover.survey import load_survey_settings, make_plan, new_survey_dir  # noqa: E402
from rover.synth import Beach, bepli_cutouts, film_survey  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--width", type=float, default=1.0, help="metres across the lanes")
    ap.add_argument("--length", type=float, default=1.5, help="metres along the lanes")
    ap.add_argument("--trash", type=int, default=30)
    ap.add_argument("--natural", type=int, default=30, help="shells, pebbles, twigs, seaweed")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--no-gyro", action="store_true")
    ap.add_argument("--res", type=float, default=0.5, help="mm per pixel of the painted plot")
    ap.add_argument("--bepli", type=Path, help="extracted BePLi folder: paste its items as trash")
    ap.add_argument("--bepli-names", type=Path,
                    help="COCO json whose image file names (stems) may be used, e.g. the test split's test_gt.json")
    ap.add_argument("--label", default="")
    ap.add_argument("--out", type=Path, help="folder (default data/surveys/<date-time>-synth[-label])")
    args = ap.parse_args()

    cutouts = None
    if args.bepli:
        from tools.bepli_to_yolo import find_coco
        names = None
        if args.bepli_names:
            names = {Path(im["file_name"]).stem for im in json.loads(args.bepli_names.read_text())["images"]}
        cutouts = []
        for c in find_coco(args.bepli):
            imgs = json.loads(c.read_text())["images"]
            keep = None if names is None else {Path(im["file_name"]).name for im in imgs
                                               if Path(im["file_name"]).stem in names}
            cutouts += bepli_cutouts(c, args.bepli, keep, seed=args.seed)
        print(f"{len(cutouts)} BePLi cut-outs")
        if not cutouts:
            sys.exit("no cut-outs found")

    t = time.perf_counter()
    plan = make_plan(args.width * 1000, args.length * 1000, load_survey_settings())
    print(plan.describe())
    beach = Beach(plan.width_mm, plan.length_mm, args.res, args.seed)
    beach.scatter(args.trash, args.natural, cutouts)
    folder = args.out or new_survey_dir("synth" + (f"-{args.label}" if args.label else ""))
    folder.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(folder / "beach.jpg"), cv2.resize(beach.img, None, fx=0.25, fy=0.25, interpolation=cv2.INTER_AREA),
                [cv2.IMWRITE_JPEG_QUALITY, 85])
    n_trash = sum(t.trash for t in beach.things)
    print(f"beach painted: {n_trash} trash, {len(beach.things) - n_trash} natural ({time.perf_counter() - t:.0f} s)")
    s = film_survey(folder, beach, plan, CameraModel.load(), load_analysis_settings().image_forward,
                    gyro=not args.no_gyro, seed=args.seed)
    print(f"{s['status']}: {s['lanes_done']}/{s['lanes_planned']} lanes, {s['frames']} frames "
          f"({time.perf_counter() - t:.0f} s)")
    print(f"saved {folder}")


if __name__ == "__main__":
    main()
