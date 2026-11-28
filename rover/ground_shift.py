"""Ground shift: how far the camera moved over the ground between two frames.

The camera looks straight down at flat ground from a fixed height, so after
undistortion a frame is a scaled map of the ground (mm_per_px from the
calibration) and moving the rover only slides and rotates that map. Phase
correlation measures the slide; the rotation comes first from the frames'
spectra (Fourier-Mellin: a rotation of the image rotates its spectrum, while
the spectrum's magnitude ignores the slide).

Results are in the first frame's image axes, as seen from above:
x = toward the image's right edge, y = toward its top edge, rotation
clockwise +. Which image direction is the rover's forward depends on how the
camera is mounted: find it by pushing the rover forward by hand
(`tools/ground_shift.py live`).

Ground with no texture (blank paper, smooth wet sand) or straight parallel
lines (wood grain, ripples) can't pin the slide in every direction: check
`response`, the correlation peak's strength (about 0.05 and below = guess).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import cv2
import numpy as np

from rover.camera_model import CameraModel

SCALE = 0.5              # work at half resolution: ~0.39 mm/px, ~15 ms per pair on the Pi
LIGHT_BLUR = 25          # px (working scale): subtract this blur to drop lighting gradients
ANGLE_BINS = 720         # polar spectrum rows over 360 deg (only half is used: 0.5 deg/row)
BAND = (0.04, 0.6)       # spectrum radii used for rotation, as fractions of the max radius


@dataclass
class Shift:
    """Camera motion from frame a to frame b, in frame a's axes."""
    x_mm: float          # + = toward a's right edge
    y_mm: float          # + = toward a's top edge
    rot_deg: float       # + = camera turned clockwise, seen from above
    response: float      # translation peak strength; low = unreliable

    @property
    def dist_mm(self) -> float:
        return math.hypot(self.x_mm, self.y_mm)


@dataclass
class Prepared:
    image: np.ndarray    # undistorted, half size, lighting-flattened, float32
    polar: np.ndarray    # log spectrum of the centre square in polar form (rotation only)


