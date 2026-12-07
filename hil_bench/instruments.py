"""Bench-side I/O: sensor emulation (bench -> ECU) and output reading (ECU -> bench)."""
from __future__ import annotations

import threading
from enum import Enum

from .can_bus import CanNode
from .messages import CabinTemperature, HvacStatus, decode_frame
from .signal_bus import SignalBus
from .worker import PeriodicWorker


class SensorMode(Enum):
    NORMAL = "normal"
    DROPOUT = "dropout"            # sensor stops transmitting (open circuit)
    STUCK = "stuck"                # sensor freezes on its last value
    OUT_OF_RANGE = "out_of_range"  # sensor reports an impossible value


class SensorEmulator(PeriodicWorker):
    """Reads the plant's true temperature and sends it to the ECU, with fault injection."""

    OUT_OF_RANGE_VALUE_C = 150.0

    def __init__(self, node: CanNode, signals: SignalBus, period_s: float = 0.02) -> None:
        super().__init__("sensor-emulator", period_s)
        self._node = node
        self._signals = signals
        self._lock = threading.Lock()      # guards _mode/_held (written by the test thread)
        self._mode = SensorMode.NORMAL
        self._held = None

    def set_mode(self, mode: SensorMode) -> None:
        with self._lock:
            self._mode = mode
            self._held = None

    @property
    def mode(self) -> SensorMode:
        with self._lock:
            return self._mode

    def step(self) -> None:
        true_temp = self._signals.get("cabin_temp_c")
        if true_temp is None:
            return
        with self._lock:
            if self._mode is SensorMode.DROPOUT:
                return
            if self._mode is SensorMode.OUT_OF_RANGE:
                value = self.OUT_OF_RANGE_VALUE_C
            elif self._mode is SensorMode.STUCK:
                if self._held is None:
                    self._held = true_temp
                value = self._held
            else:
                value = true_temp
        self._node.send(CabinTemperature(value).to_frame())


class EcuOutputReader(PeriodicWorker):
    """Decodes ECU status frames and publishes them as one atomic update."""

    def __init__(self, node: CanNode, signals: SignalBus, period_s: float = 0.01) -> None:
        super().__init__("ecu-output-reader", period_s)
        self._node = node
        self._signals = signals
        self.status_frames = 0

    def step(self) -> None:
        for frame in self._node.drain():
            msg = decode_frame(frame)
            if isinstance(msg, HvacStatus):
                # ONE set_many => readers can never see heater/cooling from different frames.
                self._signals.set_many({
                    "heater_duty": msg.heater_duty,
                    "cooling_duty": msg.cooling_duty,
                    "fan_speed": msg.fan_speed,
                    "fault_flags": msg.fault_flags,
                })
                self.status_frames += 1
