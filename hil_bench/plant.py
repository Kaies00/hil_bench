"""The 'plant': a first-order thermal model of the cabin, driven by its own thread."""
from __future__ import annotations

import threading
from dataclasses import dataclass

from .clock import SimClock
from .signal_bus import SignalBus
from .worker import PeriodicWorker


@dataclass(frozen=True)
class ThermalParams:
    tau_s: float = 600.0              # heat leak time constant to ambient
    heat_gain_c_per_s: float = 0.08   # at 100 % heater duty
    cool_gain_c_per_s: float = 0.08   # at 100 % cooling duty


class CabinThermalModel:
    """Pure model (no threads). Ambient is lock-protected because tests change it live."""

    def __init__(self, initial_temp_c: float, ambient_c: float, params: ThermalParams = ThermalParams()):
        self._lock = threading.Lock()
        self._ambient_c = ambient_c
        self.params = params
        self.temperature_c = initial_temp_c

    def set_ambient(self, ambient_c: float) -> None:
        with self._lock:
            self._ambient_c = ambient_c

    def step(self, dt_s: float, heater_duty: float, cooling_duty: float) -> float:
        with self._lock:
            ambient = self._ambient_c
        p = self.params
        leak = (ambient - self.temperature_c) / p.tau_s
        drive = (p.heat_gain_c_per_s * heater_duty - p.cool_gain_c_per_s * cooling_duty) / 100.0
        self.temperature_c += (leak + drive) * dt_s
        return self.temperature_c


class PlantWorker(PeriodicWorker):
    """Reads actuator duties from the SignalBus, publishes the new cabin temperature."""

    def __init__(self, model: CabinThermalModel, signals: SignalBus, clock: SimClock,
                 period_s: float = 0.02) -> None:
        super().__init__("plant", period_s)
        self._model = model
        self._signals = signals
        self._clock = clock
        self._last = 0.0

    def on_start(self) -> None:
        self._last = self._clock.now()

    def step(self) -> None:
        now = self._clock.now()
        dt, self._last = now - self._last, now
        snap = self._signals.snapshot()
        temp = self._model.step(dt, snap.get("heater_duty", 0), snap.get("cooling_duty", 0))
        self._signals.set_many({"cabin_temp_c": temp})
