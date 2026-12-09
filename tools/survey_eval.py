#!/usr/bin/env python3
"""Score a survey's analysis against ground truth (roadmap 9).

    python3 tools/survey_eval.py data/surveys/<run> [--analysis analysis] [--truth truth.json]

Ground truth (truth.json in the survey folder): {"items": [{"x_mm", "y_mm",
"size_mm"?}, ...]} in plot coordinates (rover/analysis.py), or just
{"count": N} when only the total is known (count and density errors only).
Synthetic surveys (tools/synth_survey.py) write it; for a real plot, lay or
mark items and tape-measure them from the start corner (x across toward the
lanes' side, y along).

Only true items on ground the analysis saw (its coverage.png) are expected.
An analysed item matches the nearest unmatched true item within --tol mm
(or half that item's size, if larger). Prints matches, misses, false
finds, items counted twice, and the count and density errors.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from pathlib import Path

import cv2

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from rover.analysis import CELL_MM  # noqa: E402


def evaluate(folder: Path, analysis: str = "analysis", truth_name: str = "truth.json", tol: float = 40.0) -> dict:
    a = folder / analysis
    summary = json.loads((a / "summary.json").read_text())
    with open(a / "items.csv", newline="") as f:
        found = [(int(r["item"]), float(r["x_mm"]), float(r["y_mm"])) for r in csv.DictReader(f)]
    truth = json.loads((folder / truth_name).read_text())
    area = summary["area_m2"]
    out = {"found": len(found), "area_m2": area, "density": summary["density_per_m2"]}
    if "items" not in truth:
        n = int(truth["count"])
        out.update(expected=n, count_error=len(found) - n,
                   count_error_rel=(len(found) - n) / n if n else None)
        return out
    cov = cv2.imread(str(a / "coverage.png"), cv2.IMREAD_GRAYSCALE)

    def seen(x, y):
        i, j = int(y // CELL_MM), int(x // CELL_MM)
        return 0 <= i < cov.shape[0] and 0 <= j < cov.shape[1] and cov[i, j] > 0

    expected = [t for t in truth["items"] if seen(t["x_mm"], t["y_mm"])]
    pairs = sorted((math.hypot(fx - t["x_mm"], fy - t["y_mm"]), k, ti)
                   for k, (_, fx, fy) in enumerate(found) for ti, t in enumerate(expected))
    used_f, used_t, matches = set(), set(), []
    near_t = {}
    for d, k, ti in pairs:
        if d > max(tol, expected[ti].get("size_mm", 0) / 2):
            continue
        near_t.setdefault(k, ti)
        if k in used_f or ti in used_t:
            continue
        used_f.add(k)
        used_t.add(ti)
        matches.append(d)
    extra = [k for k in range(len(found)) if k not in used_f]
    doubles = [k for k in extra if k in near_t]           # next to an item already matched
    # False finds on a natural thing (shell, pebble...) rather than bare ground.
    natural = truth.get("natural", [])
    on_natural = [k for k in extra if k not in near_t and any(
        math.hypot(found[k][1] - t["x_mm"], found[k][2] - t["y_mm"]) <= max(tol, t.get("size_mm", 0) / 2)
        for t in natural)]
    n = len(expected)
    out.update(expected=n, truth_total=len(truth["items"]), matched=len(matches),
               missed=n - len(matches), false=len(extra) - len(doubles), double=len(doubles),
               false_on_natural=len(on_natural),
               precision=len(matches) / len(found) if found else 1.0,
               recall=len(matches) / n if n else 1.0,
               count_error=len(found) - n, count_error_rel=(len(found) - n) / n if n else None,
               true_density=round(n / area, 2) if area else None,
               position_error_mm=round(sorted(matches)[len(matches) // 2], 1) if matches else None,
               missed_items=[expected[i].get("id", i) for i in range(n) if i not in used_t])
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("survey", type=Path)
    ap.add_argument("--analysis", default="analysis")
    ap.add_argument("--truth", default="truth.json")
    ap.add_argument("--tol", type=float, default=40.0, help="mm between a found and a true item to match")
    args = ap.parse_args()
    r = evaluate(args.survey, args.analysis, args.truth, args.tol)
    if "matched" in r:
        print(f"{r['expected']} true items on the ground seen ({r['truth_total']} in the plot); found {r['found']}: "
              f"{r['matched']} right, {r['missed']} missed, {r['false']} false ({r['false_on_natural']} on "
              f"natural things), {r['double']} counted twice")
        print(f"precision {r['precision']:.2f}, recall {r['recall']:.2f}, median position error "
              f"{r['position_error_mm']} mm")
        print(f"count error {r['count_error']:+d} ({r['count_error_rel']:+.0%}); density {r['density']} vs true "
              f"{r['true_density']} items/m^2")
        if r["missed_items"]:
            print(f"missed true items: {r['missed_items']}")
    else:
        print(f"found {r['found']}, expected {r['expected']}: count error {r['count_error']:+d} "
              f"({r['count_error_rel']:+.0%})")
    (args.survey / args.analysis / "eval.json").write_text(json.dumps(r, indent=2))


if __name__ == "__main__":
    main()
