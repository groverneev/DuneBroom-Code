#!/usr/bin/env python3
"""Turn a COCO litter dataset (BePLi, TACO) into a one-class YOLO training set.

BePLi v2: 3722 beach photos, 13 plastic classes, COCO + RLE masks, CC BY-NC-SA,
non-commercial research only. https://www.seanoe.org/data/00858/96963/
(106157.tar.gz, 9.5 GB). Wide beach views at ~750 x 560 px: the median item
is ~13 px, nothing like the rover's close-up frames.
TACO: 1500 close-up photos of litter on the ground (many top-down), 60
classes, CC BY 4.0. Annotations: github.com/pedropro/TACO data/annotations.json;
images from each image's flickr_url. Its file names repeat across batch
folders (batch_1/000006.jpg), so save them flat (batch_1_000006.jpg) and
point a copy of the annotations at those names.

    python tools/coco_to_yolo.py --src DATASET_DIR --out YOLO_DIR

Every class becomes one "trash" class (the rover counts items; it doesn't
sort them) unless --keep-classes. Images are re-saved as JPEG, longest side
--max-side, so the set is small enough to copy around. The images are split
at random (fixed seed) into train / val / test; test also gets a COCO file
(test_gt.json) in the re-saved pixel scale for tools/detect_eval.py.

Every *.json under --src that looks like COCO is read, so it works whether
BePLi ships one file or one per split (its own split is ignored).
"""

from __future__ import annotations

import argparse
import json
import random
from pathlib import Path

import cv2


def find_coco(src: Path) -> list[Path]:
    out = []
    for p in sorted(src.rglob("*.json")):
        try:
            head = json.loads(p.read_text())
        except (ValueError, UnicodeDecodeError):
            continue
        if isinstance(head, dict) and {"images", "annotations", "categories"} <= head.keys():
            out.append(p)
    return out


def index_images(src: Path) -> dict[str, Path]:
    """Basename -> path, for every image under src."""
    idx = {}
    for p in src.rglob("*"):
        if p.suffix.lower() in {".png", ".jpg", ".jpeg"}:
            idx.setdefault(p.name, p)
    return idx


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--max-side", type=int, default=1920)
    ap.add_argument("--val", type=float, default=0.1, help="fraction of images for validation")
    ap.add_argument("--test", type=int, default=150, help="images held out for testing")
    ap.add_argument("--keep-classes", action="store_true")
    ap.add_argument("--seed", type=int, default=0)
    args = ap.parse_args()

    cocos = find_coco(args.src)
    if not cocos:
        raise SystemExit(f"no COCO json under {args.src}")
    files = index_images(args.src)
    print(f"{len(cocos)} COCO files, {len(files)} image files")

    # Merge all COCO files: images keyed by basename (de-duplicated across files).
    images: dict[str, dict] = {}
    anns: dict[str, list] = {}
    cat_names: dict[str, int] = {}
    for c in cocos:
        coco = json.loads(c.read_text())
        cats = {k["id"]: k["name"] for k in coco["categories"]}
        for name in cats.values():
            cat_names.setdefault(name, len(cat_names))
        by_id = {}
        for im in coco["images"]:
            base = Path(im["file_name"]).name
            by_id[im["id"]] = base
            if base not in images:
                images[base] = im
                anns[base] = []
        for a in coco["annotations"]:
            if a.get("iscrowd"):
                continue
            base = by_id.get(a["image_id"])
            if base is not None:
                anns[base].append((cat_names[cats[a["category_id"]]], a["bbox"]))
        print(f"  {c.relative_to(args.src)}: {len(coco['images'])} images, {len(coco['annotations'])} boxes")
    # The same image may appear in several files with the same boxes: drop exact repeats.
    for base in anns:
        anns[base] = list(dict.fromkeys((k, tuple(b)) for k, b in anns[base]))

    names = sorted(images)
    missing = [n for n in names if n not in files]
    if missing:
        print(f"warning: {len(missing)} images listed but not found, e.g. {missing[:3]}")
    names = [n for n in names if n in files]
    random.Random(args.seed).shuffle(names)
    n_val = int(len(names) * args.val)
    split = {"test": names[:args.test], "val": names[args.test:args.test + n_val],
             "train": names[args.test + n_val:]}
    classes = sorted(cat_names, key=cat_names.get) if args.keep_classes else ["trash"]

    test_coco = {"images": [], "annotations": [], "categories": [{"id": 0, "name": "trash"}]}
    for part, members in split.items():
        (args.out / "images" / part).mkdir(parents=True, exist_ok=True)
        (args.out / "labels" / part).mkdir(parents=True, exist_ok=True)
        for i, base in enumerate(members):
            img = cv2.imread(str(files[base]))
            if img is None:
                print(f"cannot read {files[base]}")
                continue
            h, w = img.shape[:2]
            want = (images[base].get("height"), images[base].get("width"))
            if None not in want and (h, w) != want:
                # Usually a photo whose EXIF rotation the labels don't follow.
                print(f"skipping {base}: image is {w}x{h}, labels are for {want[1]}x{want[0]}")
                continue
            s = min(1.0, args.max_side / max(h, w))
            if s < 1.0:
                img = cv2.resize(img, (round(w * s), round(h * s)), interpolation=cv2.INTER_AREA)
            stem = Path(base).stem
            cv2.imwrite(str(args.out / "images" / part / f"{stem}.jpg"), img, [cv2.IMWRITE_JPEG_QUALITY, 92])
            lines = []
            for k, (x, y, bw, bh) in anns[base]:
                cls = k if args.keep_classes else 0
                lines.append(f"{cls} {(x + bw / 2) / w:.6f} {(y + bh / 2) / h:.6f} {bw / w:.6f} {bh / h:.6f}")
                if part == "test":
                    test_coco["annotations"].append({"id": len(test_coco["annotations"]) + 1,
                                                     "image_id": len(test_coco["images"]) + 1, "category_id": 0,
                                                     "bbox": [x * s, y * s, bw * s, bh * s]})
            (args.out / "labels" / part / f"{stem}.txt").write_text("\n".join(lines) + ("\n" if lines else ""))
            if part == "test":
                test_coco["images"].append({"id": len(test_coco["images"]) + 1, "file_name": f"{stem}.jpg",
                                            "width": img.shape[1], "height": img.shape[0]})
            if (i + 1) % 200 == 0:
                print(f"  {part}: {i + 1}/{len(members)}", flush=True)

    (args.out / "test_gt.json").write_text(json.dumps(test_coco))
    yaml = [f"path: {args.out.resolve().as_posix()}", "train: images/train", "val: images/val",
            "test: images/test", "names:"] + [f"  {i}: {n}" for i, n in enumerate(classes)]
    (args.out / "data.yaml").write_text("\n".join(yaml) + "\n")
    n_boxes = sum(len(anns[n]) for n in names)
    print(f"{len(names)} images ({', '.join(f'{k} {len(v)}' for k, v in split.items())}), {n_boxes} boxes, "
          f"classes in source: {', '.join(sorted(cat_names, key=cat_names.get))}")
    print(f"wrote {args.out / 'data.yaml'} and {args.out / 'test_gt.json'}")


if __name__ == "__main__":
    main()
