#!/usr/bin/env python3
"""Shells as hard negatives: cut them out, paste them unlabelled onto litter photos.

    python tools/shell_paste.py cut   SHELLS_DIR OUT_DIR            # cut-outs + 100 held out
    python tools/shell_paste.py paste OUT_DIR YOLO_SET [YOLO_SET..] --dest DEST --n 1500

The detector's main mistake is calling shells and pebbles trash (TACO, its
main training set, has no beaches). "Shells in the Wild" (DS-77 on Hugging
Face, MIT) is 776 studio photos of single broken shells on dark felt: used
as they are they would only teach "felt = background". So each shell is cut
out of its plain background (`cut`), and pasted onto training photos of
litter on the ground (`paste`) at 4-15 % of the short side (a 1-3 cm shell
in our 210 mm view), away from the labelled litter, with a soft edge and a
drop shadow. The labels are copied unchanged: the shells stay unlabelled, so
the model learns they're background. `cut` holds out every 8th shell
(test/) for scoring the false finds on shells.
"""

from __future__ import annotations

import argparse
import json
import random
import shutil
from pathlib import Path

import cv2
import numpy as np

WORK = 1296            # long side for cutting (photos are 5184 x 3456)
MIN_AREA = 0.003       # of the photo: smaller blobs aren't the shell
MIN_SOLIDITY = 0.85    # blob area / convex hull area
SIZE = (0.04, 0.15)    # pasted shell's long side, as a fraction of the image's short side


