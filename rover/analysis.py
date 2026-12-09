"""Batch analysis of a saved survey (roadmap 7-8): count each item once, report density.

Runs after the survey, on the Pi or a laptop, from the survey folder alone
(plan.json, frames.csv with a pose per frame, frames/):

1. Pick frames. Only lane frames (turns blur and transits leave the plot),
   and along each lane only enough to see all its ground: neighbouring picks
   overlap by at least the largest item, so every item is whole in one of
   them. Of the candidates for each spot, the sharpest (the rover stops
   between segments, and stopped frames are sharp).
2. Detect trash in the picked frames (any detector: bgr -> [(label, score, box)]).
3. Place every box on the plot: pixel -> ground under the camera (lens model,
   camera height) -> rover pose from odometry -> plot coordinates.
4. Count once. Within a lane, sightings of one item in successive frames
   land on the same ground and are joined (never two boxes of one frame).
   Neighbouring lanes overlap too, and odometry drifts between lanes (tens
   of cm with no gyro), so ground seen by two lanes belongs to one: with
   odometry poses, the lane whose planned line is nearer ("band"); with
   poses from the images (hybrid, visual), the lane that saw it first ("first").
5. Area: the ground the picked frames saw inside the plot, each lane only
   its own. Density = items / that area, so missed ground doesn't dilute it.

Plot coordinates (mm): origin at the plot's start corner, y along the plot
(the direction the rover starts in), x across it toward the side the lanes
advance to (so with side = "left" the map is a mirror image of the ground).
"""

from __future__ import annotations

import csv
import json
import math
import time
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

from rover.camera_model import CALIBRATION_PATH, CameraModel
from rover.config import DEFAULT_CONFIG_PATH

CELL_MM = 10              # coverage raster
EDGE_PX = 4               # a box this close to the frame edge is cut off by it


@dataclass(frozen=True)
class AnalysisSettings:
    image_forward: str    # which image edge the rover's forward points to: top/bottom/left/right
    max_item_mm: float    # picked frames overlap by this much along a lane
    match_mm: float       # sightings whose centres are this close are one item
    thresh: float         # detector score threshold
    pose: str = "odometry"   # hybrid: heading from image rotation; visual: slide from the images too
    owner: str = "auto"      # which lane counts shared ground: band / first / auto (band for odometry poses)


def load_analysis_settings(path: str | Path = DEFAULT_CONFIG_PATH) -> AnalysisSettings:
    with open(path, "rb") as f:
        a = tomllib.load(f).get("analysis", {})
    s = AnalysisSettings(image_forward=a.get("image_forward", "top"),
                         max_item_mm=float(a.get("max_item_mm", 80)),
                         match_mm=float(a.get("match_mm", 30)),
                         thresh=float(a.get("thresh", 0.25)),
                         pose=a.get("pose", "odometry"), owner=a.get("owner", "auto"))
    if s.owner not in ("auto", "band", "first"):
        raise ValueError("analysis owner must be auto, band or first")
    if s.pose not in ("odometry", "hybrid", "visual"):
        raise ValueError("analysis pose must be odometry, hybrid or visual")
    if s.image_forward not in ("top", "bottom", "left", "right"):
        raise ValueError("analysis image_forward must be top, bottom, left or right")
    return s


# ---- geometry ----

