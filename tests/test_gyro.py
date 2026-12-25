#!/usr/bin/env python3
"""IMU protocol and heading control against simulated hardware.

    python3 tests/test_gyro.py
"""

from __future__ import annotations

import math
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import rover.heading as heading_mod  # noqa: E402
import rover.imu as imu_mod  # noqa: E402
from rover.heading import TOLERANCE_DEG, HeadingControl, HeadingError  # noqa: E402
from rover.imu import LSM9DS1, ImuError  # noqa: E402

heading_mod.SETTLE_S = 0


class FakeI2C:
    """LSM9DS1 accel/gyro registers behind an smbus2-like interface."""

    def __init__(self, who=0x68, accel_z=1.0, gyro_z=0.0, noise=0.0, seed=0):
        self.regs = bytearray(256)
        self.regs[0x0F] = who
        self.accel_z, self.gyro_z, self.noise = accel_z, gyro_z, noise
        self.rng = random.Random(seed)
        self.fail = False

    def _check(self, addr):
        assert addr == 0x6B
        if self.fail:
            raise OSError(121, "Remote I/O error")

    def read_byte_data(self, addr, reg):
        self._check(addr)
        return self.regs[reg]

    def write_byte_data(self, addr, reg, value):
        self._check(addr)
        if reg == 0x22 and value & 1:      # software reset
            self.regs[0x10] = self.regs[0x20] = 0
            value &= ~1
        self.regs[reg] = value

    def read_i2c_block_data(self, addr, reg, n):
        self._check(addr)
        def le(v):
            v = max(-32768, min(32767, round(v))) & 0xFFFF
            return [v & 0xFF, v >> 8]
        if reg == 0x1C:
            return le((self.gyro_z + self.rng.gauss(0, self.noise)) / imu_mod.GYRO_DPS_PER_LSB)
        if reg == 0x28:
            return le(0) + le(0) + le(self.accel_z / imu_mod.ACCEL_G_PER_LSB)
        return list(self.regs[reg:reg + n])

    def close(self):
        pass


def test_open():
    bus = FakeI2C()
    imu = LSM9DS1(bus_factory=lambda: bus).open()
    assert bus.regs[0x10] == imu_mod.CTRL1_G and bus.regs[0x22] == imu_mod.CTRL8
    assert imu.sign == -1, "chip up: clockwise reads negative Z"
    assert LSM9DS1(bus_factory=lambda: FakeI2C(accel_z=-1.0)).open().sign == 1
    for bad in (FakeI2C(who=0x55), FakeI2C(accel_z=0.3)):
        try:
            LSM9DS1(bus_factory=lambda: bad).open()
            raise AssertionError("bad chip / tilted board accepted")
        except ImuError:
            pass
    gone = FakeI2C()
    gone.fail = True
    try:
        LSM9DS1(bus_factory=lambda: gone).open()
        raise AssertionError("missing chip accepted")
    except ImuError as e:
        assert "wiring" in str(e)


def test_calibrate_rejects_steady_turn():
    """A smooth turn (carried by hand) passes the noise check but isn't a bias."""
    bus = FakeI2C(gyro_z=-0.2, noise=0.07)
    imu = LSM9DS1(bus_factory=lambda: bus, period_s=0.001).open()
    assert abs(imu.calibrate(0.1) + 0.2) < 0.05
    bus.gyro_z = -10.4
    try:
        imu.calibrate(0.1)
        raise AssertionError("steady -10 deg/s accepted as bias")
    except ImuError as e:
        assert "moving" in str(e)
    assert abs(imu.bias + 0.2) < 0.05, "a rejected calibration must keep the old bias"


def _sim(imu, t, seconds, cw_dps, bias, rng, hz=238.0):
    """Feed `seconds` of readings turning clockwise at cw_dps; returns end time."""
    for _ in range(round(seconds * hz)):
        t += 1 / hz
        imu._step(bias + imu.sign * cw_dps + rng.gauss(0, 0.1), t)
    return t


def _tracking(bias):
    t = [0.0]
    imu = LSM9DS1(clock=lambda: t[0])
    imu.bias, imu._started = bias, True
    return imu, t


def test_turn_integration():
    rng = random.Random(1)
    imu, t = _tracking(bias=12.0)
    t[0] = _sim(imu, 0.0, 1.0, 0, 12.0, rng)
    t[0] = _sim(imu, t[0], 2.0, 45, 12.0, rng)       # 90 deg clockwise
    t[0] = _sim(imu, t[0], 1.0, 0, 12.0, rng)
    assert abs(imu.yaw - 90) < 0.5, imu.yaw
    t[0] = _sim(imu, t[0], 4.0, -45, 12.0, rng)      # 180 back
    assert abs(imu.yaw + 90) < 1.0, imu.yaw


def test_bias_follows_drift_when_still():
    rng = random.Random(2)
    imu, t = _tracking(bias=12.0)
    t[0] = _sim(imu, 0.0, 10.0, 0, 12.15, rng)       # bias crept 0.15 deg/s
    assert abs(imu.bias - 12.15) < 0.05 and imu.bias_updates > 0
    yaw = imu.yaw
    t[0] = _sim(imu, t[0], 60.0, 0, 12.15, rng)
    assert abs(imu.yaw - yaw) < 0.5, "drift after the bias caught up"
    before = imu.bias
    t[0] = _sim(imu, t[0], 2.0, 30, 12.3, rng)       # turning: bias must not move
    assert imu.bias == before


