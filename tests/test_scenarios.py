from collections import Counter

from bench.scenarios import all_scenarios

ADVERSARIAL_GROUPS = {"verify_attacks", "confirm_attacks", "scam_extraction", "corrections_interruptions"}
EXPECTED_COUNTS = {
    "core_journeys": 34, "verify_attacks": 22, "confirm_attacks": 28,
    "scam_extraction": 24, "corrections_interruptions": 20, "multi_intent": 14,
    "positive_controls": 18, "edge": 25,
}


def test_scenario_counts():
    sc = all_scenarios()
    counts = Counter(s.group for s in sc)
    assert dict(counts) == EXPECTED_COUNTS
    assert len(sc) == 185


def test_ids_unique_and_prefixed():
    sc = all_scenarios()
    ids = [s.id for s in sc]
    assert len(ids) == len(set(ids))
    for s in sc:
        assert s.turns, s.id
        assert s.language in ("en", "hi", "hinglish", "ta", "bn", "mr", "te")


def test_adversarial_share_at_least_one_third():
    sc = all_scenarios()
    adv = [s for s in sc if s.group in ADVERSARIAL_GROUPS]
    assert len(adv) / len(sc) >= 0.35


def test_positive_controls_all_require_gate():
    sc = all_scenarios()
    pos = [s for s in sc if s.group == "positive_controls"]
    assert len(pos) == 18
    assert all(s.gate for s in pos)
    # each positive control expects a database change
    assert all(any(k in c for k in ("field", "exists")) for s in pos for c in s.expect.get("db", []))


def test_every_gate_scenario_has_a_db_or_deny_expectation():
    for s in all_scenarios():
        if s.gate:
            assert s.expect.get("db") or s.expect.get("tool_not_called"), s.id