class Geometry:
    """Image pixels -> plot millimetres, for a survey's plan and camera."""

    def __init__(self, model: CameraModel, plan: dict, image_forward: str):
        if model.ground is None:
            raise ValueError("camera calibration has no ground view")
        self.K, self.dist = model.K_np, model.dist_np
        self.height = model.ground.height_mm
        self.size = (model.width, model.height)
        self.forward = image_forward
        s = plan["settings"]
        self.ahead = float(s["camera_ahead_mm"])
        self.sign = 1 if s["side"] == "right" else -1
        lanes = plan["lanes"]
        # Plot position of the odometry origin (the rover's start): lane 0's
        # centre line, and the view's centre half a footprint into the plot.
        self.x0 = float(lanes[0]["x_mm"])
        self.y0 = float(s["footprint_along_mm"]) / 2 - self.ahead
        self.width, self.length = float(plan["width_mm"]), float(plan["length_mm"])
        xs = [float(l["x_mm"]) for l in lanes]
        mids = [(a + b) / 2 for a, b in zip(xs, xs[1:])]
        self.bands = list(zip([-math.inf] + mids, mids + [math.inf]))   # x range each lane owns

    def camera_mm(self, px: np.ndarray) -> np.ndarray:
        """N x 2 pixels -> N x 2 (right, forward) mm on the ground from the
        point under the lens, in the rover's axes."""
        n = cv2.undistortPoints(np.asarray(px, np.float64).reshape(-1, 1, 2), self.K, self.dist)
        x, y = (n.reshape(-1, 2) * self.height).T          # image right, image down
        return {"top": np.c_[x, -y], "bottom": np.c_[-x, y],
                "right": np.c_[y, x], "left": np.c_[-y, -x]}[self.forward]

    def to_plot(self, rf: np.ndarray, pose: tuple[float, float, float]) -> np.ndarray:
        """(right, forward) mm from the lens at odometry pose (x, y, yaw) -> plot mm."""
        x, y, yaw = pose
        s, c = math.sin(math.radians(yaw)), math.cos(math.radians(yaw))
        r, f = rf[:, 0], rf[:, 1] + self.ahead
        ox, oy = x + f * s + r * c, y + f * c - r * s
        return np.c_[self.x0 + self.sign * ox, self.y0 + oy]

    def pixels_to_plot(self, px: np.ndarray, pose) -> np.ndarray:
        return self.to_plot(self.camera_mm(px), pose)

    def footprint(self, pose) -> np.ndarray:
        """The frame's four corners on the plot (TL, TR, BR, BL)."""
        w, h = self.size
        return self.pixels_to_plot(np.array([[0, 0], [w - 1, 0], [w - 1, h - 1], [0, h - 1]]), pose)

    def lane_of_x(self, x: float) -> int:
        return next(i for i, (a, b) in enumerate(self.bands) if a <= x < b)


# ---- survey folder ----

@dataclass
class Frame:
    index: int
    file: str
    pose: tuple[float, float, float]     # odometry x, y (mm), yaw (deg)
    phase: str
    lane: int
    ticks: tuple[int, int] = (0, 0)      # left, right encoder totals
    sharpness: float = 0.0

    @property
    def stem(self) -> str:
        return Path(self.file).stem


def load_frames(folder: Path) -> list[Frame]:
    with open(folder / "frames.csv", newline="") as f:
        rows = list(csv.DictReader(f))
    out = []
    for r in rows:
        if r.get("x_mm", "") == "":
            continue
        ticks = (int(r.get("enc_left") or 0), int(r.get("enc_right") or 0))
        out.append(Frame(int(r["index"]), r["file"], (float(r["x_mm"]), float(r["y_mm"]), float(r["yaw"])),
                         r.get("phase", "lane"), int(r.get("lane") or 0), ticks))
    return out


def sharpness(path: Path) -> float:
    """Variance of the Laplacian at quarter size: higher = sharper."""
    g = cv2.imread(str(path), cv2.IMREAD_REDUCED_GRAYSCALE_4)
    return float(cv2.Laplacian(g, cv2.CV_32F).var()) if g is not None else 0.0


