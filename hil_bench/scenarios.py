"""Concrete HIL test cases for the climate ECU. Time arguments are SIMULATED seconds."""
from __future__ import annotations

import time
from typing import List

from .bench import BenchConfig, HilBench
from .framework import HilTestCase
from .instruments import SensorMode
from .messages import FaultFlag


class ClimateScenario(HilTestCase):
    """Shared base: ambient/initial temperatures as class attributes + a power-up helper."""

    AMBIENT_C = 20.0
    INITIAL_C = 20.0

    def configure(self) -> BenchConfig:
        return BenchConfig(ambient_c=self.AMBIENT_C, initial_cabin_c=self.INITIAL_C)

    def wait_ecu_healthy(self, bench: HilBench) -> None:
        ok = bench.wait_signal("fault_flags", lambda f: f == 0, sim_timeout_s=100)
        self.expect(ok, "ECU never reported a fault-free status after power-up")


class HeatUpScenario(ClimateScenario):
    name = "heat_up_reaches_setpoint"
    requirements = ("REQ-HVAC-001",)
    description = "From 5 degC, cabin reaches 22 +/-1 degC within 600 s"
    AMBIENT_C = INITIAL_C = 5.0

    def run(self, bench):
        self.wait_ecu_healthy(bench)
        bench.send_command(22.0, fan_level=3)
        ok = bench.wait_signal("cabin_temp_c", lambda t: abs(t - 22.0) <= 1.0, sim_timeout_s=600)
        last = bench.signals.get("cabin_temp_c")
        self.expect(ok, f"setpoint not reached in 600 s (last cabin temp {last:.1f} degC)")


class NoOvershootScenario(ClimateScenario):
    name = "heat_up_limited_overshoot"
    requirements = ("REQ-HVAC-002",)
    description = "Peak stays <= setpoint + 1.5 degC and settles within 0.5 degC"
    AMBIENT_C = INITIAL_C = 5.0

    def run(self, bench):
        self.wait_ecu_healthy(bench)
        bench.send_command(22.0)
        self.expect(bench.wait_signal("cabin_temp_c", lambda t: t >= 21.0, 600), "never approached setpoint")
        bench.sleep_sim(250)                 # observe the settling phase
        time.sleep(0.2)                      # let the LogWriter thread drain its queue
        peak = max(bench.log.column("cabin_temp_c"))
        self.expect(peak <= 22.0 + 1.5, f"overshoot too large: peak {peak:.2f} degC")
        self.expect_close(bench.signals.get("cabin_temp_c"), 22.0, 0.5, "steady-state temperature")


class CoolDownScenario(ClimateScenario):
    name = "cool_down_reaches_setpoint"
    requirements = ("REQ-HVAC-003",)
    description = "With A/C on, from 35 degC the cabin reaches 22 +/-1 degC within 600 s"
    AMBIENT_C = INITIAL_C = 35.0

    def run(self, bench):
        self.wait_ecu_healthy(bench)
        bench.send_command(22.0, ac_enable=True)
        ok = bench.wait_signal("cabin_temp_c", lambda t: abs(t - 22.0) <= 1.0, 600)
        self.expect(ok, "cabin did not cool to setpoint within 600 s")


class AcDisabledScenario(ClimateScenario):
    name = "ac_off_never_cools"
    requirements = ("REQ-HVAC-021",)
    description = "With A/C disabled the cooling output stays at 0 %"
    AMBIENT_C = INITIAL_C = 35.0

    def run(self, bench):
        self.wait_ecu_healthy(bench)
        bench.send_command(22.0, ac_enable=False)
        bench.sleep_sim(150)
        time.sleep(0.2)
        self.expect(len(bench.log.column("cooling_duty")) > 5, "no log data captured")
        self.expect(max(bench.log.column("cooling_duty")) == 0, "cooling output active while A/C disabled")


