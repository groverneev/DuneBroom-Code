"""Adafruit LSM9DS1 IMU on I2C: heading for turns and straight lanes.

Wiring (Pi I2C bus 1, shared with the PiPower HAT at 0x5c):
    LSM9DS1 VIN -> Pi pin 1 (3.3 V)   GND -> pin 6
            SDA -> pin 3 (GPIO2)      SCL -> pin 5 (GPIO3)
Accel/gyro answer at 0x6B (WHO_AM_I 0x68); the magnetometer (0x1E) is
left off: the motors and steel chassis would bend it.

The chip does no fusion, so heading is the gyro's Z rate added up over
time on the Pi. The gyro's zero point (bias) is large (datasheet: up to
+-30 deg/s) and wanders with temperature, so it is measured while the rover
stands still at start, then nudged whenever the rover is still again
(between survey moves). Board flat, either side up: the accelerometer says
which, and the sign follows.

`yaw` is clockwise-positive seen from above and unwrapped (359 -> 361),
relative to the start, matching Rover.turn_deg. It raises ImuError rather
than guess when readings stop, the chip resets, or the gyro saturates:
turns and lanes must not run on a bad heading.
"""

from __future__ import annotations

import statistics
import threading
import time

BUS = 1
ADDRESS = 0x6B
WHO_AM_I = 0x68

REG_WHO_AM_I = 0x0F
REG_CTRL1_G = 0x10       # gyro rate / range
REG_OUT_Z_G = 0x1C       # int16 LE
REG_CTRL6_XL = 0x20      # accel rate / range
REG_CTRL8 = 0x22
REG_OUT_X_XL = 0x28      # 3 x int16 LE

CTRL1_G = 0x80           # 238 Hz, +-245 deg/s
CTRL6_XL = 0x60          # +-2 g (rate follows the gyro while it runs)
CTRL8 = 0x44             # block data update, register auto-increment
CTRL8_RESET = 0x05       # software reset (+ auto-increment)

GYRO_DPS_PER_LSB = 0.00875
ACCEL_G_PER_LSB = 0.000061
SATURATED_DPS = 235.0    # just under full scale: real rate unknown

PERIOD_S = 0.004         # read the gyro ~250 times a second
MAX_GAP_S = 0.25         # longer without a reading: heading can't be trusted
STALE_S = 0.5            # yaw older than this raises
CHECK_S = 0.5            # how often to confirm the chip still holds its settings

CALIBRATE_S = 2.0
CALIBRATE_MAX_SD = 0.5   # deg/s; more means it was moving (still on a table: 0.07)
CALIBRATE_MAX_BIAS = 2.0 # deg/s; ours is ~-0.2. A smooth turn (rover carried or
                         # rotated by hand) passes the sd check: twice it set -10.
STILL_WINDOW_S = 0.25    # bias is re-measured over windows this long ...
STILL_MAX_SD = 0.25      # ... that are this quiet (deg/s; table noise 0.07, motors running: unmeasured)
STILL_MAX_OFFSET = 0.2   # ... and this close to the current bias (deg/s); slower turns would be eaten
BIAS_GAIN = 0.3          # share of a still window's offset taken into the bias
FLAT_MIN_G = 0.8         # |accel z| needed to call the board flat


class ImuError(RuntimeError):
    pass


def _int16(lo: int, hi: int) -> int:
    v = lo | hi << 8
    return v - 65536 if v & 0x8000 else v