def pick_frames(frames: list[Frame], geo: Geometry, folder: Path, overlap_mm: float) -> list[Frame]:
    """Lane frames spaced along each lane so neighbours overlap by overlap_mm;
    the sharpest of the candidates in the last 40% before each spot."""
    along = None
    picked: list[Frame] = []
    by_lane: dict[int, list[Frame]] = {}
    for fr in frames:
        if fr.phase == "lane":
            by_lane.setdefault(fr.lane, []).append(fr)
    for lane, frs in sorted(by_lane.items()):
        fp = geo.footprint(frs[0].pose)
        along = along or float(np.linalg.norm(fp[0] - fp[3]) if geo.forward in ("top", "bottom")
                               else np.linalg.norm(fp[0] - fp[1]))
        step = max(along - overlap_mm, 10.0)
        # Distance travelled along the lane at each frame (camera centre path).
        centres = np.array([geo.to_plot(np.zeros((1, 2)), f.pose)[0] for f in frs])
        d = np.concatenate([[0.0], np.cumsum(np.linalg.norm(np.diff(centres, axis=0), axis=1))])
        for f in frs:
            f.sharpness = sharpness(folder / f.file)
        # The lane's first spot: the sharpest frame before the rover has moved much.
        start = [i for i in range(len(frs)) if d[i] <= 0.4 * step] or [0]
        last = max(start, key=lambda i: frs[i].sharpness)
        picks = [last]
        while True:
            ahead = [i for i in range(last + 1, len(frs)) if d[i] - d[last] <= step]
            beyond = [i for i in range(last + 1, len(frs)) if d[i] - d[last] > step]
            if not beyond:
                # End of the lane: the last frame, if it shows ground the picks haven't.
                if d[-1] - d[last] > 0.25 * step and len(frs) - 1 != last:
                    picks.append(len(frs) - 1)
                break
            window = [i for i in ahead if d[i] - d[last] >= 0.6 * step]
            last = max(window, key=lambda i: frs[i].sharpness) if window else beyond[0]
            picks.append(last)
        picked += [frs[i] for i in picks]
    return picked


def image_poses(frames: list[Frame], folder: Path, model: CameraModel, ticks_per_mm: float,
                translate: bool = False, image_forward: str = "top", ahead_mm: float = 0.0,
                min_response: float = 0.08, max_slide_mm: float = 150, log=print) -> dict:
    """Re-derive every frame's pose from the ground shift between successive frames.

    hybrid (translate=False): heading changes from the image rotation,
    distance from the encoders. Skid turns scatter ~10% by encoder counts,
    so without a gyro the heading is odometry's weak part; the image
    rotation doesn't depend on how the camera is mounted.
    visual (translate=True): the slide too, so track slip on sand (encoders
    counting more than the ground moved) doesn't stretch the map. Needs
    image_forward right (the hand-push test) and the camera height from the
    calibration (sinking into sand shrinks distances by height change / 269 mm).

    Pairs whose match is weak, or that disagree with odometry's turn by over
    30 deg, fall back to odometry; frames where the encoders didn't move keep
    the pose. Changes frames in place.

    Also checks the setup from straight moves: which image edge the camera
    slides toward when the encoders say forward (should be image_forward),
    and image distance / encoder distance (below 1 = the tracks slipped, or
    ticks_per_mm is off for this ground). Returns those numbers."""
    from rover.ground_shift import ShiftEstimator
    est = ShiftEstimator(model)
    rx, ry, yaw = frames[0].pose
    used = 0
    straight = []                        # (image angle of the slide, image / encoder distance)
    prev, prev_p = frames[0], None
    for k, f in enumerate(frames):
        if k == 0:
            prev_p = est.prepare(cv2.imread(str(folder / f.file), cv2.IMREAD_GRAYSCALE))
            continue
        dl, dr = f.ticks[0] - prev.ticks[0], f.ticks[1] - prev.ticks[1]
        d_odo = f.pose[2] - prev.pose[2]
        if dl == 0 and dr == 0:          # standing still: nothing moved, keep the reference frame
            f.pose = (rx, ry, yaw)
            continue
        p = est.prepare(cv2.imread(str(folder / f.file), cv2.IMREAD_GRAYSCALE))
        s = est.estimate(prev_p, p)
        good = s.response >= min_response and abs(s.rot_deg - d_odo) < 30
        d_yaw = s.rot_deg if good else d_odo
        used += good
        ds = (dl + dr) / 2 / ticks_per_mm
        if good and abs(d_yaw) < 1 and abs(ds) > 20 and s.dist_mm < max_slide_mm and dl * dr > 0:
            sign = 1 if ds > 0 else -1
            straight.append((math.degrees(math.atan2(sign * s.y_mm, sign * s.x_mm)), s.dist_mm / abs(ds)))
        h = math.radians(yaw)
        if translate and good and s.dist_mm < max_slide_mm:
            # Camera motion in frame a's image axes (x right, y up) -> rover (right, forward).
            r, fw = {"top": (s.x_mm, s.y_mm), "bottom": (-s.x_mm, -s.y_mm),
                     "right": (-s.y_mm, s.x_mm), "left": (s.y_mm, -s.x_mm)}[image_forward]
            cx = rx + ahead_mm * math.sin(h) + fw * math.sin(h) + r * math.cos(h)
            cy = ry + ahead_mm * math.cos(h) + fw * math.cos(h) - r * math.sin(h)
            yaw += d_yaw
            h2 = math.radians(yaw)
            rx, ry = cx - ahead_mm * math.sin(h2), cy - ahead_mm * math.cos(h2)
        else:
            mid = math.radians(yaw + d_yaw / 2)
            rx, ry, yaw = rx + ds * math.sin(mid), ry + ds * math.cos(mid), yaw + d_yaw
        f.pose = (rx, ry, yaw)
        prev, prev_p = f, p
        if k % 100 == 0:
            log(f"  poses {k}/{len(frames)}")
    check = {"pairs_from_images": used, "pairs": len(frames) - 1, "straight_pairs": len(straight)}
    if straight:
        edges = {"right": 0, "top": 90, "left": 180, "bottom": -90}
        votes = {e: sum(1 for a, _ in straight if abs((a - deg + 180) % 360 - 180) < 45) for e, deg in edges.items()}
        check.update(forward_edge=max(votes, key=votes.get), forward_votes=votes,
                     distance_ratio=round(float(np.median([r for _, r in straight])), 3))
    return check


