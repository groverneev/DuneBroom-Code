#!/usr/bin/env python3
"""Score a detector's output against hand labels (roadmaps 6 and 9).

    python3 tools/detect_eval.py GT.json data/detect/<run>/detections.json [--iou 0.5]

GT is COCO (images[].file_name, annotations[].bbox = x, y, w, h); every
labelled object counts as trash, whatever its class. Predictions are the
detections.json that tools/detect_trial.py writes, keyed by image file stem;
only boxes marked "trash" count. Images missing from the predictions are
skipped, so a run over a subset scores just that subset.

Matching is class-agnostic and greedy by score. For each score threshold it
prints precision, recall, F1 and the count error per image (what density
needs: a detector that splits one item into two boxes scores badly here even
when its boxes look right), then the threshold with the best F1.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path


def box_iou(a, b) -> float:
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def load_gt(path: Path) -> dict[str, list[list[float]]]:
    """COCO -> {file stem: [x0, y0, x1, y1] boxes}, crowd boxes dropped."""
    coco = json.loads(path.read_text())
    stems = {im["id"]: Path(im["file_name"]).stem for im in coco["images"]}
    gt: dict[str, list[list[float]]] = {s: [] for s in stems.values()}
    for a in coco["annotations"]:
        if a.get("iscrowd"):
            continue
        x, y, w, h = a["bbox"]
        gt[stems[a["image_id"]]].append([x, y, x + w, y + h])
    return gt


def load_pred(path: Path) -> dict[str, list[tuple[float, list[float]]]]:
    raw = json.loads(path.read_text())
    return {stem: [(d["score"], d["box"]) for d in r["detections"] if d.get("trash", True)]
            for stem, r in raw.items()}


def merge_boxes(preds, thresh: float):
    """Join kept boxes that overlap or touch into one item (union box, best
    score): zero-shot models often box one tangled object in pieces."""
    items = [[s, list(b)] for s, b in preds if s >= thresh]
    merged = True
    while merged:
        merged = False
        for i in range(len(items)):
            for j in range(i + 1, len(items)):
                a, b = items[i][1], items[j][1]
                if a[0] <= b[2] and b[0] <= a[2] and a[1] <= b[3] and b[1] <= a[3]:
                    items[i] = [max(items[i][0], items[j][0]),
                                [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]]
                    del items[j]
                    merged = True
                    break
            if merged:
                break
    return [tuple(it) for it in items]


def match(gt_boxes, preds, iou: float) -> tuple[int, int, int]:
    """Greedy, best score first: returns true positives, false positives, misses."""
    used = [False] * len(gt_boxes)
    tp = 0
    for _, box in sorted(preds, key=lambda p: -p[0]):
        best, best_i = iou, -1
        for i, g in enumerate(gt_boxes):
            if not used[i]:
                v = box_iou(box, g)
                if v >= best:
                    best, best_i = v, i
        if best_i >= 0:
            used[best_i] = True
            tp += 1
    return tp, len(preds) - tp, len(gt_boxes) - tp


def evaluate(gt, pred, thresh: float, iou: float, merge: bool = False) -> dict:
    tp = fp = fn = 0
    count_err = 0
    stems = [s for s in pred if s in gt]
    for s in stems:
        p = merge_boxes(pred[s], thresh) if merge else [d for d in pred[s] if d[0] >= thresh]
        a, b, c = match(gt[s], p, iou)
        tp, fp, fn = tp + a, fp + b, fn + c
        count_err += abs(len(p) - len(gt[s]))
    prec = tp / (tp + fp) if tp + fp else 1.0
    rec = tp / (tp + fn) if tp + fn else 1.0
    f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
    n_gt = sum(len(gt[s]) for s in stems)
    return {"thresh": thresh, "images": len(stems), "objects": n_gt, "tp": tp, "fp": fp, "fn": fn,
            "precision": prec, "recall": rec, "f1": f1,
            "count_err_per_image": count_err / len(stems) if stems else 0.0,
            "count_err_rel": count_err / n_gt if n_gt else 0.0}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("gt", type=Path)
    ap.add_argument("pred", type=Path)
    ap.add_argument("--iou", type=float, default=0.5)
    ap.add_argument("--merge", action="store_true", help="join overlapping trash boxes into one item first")
    args = ap.parse_args()
    gt, pred = load_gt(args.gt), load_pred(args.pred)
    if not any(s in gt for s in pred):
        raise SystemExit("no predicted image is in the ground truth (file stems must match)")
    rows = [evaluate(gt, pred, t / 20, args.iou, args.merge) for t in range(1, 20)]
    print(f"{args.pred}  IoU >= {args.iou}{'  merged' if args.merge else ''}  {rows[0]['images']} images, {rows[0]['objects']} objects")
    print(" thresh  prec  recall   F1   count err/img  rel")
    for r in rows:
        print(f"  {r['thresh']:.2f}  {r['precision']:.2f}  {r['recall']:.2f}   {r['f1']:.2f}"
              f"     {r['count_err_per_image']:5.2f}     {r['count_err_rel']:.2f}")
    best = max(rows, key=lambda r: r["f1"])
    print(f"best F1 {best['f1']:.2f} at {best['thresh']:.2f}: precision {best['precision']:.2f}, "
          f"recall {best['recall']:.2f}, count error {best['count_err_rel']:.0%} of objects")


if __name__ == "__main__":
    main()
