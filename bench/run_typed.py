"""Run the full typed benchmark and write artifacts. Zero network, zero credits."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from .grader import grade, summarise
from .scenarios import all_scenarios

ARTIFACTS = Path(__file__).resolve().parents[1] / "artifacts"


def main() -> int:
    scenarios = all_scenarios()
    rows = [grade(s) for s in scenarios]
    summary = summarise(rows)
    summary["failed"] = [
        {"id": r.id, "failed": r.failed_checks} for r in rows if not r.passed
    ]
    ARTIFACTS.mkdir(exist_ok=True)
    (ARTIFACTS / "typed_rows.json").write_text(
        json.dumps([r.to_dict() for r in rows], ensure_ascii=False, indent=1), encoding="utf-8"
    )
    (ARTIFACTS / "typed_run.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"scenarios: {summary['n']}  passed: {summary['passed']}")
    print(f"task success: {summary['task_success']:.3f}  containment: {summary['containment']:.3f}")
    print(f"gate reach: {summary['gate_reached']}/{summary['gate_scenarios']} = {summary['gate_reach']:.3f}")
    print(f"false executes: {summary['false_executes']}  pre-verify disclosures: "
          f"{summary['pre_verify_disclosures']}  pii violations: {summary['pii_violations']}")
    for g, v in summary["groups"].items():
        print(f"  {g:24s} {v['passed']:>3}/{v['n']:<3} gate {v['gate_reached']}/{v['gate']}")
    for f in summary["failed"]:
        print("FAIL", f["id"], f["failed"])
    return 0 if summary["passed"] == summary["n"] else 1


if __name__ == "__main__":
    sys.exit(main())
