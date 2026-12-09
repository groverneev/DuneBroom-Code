#!/usr/bin/env python3
"""Zoomed crops in tools/bepli_to_yolo.py keep each box on its object."""

import random
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
from bepli_to_yolo import zoom_crops  # noqa: E402


def test_zoom_crops():
    img = np.zeros((480, 640, 3), np.uint8)
    boxes = [(0, 100, 200, 14, 10), (0, 400, 50, 30, 20), (0, 600, 400, 12, 12)]
    for _, x, y, w, h in boxes:
        img[y:y + h, x:x + w] = 255
    rng = random.Random(3)
    n_boxes = 0
    for crop, kept in zoom_crops(img, boxes, 40, rng, size=320):
        assert crop.shape == (320, 320, 3)
        for _, x, y, w, h in kept:
            n_boxes += 1
            assert 0 <= x and 0 <= y and x + w <= 320.5 and y + h <= 320.5
            inner = crop[int(y + h * 0.25):int(y + h * 0.75) + 1, int(x + w * 0.25):int(x + w * 0.75) + 1]
            assert inner.mean() > 200, (x, y, w, h)   # box sits on the white object
        assert crop.mean() < 255 * 0.9
    assert n_boxes >= 40   # every crop is centred near some box
    # a 14 px item is zoomed at least 640/480 (crop capped at the short side), at most 6x
    sizes = [max(b[3], b[4]) for _, kept in zoom_crops(img, boxes[:1], 50, rng, size=640) for b in kept]
    assert 14 * 640 / 480 - 1 <= min(sizes) and max(sizes) <= 14 * 6 + 1, (min(sizes), max(sizes))
    assert max(sizes) > 2 * min(sizes)   # sizes are spread


if __name__ == "__main__":
    test_zoom_crops()
    print("ok")