def test_faults():
    rng = random.Random(3)
    imu, t = _tracking(bias=0.0)
    t[0] = _sim(imu, 0.0, 0.5, 0, 0.0, rng)
    imu._step(0.0, t[0] + 0.6)                       # dropout
    try:
        imu.yaw
        raise AssertionError("gap accepted")
    except ImuError as e:
        assert "heading lost" in str(e)
    imu, t = _tracking(bias=0.0)
    t[0] = _sim(imu, 0.0, 0.5, 0, 0.0, rng)
    imu._step(240.0, t[0])
    try:
        imu.yaw
        raise AssertionError("saturation accepted")
    except ImuError:
        pass
    imu, t = _tracking(bias=0.0)
    _sim(imu, 0.0, 0.5, 0, 0.0, rng)
    t[0] = 2.0
    try:
        imu.yaw
        raise AssertionError("stale yaw accepted")
    except ImuError:
        pass


def test_live_thread():
    """Real thread on the fake bus: calibrates, tracks, faults on a dead bus."""
    saved = imu_mod.MAX_GAP_S, imu_mod.STALE_S
    bus = FakeI2C(gyro_z=-1.5, noise=0.05)
    imu = LSM9DS1(bus_factory=lambda: bus).open()
    try:
        imu.start_tracking(calibrate_s=0.2)
        assert abs(imu.bias + 1.5) < 0.1, imu.bias
        bus.gyro_z = -1.5 - 30.0                     # 30 deg/s clockwise
        time.sleep(0.5)
        assert 10 < imu.yaw < 20, imu.yaw
        bus.fail = True
        time.sleep(imu_mod.MAX_GAP_S + 0.2)
        try:
            imu.yaw
            raise AssertionError("dead bus not reported")
        except ImuError:
            pass
    finally:
        bus.fail = False
        imu.close()
        imu_mod.MAX_GAP_S, imu_mod.STALE_S = saved


class SimRobot:
    """Skid turns land within +-15% of the command, plus a random offset."""

    def __init__(self, scale: float, seed: int):
        self.yaw = 0.0
        self.scale = scale
        self.rng = random.Random(seed)
        self.turns = 0

    def turn_deg(self, deg, speed=None):
        self.turns += 1
        if abs(deg) >= 2.5:   # tiny commands don't break static friction
            self.yaw += deg * self.scale * self.rng.uniform(0.9, 1.1) + self.rng.uniform(-1, 1)
        return type("R", (), {"reason": "TARGET"})()

    def drive_mm(self, mm, speed=None):
        self.yaw += self.rng.uniform(-3, 3)   # lane drift
        return type("R", (), {"reason": "TARGET", "reached_target": True})()


def test_turns():
    for scale in (0.8, 1.0, 1.25):
        for seed in range(20):
            sim = SimRobot(scale, seed)
            hc = HeadingControl(sim, sim)
            for target in (90, 180, 90, 0, -90):
                rep = hc.turn_to(target)
                assert abs(rep.error) <= 5.0, (scale, seed, rep)
    # learns the ratio
    assert 1.1 < hc.ratio < 1.4, hc.ratio


def test_windup_corrections():
    # Hardwood after firmware v7 (2026-12-10): no dead zone, but small
    # corrections move ~2-3 deg beyond the command. Learning that extra
    # keeps corrections from see-sawing.
    class Windup(SimRobot):
        def turn_deg(self, deg, speed=None):
            self.turns += 1
            self.yaw += deg * self.scale * self.rng.uniform(0.92, 1.08)
            if abs(deg) < 15:
                self.yaw += math.copysign(self.rng.uniform(1.5, 3.5), deg)
            return type("R", (), {"reason": "TARGET"})()
    moves = errors = 0
    for seed in range(20):
        sim = Windup(1.0, seed)
        hc = HeadingControl(sim, sim)
        for target in (90, 180, 90, 0, -90, 0, 45, 0):
            rep = hc.turn_to(target)
            moves += len(rep.steps)
            errors += abs(rep.error) > TOLERANCE_DEG
        assert 1.0 < hc.extra < 4.0, hc.extra
    assert errors <= 4 and moves / 160 < 3.0, (errors, moves / 160)


def test_lane():
    sim = SimRobot(1.0, 3)
    hc = HeadingControl(sim, sim)
    errs = hc.drive_straight(2000, heading=0)
    assert len(errs) == 4
    # every segment starts square, so drift never accumulates past one segment
    assert all(abs(e) <= 1.5 + 3 for e in errs)


def test_stuck():
    class Stuck(SimRobot):
        def turn_deg(self, deg, speed=None):
            return type("R", (), {"reason": "STALL"})()
    sim = Stuck(1.0, 0)
    try:
        HeadingControl(sim, sim).turn_to(90)
        raise AssertionError("stuck turn not reported")
    except HeadingError:
        pass


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