class SensorDropoutScenario(ClimateScenario):
    name = "sensor_dropout_fault_and_recovery"
    requirements = ("REQ-HVAC-010", "REQ-HVAC-012")
    description = "Lost temperature frames -> SENSOR_TIMEOUT + outputs off; recovers when restored"

    def run(self, bench):
        self.wait_ecu_healthy(bench)
        bench.send_command(25.0)                              # 5 degC error => heater is working
        self.expect(bench.wait_signal("heater_duty", lambda d: d > 0, 100), "heater never started")

        bench.sensor.set_mode(SensorMode.DROPOUT)             # fault injection
        ok = bench.wait_signal("fault_flags", lambda f: f & FaultFlag.SENSOR_TIMEOUT, 150)
        self.expect(ok, "SENSOR_TIMEOUT not flagged within 150 s of dropout")
        snap = bench.signals.snapshot()                       # atomic: flag and outputs together
        self.expect(snap["heater_duty"] == 0 and snap["cooling_duty"] == 0,
                    f"outputs not in safe state during fault: {snap}")

        bench.sensor.set_mode(SensorMode.NORMAL)              # remove the fault
        ok = bench.wait_signal("fault_flags", lambda f: f == 0, 100)
        self.expect(ok, "fault did not clear within 100 s of sensor recovery")


class SensorOutOfRangeScenario(ClimateScenario):
    name = "sensor_out_of_range_fault"
    requirements = ("REQ-HVAC-011",)
    description = "Implausible temperature (150 degC) -> SENSOR_RANGE and outputs off"

    def run(self, bench):
        self.wait_ecu_healthy(bench)
        bench.send_command(25.0)
        self.expect(bench.wait_signal("heater_duty", lambda d: d > 0, 100), "heater never started")
        bench.sensor.set_mode(SensorMode.OUT_OF_RANGE)
        ok = bench.wait_signal("fault_flags", lambda f: f & FaultFlag.SENSOR_RANGE, 100)
        self.expect(ok, "SENSOR_RANGE not flagged")
        snap = bench.signals.snapshot()
        self.expect(snap["heater_duty"] == 0 and snap["cooling_duty"] == 0, f"outputs active: {snap}")


class SetpointReversalScenario(ClimateScenario):
    name = "heat_to_cool_reversal_exclusive"
    requirements = ("REQ-HVAC-020",)
    description = "Reversing heat->cool never drives both outputs (SafetyMonitor enforces)"

    def run(self, bench):
        self.wait_ecu_healthy(bench)
        bench.send_command(25.0)
        self.expect(bench.wait_signal("cabin_temp_c", lambda t: t >= 24.0, 400), "heating phase too slow")
        bench.send_command(15.0)
        self.expect(bench.wait_signal("cabin_temp_c", lambda t: t <= 16.0, 600), "cooling phase too slow")
        time.sleep(0.2)
        self.expect(max(bench.log.column("heater_duty")) > 0, "test never exercised heating")
        self.expect(max(bench.log.column("cooling_duty")) > 0, "test never exercised cooling")
        # The exclusivity rule itself is checked continuously by SafetyMonitor (enforce_safety=True).


class FanLatencyScenario(ClimateScenario):
    name = "fan_command_latency"
    requirements = ("REQ-HVAC-030",)
    description = "Fan level change is reflected on the CAN status within 250 ms (real time)"

    def run(self, bench):
        self.wait_ecu_healthy(bench)
        bench.send_command(22.0, fan_level=1)
        self.expect(bench.signals.wait_for("fan_speed", lambda v: v == 20, 1.0), "fan level 1 not applied")
        t0 = time.perf_counter()
        bench.send_command(22.0, fan_level=4)
        ok = bench.signals.wait_for("fan_speed", lambda v: v == 80, 1.0)
        latency = time.perf_counter() - t0
        self.expect(ok, "fan level 4 never applied")
        self.expect(latency < 0.25, f"command latency {latency * 1000:.0f} ms exceeds 250 ms")


def all_scenarios() -> List[HilTestCase]:
    return [HeatUpScenario(), NoOvershootScenario(), CoolDownScenario(), AcDisabledScenario(),
            SensorDropoutScenario(), SensorOutOfRangeScenario(), SetpointReversalScenario(),
            FanLatencyScenario()]
