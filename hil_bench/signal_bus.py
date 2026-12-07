"""Thread-safe shared signal store (the bench's 'data sharing' backbone)."""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, Mapping


@dataclass(frozen=True)
class Sample:
    value: Any
    timestamp: float  # time.monotonic() of the last write


class SignalBus:
    """Key/value store guarded by ONE Condition.

    * set_many() updates several signals atomically, so readers using
      snapshot() never observe a half-updated group (e.g. heater=0 but
      cooling not yet written).
    * wait_for() blocks on the condition instead of busy-polling.
    """

    def __init__(self) -> None:
        self._cond = threading.Condition()
        self._signals: Dict[str, Sample] = {}

    def set(self, name: str, value: Any) -> None:
        self.set_many({name: value})

    def set_many(self, values: Mapping[str, Any]) -> None:
        now = time.monotonic()
        with self._cond:
            for name, value in values.items():
                self._signals[name] = Sample(value, now)
            self._cond.notify_all()

    def get(self, name: str, default: Any = None) -> Any:
        with self._cond:
            sample = self._signals.get(name)
            return default if sample is None else sample.value

    def snapshot(self) -> Dict[str, Any]:
        with self._cond:
            return {name: s.value for name, s in self._signals.items()}

    def wait_for(self, name: str, predicate: Callable[[Any], bool], timeout: float) -> bool:
        """Block until predicate(value) is true. Returns False on timeout."""
        deadline = time.monotonic() + timeout
        with self._cond:
            while True:
                sample = self._signals.get(name)
                if sample is not None and predicate(sample.value):
                    return True
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._cond.wait(remaining)
