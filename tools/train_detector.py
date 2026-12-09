#!/usr/bin/env python3
"""Train the one-class trash detector on a YOLO set (PC with a GPU).

    python tools/train_detector.py --data DATASET/data.yaml --model yolo11n.pt --imgsz 640 --name bepli-n640

Wraps ultralytics training, then copies the best weights to
data/models/<name>.pt and scores them on the set's test split the way the
rover cares about (tools/detect_eval.py: precision, recall, count error),
writing data/models/<name>-on-<dataset folder>.json (--eval-only scores
an existing model on another set's test split). Copy the chosen .pt to the Pi as
data/models/trash.pt.

Environment on the PC: uv venv with CUDA torch + ultralytics, e.g.
    uv venv ~/dbml --python 3.12
    uv pip install --python ~/dbml/Scripts/python.exe torch torchvision --index-url https://download.pytorch.org/whl/cu128
    uv pip install --python ~/dbml/Scripts/python.exe ultralytics
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.detect_eval import evaluate, load_gt  # noqa: E402


def predict_split(weights: Path, images: list[Path], imgsz: int, conf: float = 0.05) -> tuple[dict, float]:
    """detections in detect_trial's format, keyed by file stem; mean seconds per image."""
    from ultralytics import YOLO
    model = YOLO(str(weights))
    out, t_total = {}, 0.0
    for p in images:
        t = time.perf_counter()
        r = model.predict(str(p), conf=conf, imgsz=imgsz, verbose=False)[0]
        t_total += time.perf_counter() - t
        out[p.stem] = {"detections": [{"label": "trash", "score": float(s), "box": [float(v) for v in b],
                                       "trash": True} for s, b in zip(r.boxes.conf, r.boxes.xyxy)]}
    return out, t_total / max(1, len(images))


def score(gt_path: Path, pred: dict, iou: float = 0.5) -> dict:
    gt = load_gt(gt_path)
    pred_t = {k: [(d["score"], d["box"]) for d in v["detections"]] for k, v in pred.items()}
    rows = [evaluate(gt, pred_t, t / 20, iou) for t in range(1, 20)]
    best = max(rows, key=lambda r: r["f1"])
    return {"best": best, "rows": rows}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", type=Path, required=True, help="data.yaml from tools/coco_to_yolo.py")
    ap.add_argument("--model", default="yolo11n.pt")
    ap.add_argument("--imgsz", type=int, default=640)
    ap.add_argument("--epochs", type=int, default=100)
    ap.add_argument("--batch", type=int, default=16)
    ap.add_argument("--name", required=True)
    ap.add_argument("--patience", type=int, default=25)
    ap.add_argument("--eval-only", action="store_true", help="skip training; score data/models/<name>.pt")
    ap.add_argument("--extra", default="", help="more ultralytics args, k=v,k=v")
    args = ap.parse_args()

    models = ROOT / "data" / "models"
    models.mkdir(parents=True, exist_ok=True)
    dest = models / f"{args.name}.pt"
    extra = dict(kv.split("=", 1) for kv in args.extra.split(",") if kv)
    for k, v in list(extra.items()):
        try:
            extra[k] = json.loads(v)
        except ValueError:
            pass
    if not args.eval_only:
        from ultralytics import YOLO
        model = YOLO(args.model)
        t = time.time()
        model.train(data=str(args.data), imgsz=args.imgsz, epochs=args.epochs, batch=args.batch,
                    patience=args.patience, project=str(ROOT / "data" / "train"), name=args.name,
                    exist_ok=True, plots=True, **extra)
        best = ROOT / "data" / "train" / args.name / "weights" / "best.pt"
        shutil.copy(best, dest)
        print(f"trained in {(time.time() - t) / 60:.0f} min -> {dest}")

    base = args.data.parent
    gt_path = base / "test_gt.json"
    images = sorted((base / "images" / "test").glob("*.jpg"))
    pred, secs = predict_split(dest, images, args.imgsz)
    on = base.name                       # reports are per test set: a model can be scored on several
    (models / f"{args.name}-on-{on}-detections.json").write_text(json.dumps(pred))
    s = score(gt_path, pred)
    b = s["best"]
    report = {"name": args.name, "model": args.model, "imgsz": args.imgsz, "data": str(args.data),
              "test_images": len(images), "seconds_per_image_here": round(secs, 3),
              "best_f1_thresh": b["thresh"], "precision": round(b["precision"], 3), "recall": round(b["recall"], 3),
              "f1": round(b["f1"], 3), "count_err_rel": round(b["count_err_rel"], 3),
              "rows": [{k: (round(v, 3) if isinstance(v, float) else v) for k, v in r.items()} for r in s["rows"]]}
    (models / f"{args.name}-on-{on}.json").write_text(json.dumps(report, indent=2))
    print(f"test split ({len(images)} images): best F1 {b['f1']:.2f} at {b['thresh']:.2f}: precision "
          f"{b['precision']:.2f}, recall {b['recall']:.2f}, count error {b['count_err_rel']:.0%}; "
          f"{secs * 1000:.0f} ms/image here")


if __name__ == "__main__":
    main()
