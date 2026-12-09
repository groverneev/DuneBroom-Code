#!/usr/bin/env python3
"""Checks tools/detect_eval.py matching and scoring. Run: python3 tests/test_detect_eval.py"""

import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import detect_eval as de  # noqa: E402


def test_match():
    gt = [[0, 0, 10, 10], [20, 20, 30, 30]]
    # One good box, one duplicate of it, one far away: 1 TP, 2 FP, 1 miss.
    preds = [(0.9, [0, 0, 10, 10]), (0.8, [1, 1, 10, 10]), (0.7, [50, 50, 60, 60])]
    assert de.match(gt, preds, 0.5) == (1, 2, 1)
    assert de.match(gt, [], 0.5) == (0, 0, 2)
    assert de.match([], preds, 0.5) == (0, 3, 0)


def test_merge():
    preds = [(0.3, [0, 0, 10, 10]), (0.5, [8, 8, 20, 20]), (0.2, [20, 0, 25, 5]), (0.9, [50, 50, 60, 60]),
             (0.05, [0, 0, 100, 100])]           # below threshold: ignored, not merged
    out = sorted(de.merge_boxes(preds, 0.1))
    assert out == [(0.5, [0, 0, 25, 20]), (0.9, [50, 50, 60, 60])], out


def test_evaluate_and_load():
    coco = {"images": [{"id": 1, "file_name": "a/img1.jpg"}, {"id": 2, "file_name": "img2.png"}],
            "annotations": [{"image_id": 1, "bbox": [0, 0, 10, 10]},
                            {"image_id": 2, "bbox": [5, 5, 10, 10]},
                            {"image_id": 2, "bbox": [0, 0, 100, 100], "iscrowd": 1}]}
    pred = {"img1": {"detections": [{"score": 0.9, "box": [0, 0, 10, 10], "trash": True},
                                    {"score": 0.3, "box": [0, 0, 10, 10], "trash": False}]},
            "img2": {"detections": [{"score": 0.2, "box": [5, 5, 15, 15], "trash": True}]},
            "other": {"detections": []}}
    with tempfile.TemporaryDirectory() as d:
        g, p = Path(d, "gt.json"), Path(d, "pred.json")
        g.write_text(json.dumps(coco))
        p.write_text(json.dumps(pred))
        gt, pr = de.load_gt(g), de.load_pred(p)
    assert gt == {"img1": [[0, 0, 10, 10]], "img2": [[5, 5, 15, 15]]}
    assert len(pr["img1"]) == 1          # the non-trash box is dropped
    lo = de.evaluate(gt, pr, 0.1, 0.5)
    assert (lo["tp"], lo["fp"], lo["fn"], lo["images"]) == (2, 0, 0, 2) and lo["f1"] == 1.0
    hi = de.evaluate(gt, pr, 0.5, 0.5)
    assert (hi["tp"], hi["fn"]) == (1, 1) and hi["count_err_per_image"] == 0.5


if __name__ == "__main__":
    test_match()
    test_merge()
    test_evaluate_and_load()
    print("ok")
