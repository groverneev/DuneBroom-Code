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

BePLi items are small (median box ~14 px) while ours fill 20-250 px of a
640 px view of a frame (0.58 mm/px). --zoom N writes N square crops per
photo instead, each zoomed so one random item spans a random 24-240 px of
--zoom-size, to train (and test) at our camera's scale.
"""

from __future__ import annotations

import argparse
import json
import math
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


def zoom_crops(img, boxes, n: int, rng: random.Random, size: int = 640,
               target: tuple[float, float] = (24, 240), max_zoom: float = 6.0):
    """n square crops of img resized to size x size. Each is zoomed so a random
    box's long side becomes a log-uniform random length in target (zoom capped
    at max_zoom, crop capped at the short side) and shifted at random around it.
    boxes: [(cls, x, y, w, h)] in img pixels. Returns [(crop, boxes in crop
    pixels)], keeping boxes with at least a quarter of their area inside."""
    h, w = img.shape[:2]
    out = []
    for _ in range(n):
        if boxes:
            _, bx, by, bw, bh = rng.choice(boxes)
            want = math.exp(rng.uniform(math.log(target[0]), math.log(target[1])))
            side = size * max(bw, bh, 1) / want
        else:
            bx, by, bw, bh = rng.uniform(0, w), rng.uniform(0, h), 0, 0
            side = size / rng.uniform(1.5, max_zoom)
        s = int(round(min(max(side, size / max_zoom), w, h)))
        cx = bx + bw / 2 + rng.uniform(-0.3, 0.3) * s
        cy = by + bh / 2 + rng.uniform(-0.3, 0.3) * s
        x0 = int(round(min(max(cx - s / 2, 0), w - s)))
        y0 = int(round(min(max(cy - s / 2, 0), h - s)))
        z = size / s
        crop = cv2.resize(img[y0:y0 + s, x0:x0 + s], (size, size),
                          interpolation=cv2.INTER_LINEAR if z > 1 else cv2.INTER_AREA)
        kept = []
        for k, x, y, bw2, bh2 in boxes:
            ax0, ay0 = max(x, x0), max(y, y0)
            ax1, ay1 = min(x + bw2, x0 + s), min(y + bh2, y0 + s)
            if ax1 <= ax0 or ay1 <= ay0 or (ax1 - ax0) * (ay1 - ay0) < 0.25 * bw2 * bh2:
                continue
            nb = ((ax0 - x0) * z, (ay0 - y0) * z, (ax1 - ax0) * z, (ay1 - ay0) * z)
            if min(nb[2], nb[3]) >= 3:
                kept.append((k, *nb))
        out.append((crop, kept))
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--max-side", type=int, default=1920)
    ap.add_argument("--val", type=float, default=0.1, help="fraction of images for validation")
    ap.add_argument("--test", type=int, default=150, help="images held out for testing")
    ap.add_argument("--keep-classes", action="store_true")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--zoom", type=int, default=0, help="write this many zoomed crops per photo instead")
    ap.add_argument("--zoom-size", type=int, default=640)
    args = ap.parse_args()
    rng = random.Random(args.seed + 1)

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
        anns[base] = list(dict.fromkeys((k, *b) for k, b in anns[base]))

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
            stem = Path(base).stem
            if args.zoom:
                samples = [(f"{stem}_z{j}", c, b) for j, (c, b) in
                           enumerate(zoom_crops(img, anns[base], args.zoom, rng, args.zoom_size))]
            else:
                h, w = img.shape[:2]
                s = min(1.0, args.max_side / max(h, w))
                if s < 1.0:
                    img = cv2.resize(img, (round(w * s), round(h * s)), interpolation=cv2.INTER_AREA)
                samples = [(stem, img, [(k, x * s, y * s, bw * s, bh * s) for k, x, y, bw, bh in anns[base]])]
            for name, im, boxes in samples:
                h, w = im.shape[:2]
                cv2.imwrite(str(args.out / "images" / part / f"{name}.jpg"), im, [cv2.IMWRITE_JPEG_QUALITY, 92])
                lines = []
                for k, x, y, bw, bh in boxes:
                    cls = k if args.keep_classes else 0
                    lines.append(f"{cls} {(x + bw / 2) / w:.6f} {(y + bh / 2) / h:.6f} {bw / w:.6f} {bh / h:.6f}")
                    if part == "test":
                        test_coco["annotations"].append({"id": len(test_coco["annotations"]) + 1,
                                                         "image_id": len(test_coco["images"]) + 1, "category_id": 0,
                                                         "bbox": [x, y, bw, bh]})
                (args.out / "labels" / part / f"{name}.txt").write_text("\n".join(lines) + ("\n" if lines else ""))
                if part == "test":
                    test_coco["images"].append({"id": len(test_coco["images"]) + 1, "file_name": f"{name}.jpg",
                                                "width": w, "height": h})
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
