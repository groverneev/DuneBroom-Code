"""Downward survey camera (Logitech C920 PRO on USB).

Surveys need every frame to look the same, so the camera's automatic focus,
exposure and white balance are locked: the camera runs on auto for a few
seconds to settle on the current scene, then focus, white balance and
exposure are read back and set as fixed manual values. Exposure is capped at
`exposure_max` so frames taken while driving aren't smeared. Gain is then
set by measuring frames until their mean brightness reaches
`target_brightness` (if even gain 0 is too bright, exposure is shortened):
the gain the C920 reports while on auto is not the gain it uses (it read 109
for a scene that gain 0 already exposed well), so copying it blew frames out.

Light changes during a survey (shade to sun blew frames out), so the survey
calls relevel() when the rover stops between segments: if a frame is more
than RELEVEL_TOL off the target brightness, gain and exposure are metered
again (focus and white balance stay, so colours stay comparable). Frames
are read under a lock, so the recorder thread waits while that runs.

Controls go through v4l2-ctl because OpenCV's UVC control mapping is
unreliable. Units are the camera's own: exposure in 100 us, focus 0-250.
"""

from __future__ import annotations

import subprocess
import threading
import time
import tomllib
from dataclasses import asdict, dataclass, replace
from pathlib import Path

import cv2
import numpy as np

from rover.config import DEFAULT_CONFIG_PATH

MANUAL_EXPOSURE = 1
AUTO_EXPOSURE = 3  # "aperture priority" on the C920
RELEVEL_TOL = 0.3  # re-meter when a frame is this far (fraction of the target) too dark or bright


class CameraError(RuntimeError):
    pass


@dataclass(frozen=True)
class CameraConfig:
    device: str
    width: int
    height: int
    fps: int
    settle_s: float
    exposure_max: int
    target_brightness: int     # mean grey level 0-255 the lock aims for
    focus: int | None          # None = take the autofocus value at lock time
    jpeg_quality: int


@dataclass
class LockedSettings:
    exposure: int
    gain: int
    focus: int
    white_balance: int
    auto_exposure: int
    auto_gain: int             # as reported on auto; not used (see top)
    brightness: float          # measured mean grey level after locking


def load_camera_config(path: str | Path = DEFAULT_CONFIG_PATH) -> CameraConfig:
    with open(path, "rb") as f:
        cam = tomllib.load(f)["camera"]
    focus = int(cam.get("focus", -1))
    return CameraConfig(
        device=cam["device"],
        width=int(cam["width"]),
        height=int(cam["height"]),
        fps=int(cam["fps"]),
        settle_s=float(cam["settle_s"]),
        exposure_max=int(cam["exposure_max"]),
        target_brightness=int(cam.get("target_brightness", 120)),
        focus=focus if focus >= 0 else None,
        jpeg_quality=int(cam["jpeg_quality"]),
    )


