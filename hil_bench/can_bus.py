"""A tiny virtual CAN bus: every node gets its own receive queue."""
from __future__ import annotations

import queue
import threading
import time
from dataclasses import dataclass, field
from typing import List, Optional


@dataclass(frozen=True)
class CanFrame:
    arbitration_id: int
    data: bytes
    timestamp: float = field(default_factory=time.monotonic)


class CanNode:
    """One participant on the bus (like a CAN channel on an interface card)."""

    def __init__(self, name: str, bus: "VirtualCanBus", rx_depth: int) -> None:
        self.name = name
        self._bus = bus
        self._rx: "queue.Queue[CanFrame]" = queue.Queue(maxsize=rx_depth)
        self._drop_lock = threading.Lock()
        self._dropped = 0

    def send(self, frame: CanFrame) -> None:
        self._bus._broadcast(self, frame)

    def recv(self, timeout: float = 0.0) -> Optional[CanFrame]:
        try:
            if timeout > 0:
                return self._rx.get(timeout=timeout)
            return self._rx.get_nowait()
        except queue.Empty:
            return None

    def drain(self) -> List[CanFrame]:
        frames: List[CanFrame] = []
        while True:
            frame = self.recv()
            if frame is None:
                return frames
            frames.append(frame)

    @property
    def dropped(self) -> int:
        with self._drop_lock:
            return self._dropped

    def _deliver(self, frame: CanFrame) -> None:
        try:
            self._rx.put_nowait(frame)
        except queue.Full:  # receiver too slow -> frame lost, like real hardware
            with self._drop_lock:
                self._dropped += 1


class VirtualCanBus:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._nodes: List[CanNode] = []

    def attach(self, name: str, rx_depth: int = 256) -> CanNode:
        node = CanNode(name, self, rx_depth)
        with self._lock:
            self._nodes.append(node)
        return node

    def _broadcast(self, sender: CanNode, frame: CanFrame) -> None:
        with self._lock:  # copy under lock, deliver outside it
            targets = [n for n in self._nodes if n is not sender]
        for node in targets:
            node._deliver(frame)
