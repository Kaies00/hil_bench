"""Always-on safety monitor: a Rule hierarchy checked continuously by its own thread."""
from __future__ import annotations

import threading
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, List, Mapping, Optional, Sequence

from .clock import SimClock
from .signal_bus import SignalBus
from .worker import PeriodicWorker


class Rule(ABC):
    name: str

    @abstractmethod
    def check(self, snapshot: Mapping[str, Any]) -> Optional[str]:
        """Return a violation message, or None if the rule holds."""


class RangeRule(Rule):
    def __init__(self, signal: str, low: float, high: float) -> None:
        self.name = f"range:{signal}"
        self.signal, self.low, self.high = signal, low, high

    def check(self, snapshot):
        value = snapshot.get(self.signal)
        if value is not None and not (self.low <= value <= self.high):
            return f"{self.signal}={value} outside [{self.low}, {self.high}]"
        return None


class MutualExclusionRule(Rule):
    def __init__(self, *signals: str) -> None:
        self.name = "exclusive:" + "/".join(signals)
        self.signals = signals

    def check(self, snapshot):
        active = [s for s in self.signals if (snapshot.get(s) or 0) > 0]
        if len(active) > 1:
            return f"signals active simultaneously: {', '.join(active)}"
        return None


def default_rules() -> List[Rule]:
    return [
        RangeRule("cabin_temp_c", -40.0, 85.0),
        RangeRule("heater_duty", 0, 100),
        RangeRule("cooling_duty", 0, 100),
        MutualExclusionRule("heater_duty", "cooling_duty"),   # REQ-HVAC-020
    ]


@dataclass(frozen=True)
class Violation:
    rule: str
    message: str
    sim_time_s: float


class SafetyMonitor(PeriodicWorker):
    MAX_STORED = 100

    def __init__(self, signals: SignalBus, clock: SimClock, rules: Sequence[Rule],
                 period_s: float = 0.01) -> None:
        super().__init__("safety-monitor", period_s)
        self._signals, self._clock, self._rules = signals, clock, list(rules)
        self._lock = threading.Lock()
        self._violations: List[Violation] = []

    def step(self) -> None:
        snap = self._signals.snapshot()      # atomic view of all signals
        for rule in self._rules:
            message = rule.check(snap)
            if message:
                with self._lock:
                    if len(self._violations) < self.MAX_STORED:
                        self._violations.append(Violation(rule.name, message, self._clock.now()))

    @property
    def violations(self) -> List[Violation]:
        with self._lock:
            return list(self._violations)