class ShiftEstimator:
    def __init__(self, model: CameraModel, scale: float = SCALE):
        if model.ground is None:
            raise ValueError("camera calibration has no ground view (run camera_cal.py ground)")
        w, h = round(model.width * scale), round(model.height * scale)
        K = model.K_np.copy()
        K[0, 0] *= scale
        K[1, 1] *= scale
        K[0, 2] = (K[0, 2] + 0.5) * scale - 0.5
        K[1, 2] = (K[1, 2] + 0.5) * scale - 0.5
        # Undistort and shrink in one remap; the new K keeps the centre's scale.
        self.maps = cv2.initUndistortRectifyMap(model.K_np, model.dist_np, None, K, (w, h), cv2.CV_32FC1)
        self.size = (w, h)
        self.centre = (K[0, 2], K[1, 2])
        self.mm_per_px = model.ground.mm_per_px / scale
        self.window = cv2.createHanningWindow((w, h), cv2.CV_32F)
        self.side = min(w, h)
        self.square_window = cv2.createHanningWindow((self.side, self.side), cv2.CV_32F)
        r = self.side / 2
        self.radial = (round(BAND[0] * r), round(BAND[1] * r))

    # ---- per frame ----

    def prepare(self, frame: np.ndarray) -> Prepared:
        gray = frame if frame.ndim == 2 else cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        img = cv2.remap(gray, *self.maps, cv2.INTER_AREA if SCALE < 1 else cv2.INTER_LINEAR).astype(np.float32)
        img -= cv2.GaussianBlur(img, (0, 0), LIGHT_BLUR)
        img /= max(float(img.std()), 1e-3)
        return Prepared(img, self._polar_spectrum(img))

    def _polar_spectrum(self, img: np.ndarray) -> np.ndarray:
        w, h = self.size
        s = self.side
        x0, y0 = (w - s) // 2, (h - s) // 2
        sq = img[y0:y0 + s, x0:x0 + s] * self.square_window
        mag = np.log1p(np.abs(np.fft.fftshift(np.fft.fft2(sq)))).astype(np.float32)
        polar = cv2.warpPolar(mag, (s // 2, ANGLE_BINS), (s / 2, s / 2), s / 2,
                              cv2.INTER_LINEAR | cv2.WARP_POLAR_LINEAR)
        # A real image's spectrum repeats every 180 deg: keep one half, which
        # then wraps around cleanly for the circular correlation.
        band = polar[:ANGLE_BINS // 2, self.radial[0]:self.radial[1]]
        band = band - band.mean(axis=0, keepdims=True)
        return band.astype(np.float32)

    # ---- pairs ----

    def estimate(self, a: Prepared, b: Prepared) -> Shift:
        (_, rows), _ = cv2.phaseCorrelate(a.polar, b.polar)
        half = ANGLE_BINS // 2
        rows = (rows + half / 2) % half - half / 2       # into (-90, 90] deg
        content_cw = rows * 360 / ANGLE_BINS             # warpPolar angles run clockwise on screen
        best = None
        for cw in (content_cw, content_cw + 180 if content_cw <= 0 else content_cw - 180):
            shift = self._translation(a, b, cw)
            if best is None or shift.response > best.response:
                best = shift
        return best

    def estimate_frames(self, frame_a: np.ndarray, frame_b: np.ndarray) -> Shift:
        return self.estimate(self.prepare(frame_a), self.prepare(frame_b))

    def _translation(self, a: Prepared, b: Prepared, content_cw: float) -> Shift:
        """Slide between a and b once b's rotation (content_cw, clockwise on
        screen) is undone about the image centre."""
        # getRotationMatrix2D's positive angle turns content counter-clockwise on screen.
        M = cv2.getRotationMatrix2D(self.centre, content_cw, 1.0)
        b_back = cv2.warpAffine(b.image, M, self.size, flags=cv2.INTER_LINEAR, borderValue=0)
        (sx, sy), response = cv2.phaseCorrelate(a.image, b_back, self.window)
        # The content slid by (sx, sy) px (x right, y down) in a's axes, so the
        # camera moved the opposite way. Content turning clockwise on screen
        # means the camera turned counter-clockwise (the view is from above).
        return Shift(x_mm=-sx * self.mm_per_px, y_mm=sy * self.mm_per_px,
                     rot_deg=-content_cw, response=float(response))


@dataclass
class Pose:
    """Camera position (mm) and heading (deg clockwise) relative to the first frame's axes."""
    x_mm: float = 0.0
    y_mm: float = 0.0
    heading_deg: float = 0.0

    def moved(self, s: Shift) -> "Pose":
        h = math.radians(self.heading_deg)
        return Pose(self.x_mm + s.x_mm * math.cos(h) + s.y_mm * math.sin(h),
                    self.y_mm - s.x_mm * math.sin(h) + s.y_mm * math.cos(h),
                    self.heading_deg + s.rot_deg)


class GroundTracker:
    """Adds up shifts against a key frame, so standing still doesn't drift:
    each new frame is compared with the key frame, and the key frame only
    moves on once the view has slid or turned a little. Moving, that makes
    every frame a key frame: the slide between two frames must stay under half
    the frame's short side (~100 mm at 1080p), or the correlation wraps around."""

    def __init__(self, estimator: ShiftEstimator, new_key_frac: float = 0.1, new_key_deg: float = 5,
                 min_response: float = 0.05):
        self.est = estimator
        w, h = estimator.size
        self.new_key_mm = new_key_frac * min(w, h) * estimator.mm_per_px
        self.new_key_deg = new_key_deg
        self.min_response = min_response
        self.key: Prepared | None = None
        self.key_pose = Pose()
        self.pose = Pose()
        self.weak = 0                 # frames whose match was too weak to use

    def add(self, frame: np.ndarray) -> Shift | None:
        p = self.est.prepare(frame)
        if self.key is None:
            self.key = p
            return None
        s = self.est.estimate(self.key, p)
        if s.response < self.min_response:
            self.weak += 1            # keep the last pose; start again from this frame
            self.key, self.key_pose = p, self.pose
            return s
        self.pose = self.key_pose.moved(s)
        if s.dist_mm > self.new_key_mm or abs(s.rot_deg) > self.new_key_deg:
            self.key, self.key_pose = p, self.pose
        return s