def cut(src: Path, out: Path) -> None:
    files = sorted(src.rglob("*.png"), key=lambda p: int(''.join(c for c in p.stem if c.isdigit()) or 0))
    kept = 0
    for i, f in enumerate(files):
        im = cv2.imread(str(f))
        s = WORK / max(im.shape[:2])
        im = cv2.resize(im, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
        # Shell vs dark felt: brightness, Otsu, then the biggest blob, holes filled.
        v = cv2.GaussianBlur(cv2.cvtColor(im, cv2.COLOR_BGR2HSV)[..., 2], (0, 0), 2)
        _, m = cv2.threshold(v, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
        n, lab, stats, _ = cv2.connectedComponentsWithStats(m)
        if n < 2:
            continue
        k = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
        x, y, w, h, area = stats[k]
        touches = x == 0 or y == 0 or x + w >= im.shape[1] or y + h >= im.shape[0]
        if area < MIN_AREA * im.shape[0] * im.shape[1] or touches:
            continue
        mask = np.uint8(lab == k) * 255
        cnts, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        mask = cv2.drawContours(np.zeros_like(mask), cnts, -1, 255, -1)
        hull = cv2.contourArea(cv2.convexHull(max(cnts, key=cv2.contourArea)))
        if mask.sum() / 255 < MIN_SOLIDITY * hull:
            continue                    # ragged: a dark shell the felt threshold only half found
        pad = 4
        x0, y0 = max(x - pad, 0), max(y - pad, 0)
        x1, y1 = min(x + w + pad, im.shape[1]), min(y + h + pad, im.shape[0])
        rgba = np.dstack([im[y0:y1, x0:x1], mask[y0:y1, x0:x1]])
        split = "test" if i % 8 == 0 else "train"
        (out / split).mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(out / split / f"{f.stem}.png"), rgba)
        kept += 1
    print(f"{kept} of {len(files)} shells cut out to {out}/train, {out}/test")


def load_cutouts(folder: Path) -> list[np.ndarray]:
    return [cv2.imread(str(p), cv2.IMREAD_UNCHANGED) for p in sorted(folder.glob("*.png"))]


def paste_one(img: np.ndarray, shell: np.ndarray, boxes: list, rng: random.Random) -> bool:
    """Paste one shell where it doesn't touch a labelled box. False if no room."""
    H, W = img.shape[:2]
    size = rng.uniform(*SIZE) * min(H, W)
    sh = cv2.rotate(shell, rng.choice([cv2.ROTATE_90_CLOCKWISE, cv2.ROTATE_180, cv2.ROTATE_90_COUNTERCLOCKWISE])) \
        if rng.random() < 0.75 else shell
    if rng.random() < 0.5:
        sh = cv2.flip(sh, 1)
    s = size / max(sh.shape[:2])
    sh = cv2.resize(sh, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
    h, w = sh.shape[:2]
    if h < 8 or w < 8 or h >= H or w >= W:
        return False
    for _ in range(30):
        x, y = rng.randrange(0, W - w), rng.randrange(0, H - h)
        if all(x + w < bx0 or x > bx1 or y + h < by0 or y > by1 for bx0, by0, bx1, by1 in boxes):
            break
    else:
        return False
    roi = img[y:y + h, x:x + w].astype(np.float32)
    # Match the spot's sharpness (zoomed BePLi crops are soft): a sharp shell on
    # a soft photo would teach "sharp = shell".
    sigma, rgb = 0.0, sh[..., :3].astype(np.float32)
    target = cv2.Laplacian(cv2.cvtColor(roi.astype(np.uint8), cv2.COLOR_BGR2GRAY), cv2.CV_32F).var()
    for sigma in (0.0, 0.7, 1.0, 1.5, 2.0, 3.0):
        b = cv2.GaussianBlur(rgb, (0, 0), sigma) if sigma else rgb
        inner = cv2.erode(sh[..., 3], np.ones((5, 5), np.uint8)) > 0
        if not inner.any() or cv2.Laplacian(cv2.cvtColor(b.astype(np.uint8), cv2.COLOR_BGR2GRAY),
                                            cv2.CV_32F)[inner].var() <= 1.2 * target:
            break
    rgb = b
    edge = cv2.erode(sh[..., 3], np.ones((3, 3), np.uint8), iterations=2)   # drop the felt fringe
    a = cv2.GaussianBlur(edge.astype(np.float32) / 255, (0, 0), max(0.6, w / 120, sigma))[..., None]
    if not (a[..., 0] > 0.5).any():
        return False                    # too small to survive the trim
    # Match the photo's light a little: shift the shell's brightness toward the spot it lands on.
    rgb *= np.clip(roi.mean() / max(rgb[a[..., 0] > 0.5].mean(), 1), 0.6, 1.4) ** 0.5
    # Soft shadow down-right.
    off = max(1, w // 25)
    shadow = np.zeros_like(a)
    shadow[off:, off:] = a[:-off, :-off]
    shadow = cv2.GaussianBlur(shadow, (0, 0), off)[..., None] * 0.35
    roi = roi * (1 - shadow)
    img[y:y + h, x:x + w] = np.clip(rgb * a + roi * (1 - a), 0, 255).astype(np.uint8)
    boxes.append((x, y, x + w, y + h))
    return True


def paste(cutouts: Path, sets: list[Path], dest: Path, n: int, seed: int = 0, split: str = "train") -> None:
    """split "test": held-out shells on the sets' test images, and the shell
    boxes saved to dest/shells.json (for shell_eval.py)."""
    rng = random.Random(seed)
    shells = load_cutouts(cutouts / split)
    pool = [p for s in sets for p in sorted((s / "images" / split).iterdir())]
    (dest / "images" / split).mkdir(parents=True, exist_ok=True)
    (dest / "labels" / split).mkdir(parents=True, exist_ok=True)
    done = pasted = 0
    shell_boxes = {}
    for p in rng.sample(pool, min(n, len(pool))):
        img = cv2.imread(str(p))
        if img is None:
            continue
        H, W = img.shape[:2]
        lab = p.parent.parent.parent / "labels" / split / (p.stem + ".txt")
        lines = lab.read_text().splitlines() if lab.exists() else []
        boxes = []
        for ln in lines:
            _, cx, cy, bw, bh = map(float, ln.split()[:5])
            boxes.append(((cx - bw / 2) * W, (cy - bh / 2) * H, (cx + bw / 2) * W, (cy + bh / 2) * H))
        n_litter = len(boxes)
        k = sum(paste_one(img, rng.choice(shells), boxes, rng) for _ in range(rng.randint(1, 4)))
        if not k:
            continue
        name = f"{p.parent.parent.parent.name}_{p.stem}"
        cv2.imwrite(str(dest / "images" / split / f"{name}.jpg"), img, [cv2.IMWRITE_JPEG_QUALITY, 92])
        (dest / "labels" / split / f"{name}.txt").write_text("\n".join(lines) + ("\n" if lines else ""))
        shell_boxes[name] = [[round(v, 1) for v in b] for b in boxes[n_litter:]]
        done += 1
        pasted += k
    if split == "test":
        (dest / "shells.json").write_text(json.dumps(shell_boxes))
    print(f"{done} images with {pasted} shells pasted -> {dest}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("cut")
    c.add_argument("src", type=Path)
    c.add_argument("out", type=Path)
    p = sub.add_parser("paste")
    p.add_argument("cutouts", type=Path)
    p.add_argument("sets", nargs="+", type=Path)
    p.add_argument("--dest", type=Path, required=True)
    p.add_argument("--n", type=int, default=1500)
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--split", default="train", choices=["train", "test"])
    a = ap.parse_args()
    if a.cmd == "cut":
        if a.out.exists():
            shutil.rmtree(a.out)
        cut(a.src, a.out)
    else:
        if a.dest.exists():
            shutil.rmtree(a.dest)
        paste(a.cutouts, a.sets, a.dest, a.n, a.seed, a.split)


if __name__ == "__main__":
    main()