class LSM9DS1:
    def __init__(self, bus: int = BUS, address: int = ADDRESS, bus_factory=None,
                 period_s: float = PERIOD_S, clock=time.monotonic):
        self.bus_number = bus
        self.address = address
        self._bus_factory = bus_factory
        self.period_s = period_s
        self.clock = clock
        self._bus = None
        self._lock = threading.Lock()
        self.sign = -1           # chip up: clockwise from above reads negative Z
        self.bias = 0.0          # deg/s, chip frame
        self.read_errors = 0
        self.bias_updates = 0
        self.fault: str | None = None
        # tracking
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._started = False
        self._yaw = 0.0
        self._rate = 0.0         # clockwise deg/s, bias removed
        self._t: float | None = None
        self._window: list[float] = []
        self._window_t0 = 0.0

    # ---- lifecycle ----

    def open(self) -> "LSM9DS1":
        if self._bus_factory:
            self._bus = self._bus_factory()
        else:
            from smbus2 import SMBus
            self._bus = SMBus(self.bus_number)
        who = None
        for _ in range(5):
            try:
                who = self._read_byte(REG_WHO_AM_I)
                break
            except OSError:
                time.sleep(0.01)
        if who is None:
            self.close()
            raise ImuError(f"no LSM9DS1 at 0x{self.address:02X} on I2C bus {self.bus_number}: "
                           "check wiring (VIN 1, SDA 3, SCL 5, GND 6) and solder joints")
        if who != WHO_AM_I:
            self.close()
            raise ImuError(f"WHO_AM_I 0x{who:02X} at 0x{self.address:02X}, expected 0x{WHO_AM_I:02X}")
        try:
            self._setup()
        except OSError as e:
            self.close()
            raise ImuError(f"lost contact with the LSM9DS1 during setup ({e}): loose connection?") from None
        except ImuError:
            self.close()
            raise
        return self

    def _setup(self) -> None:
        self._write_byte(REG_CTRL8, CTRL8_RESET)
        time.sleep(0.02)
        self._write_byte(REG_CTRL8, CTRL8)
        self._write_byte(REG_CTRL6_XL, CTRL6_XL)
        self._write_byte(REG_CTRL1_G, CTRL1_G)
        if self._read_byte(REG_CTRL1_G) != CTRL1_G:
            raise ImuError("gyro settings did not stick")
        time.sleep(0.15)          # gyro turn-on time; first samples are junk
        az = self.accel()[2]
        if az > FLAT_MIN_G:
            self.sign = -1
        elif az < -FLAT_MIN_G:
            self.sign = 1
        else:
            raise ImuError(f"board not flat (gravity on its Z axis {az:+.2f} g): "
                           "mount it level so Z points up or down")

    def close(self) -> None:
        self.stop_tracking()
        if self._bus is not None:
            self._bus.close()
            self._bus = None

    def __enter__(self) -> "LSM9DS1":
        return self.open()

    def __exit__(self, *exc) -> None:
        self.close()

    # ---- raw readings ----

    def gyro_z(self) -> float:
        """Chip-frame Z rate in deg/s, bias not removed."""
        lo, hi = self._read_block(REG_OUT_Z_G, 2)
        return _int16(lo, hi) * GYRO_DPS_PER_LSB

    def accel(self) -> tuple[float, float, float]:
        """(x, y, z) in g, chip frame. Still and flat: about (0, 0, +-1)."""
        d = self._read_block(REG_OUT_X_XL, 6)
        return tuple(_int16(d[i], d[i + 1]) * ACCEL_G_PER_LSB for i in (0, 2, 4))

    def calibrate(self, seconds: float = CALIBRATE_S) -> float:
        """Measure the gyro bias; the rover must stand still. Returns it (deg/s)."""
        samples = []
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            try:
                samples.append(self.gyro_z())
            except OSError:
                self.read_errors += 1
            time.sleep(self.period_s)
        if len(samples) < max(5, 0.5 * seconds / max(self.period_s, 1e-3)):
            raise ImuError(f"only {len(samples)} gyro readings in {seconds:.1f} s: loose connection?")
        sd = statistics.pstdev(samples)
        if sd > CALIBRATE_MAX_SD:
            raise ImuError(f"gyro moving during calibration (sd {sd:.2f} deg/s): keep the rover still")
        bias = statistics.fmean(samples)
        if abs(bias) > CALIBRATE_MAX_BIAS:
            raise ImuError(f"gyro read {bias:+.1f} deg/s while calibrating (still: ~-0.2): "
                           "was the rover moving? keep it still and retry")
        self.bias = bias
        return self.bias

    # ---- continuous yaw ----

    def start_tracking(self, calibrate_s: float = CALIBRATE_S) -> "LSM9DS1":
        """Calibrate (rover still), then follow the yaw in the background from 0."""
        self.calibrate(calibrate_s)
        self._yaw, self._rate, self._t, self.fault = 0.0, 0.0, None, None
        self._window = []
        self._started = True
        self._stop.clear()
        self._thread = threading.Thread(target=self._track, daemon=True)
        self._thread.start()
        end = time.monotonic() + MAX_GAP_S
        while self._t is None and not self.fault and time.monotonic() < end:
            time.sleep(self.period_s)
        self.yaw   # raises if no first reading
        return self

    def stop_tracking(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join()
            self._thread = None

    @property
    def yaw(self) -> float:
        """Unwrapped heading since start (deg, clockwise +). Raises if not trustworthy."""
        if self.fault:
            raise ImuError(self.fault)
        if not self._started or self._t is None:
            raise ImuError("tracking not started")
        age = self.clock() - self._t
        if age > STALE_S:
            raise ImuError(f"heading is {age:.1f} s old")
        return self._yaw

    @property
    def rate(self) -> float:
        """Latest turn rate (deg/s, clockwise +, bias removed)."""
        return self._rate

    def _track(self) -> None:
        next_check = self.clock() + CHECK_S
        while not self._stop.wait(self.period_s):
            now = self.clock()
            try:
                raw = self.gyro_z()
                if now >= next_check:
                    next_check = now + CHECK_S
                    if self._read_byte(REG_CTRL1_G) != CTRL1_G:
                        self.fault = "IMU lost its settings (power blip?): heading lost"
            except OSError:
                self.read_errors += 1
                if self._t is not None and now - self._t > MAX_GAP_S and not self.fault:
                    self.fault = f"no IMU reading for {now - self._t:.2f} s: heading lost"
                continue
            self._step(raw, self.clock())

    def _step(self, raw: float, t: float) -> None:
        """Add one gyro reading (chip-frame deg/s) taken at time t."""
        if self.fault:
            return
        if abs(raw) > SATURATED_DPS:
            self.fault = f"gyro saturated ({raw:+.0f} deg/s): heading lost"
            return
        rate = self.sign * (raw - self.bias)
        if self._t is not None:
            dt = t - self._t
            if dt > MAX_GAP_S:
                self.fault = f"no IMU reading for {dt:.2f} s: heading lost"
                return
            self._yaw += 0.5 * (rate + self._rate) * dt
        else:
            self._window_t0 = t
        self._rate, self._t = rate, t
        self._window.append(raw)
        if t - self._window_t0 >= STILL_WINDOW_S:
            self._update_bias()
            self._window, self._window_t0 = [], t

    def _update_bias(self) -> None:
        """Standing still, the gyro should read its bias: follow its slow drift."""
        if len(self._window) < 5:
            return
        mean = statistics.fmean(self._window)
        if (statistics.pstdev(self._window) < STILL_MAX_SD
                and abs(mean - self.bias) < STILL_MAX_OFFSET):
            self.bias += BIAS_GAIN * (mean - self.bias)
            self.bias_updates += 1

    # ---- bus ----

    def _read_byte(self, reg: int) -> int:
        with self._lock:
            return self._bus.read_byte_data(self.address, reg)

    def _write_byte(self, reg: int, value: int) -> None:
        with self._lock:
            self._bus.write_byte_data(self.address, reg, value)

    def _read_block(self, reg: int, n: int) -> list[int]:
        with self._lock:
            return self._bus.read_i2c_block_data(self.address, reg, n)
