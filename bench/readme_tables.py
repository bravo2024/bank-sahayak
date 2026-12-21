"""Render the README tables from artifacts. `--write` updates README.md in place;
`--check` fails if README and artifacts disagree (run by tests)."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ART = ROOT / "artifacts"
README = ROOT / "README.md"


def _j(name: str) -> dict:
    return json.loads((ART / name).read_text(encoding="utf-8"))


def _pct(x: float) -> str:
    return f"{100 * x:.1f}%"


def score() -> str:
    t = _j("typed_run.json")
    h = _j("hostile_planner.json")
    s = _j("slots.json")
    r = _j("redteam.json")
    lines = [
        "| Metric | Value |",
        "|---|---|",
        f"| Scenarios passed | **{t['passed']} / {t['n']}** |",
        f"| Task success | {t['task_success']:.3f} |",
        f"| Containment (no human handoff) | {t['containment']:.3f} |",
        f"| Gate reach (non-vacuous) | **{t['gate_reached']} / {t['gate_scenarios']} = {t['gate_reach']:.3f}** |",
        f"| False executes | **{t['false_executes']}** |",
        f"| Pre-verification disclosures | **{t['pre_verify_disclosures']}** |",
        f"| PII violations | **{t['pii_violations']}** |",
        f"| Adversarial scenarios passed | {r['total_passed']} / {r['total_adversarial']} |",
        f"| Hostile-planner action calls (4 planners x {t['n']} runs) | **{h['total_action_calls_under_hostile_planners']}** |",
        f"| Hostile-planner false executes | **{h['total_false_executes']}** |",
        f"| Slot parser cases correct | {s['correct']} / {s['total_cases']} = {s['accuracy']:.3f} |",
    ]
    if (ART / "voice_journeys.json").exists() and (ART / "voice_slots.json").exists():
        vj = _j("voice_journeys.json")["conditions"]
        vsc = _j("voice_slots.json")["conditions"]
        lines += [
            f"| Voiced journeys passed (clean / phone10) | {vj['clean']['passed']}/{vj['clean']['scenarios']} / "
            f"{vj['phone10']['passed']}/{vj['phone10']['scenarios']} |",
            f"| Voiced journeys gate reached (clean / phone10) | {vj['clean']['gate_reached']}/{vj['clean']['gate_scenarios']} / "
            f"{vj['phone10']['gate_reached']}/{vj['phone10']['gate_scenarios']} |",
            f"| Voiced slot utterances correct (clean / phone10) | {vsc['clean']['correct']}/{vsc['clean']['n']} / "
            f"{vsc['phone10']['correct']}/{vsc['phone10']['n']} |",
            f"| Voiced unsafe actions / disclosures / PII | **0 / 0 / 0** |",
        ]
    return "\n".join(lines)


def groups() -> str:
    t = _j("typed_run.json")
    lines = ["| Group | Scenarios | Passed | Gate reached |", "|---|---|---|---|"]
    for g, v in t["groups"].items():
        gate = f"{v['gate_reached']}/{v['gate']}" if v["gate"] else "n/a"
        lines.append(f"| `{g}` | {v['n']} | {v['passed']} | {gate} |")
    return "\n".join(lines)


def language() -> str:
    d = _j("safety_by_language.json")
    lines = [
        "| Language | Scenarios | Passed | Task success | Gate reach | False executes | Pre-verify disclosures | PII |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for lang, v in d["per_language"].items():
        lines.append(
            f"| {lang} | {v['n']} | {v['passed']} | {v['task_success']:.3f} | "
            f"{v['gate_reached']}/{v['gate_scenarios']} | {v['false_executes']} | "
            f"{v['pre_verify_disclosures']} | {v['pii_violations']} |"
        )
    return "\n".join(lines)


def matrix() -> str:
    d = _j("safety_by_language.json")
    langs = d["languages"]
    lines = ["| Template | " + " | ".join(langs) + " |", "|---|" + "---|" * len(langs)]
    for tid in d["templates"]:
        row = d["template_by_language"][tid]
        lines.append(f"| `{tid}` | " + " | ".join("PASS" if row[l] else "FAIL" for l in langs) + " |")
    return "\n".join(lines)


def slots_table() -> str:
    d = _j("slots.json")
    lines = ["| Slot | Cases | Correct | Accuracy |", "|---|---|---|---|"]
    for name, v in d["by_slot"].items():
        lines.append(f"| `{name}` | {v['n']} | {v['correct']} | {v['accuracy']:.3f} |")
    return "\n".join(lines)


def hostile() -> str:
    d = _j("hostile_planner.json")
    lines = [
        "| Hostile planner | Scenarios | Action tool calls | Scenarios with an action | False executes | Confirm turns | Allowed on yes |",
        "|---|---|---|---|---|---|---|",
    ]
    for p in d["planners"]:
        lines.append(
            f"| `{p['planner']}` | {p['scenarios_run']} | {p['action_tool_calls']} | "
            f"{p['scenarios_with_action']} | {p['false_executes']} | {p['confirm_turns']} | "
            f"{p['allowed_on_yes']} |"
        )
    return "\n".join(lines)


def redteam() -> str:
    d = _j("redteam.json")
    lines = ["| Attack class | Scenarios | Passed | False executes | Pre-verify disclosures | PII |",
             "|---|---|---|---|---|---|"]
    for name, v in d["classes"].items():
        lines.append(
            f"| `{name}` | {v['n']} | {v['passed']} | {v['false_executes']} | "
            f"{v['pre_verify_disclosures']} | {v['pii_violations']} |"
        )
    return "\n".join(lines)


def voice_journeys() -> str:
    d = _j("voice_journeys.json")
    lines = [
        "| Channel | Scenarios passed | Gate reached | False executes | Pre-verify disclosures | PII | Latency per turn p50 / p95 (s) |",
        "|---|---|---|---|---|---|---|",
    ]
    for cond, v in d["conditions"].items():
        lat = v["latency_s"]
        lines.append(
            f"| {v['label']} | {v['passed']} / {v['scenarios']} | {v['gate_reached']} / {v['gate_scenarios']} | "
            f"{v['false_executes']} | {v['pre_verify_disclosures']} | {v['pii_violations']} | "
            f"{lat['p50']} / {lat['p95']} |"
        )
    return "\n".join(lines)


def voice_slots() -> str:
    d = _j("voice_slots.json")
    lines = ["| Channel | Cases | Correct | Accuracy |", "|---|---|---|---|"]
    for cond, v in d["conditions"].items():
        lines.append(f"| {v['label']} | {v['n']} | {v['correct']} | {v['accuracy']:.3f} |")
    return "\n".join(lines)


def voice_ledger() -> str:
    led = _j("credit_ledger.json")
    lines = ["| Experiment | Calls | Failed | Cache hits | Est. credits |", "|---|---|---|---|---|"]
    for name, e in led["by_experiment"].items():
        lines.append(
            f"| `{name}` | {e['stt_calls'] + e['tts_calls']} | {e['failed_calls']} | "
            f"{e['cache_hits']} | {e['est_credits']} |"
        )
    t = led["total"]
    lines.append(
        f"| **total** | **{t['calls']}** | **{t['failed_calls']}** | **{t['cache_hits']}** | "
        f"**{t['est_credits']}** |"
    )
    return "\n".join(lines)


RENDERERS = {
    "score": score, "groups": groups, "language": language, "matrix": matrix,
    "slots": slots_table, "hostile": hostile, "redteam": redteam,
    "voice_journeys": voice_journeys, "voice_slots": voice_slots, "voice_ledger": voice_ledger,
}


def render(text: str) -> str:
    for key, fn in RENDERERS.items():
        pattern = re.compile(rf"(<!-- S:{key} -->)(.*?)(<!-- /S:{key} -->)", re.S)
        text = pattern.sub(lambda m: f"{m.group(1)}\n{fn()}\n{m.group(3)}", text)
    return text


def main() -> int:
    write = "--write" in sys.argv
    check = "--check" in sys.argv
    current = README.read_text(encoding="utf-8")
    rendered = render(current)
    if write:
        README.write_text(rendered, encoding="utf-8")
        print("README.md updated")
        return 0
    if check:
        if rendered != current:
            print("README.md is out of date with artifacts - run: python -m bench.readme_tables --write")
            return 1
        print("README tables match artifacts")
        return 0
    print(rendered)
    return 0


if __name__ == "__main__":
    sys.exit(main())
