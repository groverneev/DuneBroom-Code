#!/usr/bin/env python3
"""Score a detector through the whole analysis on several synthetic surveys.

    python tools/eval_synth.py --weights data/models/X.pt data/surveys/synth-taco1*
    python tools/eval_synth.py --model yoloe --thresholds 0.1,0.2 SURVEYS...

For each survey: detect once at the lowest threshold (cached in
<survey>/eval-<name>/detections.json), re-count at each threshold, score
against truth.json (tools/survey_eval.py), and print the totals over all
surveys per threshold. Needs the ML venv.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from rover.analysis import analyze, load_analysis_settings, save  # noqa: E402
from tools.survey_eval import evaluate  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("surveys", nargs="+", type=Path)
    ap.add_argument("--model", default="yolo")
    ap.add_argument("--weights")
    ap.add_argument("--imgsz", type=int)
    ap.add_argument("--thresholds", default="0.3,0.4,0.5,0.6")
    ap.add_argument("--name", help="cache folder suffix (default: weights stem or model)")
    args = ap.parse_args()
    ths = [float(t) for t in args.thresholds.split(",")]
    name = args.name or (Path(args.weights).stem if args.weights else args.model)
    base = load_analysis_settings()
    run = None
    totals = {t: {} for t in ths}
    for folder in args.surveys:
        cache = folder / f"eval-{name}"
        det_path = cache / "detections.json"
        if det_path.exists():
            dets = json.loads(det_path.read_text())
        else:
            if run is None:
                from tools.detect_trial import MODELS, is_trash
                kw = {k: v for k, v in (("weights", args.weights), ("imgsz", args.imgsz)) if v}
                model = MODELS[args.model](**kw)
                run = lambda bgr: [d for d in model(bgr, min(ths)) if is_trash(d[0])]
            res = analyze(folder, run, None, dataclasses.replace(base, thresh=min(ths)), model_name=name,
                          log=lambda *a: None)
            cache.mkdir(parents=True, exist_ok=True)
            det_path.write_text(json.dumps(res.detections))
            dets = res.detections
        for t in ths:
            res = analyze(folder, None, dets, dataclasses.replace(base, thresh=t), model_name=name,
                          log=lambda *a: None)
            out = cache / f"t{t}"
            save(res, out)
            r = evaluate(folder, str(out.relative_to(folder)))
            for k in ("expected", "found", "matched", "missed", "false", "false_on_natural", "double"):
                totals[t][k] = totals[t].get(k, 0) + r[k]
            print(f"{folder.name} t={t}: {r['found']} found / {r['expected']} true, {r['false']} false "
                  f"({r['false_on_natural']} natural), {r['double']} double, count {r['count_error_rel']:+.0%}",
                  flush=True)
    print(f"\n{name} over {len(args.surveys)} surveys")
    print(" thresh  true  found  recall  false (natural)  double  count error")
    for t, s in totals.items():
        print(f"  {t:.2f}  {s['expected']:5d}  {s['found']:5d}   {s['matched'] / s['expected']:.2f}   "
              f"{s['false']:4d} ({s['false_on_natural']:3d})    {s['double']:4d}   "
              f"{(s['found'] - s['expected']) / s['expected']:+.0%}")


if __name__ == "__main__":
    main()
