"""HilBench: wires every thread together and exposes a small test-facing API."""
from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, List, Optional

from .can_bus import VirtualCanBus
from .clock import SimClock
from .datalog import LogWriter, Recorder
from .ecu import ClimateEcu
from .instruments import EcuOutputReader, SensorEmulator
from .messages import HvacCommand
from .monitor import SafetyMonitor, default_rules
from .plant import CabinThermalModel, PlantWorker
from .signal_bus import SignalBus
from .worker import PeriodicWorker


@dataclass(frozen=True)
class BenchConfig:
    time_scale: float = 100.0       # 1 real second == 100 simulated seconds
    ambient_c: float = 20.0
    initial_cabin_c: float = 20.0
    log_csv: Optional[Path] = None


class HilBench:
    """Context manager: `with HilBench(cfg) as bench:` starts and always stops all threads."""

    def __init__(self, config: Optional[BenchConfig] = None) -> None:
        cfg = self.config = config or BenchConfig()
        self.clock = SimClock(cfg.time_scale)
        self.signals = SignalBus()
        self.can = VirtualCanBus()
        self._bench_node = self.can.attach("bench")
        ecu_node = self.can.attach("ecu")

        self.signals.set_many({"cabin_temp_c": cfg.initial_cabin_c, "ambient_c": cfg.ambient_c})

        self._model = CabinThermalModel(cfg.initial_cabin_c, cfg.ambient_c)
        self.plant = PlantWorker(self._model, self.signals, self.clock)
        self.ecu = ClimateEcu(ecu_node, self.clock)
        self.sensor = SensorEmulator(self._bench_node, self.signals)
        self.output_reader = EcuOutputReader(self._bench_node, self.signals)
        self.monitor = SafetyMonitor(self.signals, self.clock, default_rules())
        self.log = LogWriter(cfg.log_csv)
        self.recorder = Recorder(self.signals, self.clock, self.log)

        # Start order: consumers/plant first, ECU + stimulus next, observers last.
        self._workers: List[PeriodicWorker] = [
            self.plant, self.output_reader, self.ecu, self.sensor, self.monitor, self.recorder]
        self._running = False

    # --- lifecycle -------------------------------------------------------
    def start(self) -> None:
        self.log.start()
        for worker in self._workers:
            worker.start()
        self._running = True

    def stop(self) -> None:
        if not self._running:
            return
        self._running = False
        for worker in reversed(self._workers):
            worker.stop()
        for worker in reversed(self._workers):
            worker.stop_and_join()
        self.log.close()

    def __enter__(self) -> "HilBench":
        self.start()
        return self

    def __exit__(self, *exc_info) -> None:
        self.stop()

    # --- test-facing API -------------------------------------------------
    def send_command(self, target_c: float, fan_level: int = 2, ac_enable: bool = True) -> None:
        self._bench_node.send(HvacCommand(target_c, fan_level, ac_enable).to_frame())

    def set_ambient(self, ambient_c: float) -> None:
        self._model.set_ambient(ambient_c)
        self.signals.set("ambient_c", ambient_c)

    def wait_signal(self, name: str, predicate: Callable[[Any], bool], sim_timeout_s: float) -> bool:
        """Wait up to sim_timeout_s of *simulated* time for a signal condition."""
        return self.signals.wait_for(name, predicate, self.clock.to_real(sim_timeout_s))

    def sleep_sim(self, sim_seconds: float) -> None:
        time.sleep(self.clock.to_real(sim_seconds))

    def check_health(self) -> None:
        """Raise if any bench thread died with an exception."""
        for thread in [*self._workers, self.log]:
            if thread.error is not None:
                raise RuntimeError(f"bench thread '{thread.name}' crashed: {thread.error!r}") from thread.error