class Camera:
    def __init__(self, config: CameraConfig | None = None):
        self.config = config or load_camera_config()
        self.settings: LockedSettings | None = None
        self._cap: cv2.VideoCapture | None = None
        self._io = threading.RLock()       # one reader at a time (recorder thread vs relevel)

    # ---- lifecycle ----

    def open(self, lock: bool = True) -> "Camera":
        c = self.config
        cap = cv2.VideoCapture(c.device, cv2.CAP_V4L2)
        if not cap.isOpened():
            raise CameraError(f"cannot open camera {c.device}")
        cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, c.width)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, c.height)
        cap.set(cv2.CAP_PROP_FPS, c.fps)
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        self._cap = cap
        size = (int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)))
        if size != (c.width, c.height):
            self.close()
            raise CameraError(f"camera gave {size[0]}x{size[1]}, wanted {c.width}x{c.height}")
        if lock:
            self.lock()
        return self

    def close(self) -> None:
        if self._cap is not None:
            self._cap.release()
            self._cap = None

    def __enter__(self) -> "Camera":
        return self.open() if self._cap is None else self

    def __exit__(self, *exc) -> None:
        self.close()

    # ---- settings ----

    def unlock(self) -> None:
        """Back to full auto (what the camera does on its own)."""
        self._set(
            auto_exposure=AUTO_EXPOSURE,
            exposure_dynamic_framerate=0,
            focus_automatic_continuous=1,
            white_balance_automatic=1,
        )
        self.settings = None

    def lock(self) -> LockedSettings:
        """Let auto settle on the current scene, then freeze those values."""
        self.unlock()
        end = time.monotonic() + self.config.settle_s
        while time.monotonic() < end:
            self._grab()
        auto = self._get("exposure_time_absolute", "gain", "focus_absolute", "white_balance_temperature")
        focus = self.config.focus if self.config.focus is not None else auto["focus_absolute"]
        self._set(
            auto_exposure=MANUAL_EXPOSURE,
            exposure_dynamic_framerate=0,
            focus_automatic_continuous=0,
            white_balance_automatic=0,
        )
        self._set(focus_absolute=focus, white_balance_temperature=auto["white_balance_temperature"])
        exposure, gain, brightness = self._meter(max(3, min(auto["exposure_time_absolute"], self.config.exposure_max)))
        self.settings = LockedSettings(
            exposure=exposure,
            gain=gain,
            focus=focus,
            white_balance=auto["white_balance_temperature"],
            auto_exposure=auto["exposure_time_absolute"],
            auto_gain=auto["gain"],
            brightness=round(brightness, 1),
        )
        return self.settings

    def relevel(self, tolerance: float = RELEVEL_TOL) -> LockedSettings | None:
        """Meter gain and exposure again if the light has changed; focus and
        white balance stay locked. Returns the new settings, or None if the
        frame was close enough to the target (or the camera isn't locked)."""
        if self.settings is None:
            return None
        with self._io:
            self._grab()                       # the buffered frame may be old
            now = float(cv2.cvtColor(self._grab(), cv2.COLOR_BGR2GRAY).mean())
            target = self.config.target_brightness
            if abs(now - target) <= tolerance * target:
                return None
            exposure, gain, brightness = self._meter(self.config.exposure_max)
            self.settings = replace(self.settings, exposure=exposure, gain=gain, brightness=round(brightness, 1))
            return self.settings

    def _meter(self, exposure: int) -> tuple[int, int, float]:
        """Least gain (at `exposure`) that reaches the target brightness; if
        gain 0 is already too bright, the exposure that gets closest instead.
        Returns (exposure, gain, measured brightness)."""
        target = self.config.target_brightness
        if self._brightness(exposure, 0) >= target:
            lo, hi = 3, exposure           # bright(lo) <= target <= bright(hi), roughly
            while hi - lo > 1:
                mid = (lo + hi) // 2
                if self._brightness(mid, 0) >= target:
                    hi = mid
                else:
                    lo = mid
            exposure, gain = min((lo, hi), key=lambda e: abs(self._brightness(e, 0) - target)), 0
        else:
            lo, hi = 0, 255
            while hi - lo > 1:
                mid = (lo + hi) // 2
                if self._brightness(exposure, mid) >= target:
                    hi = mid
                else:
                    lo = mid
            gain = min((lo, hi), key=lambda g: abs(self._brightness(exposure, g) - target))
        return exposure, gain, self._brightness(exposure, gain)

    def _brightness(self, exposure: int, gain: int) -> float:
        """Mean grey level of a frame taken at these settings."""
        self._set(exposure_time_absolute=exposure, gain=gain)
        for _ in range(4):                 # frames already in flight use the old settings
            self._grab()
        return float(cv2.cvtColor(self._grab(), cv2.COLOR_BGR2GRAY).mean())

    def settings_dict(self) -> dict:
        return {"config": asdict(self.config), "locked": asdict(self.settings) if self.settings else None}

    # ---- frames ----

    def read(self) -> tuple[float, np.ndarray]:
        """(unix time just after capture, BGR frame)."""
        frame = self._grab()
        return time.time(), frame

    def encode_jpeg(self, frame: np.ndarray) -> bytes:
        ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, self.config.jpeg_quality])
        if not ok:
            raise CameraError("JPEG encode failed")
        return buf.tobytes()

    # ---- internals ----

    def _grab(self) -> np.ndarray:
        if self._cap is None:
            raise CameraError("camera is not open")
        with self._io:
            ok, frame = self._cap.read()
        if not ok:
            raise CameraError("camera read failed")
        return frame

    def _set(self, **controls: int) -> None:
        arg = ",".join(f"{k}={int(v)}" for k, v in controls.items())
        r = subprocess.run(["v4l2-ctl", "-d", self.config.device, "-c", arg], capture_output=True, text=True)
        if r.returncode != 0:
            raise CameraError(f"v4l2-ctl -c {arg}: {r.stderr.strip()}")

    def _get(self, *names: str) -> dict[str, int]:
        r = subprocess.run(
            ["v4l2-ctl", "-d", self.config.device, "-C", ",".join(names)], capture_output=True, text=True
        )
        if r.returncode != 0:
            raise CameraError(f"v4l2-ctl -C: {r.stderr.strip()}")
        values = {}
        for line in r.stdout.splitlines():
            name, _, value = line.partition(":")
            values[name.strip()] = int(value)
        return values
