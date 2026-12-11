"""Synthetic surveys: a made-up beach plot filmed by the simulated rover.

Tests the analysis end to end without the rover or a beach: the plot is a
painted sand image with trash and natural things (shells, pebbles, twigs,
seaweed) at known positions; the simulated rover (rover/sim.py) drives the
real survey plan over it and a frame is rendered from the rover's TRUE pose
through the real lens model every 1/save_fps s of travel, while frames.csv
records what ODOMETRY believes, as on the rover. So odometry errors, turn
scatter and blur reach the analysis the way they would for real.

Trash is drawn (caps, butts, wrappers, fragments, rope) or pasted from
real litter photos cut out by their masks (TACO, BePLi). Sizes are
in mm; the sand is a painted texture, not a photo, so a detector's result on
it says little about real sand; it checks the counting, not the detector.

Writes a normal survey folder (plan.json, frames.csv, frames/,
summary.json) plus truth.json (items, true poses) and oracle.json (each
frame's true trash boxes, in detect_trial's detections format).
"""

from __future__ import annotations

import csv
import json
import math
import random
from dataclasses import asdict, dataclass
from pathlib import Path

import cv2
import numpy as np

from rover.analysis import Geometry
from rover.camera_model import CameraModel
from rover.sim import SimRover, turn_outcome

MARGIN_MM = 500           # painted ground around the plot (the camera sees past its edges)


# ---- the ground ----

@dataclass
class Thing:
    id: int
    kind: str
    trash: bool
    x_mm: float
    y_mm: float
    size_mm: float        # longest side
    outline: list         # polygon on the plot (mm), for boxes in frames


TRASH_KINDS = ["cap", "butt", "wrapper", "fragment", "rope"]
NATURAL_KINDS = ["shell", "pebble", "twig", "seaweed"]
PLASTIC = [(40, 40, 200), (200, 90, 30), (240, 240, 240), (40, 160, 40), (30, 200, 230), (160, 40, 160),
           (20, 20, 20), (60, 120, 230), (230, 200, 60)]


