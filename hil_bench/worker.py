"""Base class for every periodic thread on the bench."""
from __future__ import annotations

import threading
import time
from abc import ABC, abstractmethod
from typing import Optional


class PeriodicWorker(threading.Thread, ABC):
    """Runs step() at a fixed period with drift-free scheduling.

    * stop is an Event, so sleeping workers wake up immediately on stop().
    * Exceptions are captured in .error instead of silently killing the thread;
      the bench checks them at the end of every test.
    * daemon=True so a stuck worker can never hang interpreter shutdown.
    """

    def __init__(self, name: str, period_s: float) -> None:
        super().__init__(name=name, daemon=True)
        self.period_s = period_s
        self._stop_event = threading.Event()
        self.error: Optional[Exception] = None
        self.iterations = 0
        self.overruns = 0

    def on_start(self) -> None:
        """Hook: runs inside the worker thread before the first step."""

    @abstractmethod
    def step(self) -> None:
        """One cycle of work. Must not block for long."""

    def on_stop(self) -> None:
        """Hook: runs inside the worker thread after the last step."""

    def run(self) -> None:
        try:
            self.on_start()
            next_t = time.monotonic()
            while not self._stop_event.is_set():
                self.step()
                self.iterations += 1
                next_t += self.period_s
                delay = next_t - time.monotonic()
                if delay > 0:
                    self._stop_event.wait(delay)
                else:  # missed the deadline: count it and resynchronise
                    self.overruns += 1
                    next_t = time.monotonic()
        except Exception as exc:  # noqa: BLE001 - we want to record anything
            self.error = exc
        finally:
            try:
                self.on_stop()
            except Exception as exc:  # noqa: BLE001
                if self.error is None:
                    self.error = exc

    def stop(self) -> None:
        self._stop_event.set()

    def stop_and_join(self, timeout: float = 2.0) -> None:
        self.stop()
        if self.ident is not None:
            self.join(timeout)
