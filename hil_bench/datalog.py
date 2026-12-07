"""Producer/consumer data logging: Recorder (producer) -> queue -> LogWriter (consumer)."""
from __future__ import annotations

import csv
import queue
import threading
from pathlib import Path
from typing import Dict, List, Optional

from .clock import SimClock
from .signal_bus import SignalBus
from .worker import PeriodicWorker

COLUMNS = ["t_sim_s", "cabin_temp_c", "ambient_c", "heater_duty", "cooling_duty",
           "fan_speed", "fault_flags"]


class LogWriter(threading.Thread):
    """Consumes rows from a queue; keeps them in memory and optionally writes CSV."""

    _SENTINEL = object()

    def __init__(self, csv_path: Optional[Path] = None) -> None:
        super().__init__(name="log-writer", daemon=True)
        self._queue: "queue.Queue[object]" = queue.Queue()
        self._csv_path = csv_path
        self._lock = threading.Lock()
        self._rows: List[Dict] = []
        self.error: Optional[Exception] = None

    def submit(self, row: Dict) -> None:
        self._queue.put(row)

    def run(self) -> None:
        handle = None
        try:
            writer = None
            if self._csv_path is not None:
                self._csv_path.parent.mkdir(parents=True, exist_ok=True)
                handle = open(self._csv_path, "w", newline="")
                writer = csv.DictWriter(handle, fieldnames=COLUMNS)
                writer.writeheader()
            while True:
                row = self._queue.get()
                if row is self._SENTINEL:
                    break
                with self._lock:
                    self._rows.append(row)  # type: ignore[arg-type]
                if writer is not None:
                    writer.writerow(row)    # type: ignore[arg-type]
        except Exception as exc:  # noqa: BLE001
            self.error = exc
        finally:
            if handle is not None:
                handle.close()

    def close(self, timeout: float = 2.0) -> None:
        self._queue.put(self._SENTINEL)      # sentinel => graceful shutdown after draining
        if self.ident is not None:
            self.join(timeout)

    def rows(self) -> List[Dict]:
        with self._lock:
            return list(self._rows)

    def column(self, name: str, since_sim_s: float = 0.0) -> List[float]:
        return [r[name] for r in self.rows()
                if r.get(name) is not None and r["t_sim_s"] >= since_sim_s]


class Recorder(PeriodicWorker):
    def __init__(self, signals: SignalBus, clock: SimClock, sink: LogWriter,
                 period_s: float = 0.05) -> None:
        super().__init__("recorder", period_s)
        self._signals, self._clock, self._sink = signals, clock, sink

    def step(self) -> None:
        snap = self._signals.snapshot()
        row = {"t_sim_s": round(self._clock.now(), 2)}
        row.update({col: snap.get(col) for col in COLUMNS[1:]})
        self._sink.submit(row)
