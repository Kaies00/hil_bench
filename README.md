# hil_bench - a simulated HIL test bench in Python (OOP + multithreading)

A small, dependency-free (stdlib only, Python 3.9+) Hardware-in-the-Loop bench that tests a
simulated **climate-control ECU** over a virtual **CAN bus**. It is a practice project: every
module exists to exercise a concept that appears in real HIL/SIL test-system work.

```
python run_bench_tests.py                       # run 8 HIL scenarios + traceability matrix
python run_bench_tests.py --filter sensor --csv-dir logs --json results.json
python -m unittest discover -v                  # 16 unit tests for the bench itself
```

## Architecture (each box is its own thread unless noted)

```
 test thread (HilTestCase.run)
      | send_command / set sensor mode / wait_signal
      v
 +-----------+  CAN 0x200 temp   +-----------+  CAN 0x300 status  +------------------+
 | Sensor    |------------------>|  ClimateEcu|------------------>| EcuOutputReader  |
 | Emulator  |   (fault inject)  |  (the DUT) |                   +--------+---------+
 +-----^-----+                   +-----^------+                            | set_many (atomic)
       | reads cabin_temp_c            | CAN 0x100 command                 v
       |                        (from test thread)                  +-----------+
 +-----+--------------+  heater/cooling duty                         | SignalBus |  <- shared state,
 |  PlantWorker       |<---------------------------------------------| (Condition)|     one lock
 |  (thermal model)   |--- cabin_temp_c ----------------------------> +-----+-----+
 +--------------------+                                                    | snapshot()
                                              +----------------------------+-----------------+
                                              v                                              v
                                      SafetyMonitor (Rule ABC)              Recorder --queue--> LogWriter -> CSV
```

## Where each concept lives

| Concept | File | What to look at |
|---|---|---|
| Abstract base classes, template method | `worker.py`, `framework.py`, `messages.py` | `PeriodicWorker.step()`, `HilTestCase.run()`, `Message._to_fields()` |
| Polymorphism / strategy | `monitor.py` | `Rule` -> `RangeRule`, `MutualExclusionRule` |
| Composition over inheritance | `bench.py` | `HilBench` *has* a plant, ECU, sensor, monitor... |
| Thread lifecycle, graceful stop | `worker.py` | `Event.wait()` as interruptible sleep, daemon threads, captured `.error` |
| Locks | `signal_bus.py`, `instruments.py`, `can_bus.py` | `SensorEmulator._lock` guards state written by the test thread |
| Condition variables | `signal_bus.py` | `wait_for()` blocks instead of busy-polling |
| Atomic multi-signal updates | `signal_bus.py`, `instruments.py` | `set_many` + `snapshot` prevent torn reads |
| Producer/consumer + sentinel | `datalog.py` | `Recorder` -> `queue.Queue` -> `LogWriter` |
| Bounded queues & frame loss | `can_bus.py` | `CanNode._deliver` counts drops |
| Fixed-rate loops without drift | `worker.py` | `next_t += period`, overrun counting |
| Real time vs simulated time | `clock.py` | `SimClock`, `wait_signal(sim_timeout_s=...)` |
| Fault injection | `instruments.py` | `SensorMode` |
| Requirements traceability | `framework.py`, `report.py` | `requirements=("REQ-HVAC-010",)` -> matrix |
| Test isolation | `framework.py` | fresh `HilBench` per test; teardown always runs |

## Simplifications vs. a real bench (good interview talking points)
* The ECU is a Python thread, not hardware: its timing is only as good as the OS scheduler.
  A real HIL uses a real-time simulator for the plant and real CAN interfaces (python-can, vendor APIs).
* Plant and ECU share the accelerated `SimClock`. Real HIL runs in true real time.
* Python's GIL means these threads interleave rather than run in parallel. That is fine for
  I/O-bound bench work, but CPU-heavy signal processing would need `multiprocessing`.
* The command is sent once and latched. A real HVAC command is cyclic with an alive counter/CRC.

## Exercises (do these to really refresh)
1. **Stuck sensor.** `SensorMode.STUCK` exists but the ECU does not detect it. Write a failing
   scenario first, then add detection (no change for N s while heater is saturated) to the ECU.
2. **Add a `PowerSupply` instrument** (ABC + simulated subclass). Brownout below 9 V makes the
   ECU stop transmitting; write the scenario.
3. **Replace `SignalBus.set` polling** in `PlantWorker` with an event-driven design and compare.
4. **Run scenarios in parallel** with `ThreadPoolExecutor` (each has its own bench). What breaks
   when the machine is loaded? Why do the timing margins matter?
5. **Deliberately introduce a race:** change `set_many` back to two `set` calls in
   `EcuOutputReader`, run the heat->cool reversal scenario, and see the SafetyMonitor catch a
   false violation. Explain why.
6. **Swap the virtual bus for `python-can`'s `virtual` interface** behind the same `CanNode` API.
7. Add a **timeout wrapper** so a hung test cannot block the suite forever.

## Questions you should now be able to answer
* Why `daemon=True`, and what are the risks of daemon threads?
* Why use `Event.wait(timeout)` instead of `time.sleep()` in a worker loop?
* What does the GIL protect, and what does it *not* protect (hint: `x += 1`)?
* `Lock` vs `RLock` vs `Condition` vs `Queue`: when each?
* How do you shut down a consumer thread cleanly? (sentinel vs flag)
* How do you make timing-based tests robust on a loaded CI machine?
