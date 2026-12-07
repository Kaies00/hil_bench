"""Unit tests for the bench's own building blocks (fast; no HIL scenarios)."""
import threading
import time
import unittest

from hil_bench.bench import BenchConfig, HilBench
from hil_bench.can_bus import CanFrame, VirtualCanBus
from hil_bench.ecu import PIController
from hil_bench.framework import CheckFailed, HilTestCase, Status, SuiteRunner
from hil_bench.messages import CabinTemperature, HvacCommand, HvacStatus, decode_frame
from hil_bench.monitor import MutualExclusionRule, RangeRule
from hil_bench.signal_bus import SignalBus
from hil_bench.worker import PeriodicWorker


class SignalBusTests(unittest.TestCase):
    def test_wait_for_wakes_when_value_arrives(self):
        bus = SignalBus()
        threading.Timer(0.05, lambda: bus.set("x", 5)).start()
        start = time.monotonic()
        self.assertTrue(bus.wait_for("x", lambda v: v == 5, timeout=1.0))
        self.assertLess(time.monotonic() - start, 0.5)

    def test_wait_for_times_out(self):
        self.assertFalse(SignalBus().wait_for("missing", lambda v: True, timeout=0.05))

    def test_concurrent_writers_never_tear_a_group(self):
        bus, stop, torn = SignalBus(), threading.Event(), []

        def writer(n):
            while not stop.is_set():
                bus.set_many({"a": n, "b": n})   # always written together

        threads = [threading.Thread(target=writer, args=(n,)) for n in range(4)]
        for t in threads:
            t.start()
        for _ in range(5000):
            snap = bus.snapshot()
            if snap and snap["a"] != snap["b"]:
                torn.append(snap)
        stop.set()
        for t in threads:
            t.join()
        self.assertEqual(torn, [])


class CanTests(unittest.TestCase):
    def test_broadcast_excludes_sender(self):
        bus = VirtualCanBus()
        a, b = bus.attach("a"), bus.attach("b")
        a.send(CanFrame(0x1, b"\x00"))
        self.assertIsNone(a.recv())
        self.assertEqual(b.recv().arbitration_id, 0x1)

    def test_full_queue_counts_drops(self):
        bus = VirtualCanBus()
        a, b = bus.attach("a"), bus.attach("b", rx_depth=2)
        for _ in range(5):
            a.send(CanFrame(0x1, b"\x00"))
        self.assertEqual(b.dropped, 3)


class MessageTests(unittest.TestCase):
    def test_round_trips(self):
        for msg in (HvacCommand(22.5, 3, True), CabinTemperature(-12.3), HvacStatus(80, 0, 60, 1)):
            self.assertEqual(decode_frame(msg.to_frame()), msg)

    def test_unknown_id_and_bad_length_are_ignored(self):
        self.assertIsNone(decode_frame(CanFrame(0x7FF, b"\x00")))
        self.assertIsNone(decode_frame(CanFrame(HvacStatus.ARBITRATION_ID, b"\x00")))


class PIControllerTests(unittest.TestCase):
    def test_output_is_clamped(self):
        self.assertEqual(PIController(100, 0).update(10, 1, -100, 100), 100)

    def test_anti_windup_limits_recovery_time(self):
        pi = PIController(kp=1.0, ki=1.0)
        for _ in range(1000):                       # long saturation at +error
            pi.update(50, 1.0, -100, 100)
        first = pi.update(-10, 1.0, -100, 100)      # error flips sign
        self.assertLess(first, 100)                 # a wound-up integrator would stay pinned at 100


class RuleTests(unittest.TestCase):
    def test_rules(self):
        self.assertIsNone(RangeRule("t", 0, 10).check({"t": 5}))
        self.assertIsNotNone(RangeRule("t", 0, 10).check({"t": 11}))
        self.assertIsNone(RangeRule("t", 0, 10).check({}))          # missing signal is not a violation
        rule = MutualExclusionRule("h", "c")
        self.assertIsNone(rule.check({"h": 10, "c": 0}))
        self.assertIsNotNone(rule.check({"h": 10, "c": 5}))


class WorkerTests(unittest.TestCase):
    def test_crash_is_captured_not_swallowed(self):
        class Boom(PeriodicWorker):
            def step(self):
                raise ValueError("boom")
        w = Boom("boom", 0.01)
        w.start()
        w.join(1.0)
        self.assertIsInstance(w.error, ValueError)

    def test_stop_wakes_a_sleeping_worker_quickly(self):
        class Idle(PeriodicWorker):
            def step(self):
                pass
        w = Idle("idle", period_s=30.0)             # would sleep 30 s between steps
        w.start()
        time.sleep(0.05)
        start = time.monotonic()
        w.stop_and_join()
        self.assertLess(time.monotonic() - start, 0.5)
        self.assertFalse(w.is_alive())


class RunnerTests(unittest.TestCase):
    def _run(self, case):
        return SuiteRunner().run([case])[0]

    def test_pass_fail_error_are_classified(self):
        class Ok(HilTestCase):
            name = "ok"
            def run(self, bench): pass

        class Bad(HilTestCase):
            name = "bad"
            def run(self, bench): self.expect(False, "nope")

        class Crash(HilTestCase):
            name = "crash"
            def run(self, bench): raise KeyError("oops")

        self.assertEqual(self._run(Ok()).status, Status.PASS)
        self.assertEqual(self._run(Bad()).status, Status.FAIL)
        self.assertEqual(self._run(Crash()).status, Status.ERROR)

    def test_teardown_runs_even_when_test_fails(self):
        calls = []

        class Bad(HilTestCase):
            name = "bad"
            def run(self, bench): raise CheckFailed("x")
            def teardown(self, bench): calls.append("teardown")

        self._run(Bad())
        self.assertEqual(calls, ["teardown"])

    def test_bench_threads_are_all_stopped_after_a_test(self):
        class Quick(HilTestCase):
            name = "quick"
            def run(self, bench): time.sleep(0.05)

        before = threading.active_count()
        self._run(Quick())
        time.sleep(0.1)
        self.assertEqual(threading.active_count(), before)

    def test_worker_crash_during_test_is_reported(self):
        class Sabotage(HilTestCase):
            name = "sabotage"
            def run(self, bench):
                bench.sensor.step = lambda: 1 / 0   # monkeypatch a worker to crash
                time.sleep(0.1)

        result = self._run(Sabotage())
        self.assertEqual(result.status, Status.ERROR)
        self.assertIn("sensor-emulator", result.message)


if __name__ == "__main__":
    unittest.main()
