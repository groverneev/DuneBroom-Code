#!/usr/bin/env python3
"""Try zero-shot (text-prompted) detectors on survey frames (roadmap 6).

Needs the ML venv on the Pi (~/dbml: torch, transformers, ultralytics):

    ~/dbml/bin/python tools/detect_trial.py --model owlv2 data/detect/scenes/*.jpg
    ~/dbml/bin/python tools/detect_trial.py --model yoloworld --thresh 0.05 IMG...
    ~/dbml/bin/python tools/detect_trial.py --model yoloe --imgsz 640 --out yoloe640 IMG...
    models: owlv2, yoloworld, yoloe, yoloe-pf (prompt-free: names what it
    sees), gdino (Grounding DINO base), llmdet, mmgdino (MM-Grounding-DINO),
    litter (YOLOv8n trained on litter), yolo (our own, --weights W), sam3 (ungated mirror jetjodh/sam3 of facebook/sam3, whose access
    request is still pending)

Natural things (shells, leaves, stones...) are prompted too, so the model can
call them that instead of forcing them into a trash class; only trash
labels count. Writes boxed pictures and detections.json to
data/detect/<model or --out>/ and prints each frame's finds and time;
tools/detect_eval.py scores that json against hand labels.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "detect"

TRASH = ["bottle cap", "cigarette butt", "plastic wrapper", "plastic straw", "piece of plastic",
         "plastic bag", "paper label", "aluminium can", "plastic bottle", "rope or string", "foam piece",
         "cable tie", "ball"]
NATURAL = ["leaf", "seashell", "stone", "twig", "seaweed"]
# Words that make a free-form label (prompt-free models) count as trash.
TRASH_WORDS = {"cap", "cigarette", "butt", "wrapper", "straw", "plastic", "bag", "label", "can", "bottle",
               "rope", "string", "foam", "tie", "ball", "litter", "trash", "garbage", "packet", "wrapping",
               "lid", "cup", "container", "styrofoam", "net", "glove", "mask", "balloon", "tin", "carton"}


def is_trash(label: str) -> bool:
    return label == "trash" or label in TRASH or (label not in NATURAL and bool(TRASH_WORDS & set(label.lower().split())))


def owlv2(model_id: str = "google/owlv2-base-patch16-ensemble"):
    import torch
    from PIL import Image
    from transformers import Owlv2ForObjectDetection, Owlv2Processor
    proc = Owlv2Processor.from_pretrained(model_id)
    model = Owlv2ForObjectDetection.from_pretrained(model_id).eval()
    labels = TRASH + NATURAL
    queries = [[f"a photo of a {t}" for t in labels]]

    def run(bgr: np.ndarray, thresh: float):
        img = Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
        inputs = proc(text=queries, images=img, return_tensors="pt")
        with torch.no_grad():
            out = model(**inputs)
        # OWLv2 pads the image to a square: boxes are relative to that square.
        side = max(img.size)
        res = proc.post_process_grounded_object_detection(out, threshold=thresh,
                                                 target_sizes=torch.tensor([[side, side]]))[0]
        return [(labels[int(l)], float(s), [float(v) for v in b])
                for s, l, b in zip(res["scores"], res["labels"], res["boxes"])]
    return run


def yoloworld(weights: str = "yolov8s-worldv2.pt", imgsz: int = 1280):
    from ultralytics import YOLOWorld
    model = YOLOWorld(weights)
    labels = TRASH + NATURAL
    model.set_classes(labels)

    def run(bgr: np.ndarray, thresh: float):
        r = model.predict(bgr, conf=thresh, imgsz=imgsz, verbose=False)[0]
        return [(labels[int(c)], float(s), [float(v) for v in b])
                for c, s, b in zip(r.boxes.cls, r.boxes.conf, r.boxes.xyxy)]
    return run


def gdino(model_id: str = "IDEA-Research/grounding-dino-base"):
    """Grounding DINO and its retrained descendants (LLMDet, MM-Grounding-DINO)."""
    import torch
    from PIL import Image
    from transformers import AutoModelForZeroShotObjectDetection, AutoProcessor
    proc = AutoProcessor.from_pretrained(model_id)
    model = AutoModelForZeroShotObjectDetection.from_pretrained(model_id).eval()
    labels = TRASH + NATURAL
    text = ". ".join(labels) + "."      # Grounding DINO takes one prompt: lower-case phrases ending in "."

    def run(bgr: np.ndarray, thresh: float):
        img = Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
        inputs = proc(images=img, text=text, return_tensors="pt")
        with torch.no_grad():
            out = model(**inputs)
        res = proc.post_process_grounded_object_detection(
            out, inputs.input_ids, threshold=thresh, text_threshold=thresh,
            target_sizes=[img.size[::-1]])[0]
        names = res.get("text_labels", res["labels"])
        # A box's text can be a fragment or merge of phrases; map it to the prompt it overlaps most.
        return [(closest_label(str(n), labels), float(s), [float(v) for v in b])
                for n, s, b in zip(names, res["scores"], res["boxes"])]
    return run


def closest_label(text: str, labels: list[str]) -> str:
    if text in labels:
        return text
    words = set(text.split())
    return max(labels, key=lambda l: len(words & set(l.split())) / len(set(l.split())))


def sam3(model_id: str = "jetjodh/sam3"):
    """One pass per prompt (SAM 3 takes a single concept at a time); the image
    encoder runs once and is reused for every prompt."""
    import torch
    from PIL import Image
    from transformers import Sam3Model, Sam3Processor
    proc = Sam3Processor.from_pretrained(model_id)
    model = Sam3Model.from_pretrained(model_id).eval()
    labels = TRASH + NATURAL

    def run(bgr: np.ndarray, thresh: float):
        img = Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
        img_inputs = proc(images=img, return_tensors="pt")
        dets = []
        with torch.no_grad():
            vision = model.get_vision_features(pixel_values=img_inputs.pixel_values)
            for label in labels:
                t = proc(text=label, return_tensors="pt")
                out = model(vision_embeds=vision, **t)
                res = proc.post_process_instance_segmentation(
                    out, threshold=thresh, mask_threshold=0.5,
                    target_sizes=img_inputs.get("original_sizes").tolist())[0]
                dets += [(label, float(s), [float(v) for v in b]) for s, b in zip(res["scores"], res["boxes"])]
        return dets
    return run


def yoloe(weights: str = "yoloe-11l-seg.pt", imgsz: int = 1280):
    from ultralytics import YOLOE
    model = YOLOE(weights)
    labels = TRASH + NATURAL
    model.set_classes(labels, model.get_text_pe(labels))

    def run(bgr: np.ndarray, thresh: float):
        r = model.predict(bgr, conf=thresh, imgsz=imgsz, verbose=False)[0]
        return [(labels[int(c)], float(s), [float(v) for v in b])
                for c, s, b in zip(r.boxes.cls, r.boxes.conf, r.boxes.xyxy)]
    return run


def yoloe_pf(weights: str = "yoloe-11l-seg-pf.pt", imgsz: int = 1280):
    """Prompt-free: names objects from its own ~4600-word vocabulary."""
    from ultralytics import YOLOE
    model = YOLOE(weights)

    def run(bgr: np.ndarray, thresh: float):
        r = model.predict(bgr, conf=thresh, imgsz=imgsz, verbose=False)[0]
        return [(r.names[int(c)], float(s), [float(v) for v in b])
                for c, s, b in zip(r.boxes.cls, r.boxes.conf, r.boxes.xyxy)]
    return run


def litter(repo: str = "esapzoi/litter-detection-yolov8"):
    """A small YOLOv8 trained on plastic litter (bags, bottles): one class."""
    from huggingface_hub import hf_hub_download
    from ultralytics import YOLO
    model = YOLO(hf_hub_download(repo, "best.pt"))

    def run(bgr: np.ndarray, thresh: float):
        r = model.predict(bgr, conf=thresh, imgsz=640, verbose=False)[0]
        return [("litter", float(s), [float(v) for v in b]) for s, b in zip(r.boxes.conf, r.boxes.xyxy)]
    return run


def yolo(weights: str = str(ROOT / "data" / "models" / "trash.pt"), imgsz: int = 640):
    """Our own trained detector (tools/coco_to_yolo.py + tools/train_detector.py): every class
    is trash. Trained at 640, so that is the default size."""
    from ultralytics import YOLO
    model = YOLO(weights)

    def run(bgr: np.ndarray, thresh: float):
        r = model.predict(bgr, conf=thresh, imgsz=imgsz, verbose=False)[0]
        return [("trash", float(s), [float(v) for v in b]) for s, b in zip(r.boxes.conf, r.boxes.xyxy)]
    return run


MODELS = {
    "owlv2": owlv2, "yoloworld": yoloworld, "yoloe": yoloe, "yoloe-pf": yoloe_pf, "litter": litter,
    "gdino": gdino,
    "llmdet": lambda: gdino("iSEE-Laboratory/llmdet_base"),
    "mmgdino": lambda: gdino("openmmlab-community/mm_grounding_dino_base_all"),
    "sam3": sam3, "yolo": yolo,
}


def nms_by_box(dets, iou: float = 0.5):
    """One label per object: keep the best-scoring box among overlapping ones."""
    dets = sorted(dets, key=lambda d: -d[1])
    kept = []
    for d in dets:
        if all(box_iou(d[2], k[2]) < iou for k in kept):
            kept.append(d)
    return kept


def box_iou(a, b) -> float:
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def draw(bgr: np.ndarray, dets) -> np.ndarray:
    out = bgr.copy()
    for label, score, (x0, y0, x1, y1) in dets:
        colour = (0, 0, 255) if is_trash(label) else (0, 200, 0)
        cv2.rectangle(out, (int(x0), int(y0)), (int(x1), int(y1)), colour, 4)
        text = f"{label} {score:.2f}"
        cv2.putText(out, text, (int(x0), max(30, int(y0) - 10)), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 0, 0), 6)
        cv2.putText(out, text, (int(x0), max(30, int(y0) - 10)), cv2.FONT_HERSHEY_SIMPLEX, 1.0, colour, 2)
    return out


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", choices=MODELS, required=True)
    parser.add_argument("--thresh", type=float, default=0.1)
    parser.add_argument("--imgsz", type=int, help="inference size for the YOLO models (default 1280; yolo 640)")
    parser.add_argument("--weights", help="weights for --model yolo (default data/models/trash.pt)")
    parser.add_argument("--out", help="output folder name under data/detect/ (default: the model name)")
    parser.add_argument("images", nargs="+")
    args = parser.parse_args()

    t = time.perf_counter()
    kw = {"imgsz": args.imgsz} if args.imgsz else {}
    if args.weights:
        kw["weights"] = args.weights
    run = MODELS[args.model](**kw)
    print(f"{args.model} loaded in {time.perf_counter() - t:.1f} s", flush=True)
    out_dir = OUT / (args.out or args.model)
    out_dir.mkdir(parents=True, exist_ok=True)
    results = {}
    for path in args.images:
        bgr = cv2.imread(path)
        if bgr is None:
            print(f"{path}: cannot read")
            continue
        t = time.perf_counter()
        dets = nms_by_box(run(bgr, args.thresh))
        secs = time.perf_counter() - t
        name = Path(path).stem
        cv2.imwrite(str(out_dir / f"{name}.jpg"), draw(bgr, dets), [cv2.IMWRITE_JPEG_QUALITY, 85])
        results[name] = {"seconds": round(secs, 2),
                         "detections": [{"label": l, "score": round(s, 3), "box": [round(v) for v in b],
                                         "trash": is_trash(l)} for l, s, b in dets]}
        found = ", ".join(f"{l} {s:.2f}" for l, s, _ in dets) or "nothing"
        n_trash = sum(is_trash(l) for l, _, _ in dets)
        print(f"{name}: {secs:.1f} s, {n_trash} trash: {found}", flush=True)
    (out_dir / "detections.json").write_text(json.dumps(results, indent=2))
    print(f"saved {out_dir}")


if __name__ == "__main__":
    main()
