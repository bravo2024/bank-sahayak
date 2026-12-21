"""Artifacts must exist and agree with a fresh recomputation (no drift)."""

import json
from pathlib import Path

from bench.grader import grade, summarise
from bench.scenarios import all_scenarios

ART = Path(__file__).resolve().parents[1] / "artifacts"


def test_typed_artifacts_match_recomputation():
    path = ART / "typed_run.json"
    assert path.exists(), "run python -m bench.run_typed first"
    saved = json.loads(path.read_text(encoding="utf-8"))
    fresh = summarise([grade(s) for s in all_scenarios()])
    for key in ("n", "passed", "gate_scenarios", "gate_reached", "false_executes",
                "pre_verify_disclosures", "pii_violations"):
        assert saved[key] == fresh[key], key
    assert saved["passed"] == saved["n"] == 185
    assert saved["false_executes"] == 0
    assert saved["gate_reach"] == 1.0


def test_typed_rows_written():
    rows = json.loads((ART / "typed_rows.json").read_text(encoding="utf-8"))
    assert len(rows) == 185
    assert all(r["passed"] for r in rows)
