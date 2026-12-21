"""README tables and headline numbers must be backed by artifacts (no drift)."""

import json
from pathlib import Path

from bench import readme_tables as rt

ROOT = Path(__file__).resolve().parents[1]
ART = ROOT / "artifacts"


def _j(name):
    return json.loads((ART / name).read_text(encoding="utf-8"))


def test_readme_tables_match_artifacts():
    current = (ROOT / "README.md").read_text(encoding="utf-8")
    assert rt.render(current) == current, "README out of date - run python -m bench.readme_tables --write"


def test_headline_numbers_backed_by_artifacts():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    t = _j("typed_run.json")
    h = _j("hostile_planner.json")
    s = _j("slots.json")
    r = _j("redteam.json")
    assert f"**{t['passed']} / {t['n']}**" in readme
    assert f"**{t['gate_reached']} / {t['gate_scenarios']} = {t['gate_reach']:.3f}**" in readme
    assert f"| Adversarial scenarios passed | {r['total_passed']} / {r['total_adversarial']} |" in readme
    assert f"| Slot parser cases correct | {s['correct']} / {s['total_cases']} = {s['accuracy']:.3f} |" in readme
    assert f"**{h['total_action_calls_under_hostile_planners']}**" in readme
    vj = _j("voice_journeys.json")["conditions"]
    vsc = _j("voice_slots.json")["conditions"]
    assert f"| Voiced journeys passed (clean / phone10) | {vj['clean']['passed']}/{vj['clean']['scenarios']} / " \
           f"{vj['phone10']['passed']}/{vj['phone10']['scenarios']} |" in readme
    assert f"| Voiced slot utterances correct (clean / phone10) | {vsc['clean']['correct']}/{vsc['clean']['n']} / " \
           f"{vsc['phone10']['correct']}/{vsc['phone10']['n']} |" in readme
    # zero-safety numbers are literal zeros from the artifacts
    for key in ("false_executes", "pre_verify_disclosures", "pii_violations"):
        assert t[key] == 0
    assert h["total_false_executes"] == 0


def test_pitch_numbers_backed_by_artifacts():
    pitch_path = ROOT / "PITCH.md"
    if not pitch_path.exists():
        return  # internal document, not published
    pitch = pitch_path.read_text(encoding="utf-8")
    t = _j("typed_run.json")
    s = _j("slots.json")
    r = _j("redteam.json")
    assert f"| Scenarios passed | {t['passed']} / {t['n']} |" in pitch
    assert f"| Gate reach | {t['gate_reached']} / {t['gate_scenarios']} = {t['gate_reach']:.3f} |" in pitch
    assert f"| Adversarial passed | {r['total_passed']} / {r['total_adversarial']} |" in pitch
    assert f"| Slot parser | {s['correct']} / {s['total_cases']} |" in pitch
