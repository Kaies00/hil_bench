#!/usr/bin/env python3
"""Run the HIL scenarios.  Examples:
    python run_bench_tests.py
    python run_bench_tests.py --filter sensor --csv-dir logs --json results.json
"""
import argparse
import sys
from pathlib import Path

from hil_bench.framework import SuiteRunner, Status
from hil_bench.report import format_report, format_traceability, to_json
from hil_bench.scenarios import all_scenarios


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--filter", help="only run tests whose name contains this text")
    parser.add_argument("--csv-dir", type=Path, help="write a CSV log per test into this folder")
    parser.add_argument("--json", type=Path, help="write a JSON report")
    args = parser.parse_args()

    cases = [c for c in all_scenarios() if not args.filter or args.filter in c.name]
    if not cases:
        print("no tests match the filter")
        return 2

    results = SuiteRunner(csv_dir=args.csv_dir).run(cases)
    print(format_report(results))
    print()
    print(format_traceability(results))
    if args.json:
        args.json.write_text(to_json(results))
    return 0 if all(r.status is Status.PASS for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