class Beach:
    """Painted plot at `res` mm per pixel, MARGIN_MM of sand around it."""

    def __init__(self, width_mm: float, length_mm: float, res: float = 0.5, seed: int = 0):
        self.width, self.length, self.res = width_mm, length_mm, res
        self.rng = np.random.default_rng(seed)
        self.r = random.Random(seed)
        w = int((width_mm + 2 * MARGIN_MM) / res)
        h = int((length_mm + 2 * MARGIN_MM) / res)
        self.img = self._sand(w, h)
        self.things: list[Thing] = []

    def _sand(self, w: int, h: int) -> np.ndarray:
        rng = self.rng
        base = np.array([150, 185, 210], np.float32) * rng.uniform(0.85, 1.1)    # BGR sand
        def noise(scale_px: float, amp: float) -> np.ndarray:
            sw, sh = max(2, int(w / scale_px)), max(2, int(h / scale_px))
            n = rng.normal(0, 1, (sh, sw)).astype(np.float32)
            return cv2.resize(n, (w, h), interpolation=cv2.INTER_CUBIC) * amp
        light = noise(400 / self.res, 10) + noise(60 / self.res, 6)
        # Wind ripples: wavy stripes ~80 mm apart.
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        ang = rng.uniform(0, math.pi)
        phase = (xx * math.cos(ang) + yy * math.sin(ang)) * self.res / 80 * 2 * math.pi
        light += 7 * np.sin(phase + noise(300 / self.res, 1.5))
        del xx, yy, phase
        grain = rng.normal(0, 14, (h, w)).astype(np.float32)
        grain = cv2.GaussianBlur(grain, (0, 0), 0.6)
        img = base[None, None, :] + (light + grain)[..., None]
        img += rng.normal(0, 5, (h, w, 3)).astype(np.float32)     # colour speckle
        img = np.clip(img, 0, 255).astype(np.uint8)
        # Scattered dark and light grains, ~1 mm.
        n = int(w * h * 0.002)
        ys, xs = rng.integers(0, h, n), rng.integers(0, w, n)
        shade = rng.choice([60, 90, 230], n)
        for y, x, s in zip(ys, xs, shade):
            cv2.circle(img, (int(x), int(y)), max(1, int(rng.uniform(0.3, 1.0) / self.res)), (int(s * 0.9), int(s), int(s)), -1)
        return img

    def px(self, x_mm: float, y_mm: float) -> tuple[float, float]:
        """Plot mm -> image px (image row 0 = far end, so the image is the plot seen from above)."""
        return (x_mm + MARGIN_MM) / self.res, (self.length + MARGIN_MM - y_mm) / self.res

    # ---- objects ----

    def scatter(self, n_trash: int, n_natural: int, cutouts: list[np.ndarray] | None = None,
                min_gap_mm: float = 15) -> None:
        """Place things at random inside the plot, not overlapping."""
        r = self.r
        kinds = [(True, None)] * n_trash + [(False, None)] * n_natural
        r.shuffle(kinds)
        for trash, _ in kinds:
            for _try in range(200):
                kind = r.choice(TRASH_KINDS if trash else NATURAL_KINDS)
                size = self._size("cutout" if trash and cutouts else kind)
                x, y = r.uniform(0, self.width), r.uniform(0, self.length)
                if all(math.hypot(x - t.x_mm, y - t.y_mm) > (size + t.size_mm) / 2 + min_gap_mm
                       for t in self.things):
                    break
            else:
                continue
            ang = r.uniform(0, 180)
            if trash and cutouts:
                outline = self._paste(r.choice(cutouts), x, y, size, ang)
                kind = "cutout"
            else:
                outline = self._draw(kind, x, y, size, ang)
            self.things.append(Thing(len(self.things) + 1, kind, trash, round(x, 1), round(y, 1), size, outline))

    def _size(self, kind: str) -> float:
        lo, hi = {"cap": (22, 35), "butt": (20, 30), "wrapper": (40, 110), "fragment": (12, 45),
                  "rope": (50, 130), "shell": (15, 50), "pebble": (8, 35), "twig": (50, 150),
                  "seaweed": (30, 90), "cutout": (20, 150)}[kind]
        return round(math.exp(self.r.uniform(math.log(lo), math.log(hi))), 1)

    def _outline(self, x, y, w_mm, h_mm, ang) -> list:
        c, s = math.cos(math.radians(ang)), math.sin(math.radians(ang))
        pts = [(-w_mm / 2, -h_mm / 2), (w_mm / 2, -h_mm / 2), (w_mm / 2, h_mm / 2), (-w_mm / 2, h_mm / 2)]
        return [[round(x + a * c - b * s, 1), round(y + a * s + b * c, 1)] for a, b in pts]

    def _draw(self, kind: str, x: float, y: float, size: float, ang: float) -> list:
        """Paint one thing; returns its outline on the plot (mm)."""
        r, res = self.r, self.res
        cx, cy = self.px(x, y)
        L = size / res
        pad = int(L) + 20
        x0, y0 = int(cx) - pad, int(cy) - pad
        patch = self.img[y0:y0 + 2 * pad, x0:x0 + 2 * pad]
        if patch.shape[0] != 2 * pad or patch.shape[1] != 2 * pad:
            return self._outline(x, y, size, size, ang)
        layer = patch.copy()
        mask = np.zeros(patch.shape[:2], np.uint8)
        c = (pad + (cx - int(cx)), pad + (cy - int(cy)))
        col = tuple(int(v) for v in r.choice(PLASTIC))
        rect = lambda w, h: cv2.boxPoints(((c[0], c[1]), (w, h), -ang)).astype(np.int32)
        w_mm, h_mm = size, size
        if kind == "cap":
            rad = int(L / 2)
            cv2.circle(layer, (int(c[0]), int(c[1])), rad, col, -1, cv2.LINE_AA)
            cv2.circle(layer, (int(c[0]), int(c[1])), int(rad * 0.8), tuple(int(v * 0.75) for v in col), 2, cv2.LINE_AA)
            cv2.circle(layer, (int(c[0] - rad / 3), int(c[1] - rad / 3)), max(1, rad // 5), (250, 250, 250), -1)
            cv2.circle(mask, (int(c[0]), int(c[1])), rad, 255, -1)
        elif kind == "butt":
            h_mm = size * 0.3
            p = rect(L, L * 0.3)
            cv2.fillConvexPoly(layer, p, (235, 240, 240), cv2.LINE_AA)
            tip = cv2.boxPoints(((c[0] + math.cos(math.radians(-ang)) * L * 0.3,
                                  c[1] + math.sin(math.radians(-ang)) * L * 0.3), (L * 0.4, L * 0.3), -ang))
            cv2.fillConvexPoly(layer, tip.astype(np.int32), (70, 140, 200), cv2.LINE_AA)
            cv2.fillConvexPoly(mask, p, 255)
        elif kind in ("wrapper", "fragment"):
            n = r.randint(5, 9)
            angs = sorted(r.uniform(0, 2 * math.pi) for _ in range(n))
            pts = np.array([[c[0] + math.cos(a) * L / 2 * r.uniform(0.55, 1.0),
                             c[1] + math.sin(a) * L / 2 * r.uniform(0.55, 1.0)] for a in angs], np.int32)
            cv2.fillPoly(layer, [pts], col, cv2.LINE_AA)
            if kind == "wrapper":
                col2 = tuple(int(v) for v in r.choice(PLASTIC))
                for k in range(3):
                    off = (k - 1) * L / 5
                    cv2.line(layer, (int(c[0] - L / 2), int(c[1] + off)), (int(c[0] + L / 2), int(c[1] + off)),
                             col2, max(1, int(L / 14)))
                for _ in range(4):   # crinkle highlights
                    a = (int(c[0] + r.uniform(-L / 3, L / 3)), int(c[1] + r.uniform(-L / 3, L / 3)))
                    cv2.line(layer, a, (a[0] + int(L / 8), a[1] + int(r.uniform(-L / 10, L / 10))), (250, 250, 250), 1)
            cv2.fillPoly(mask, [pts], 255)
        elif kind == "rope":
            thick = max(2, int(r.uniform(3, 6) / res))
            pts = []
            a = math.radians(ang)
            for t in np.linspace(-0.5, 0.5, 12):
                bend = math.sin(t * math.pi * r.uniform(1, 2.5)) * L * 0.12
                pts.append([c[0] + t * L * math.cos(a) - bend * math.sin(a), c[1] + t * L * math.sin(a) + bend * math.cos(a)])
            pts = np.array(pts, np.int32)
            cv2.polylines(layer, [pts], False, col, thick, cv2.LINE_AA)
            cv2.polylines(layer, [pts], False, tuple(int(v * 0.7) for v in col), max(1, thick // 4), cv2.LINE_AA)
            cv2.polylines(mask, [pts], False, 255, thick)
        elif kind == "shell":
            rad = (L / 2, L * 0.38)
            cv2.ellipse(layer, (int(c[0]), int(c[1])), (int(rad[0]), int(rad[1])), -ang, 0, 360, (200, 215, 230), -1, cv2.LINE_AA)
            for k in range(1, 5):
                cv2.ellipse(layer, (int(c[0]), int(c[1] + rad[1] * 0.3)), (int(rad[0] * k / 5), int(rad[1] * k / 5)),
                            -ang, 180, 360, (150, 165, 185), 1, cv2.LINE_AA)
            cv2.ellipse(mask, (int(c[0]), int(c[1])), (int(rad[0]), int(rad[1])), -ang, 0, 360, 255, -1)
            h_mm = size * 0.76
        elif kind == "pebble":
            g = r.uniform(70, 150)
            tone = (int(g * 0.95), int(g), int(g * r.uniform(1.0, 1.15)))
            cv2.ellipse(layer, (int(c[0]), int(c[1])), (int(L / 2), int(L * 0.35)), -ang, 0, 360, tone, -1, cv2.LINE_AA)
            cv2.ellipse(mask, (int(c[0]), int(c[1])), (int(L / 2), int(L * 0.35)), -ang, 0, 360, 255, -1)
            h_mm = size * 0.7
        elif kind == "twig":
            a = math.radians(ang)
            p0 = (int(c[0] - L / 2 * math.cos(a)), int(c[1] - L / 2 * math.sin(a)))
            p1 = (int(c[0] + L / 2 * math.cos(a)), int(c[1] + L / 2 * math.sin(a)))
            cv2.line(layer, p0, p1, (40, 70, 100), max(2, int(r.uniform(2, 5) / res)), cv2.LINE_AA)
            cv2.line(mask, p0, p1, 255, max(2, int(4 / res)))
            h_mm = 4
        elif kind == "seaweed":
            for _ in range(6):
                q = (int(c[0] + r.uniform(-L / 3, L / 3)), int(c[1] + r.uniform(-L / 3, L / 3)))
                cv2.ellipse(layer, q, (int(L / 5), int(L / 10)), r.uniform(0, 180), 0, 360, (30, 70, 50), -1, cv2.LINE_AA)
                cv2.ellipse(mask, q, (int(L / 5), int(L / 10)), 0, 0, 360, 255, -1)
        self._shadow_patch(patch, mask)
        m = (cv2.GaussianBlur(mask, (0, 0), 0.7).astype(np.float32) / 255)[..., None]
        patch[:] = (layer * m + patch * (1 - m)).astype(np.uint8)
        return self._outline_from_mask(mask, x0, y0) or self._outline(x, y, w_mm, h_mm, ang)

    def _shadow_patch(self, patch: np.ndarray, mask: np.ndarray) -> None:
        off = max(1, int(1.5 / self.res))
        sh = cv2.GaussianBlur(np.roll(mask, (off, off), (0, 1)).astype(np.float32) / 255, (0, 0), 1.5 / self.res)
        patch[:] = (patch * (1 - 0.35 * sh[..., None])).astype(np.uint8)

    def _outline_from_mask(self, mask: np.ndarray, x0: int, y0: int) -> list | None:
        """The thing's rotated box on the plot (mm), from what was painted."""
        ys, xs = np.nonzero(mask)
        if len(xs) < 3:
            return None
        box = cv2.boxPoints(cv2.minAreaRect(np.c_[xs, ys].astype(np.float32)))
        return [[round(float((x0 + bx) * self.res - MARGIN_MM), 1), round(float(self.length + MARGIN_MM - (y0 + by) * self.res), 1)]
                for bx, by in box]

    def _paste(self, rgba: np.ndarray, x: float, y: float, size: float, ang: float) -> list:
        """A litter cut-out (BGRA, alpha = mask), scaled so its long side is `size` mm."""
        h, w = rgba.shape[:2]
        s = size / self.res / max(h, w)
        img = cv2.resize(rgba, (max(1, int(w * s)), max(1, int(h * s))), interpolation=cv2.INTER_AREA)
        h, w = img.shape[:2]
        side = int(math.hypot(h, w)) + 4
        canvas = np.zeros((side, side, 4), np.uint8)
        canvas[(side - h) // 2:(side - h) // 2 + h, (side - w) // 2:(side - w) // 2 + w] = img
        M = cv2.getRotationMatrix2D((side / 2, side / 2), ang, 1.0)
        canvas = cv2.warpAffine(canvas, M, (side, side), flags=cv2.INTER_LINEAR)
        cx, cy = self.px(x, y)
        x0, y0 = int(cx - side / 2), int(cy - side / 2)
        patch = self.img[y0:y0 + side, x0:x0 + side]
        if patch.shape[:2] != (side, side):
            return self._outline(x, y, size, size, ang)
        mask = canvas[..., 3]
        self._shadow_patch(patch, mask)
        a = (mask.astype(np.float32) / 255)[..., None]
        patch[:] = (canvas[..., :3] * a + patch * (1 - a)).astype(np.uint8)
        return self._outline_from_mask((mask > 127).astype(np.uint8), x0, y0) or self._outline(x, y, size, size, ang)


def rle_counts(s: str) -> list[int]:
    """COCO compressed RLE string -> run lengths (pycocotools' rleFrString)."""
    counts, p = [], 0
    while p < len(s):
        x, k, more = 0, 0, True
        while more:
            c = ord(s[p]) - 48
            x |= (c & 0x1F) << (5 * k)
            more = bool(c & 0x20)
            p += 1
            k += 1
            if not more and (c & 0x10):
                x |= -1 << (5 * k)
        if len(counts) > 2:
            x += counts[-2]
        counts.append(x)
    return counts


def decode_mask(seg, h: int, w: int) -> np.ndarray:
    """COCO segmentation (polygons, or RLE as BePLi uses) -> uint8 mask, 255 inside."""
    if isinstance(seg, list):
        mask = np.zeros((h, w), np.uint8)
        for poly in seg:
            cv2.fillPoly(mask, [np.array(poly, np.float32).reshape(-1, 2).astype(np.int32)], 255)
        return mask
    rh, rw = seg["size"]
    counts = rle_counts(seg["counts"]) if isinstance(seg["counts"], str) else list(seg["counts"])
    flat = np.zeros(rh * rw, np.uint8)
    pos, val = 0, 0
    for n in counts:
        if val:
            flat[pos:pos + n] = 255
        pos += n
        val ^= 1
    return flat.reshape(rw, rh).T.copy()        # runs go down the columns


def litter_cutouts(coco_json: Path, image_dir: Path, names: set[str] | None = None, limit: int = 300,
                  seed: int = 0, min_px: int = 24) -> list[np.ndarray]:
    """BGRA cut-outs of litter photos (TACO, BePLi) from their COCO masks.
    `names`: image file names to use (e.g. only the test split, which the
    detector never saw)."""
    coco = json.loads(Path(coco_json).read_text())
    ims = {im["id"]: im for im in coco["images"]}
    anns = [a for a in coco["annotations"] if a.get("segmentation")
            and (names is None or Path(ims[a["image_id"]]["file_name"]).name in names)
            and min(a["bbox"][2:]) >= min_px]
    random.Random(seed).shuffle(anns)
    paths = {p.name: p for p in Path(image_dir).rglob("*") if p.suffix.lower() in (".jpg", ".jpeg", ".png")}
    out = []
    for a in anns[:limit]:
        im = ims[a["image_id"]]
        p = paths.get(Path(im["file_name"]).name)
        img = cv2.imread(str(p)) if p else None
        if img is None:
            continue
        x, y, w, h = (int(round(v)) for v in a["bbox"])
        mask = decode_mask(a["segmentation"], img.shape[0], img.shape[1])[y:y + h, x:x + w]
        crop = img[y:y + h, x:x + w]
        if crop.size == 0 or mask.shape != crop.shape[:2] or mask.mean() < 10:
            continue
        out.append(np.dstack([crop, mask]))
    return out


# ---- filming ----

class Renderer:
    """Frames of the beach from a pose, through the real lens model."""

    def __init__(self, beach: Beach, geo: Geometry, rng: np.random.Generator):
        self.beach, self.geo, self.rng = beach, geo, rng
        w, h = geo.size
        u, v = np.meshgrid(np.arange(w, dtype=np.float32), np.arange(h, dtype=np.float32))
        self.rf = geo.camera_mm(np.c_[u.ravel(), v.ravel()]).astype(np.float32)   # (right, fwd) per pixel

    def frame(self, pose, blur_px: float = 0.0, brightness: float = 1.0) -> np.ndarray:
        w, h = self.geo.size
        p = self.geo.to_plot(self.rf.astype(np.float64), pose)
        mx = ((p[:, 0] + MARGIN_MM) / self.beach.res).astype(np.float32).reshape(h, w)
        my = ((self.beach.length + MARGIN_MM - p[:, 1]) / self.beach.res).astype(np.float32).reshape(h, w)
        img = cv2.remap(self.beach.img, mx, my, cv2.INTER_LINEAR, borderValue=(128, 128, 128))
        if blur_px >= 1.5:
            k = int(blur_px) | 1
            kern = np.zeros((k, k), np.float32)
            a = self.rng.uniform(0, math.pi)
            c = k // 2
            cv2.line(kern, (int(c - math.cos(a) * c), int(c - math.sin(a) * c)),
                     (int(c + math.cos(a) * c), int(c + math.sin(a) * c)), 1.0, 1)
            img = cv2.filter2D(img, -1, kern / kern.sum())
        img = img.astype(np.float32) * brightness + self.rng.normal(0, 3, img.shape).astype(np.float32)
        return np.clip(img, 0, 255).astype(np.uint8)

    def boxes(self, things: list[Thing], pose, min_visible: float = 0.25) -> list[list[float]]:
        """Pixel boxes of the trash in view (clipped; dropped if mostly outside)."""
        w, h = self.geo.size
        out = []
        for t in things:
            if not t.trash:
                continue
            px = plot_to_pixels(self.geo, np.array(t.outline, np.float64), pose)
            if px is None:
                continue
            x0, y0 = px.min(axis=0)
            x1, y1 = px.max(axis=0)
            full = (x1 - x0) * (y1 - y0)
            cx0, cy0, cx1, cy1 = max(x0, 0), max(y0, 0), min(x1, w - 1), min(y1, h - 1)
            if cx1 <= cx0 or cy1 <= cy0 or full <= 0:
                continue
            if (cx1 - cx0) * (cy1 - cy0) / full >= min_visible:
                out.append([round(float(v), 1) for v in (cx0, cy0, cx1, cy1)] + [t.id])
        return out


def plot_to_pixels(geo: Geometry, pts: np.ndarray, pose) -> np.ndarray:
    """Inverse of Geometry.pixels_to_plot (plot mm -> distorted pixels)."""
    x, y, yaw = pose
    s, c = math.sin(math.radians(yaw)), math.cos(math.radians(yaw))
    ox = (pts[:, 0] - geo.x0) * geo.sign - x
    oy = pts[:, 1] - geo.y0 - y
    f = ox * s + oy * c - geo.ahead
    r = ox * c - oy * s
    # (right, forward) -> image x right / y down (ground at camera height)
    gx, gy = {"top": (r, -f), "bottom": (-r, f), "right": (f, r), "left": (-f, -r)}[geo.forward]
    nx, ny = gx / geo.height, gy / geo.height
    # The lens polynomial folds far-off points back into the frame: pull
    # anything well outside the view (frame corners are at r ~ 0.8) in to r = 1.1.
    r = np.hypot(nx, ny)
    k = np.where(r > 1.1, 1.1 / np.maximum(r, 1e-9), 1.0)
    obj = np.c_[nx * k, ny * k, np.ones(len(pts))]
    px, _ = cv2.projectPoints(obj, np.zeros(3), np.zeros(3), geo.K, geo.dist)
    return px.reshape(-1, 2)


class FilmingRover(SimRover):
    """SimRover that moves in small steps and calls on_frame(phase hint) as a
    camera recording at save_fps / turn_fps would see it: every mm_per_frame
    of travel, every deg_per_frame of turning, and a couple of times while
    stopped."""

    def __init__(self, *a, mm_per_frame: float = 56.0, deg_per_frame: float = 24.0,
                 still_frames: int = 2, slip: tuple[float, float] = (0.98, 1.02), **kw):
        super().__init__(*a, **kw)
        self.mm_per_frame, self.deg_per_frame, self.still_frames = mm_per_frame, deg_per_frame, still_frames
        self.slip = slip
        self.on_frame = lambda moving: None

    def drive_mm(self, mm, speed=None):
        self.moves += 1
        ticks = round(mm * self.config.ticks_per_mm)
        travelled = mm * self.rng.uniform(*self.slip)
        d_yaw = self.rng.uniform(-1, 1) * self.drift * abs(mm) / 1000
        n = max(1, math.ceil(abs(mm) / self.mm_per_frame))
        done = 0
        for k in range(1, n + 1):
            t = round(ticks * k / n) - done
            done += t
            self.left += t
            self.right += t
            step = travelled / n
            mid = math.radians(self.yaw + d_yaw / n / 2)
            self.x += step * math.sin(mid)
            self.y += step * math.cos(mid)
            self.yaw += d_yaw / n
            self.ms += int(abs(step) / 0.28)
            self.on_frame(True)
        for _ in range(self.still_frames):
            self.ms += 200
            self.on_frame(False)
        return _result("D", ticks, ticks)

    def turn_deg(self, degrees, speed=None):
        self.moves += 1
        ticks = round(abs(degrees) * self.config.ticks_per_degree) * (1 if degrees > 0 else -1)
        true = turn_outcome(self.rng, degrees, self.turn_scale)
        n = max(1, math.ceil(abs(degrees) / self.deg_per_frame))
        done = 0
        for k in range(1, n + 1):
            t = round(ticks * k / n) - done
            done += t
            self.left += t
            self.right -= t
            self.yaw += true / n
            self.ms += int(abs(degrees) / n / 0.12)
            self.on_frame(True)
        for _ in range(self.still_frames):
            self.ms += 200
            self.on_frame(False)
        return _result("R", ticks, -ticks)


def _result(kind, left, right):
    from rover.sim import _Result
    return _Result(kind, "TARGET", left, right)


def film_survey(folder: Path, beach: Beach, plan, model: CameraModel, image_forward: str = "top",
                gyro: bool = True, seed: int = 0, slip: float = 0.0, blur_moving: tuple[float, float] = (3, 9),
                jpeg_quality: int = 90, log=print) -> dict:
    """Run the survey plan on the simulated rover over `beach`, saving a
    survey folder like the real one plus truth.json and oracle.json."""
    import rover.heading as heading_mod
    from rover.heading import EncoderYaw, HeadingControl
    from rover.survey import SurveyRunner

    heading_mod.SETTLE_S = 0
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "frames").mkdir(exist_ok=True)
    plan_d = asdict(plan)
    geo = Geometry(model, plan_d, image_forward)
    rng = np.random.default_rng(seed)
    ren = Renderer(beach, geo, rng)
    # Frames as the real recorder takes them: ~280 mm/s at save_fps, turns
    # (~120 deg/s, gyro-measured) at turn_fps.
    sim = FilmingRover(seed=seed, slip=(0.98 - slip, 1.02 - slip), mm_per_frame=280 / plan.settings.save_fps,
                       deg_per_frame=120 / plan.settings.turn_fps)
    imu = sim if gyro else EncoderYaw(sim)
    runner = SurveyRunner(plan, sim, imu, HeadingControl(sim, imu), folder)
    rows, poses, oracle = [], [], {}
    brightness = 1.0

    def on_frame(moving: bool) -> None:
        nonlocal brightness
        ms, left, right, x, y, yaw = runner.odo.update()
        true = (sim.x, sim.y, sim.yaw)
        brightness = float(np.clip(brightness + rng.normal(0, 0.01), 0.9, 1.1))
        blur = rng.uniform(*blur_moving) if moving else 0.0
        img = ren.frame(true, blur, brightness)
        idx = len(rows) + 1
        name = f"{idx:06d}.jpg"
        cv2.imwrite(str(folder / "frames" / name), img, [cv2.IMWRITE_JPEG_QUALITY, jpeg_quality])
        rows.append([idx, f"frames/{name}", f"{1e9 + ms / 1000:.3f}", "", "", ms, left, right, x, y, yaw,
                     runner.phase, runner.lane])
        poses.append([round(v, 2) for v in true])
        oracle[f"{idx:06d}"] = {"seconds": 0, "detections": [
            {"label": "trash", "score": 1.0, "box": b[:4], "trash": True, "thing": b[4]}
            for b in ren.boxes(beach.things, true)]}
        if idx % 50 == 0:
            log(f"  {idx} frames")

    sim.on_frame = on_frame
    summary = runner.run()
    with open(folder / "frames.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["index", "file", "unix_time", "left_ticks", "right_ticks", "ms", "enc_left", "enc_right",
                    "x_mm", "y_mm", "yaw", "phase", "lane"])
        w.writerows(rows)
    truth = {"plot_mm": [beach.width, beach.length], "image_forward": image_forward, "gyro": gyro, "seed": seed,
             "slip": slip,
             "items": [asdict(t) for t in beach.things if t.trash],
             "natural": [asdict(t) for t in beach.things if not t.trash],
             "true_poses": poses}
    (folder / "truth.json").write_text(json.dumps(truth))
    (folder / "oracle.json").write_text(json.dumps(oracle))
    summary["frames"] = len(rows)
    (folder / "summary.json").write_text(json.dumps(summary, indent=2))
    return summary
