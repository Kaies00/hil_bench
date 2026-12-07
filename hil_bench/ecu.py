"""Device under test: a simulated climate-control ECU.

Like a real DUT it is a black box to the bench: it only talks CAN.
"""
from __future__ import annotations

from typing import Optional

from .can_bus import CanNode
from .clock import SimClock
from .messages import CabinTemperature, FaultFlag, HvacCommand, HvacStatus, decode_frame
from .worker import PeriodicWorker


class PIController:
    """PI with conditional-integration anti-windup and dynamic output limits."""

    def __init__(self, kp: float, ki: float) -> None:
        self.kp = kp
        self.ki = ki
        self._integral = 0.0

    def reset(self) -> None:
        self._integral = 0.0

    def update(self, error: float, dt: float, out_min: float, out_max: float) -> float:
        candidate = self._integral + error * dt
        unsat = self.kp * error + self.ki * candidate
        high, low = unsat > out_max, unsat < out_min
        # Only integrate if we are not saturated, or if integrating helps leave saturation.
        if (not high and not low) or (high and error < 0) or (low and error > 0):
            self._integral = candidate
        out = self.kp * error + self.ki * self._integral
        return min(max(out, out_min), out_max)


class ClimateEcu(PeriodicWorker):
    SENSOR_TIMEOUT_S = 50.0          # simulated seconds without a temperature frame
    TEMP_MIN_C, TEMP_MAX_C = -40.0, 85.0
    MAX_DT_S = 20.0                  # clamp dt so a thread stall cannot kick the integrator

    def __init__(self, node: CanNode, clock: SimClock, period_s: float = 0.02) -> None:
        super().__init__("ecu", period_s)
        self._node = node
        self._clock = clock
        self._pi = PIController(kp=30.0, ki=0.3)
        self._command: Optional[HvacCommand] = None
        self._temp_c: Optional[float] = None
        self._temp_rx_time = 0.0
        self._last = 0.0

    def on_start(self) -> None:
        self._last = self._clock.now()

    def step(self) -> None:
        now = self._clock.now()
        dt = min(now - self._last, self.MAX_DT_S)
        self._last = now

        self._process_rx(now)
        faults = self._diagnose(now)
        heater, cooling = self._control(faults, dt)
        fan = 0 if self._command is None else min(self._command.fan_level, 5) * 20

        status = HvacStatus(round(heater), round(cooling), fan, int(faults))
        self._node.send(status.to_frame())

    # --- internals -------------------------------------------------------
    def _process_rx(self, now: float) -> None:
        for frame in self._node.drain():
            msg = decode_frame(frame)
            if isinstance(msg, HvacCommand):
                self._command = msg
            elif isinstance(msg, CabinTemperature):
                self._temp_c, self._temp_rx_time = msg.temp_c, now

    def _diagnose(self, now: float) -> FaultFlag:
        if self._temp_c is None or now - self._temp_rx_time > self.SENSOR_TIMEOUT_S:
            return FaultFlag.SENSOR_TIMEOUT
        if not (self.TEMP_MIN_C <= self._temp_c <= self.TEMP_MAX_C):
            return FaultFlag.SENSOR_RANGE
        return FaultFlag.NONE

    def _control(self, faults: FaultFlag, dt: float):
        if faults or self._command is None:   # fail-safe: outputs off
            self._pi.reset()
            return 0.0, 0.0
        cmd = self._command
        out = self._pi.update(cmd.target_temp_c - self._temp_c, dt,
                              out_min=-100.0 if cmd.ac_enable else 0.0, out_max=100.0)
        return max(out, 0.0), max(-out, 0.0)
