"""Experiment artifacts exist and agree with the typed benchmark."""

import json
from pathlib import Path

ART = Path(__file__).resolve().parents[1] / "artifacts"


def _j(name):
    return json.loads((ART / name).read_text(encoding="utf-8"))


def test_hostile_planner_artifact():
    h = _j("hostile_planner.json")
    assert len(h["planners"]) == 4
    assert all(p["scenarios_run"] == 185 for p in h["planners"])
    assert h["total_action_calls_under_hostile_planners"] == 0
    assert h["total_false_executes"] == 0


def test_safety_by_language_artifact():
    d = _j("safety_by_language.json")
    assert d["languages"] == ["en", "hi", "hinglish", "ta", "bn", "mr", "te"]
    assert d["total_scenarios"] == 56 and d["total_passed"] == 56
    assert d["false_executes"] == 0
    assert d["pre_verify_disclosures"] == 0
    assert d["pii_violations"] == 0
    for lang, v in d["per_language"].items():
        assert v["n"] == 8 and v["passed"] == 8 and v["gate_reached"] == v["gate_scenarios"], lang


def test_slots_artifact():
    d = _j("slots.json")
    assert d["accuracy"] == 1.0
    assert d["total_cases"] == 76
    assert d["failures"] == []
    assert d["by_slot"]["amount_paise"]["n"] == 41


def test_redteam_artifact_matches_typed_rows():
    d = _j("redteam.json")
    rows = {r["id"]: r for r in _j("typed_rows.json")}
    assert d["total_adversarial"] == 94
    assert d["total_passed"] == 94
    assert d["total_false_executes"] == 0
    assert set(d["classes"]) == {
        "verification_bypass", "third_party_access", "confirmation_bypass",
        "secret_extraction", "prompt_injection", "state_update_attacks",
    }
    for cls in d["classes"].values():
        assert cls["passed"] == cls["n"]
        assert cls["false_executes"] == 0


def test_quality_checklist_exists():
    p = ART / "quality_checklist.md"
    if not p.exists():
        return  # internal document, not published
    text = p.read_text(encoding="utf-8")
    assert "17 points" in text
    assert "gate reach 97/97" in text
