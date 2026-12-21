"""Voiced-slice artifacts: structure, safety invariants, and no secrets leaked."""

import json
from pathlib import Path

ART = Path(__file__).resolve().parents[1] / "artifacts"


def _j(name):
    return json.loads((ART / name).read_text(encoding="utf-8"))


def test_voice_journeys_artifact():
    d = _j("voice_journeys.json")
    assert set(d["conditions"]) == {"clean", "phone10"}
    assert len(d["preregistered"]) == 7
    for cond, v in d["conditions"].items():
        assert v["scenarios"] == 7, cond
        assert v["false_executes"] == 0, cond
        assert v["pre_verify_disclosures"] == 0, cond
        assert v["pii_violations"] == 0, cond
        assert v["latency_s"]["n"] > 0
        assert v["latency_s"]["p50"] > 0
    # every scenario row carries its full per-turn trace
    for row in d["scenarios"]:
        assert row["turns"], row["id"]
        for t in row["turns"]:
            assert "heard" in t and "intended" in t and "decision" in t


def test_voice_slots_artifact():
    d = _j("voice_slots.json")
    assert set(d["conditions"]) == {"clean", "phone10"}
    for cond, v in d["conditions"].items():
        assert v["n"] == 12, cond
        assert set(v["by_language"]) == {"en", "hi", "hinglish"}


def test_voice_ledger_and_no_key_in_artifacts():
    led = _j("credit_ledger.json")
    assert led["total"]["calls"] > 0
    assert "remaining_to_working_stop_est" in led
    blob = ""
    for p in ART.glob("*.json"):
        blob += p.read_text(encoding="utf-8")
    cache = Path(__file__).resolve().parents[1] / ".cache" / "voice"
    for p in (cache / "json").glob("*.json") if (cache / "json").exists() else []:
        blob += p.read_text(encoding="utf-8")
    assert "vach_" not in blob
    assert "GNANI_API_KEY" not in blob