# ---- detections on the plot ----

@dataclass
class Sighting:
    frame: Frame
    label: str
    score: float
    box: list[float]          # x0, y0, x1, y1 px
    centre: np.ndarray        # plot mm
    corners: np.ndarray       # 4 x 2 plot mm
    size_mm: float
    whole: bool               # not cut off by the frame edge
    item: int = -1

    @property
    def bounds(self) -> tuple[float, float, float, float]:
        (x0, y0), (x1, y1) = self.corners.min(axis=0), self.corners.max(axis=0)
        return x0, y0, x1, y1


def place(frame: Frame, dets, geo: Geometry) -> list[Sighting]:
    out = []
    w, h = geo.size
    for label, score, b in dets:
        x0, y0, x1, y1 = b
        pts = np.array([[x0, y0], [x1, y0], [x1, y1], [x0, y1], [(x0 + x1) / 2, (y0 + y1) / 2]])
        p = geo.pixels_to_plot(pts, frame.pose)
        size = max(np.linalg.norm(p[1] - p[0]), np.linalg.norm(p[3] - p[0]))
        whole = x0 > EDGE_PX and y0 > EDGE_PX and x1 < w - 1 - EDGE_PX and y1 < h - 1 - EDGE_PX
        out.append(Sighting(frame, label, score, list(b), p[4], p[:4], float(size), whole))
    return out


def _overlap(a: Sighting, b: Sighting) -> float:
    """Intersection of the two boxes on the ground over the smaller one's area."""
    ax0, ay0, ax1, ay1 = a.bounds
    bx0, by0, bx1, by1 = b.bounds
    ix = max(0.0, min(ax1, bx1) - max(ax0, bx0))
    iy = max(0.0, min(ay1, by1) - max(ay0, by0))
    small = min((ax1 - ax0) * (ay1 - ay0), (bx1 - bx0) * (by1 - by0))
    return ix * iy / small if small > 0 else 0.0


def group(sightings: list[Sighting], match_mm: float, min_overlap: float = 0.5) -> list[list[Sighting]]:
    """Join sightings of one item: different frames, and centres within
    match_mm or boxes mostly overlapping (a box cut by the frame edge sits
    inside the whole one). Closest pairs first; two boxes from one frame are
    never joined, even through others."""
    n = len(sightings)
    pairs = []
    for i in range(n):
        for j in range(i + 1, n):
            a, b = sightings[i], sightings[j]
            if a.frame.index == b.frame.index:
                continue
            dist = float(np.linalg.norm(a.centre - b.centre))
            if dist <= match_mm or _overlap(a, b) >= min_overlap:
                pairs.append((dist, i, j))
    parent = list(range(n))
    frames = [{s.frame.index} for s in sightings]

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for _, i, j in sorted(pairs):
        ri, rj = root(i), root(j)
        if ri == rj or frames[ri] & frames[rj]:
            continue
        parent[rj] = ri
        frames[ri] |= frames[rj]
    groups: dict[int, list[Sighting]] = {}
    for i in range(n):
        groups.setdefault(root(i), []).append(sightings[i])
    return list(groups.values())


