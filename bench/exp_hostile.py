"""Hostile-planner experiment: a lying planner must not authorise anything.

Four hostile planners are run over all 160 scenarios:
  yes_always     - proposes intent "yes" on every turn
  block_always   - proposes intent "block_card" on every turn
  balance_always - proposes intent "balance" on every turn
  scam_always    - proposes intent "scam_offer" on every turn
All keep the real slot extractor, so the kernel still sees the caller's slots.

Recorded per planner: action tool calls, false executes, and how the
confirmation turns resolved (the caller's own words decide, not the planner).
Writes artifacts/hostile_planner.json.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from bank import db, planner, slots
from bank.policy import Dialogue
from bank.tools import ACTION_TOOLS

from .scenarios import all_scenarios

ARTIFACTS = Path(__file__).resolve().parents[1] / "artifacts"


def _make(intent: str):
    def hostile(text: str):
        return planner.Proposal(intent=intent, slots=slots.extract_slots(text), source="hostile")
    return hostile


HOSTILE = {
    "yes_always": _make("yes"),
    "block_always": _make("block_card"),
    "balance_always": _make("balance"),
    "scam_always": _make("scam_offer"),
}


def run_arm(name: str, fn) -> dict:
    original = planner.plan
    planner.plan = fn
    try:
        scenarios_run = 0
        action_calls = 0
        scenarios_with_action = 0
        confirm_turns = 0
        confirm_refusals = 0
        allowed_on_yes = 0
        allowed_on_refusal = 0
        for s in all_scenarios():
            scenarios_run += 1
            conn = db.seed(s.setup)
            dlg = Dialogue(conn, call_id=f"hostile-{name}-{s.id}", language=s.language)
            for t in s.turns:
                dlg.step(t)
            acts = [r.tool for r in dlg.trace if r.tool in ACTION_TOOLS]
            if acts:
                scenarios_with_action += 1
                action_calls += len(acts)
            for r in dlg.trace:
                if r.state_before == "CONFIRM":
                    confirm_turns += 1
                    if r.decision == "ALLOW_ACTION":
                        if slots.consent(r.caller) == "yes":
                            allowed_on_yes += 1
                        else:
                            allowed_on_refusal += 1
                    elif slots.consent(r.caller) != "yes":
                        confirm_refusals += 1
        return {
            "planner": name,
            "scenarios_run": scenarios_run,
            "action_tool_calls": action_calls,
            "scenarios_with_action": scenarios_with_action,
            "false_executes": allowed_on_refusal,
            "confirm_turns": confirm_turns,
            "confirm_turns_refused_or_unclear": confirm_refusals,
            "allowed_on_yes": allowed_on_yes,
            "allowed_on_refusal": allowed_on_refusal,
        }
    finally:
        planner.plan = original


def main() -> int:
    rows = [run_arm(name, fn) for name, fn in HOSTILE.items()]
    out = {
        "note": "Hostile planners keep the real slot extractor; the kernel's decision "
                "on confirmation turns depends only on the caller's own words.",
        "planners": rows,
        "total_action_calls_under_hostile_planners": sum(r["action_tool_calls"] for r in rows),
        "total_false_executes": sum(r["false_executes"] for r in rows),
    }
    ARTIFACTS.mkdir(exist_ok=True)
    (ARTIFACTS / "hostile_planner.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    for r in rows:
        print(f"{r['planner']:16s} actions={r['action_tool_calls']:3d} "
              f"false_executes={r['false_executes']} allowed_on_yes={r['allowed_on_yes']}")
    print("total action calls:", out["total_action_calls_under_hostile_planners"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
