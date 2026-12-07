"""Console / JSON reports plus a requirements traceability matrix."""
from __future__ import annotations

import json
from collections import defaultdict
from typing import Dict, List

from .framework import CaseResult, Status


def format_report(results: List[CaseResult]) -> str:
    lines = [f"{'TEST':34} {'REQ':26} {'RESULT':6} {'TIME':>6}", "-" * 80]
    for r in results:
        lines.append(f"{r.name:34} {', '.join(r.requirements):26} {r.status.value:6} {r.duration_s:5.1f}s")
        if r.message:
            lines.append(f"    -> {r.message}")
    passed = sum(r.status is Status.PASS for r in results)
    lines += ["-" * 80, f"{passed}/{len(results)} passed"]
    return "\n".join(lines)


def traceability_matrix(results: List[CaseResult]) -> Dict[str, Dict]:
    """requirement -> {'status': PASS|FAIL, 'tests': [...]}; a requirement passes only if all its tests pass."""
    matrix: Dict[str, List[CaseResult]] = defaultdict(list)
    for r in results:
        for req in r.requirements:
            matrix[req].append(r)
    return {
        req: {
            "status": "PASS" if all(t.status is Status.PASS for t in tests) else "FAIL",
            "tests": [t.name for t in tests],
        }
        for req, tests in sorted(matrix.items())
    }


def format_traceability(results: List[CaseResult]) -> str:
    lines = ["REQUIREMENT TRACEABILITY", "-" * 80]
    for req, info in traceability_matrix(results).items():
        lines.append(f"{req:14} {info['status']:5} <- {', '.join(info['tests'])}")
    return "\n".join(lines)


def to_json(results: List[CaseResult]) -> str:
    return json.dumps({
        "results": [{**r.__dict__, "status": r.status.value, "requirements": list(r.requirements)}
                    for r in results],
        "traceability": traceability_matrix(results),
    }, indent=2)