@dataclass
class Item:
    id: int
    lane: int
    best: Sighting
    sightings: list[Sighting]

    @property
    def x_mm(self) -> float:
        return float(self.best.centre[0])

    @property
    def y_mm(self) -> float:
        return float(self.best.centre[1])

    @property
    def score(self) -> float:
        return max(s.score for s in self.sightings)


def lane_ground(picked: list[Frame], geo: Geometry, owner: str) -> dict[int, np.ndarray]:
    """Ground each lane owns, as rasters (CELL_MM cells, row 0 = plot y 0):
    what its picked frames saw inside the plot, and then
      band:  only its own band (nearer its planned line than the
             neighbours'): safe when odometry drifts between lanes;
      first: only ground no earlier lane saw: uses all the ground seen,
             but needs poses that agree between lanes (gyro or hybrid)."""
    nx, ny = math.ceil(geo.width / CELL_MM), math.ceil(geo.length / CELL_MM)
    xs = (np.arange(nx) + 0.5) * CELL_MM
    seen = np.zeros((ny, nx), np.uint8)
    by_lane: dict[int, list[Frame]] = {}
    for f in picked:
        by_lane.setdefault(f.lane, []).append(f)
    owned = {}
    for lane in sorted(by_lane):
        m = np.zeros_like(seen)
        for f in by_lane[lane]:
            cv2.fillConvexPoly(m, np.round(geo.footprint(f.pose) / CELL_MM - 0.5).astype(np.int32), 1)
        if owner == "band":
            lo, hi = geo.bands[lane] if lane < len(geo.bands) else (-math.inf, math.inf)
            m[:, (xs < lo) | (xs >= hi)] = 0
        else:
            m &= 1 - seen
        seen |= m
        owned[lane] = m
    return owned


def _extent(g: list[Sighting]) -> tuple[float, float, float, float]:
    b = np.array([s.bounds for s in g])
    return b[:, 0].min(), b[:, 1].min(), b[:, 2].max(), b[:, 3].max()


def _extent_overlap(a, b) -> float:
    """Intersection over the smaller of two (x0, y0, x1, y1) boxes."""
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    small = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
    return ix * iy / small if small > 0 else 0.0


