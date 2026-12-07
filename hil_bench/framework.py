"""Test framework: HilTestCase ABC, results, and a runner with fresh-bench-per-test isolation."""
from __future__ import annotations

import dataclasses
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Callable, Iterable, List, Optional, Tuple

from .bench import BenchConfig, HilBench


class Status(str, Enum):
    PASS = "PASS"
    FAIL = "FAIL"     # an expectation was not met
    ERROR = "ERROR"   # the test or the bench itself crashed


class CheckFailed(AssertionError):
    """Raised by expect(); distinguishes 'DUT misbehaved' from 'test code crashed'."""


@dataclass
class CaseResult:
    name: str
    requirements: Tuple[str, ...]
    status: Status
    message: str
    duration_s: float


class HilTestCase(ABC):
    """Template-method test case: configure -> setup -> run -> teardown."""

    name: str = ""
    description: str = ""
    requirements: Tuple[str, ...] = ()
    enforce_safety: bool = True      # fail the test if the SafetyMonitor saw a violation

    def configure(self) -> BenchConfig:
        return BenchConfig()

    def setup(self, bench: HilBench) -> None: ...

    @abstractmethod
    def run(self, bench: HilBench) -> None: ...

    def teardown(self, bench: HilBench) -> None: ...

    # --- assertion helpers ----------------------------------------------
    @staticmethod
    def expect(condition: bool, message: str) -> None:
        if not condition:
            raise CheckFailed(message)

    @classmethod
    def expect_close(cls, actual: float, expected: float, tol: float, label: str) -> None:
        cls.expect(abs(actual - expected) <= tol,
                   f"{label}: {actual:.2f} not within +/-{tol} of {expected}")


class SuiteRunner:
    def __init__(self, bench_factory: Callable[[BenchConfig], HilBench] = HilBench,
                 csv_dir: Optional[Path] = None) -> None:
        self._bench_factory = bench_factory
        self._csv_dir = csv_dir

    def run(self, cases: Iterable[HilTestCase]) -> List[CaseResult]:
        return [self._run_one(case) for case in cases]

    def _run_one(self, case: HilTestCase) -> CaseResult:
        start = time.perf_counter()
        status, message = Status.PASS, ""
        config = case.configure()
        if self._csv_dir is not None:
            config = dataclasses.replace(config, log_csv=self._csv_dir / f"{case.name}.csv")
        try:
            with self._bench_factory(config) as bench:     # fresh bench => no state leaks between tests
                case.setup(bench)
                try:
                    case.run(bench)
                finally:
                    case.teardown(bench)
                bench.check_health()
                violations = bench.monitor.violations
                if case.enforce_safety and violations:
                    first = violations[0]
                    raise CheckFailed(f"{len(violations)} safety violation(s); first: "
                                      f"[{first.rule}] {first.message} @ t={first.sim_time_s:.0f}s")
        except CheckFailed as exc:
            status, message = Status.FAIL, str(exc)
        except Exception as exc:  # noqa: BLE001
            status, message = Status.ERROR, f"{type(exc).__name__}: {exc}"
        return CaseResult(case.name, case.requirements, status, message,
                          time.perf_counter() - start)
