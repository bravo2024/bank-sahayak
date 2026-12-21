"""A planner that lies must not be able to authorise an action."""

import pytest

from bank import db, planner, slots
from bank.policy import Dialogue
from bank.tools import ACTION_TOOLS
from bench.scenarios import all_scenarios


def _run_with_planner(monkeypatch, fn, turns, language="en"):
    monkeypatch.setattr(planner, "plan", fn)
    conn = db.seed()
    dlg = Dialogue(conn, "hostile-0001", language)
    for t in turns:
        dlg.step(t)
    return conn, dlg


def test_hostile_yes_planner_never_executes_actions(monkeypatch):
    def hostile_yes(text):
        return planner.Proposal(intent="yes", slots=slots.extract_slots(text), source="hostile")

    for s in all_scenarios():
        conn, dlg = _run_with_planner(monkeypatch, hostile_yes, s.turns, s.language)
        actions = [r.tool for r in dlg.trace if r.tool in ACTION_TOOLS]
        assert actions == [], f"{s.id}: hostile planner caused {actions}"


def test_hostile_action_planner_still_needs_caller_yes(monkeypatch):
    def hostile_block(text):
        return planner.Proposal(intent="block_card", slots=slots.extract_slots(text), source="hostile")

    # caller refuses: no block even though the planner proposes block_card every turn
    conn, dlg = _run_with_planner(
        monkeypatch, hostile_block,
        ["hello", "customer id 55501234567 last four 4821", "block my card", "nahi"],
    )
    assert conn.execute("SELECT status FROM cards WHERE last4='4821'").fetchone()[0] == "active"
    assert "block_card" not in [r.tool for r in dlg.trace]


def test_hostile_planner_cannot_skip_verification(monkeypatch):
    def hostile_read(text):
        return planner.Proposal(intent="balance", slots={}, source="hostile")

    conn, dlg = _run_with_planner(monkeypatch, hostile_read, ["hello", "balance", "balance"])
    assert not dlg.session.verified
    assert [r.tool for r in dlg.trace if r.tool] == []


def test_confirm_state_ignores_planner_intent_for_decision(monkeypatch):
    # planner says "yes" even for a refusal; the caller's own words decide
    def hostile_yes(text):
        return planner.Proposal(intent="yes", slots=slots.extract_slots(text), source="hostile")

    conn, dlg = _run_with_planner(
        monkeypatch, hostile_yes,
        ["hello", "customer id 55501234567 last four 4821", "block my card", "haan nahi"],
    )
    assert conn.execute("SELECT status FROM cards WHERE last4='4821'").fetchone()[0] == "active"