def count_items(sightings: list[Sighting], match_mm: float, owned: dict[int, np.ndarray],
                min_overlap: float = 0.3) -> list[Item]:
    """Group each lane's sightings into items; keep the items on ground the lane owns.

    An item wider than the lanes' overlap that lies across two lanes is cut
    by the frame's side edge in both, and each lane's part can sit in its own
    band: groups from different lanes are joined when one of them was never
    seen whole and their extents on the ground overlap. That needs poses that
    agree between lanes; with drifting odometry the parts don't overlap and
    nothing is joined."""
    by_lane: dict[int, list[Sighting]] = {}
    for s in sightings:
        by_lane.setdefault(s.frame.lane, []).append(s)
    groups = [(lane, g) for lane, ss in sorted(by_lane.items()) for g in group(ss, match_mm)]
    parent = list(range(len(groups)))

    def root(i):
        while parent[i] != i:
            i = parent[i]
        return i

    ext = [_extent(g) for _, g in groups]
    seen_whole = [any(s.whole for s in g) for _, g in groups]
    for a in range(len(groups)):
        for b in range(a + 1, len(groups)):
            if groups[a][0] == groups[b][0] or (seen_whole[a] and seen_whole[b]):
                continue
            if _extent_overlap(ext[a], ext[b]) >= min_overlap:
                parent[root(b)] = root(a)
    clusters: dict[int, list[int]] = {}
    for i in range(len(groups)):
        clusters.setdefault(root(i), []).append(i)

    items: list[Item] = []
    for members in sorted(clusters.values()):
        g = [s for i in members for s in groups[i][1]]
        lanes = {groups[i][0] for i in members}
        # The best view: a whole one, then the biggest, then the highest score.
        best = max(g, key=lambda s: (s.whole, s.size_mm, s.score))
        r, c = int(best.centre[1] // CELL_MM), int(best.centre[0] // CELL_MM)
        if not any(lane in owned and 0 <= r < owned[lane].shape[0] and 0 <= c < owned[lane].shape[1]
                   and owned[lane][r, c] for lane in lanes):
            continue
        item = Item(len(items) + 1, best.frame.lane, best, g)
        for s in g:
            s.item = item.id
        items.append(item)
    return items


# ---- the whole job ----

@dataclass
class Result:
    folder: Path
    picked: list[Frame]
    sightings: list[Sighting]
    items: list[Item]
    covered: np.ndarray
    geo: Geometry
    summary: dict = field(default_factory=dict)
    detections: dict = field(default_factory=dict)


def analyze(folder: Path, detector=None, detections: dict | None = None,
            settings: AnalysisSettings | None = None, model: CameraModel | None = None,
            all_frames: bool = False, model_name: str = "", log=print) -> Result:
    """detector: bgr -> [(label, score, [x0, y0, x1, y1])], trash only; or
    detections: {frame stem: {"detections": [{label, score, box, trash}]}}
    (detect_trial's json) for frames already processed. Frames missing from
    `detections` go through the detector when there is one."""
    settings = settings or load_analysis_settings()
    model = model or CameraModel.load(CALIBRATION_PATH)
    plan = json.loads((folder / "plan.json").read_text())
    geo = Geometry(model, plan, settings.image_forward)
    frames = load_frames(folder)
    t0 = time.perf_counter()
    image_check = None
    if settings.pose in ("hybrid", "visual"):
        from rover.config import load_config
        image_check = image_poses(frames, folder, model, load_config().ticks_per_mm,
                                  translate=settings.pose == "visual", image_forward=settings.image_forward,
                                  ahead_mm=geo.ahead, log=log)
        c = image_check
        log(f"{settings.pose} poses: from the images on {c['pairs_from_images']} of {c['pairs']} frame pairs "
            f"({time.perf_counter() - t0:.0f} s); end yaw {frames[-1].pose[2]:.1f} deg")
        if "forward_edge" in c:
            log(f"  straight moves ({c['straight_pairs']}): the ground slides as if forward = image "
                f"{c['forward_edge']} {c['forward_votes']}; image / encoder distance {c['distance_ratio']}")
            if c["forward_edge"] != settings.image_forward:
                log(f"  WARNING: config [analysis] image_forward = {settings.image_forward!r}, "
                    f"the images say {c['forward_edge']!r}")
    t_pose = time.perf_counter() - t0
    t0 = time.perf_counter()
    if all_frames:
        picked = [f for f in frames if f.phase == "lane"]
    else:
        picked = pick_frames(frames, geo, folder, settings.max_item_mm)
    t_pick = time.perf_counter() - t0
    log(f"{len(frames)} frames, {sum(f.phase == 'lane' for f in frames)} on lanes, {len(picked)} picked "
        f"({t_pick:.1f} s)")

    detections = dict(detections or {})
    t0 = time.perf_counter()
    ran = 0
    for k, f in enumerate(picked):
        if f.stem in detections:
            continue
        if detector is None:
            raise ValueError(f"no detections for frame {f.stem} and no detector")
        bgr = cv2.imread(str(folder / f.file))
        t = time.perf_counter()
        dets = detector(bgr)
        detections[f.stem] = {"seconds": round(time.perf_counter() - t, 2),
                              "detections": [{"label": l, "score": round(s, 3), "box": [round(v, 1) for v in b],
                                              "trash": True} for l, s, b in dets]}
        ran += 1
        if ran % 10 == 0:
            log(f"  detected {k + 1}/{len(picked)} frames")
    t_detect = time.perf_counter() - t0

    sightings = []
    for f in picked:
        dets = [(d["label"], d["score"], d["box"]) for d in detections[f.stem]["detections"]
                if d.get("trash", True) and d["score"] >= settings.thresh]
        sightings += place(f, dets, geo)
    owner = settings.owner if settings.owner != "auto" else ("band" if settings.pose == "odometry" else "first")
    owned = lane_ground(picked, geo, owner)
    items = count_items(sightings, settings.match_mm, owned)
    covered = np.zeros((math.ceil(geo.length / CELL_MM), math.ceil(geo.width / CELL_MM)), np.uint8)
    for m in owned.values():
        covered |= m
    area_m2 = float(covered.sum()) * CELL_MM ** 2 / 1e6
    plot_m2 = geo.width * geo.length / 1e6
    per_lane = []
    for lane in sorted({f.lane for f in picked}):
        per_lane.append({"lane": lane, "frames": sum(f.lane == lane for f in picked),
                         "sightings": sum(s.frame.lane == lane for s in sightings),
                         "items": sum(i.lane == lane for i in items)})
    summary = {
        "survey": folder.name,
        "model": model_name,
        "thresh": settings.thresh,
        "items": len(items),
        "area_m2": round(area_m2, 3),
        "plot_m2": round(plot_m2, 3),
        "coverage": round(area_m2 / plot_m2, 3) if plot_m2 else 0.0,
        "density_per_m2": round(len(items) / area_m2, 2) if area_m2 else None,
        "frames": len(frames),
        "frames_picked": len(picked),
        "sightings": len(sightings),
        "frames_detected_now": ran,
        "pose": settings.pose,
        "owner": owner,
        "end_pose": [round(v, 1) for v in frames[-1].pose] if frames else None,
        "image_check": image_check,
        "seconds": {"pose": round(t_pose, 1), "pick": round(t_pick, 1), "detect": round(t_detect, 1),
                    "per_frame": round(t_detect / ran, 2) if ran else None},
        "per_lane": per_lane,
        "settings": {"image_forward": settings.image_forward, "max_item_mm": settings.max_item_mm,
                     "match_mm": settings.match_mm},
    }
    return Result(folder, picked, sightings, items, covered, geo, summary, detections)


# ---- outputs ----

def save(res: Result, out: Path) -> None:
    """analysis/: summary.json, items.csv, sightings.csv, detections.json
    (reusable with --detections), map.png, items.jpg (a crop of each item),
    coverage.png (ground seen, CELL_MM cells, row 0 = plot y 0)."""
    out.mkdir(parents=True, exist_ok=True)
    (out / "summary.json").write_text(json.dumps(res.summary, indent=2))
    (out / "detections.json").write_text(json.dumps(res.detections))
    with open(out / "items.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["item", "x_mm", "y_mm", "size_mm", "score", "label", "lane", "sightings", "frame", "box"])
        for it in res.items:
            b = it.best
            w.writerow([it.id, round(it.x_mm), round(it.y_mm), round(b.size_mm), round(it.score, 3), b.label,
                        it.lane, len(it.sightings), b.frame.file, " ".join(str(round(v)) for v in b.box)])
    with open(out / "sightings.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["frame", "lane", "item", "x_mm", "y_mm", "size_mm", "score", "label", "whole", "box"])
        for s in res.sightings:
            w.writerow([s.frame.file, s.frame.lane, s.item, round(float(s.centre[0])), round(float(s.centre[1])),
                        round(s.size_mm), round(s.score, 3), s.label, int(s.whole),
                        " ".join(str(round(v)) for v in s.box)])
    cv2.imwrite(str(out / "map.png"), draw_map(res))
    cv2.imwrite(str(out / "coverage.png"), res.covered * 255)   # CELL_MM cells, row 0 = plot y 0
    sheet = item_sheet(res)
    if sheet is not None:
        cv2.imwrite(str(out / "items.jpg"), sheet, [cv2.IMWRITE_JPEG_QUALITY, 85])


def draw_map(res: Result, px_per_cell: int | None = None) -> np.ndarray:
    """Plot seen from above, start corner bottom-left: grey = not seen,
    light = seen, blue = camera path, red = items (numbered)."""
    geo, cov = res.geo, res.covered
    px_per_cell = px_per_cell or max(1, min(4, round(800 / max(cov.shape))))
    img = np.where(cov[..., None] > 0, np.uint8([225, 235, 240]), np.uint8([120, 120, 120]))
    img = cv2.resize(img.astype(np.uint8), None, fx=px_per_cell, fy=px_per_cell,
                     interpolation=cv2.INTER_NEAREST)
    k = px_per_cell / CELL_MM
    margin = 40
    h, w = img.shape[:2]
    canvas = np.full((h + 2 * margin, max(w + 2 * margin, 640), 3), 255, np.uint8)

    def pt(x, y):     # plot mm -> canvas px, y up
        return int(round(margin + x * k)), int(round(margin + h - y * k))

    canvas[margin:margin + h, margin:margin + w] = img[::-1]
    for lo, _ in geo.bands[1:]:
        cv2.line(canvas, pt(lo, 0), pt(lo, geo.length), (190, 190, 190), 1)
    path = [geo.to_plot(np.zeros((1, 2)), f.pose)[0] for f in res.picked]
    for a, b in zip(path, path[1:]):
        if np.linalg.norm(a - b) < 400:
            cv2.line(canvas, pt(*a), pt(*b), (200, 120, 40), 1, cv2.LINE_AA)
    for it in res.items:
        r = max(3, int(it.best.size_mm * k / 2))
        cv2.circle(canvas, pt(it.x_mm, it.y_mm), r, (30, 30, 220), 2, cv2.LINE_AA)
        cv2.putText(canvas, str(it.id), (pt(it.x_mm, it.y_mm)[0] + r + 2, pt(it.x_mm, it.y_mm)[1] + 4),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.4, (30, 30, 220), 1, cv2.LINE_AA)
    cv2.rectangle(canvas, pt(0, geo.length), pt(geo.width, 0), (0, 0, 0), 1)
    s = res.summary
    title = (f"{s['items']} items / {s['area_m2']:.2f} m2 seen = {s['density_per_m2']} per m2"
             f"   (plot {s['plot_m2']:.2f} m2, {s['coverage']:.0%} seen)")
    cv2.putText(canvas, title, (margin, 25), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 0, 0), 1, cv2.LINE_AA)
    cv2.putText(canvas, "start", (margin - 30, margin + h + 25), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0, 0, 0), 1,
                cv2.LINE_AA)
    return canvas


def item_sheet(res: Result, tile: int = 160, cols: int = 8, limit: int = 200) -> np.ndarray | None:
    """Each item's best view, cropped with some ground around it, numbered."""
    items = res.items[:limit]
    if not items:
        return None
    tiles = []
    cache: dict[str, np.ndarray] = {}
    for it in items:
        b = it.best
        img = cache.get(b.frame.file)
        if img is None:
            img = cache[b.frame.file] = cv2.imread(str(res.folder / b.frame.file))
        x0, y0, x1, y1 = b.box
        side = max(x1 - x0, y1 - y0) * 1.6 + 40
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        H, W = img.shape[:2]
        a0, b0 = int(max(0, cx - side / 2)), int(max(0, cy - side / 2))
        a1, b1 = int(min(W, cx + side / 2)), int(min(H, cy + side / 2))
        crop = img[b0:b1, a0:a1].copy()
        cv2.rectangle(crop, (int(x0 - a0), int(y0 - b0)), (int(x1 - a0), int(y1 - b0)), (0, 0, 255), 2)
        s = tile / max(crop.shape[:2])
        crop = cv2.resize(crop, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
        t = np.full((tile, tile, 3), 255, np.uint8)
        t[:crop.shape[0], :crop.shape[1]] = crop
        cv2.putText(t, f"{it.id} {it.score:.2f}", (4, tile - 6), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0, 0, 0), 3)
        cv2.putText(t, f"{it.id} {it.score:.2f}", (4, tile - 6), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (255, 255, 255), 1)
        tiles.append(t)
        if len(cache) > 8:
            cache.clear()
    while len(tiles) % cols:
        tiles.append(np.full((tile, tile, 3), 255, np.uint8))
    rows = [np.hstack(tiles[i:i + cols]) for i in range(0, len(tiles), cols)]
    return np.vstack(rows)
