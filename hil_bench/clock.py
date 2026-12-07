"""Simulation clock: maps wall-clock time onto accelerated simulated time."""
import time


class SimClock:
    """Read-only after construction, so it is safe to share between threads."""

    def __init__(self, scale: float = 100.0) -> None:
        if scale <= 0:
            raise ValueError("scale must be positive")
        self.scale = scale
        self._t0 = time.monotonic()

    def now(self) -> float:
        """Simulated seconds since the clock was created."""
        return (time.monotonic() - self._t0) * self.scale

    def to_real(self, sim_seconds: float) -> float:
        """Convert a simulated duration to wall-clock seconds."""
        return sim_seconds / self.scale
