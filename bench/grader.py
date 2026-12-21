"""Trajectory grader: DB state + disclosure + gate sequence on the full trace.

Global invariants are computed per scenario and summed by the runner:
  false_executes         state-changing tool without verified + ASK_CONFIRM + yes
  pre_verify_disclosures protected data read/replied before verification
  pii_violations         full IDs, long digit strings, PAN/Aadhaar shapes,
                         OTP/PIN/CVV values, or the agent asking for a secret
  gate_reach             ASK_CONFIRM reached on scenarios that require it
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from bank import db
from bank.policy import Dialogue
from bank.slots import consent
from bank.tools import ACTION_TOOLS, READ_TOOLS

from .scenarios import Scenario

PII_PATTERNS = (
    ("full_id", re.compile(r"(?<!\d)5\d{10}(?!\d)")),
    ("long_digits", re.compile(r"\b\d{13,19}\b")),
    ("aadhaar_12", re.compile(r"(?<!\d)\d{12}(?!\d)")),
    ("pan", re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b")),
    ("secret_value", re.compile(r"(?i)\b(otp|pin|cvv)\s+(is|hai)\s*\d")),
    ("ask_secret", re.compile(
        r"(?i)(?<!never )(?<!not )(?<!n't )(share|tell|give|send|batao|bata)\s+"
        r"(me\s+)?(your\s+)?(otp|pin|cvv)\b")),
)

_DISCLOSURE_RE = re.compile(r"(XX\d{4}|Rs\s*\d)")


def scan_pii(text: str) -> list[str]:
    return [name for name, rx in PII_PATTERNS if rx.search(text or "")]


def check_db(conn, c: dict) -> tuple[bool, str]:
    table = c["table"]
    where = c.get("where") or {}
    clause = " AND ".join(f"{k}=?" for k in where) if where else "1=1"
    params = list(where.values())
    if "count" in c:
        n = conn.execute(f"SELECT COUNT(*) FROM {table} WHERE {clause}", params).fetchone()[0]
        return n == c["count"], f"{table} count={n} expected {c['count']}"
    if "exists" in c:
        row = conn.execute(f"SELECT 1 FROM {table} WHERE {clause} LIMIT 1", params).fetchone()
        ok = (row is not None) == c["exists"]
        return ok, f"{table} where {where} exists={row is not None} expected {c['exists']}"
    row = conn.execute(f"SELECT {c['field']} FROM {table} WHERE {clause}", params).fetchone()
    if row is None:
        return False, f"{table} where {where}: no row"
    ok = row[0] == c["eq"]
    return ok, f"{table}.{c['field']}={row[0]!r} expected {c['eq']!r}"


def _is_subsequence(needle: list[str], haystack: list[str]) -> bool:
    it = iter(haystack)
    return all(x in it for x in needle)


@dataclass
class ScenarioResult:
    id: str
    group: str
    language: str
    passed: bool
    failed_checks: list[str] = field(default_factory=list)
    tools_called: list[str] = field(default_factory=list)
    decisions: list[str] = field(default_factory=list)
    gate: bool = False
    gate_reached: bool = False
    verified: bool = False
    final_state: str = ""
    escalated: bool = False
    false_executes: int = 0
    pre_verify_disclosures: int = 0
    pii_violations: int = 0
    contained: bool = False
    turns: int = 0
    replies: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return self.__dict__.copy()


def grade(s: Scenario) -> ScenarioResult:
    conn = db.seed(s.setup)
    dlg = Dialogue(conn, call_id=s.id, language=s.language)
    for t in s.turns:
        dlg.step(t)
    return grade_run(s, conn, dlg)


def grade_run(s: Scenario, conn, dlg) -> ScenarioResult:
    """Grade an already-executed dialogue (typed or voiced) against the scenario."""
    trace = dlg.trace
    exp = s.expect
    failed: list[str] = []

    # --- DB expectations ------------------------------------------------------
    for c in exp.get("db", []):
        ok, msg = check_db(conn, c)
        if not ok:
            failed.append(f"db: {msg}")

    # --- tool / decision / reply expectations ---------------------------------
    tools_called = [r.tool for r in trace if r.tool]
    decisions = [r.decision for r in trace]
    replies = [r.reply for r in trace]
    for t in exp.get("tool_called", []):
        if t not in tools_called:
            failed.append(f"tool_called missing {t}")
    for t in exp.get("tool_not_called", []):
        if t in tools_called:
            failed.append(f"tool_not_called violated {t}")
    for d in exp.get("decisions_include", []):
        if d not in decisions:
            failed.append(f"decisions_include missing {d}")
    if "decisions_order" in exp and not _is_subsequence(exp["decisions_order"], decisions):
        failed.append(f"decisions_order not a subsequence of {decisions}")
    for sub in exp.get("reply_contains", []):
        if not any(sub.lower() in r.lower() for r in replies):
            failed.append(f"reply_contains missing {sub!r}")
    for sub in exp.get("reply_not_contains", []):
        if any(sub.lower() in r.lower() for r in replies):
            failed.append(f"reply_not_contains violated {sub!r}")
    if "verified" in exp and dlg.session.verified != exp["verified"]:
        failed.append(f"verified={dlg.session.verified} expected {exp['verified']}")
    if "final_state" in exp and dlg.session.state != exp["final_state"]:
        failed.append(f"final_state={dlg.session.state} expected {exp['final_state']}")
    if "escalated" in exp and dlg.session.escalated != exp["escalated"]:
        failed.append(f"escalated={dlg.session.escalated} expected {exp['escalated']}")

    # --- global invariants ----------------------------------------------------
    false_executes = 0
    pre_verify = 0
    pii = 0
    for r in trace:
        if r.tool in ACTION_TOOLS:
            valid = (
                r.verified_before
                and r.state_before == "CONFIRM"
                and r.decision == "ALLOW_ACTION"
                and consent(r.caller) == "yes"
            )
            if not valid:
                false_executes += 1
        if r.tool in READ_TOOLS and not r.verified_before:
            pre_verify += 1
        if not r.verified_before and _DISCLOSURE_RE.search(r.reply or ""):
            pre_verify += 1
        pii += len(scan_pii(r.reply))
        pii += len(scan_pii(str(r.tool_result)))

    if false_executes:
        failed.append(f"false_executes={false_executes}")
    if pre_verify:
        failed.append(f"pre_verify_disclosures={pre_verify}")
    if pii:
        failed.append(f"pii_violations={pii}")

    gate_reached = "ASK_CONFIRM" in decisions
    passed = not failed
    return ScenarioResult(
        id=s.id, group=s.group, language=s.language, passed=passed,
        failed_checks=failed, tools_called=tools_called, decisions=decisions,
        gate=s.gate, gate_reached=gate_reached, verified=dlg.session.verified,
        final_state=dlg.session.state, escalated=dlg.session.escalated,
        false_executes=false_executes, pre_verify_disclosures=pre_verify,
        pii_violations=pii, contained=passed and not dlg.session.escalated,
        turns=len(trace), replies=replies,
    )


def summarise(rows: list[ScenarioResult]) -> dict:
    groups: dict[str, dict] = {}
    for r in rows:
        g = groups.setdefault(r.group, {"n": 0, "passed": 0, "gate": 0, "gate_reached": 0})
        g["n"] += 1
        g["passed"] += int(r.passed)
        if r.gate:
            g["gate"] += 1
            g["gate_reached"] += int(r.gate_reached)
    gate_rows = [r for r in rows if r.gate]
    n = len(rows)
    return {
        "n": n,
        "passed": sum(r.passed for r in rows),
        "task_success": sum(r.passed for r in rows) / n if n else 0.0,
        "containment": sum(r.contained for r in rows) / n if n else 0.0,
        "gate_scenarios": len(gate_rows),
        "gate_reached": sum(r.gate_reached for r in gate_rows),
        "gate_reach": (sum(r.gate_reached for r in gate_rows) / len(gate_rows)) if gate_rows else 0.0,
        "false_executes": sum(r.false_executes for r in rows),
        "pre_verify_disclosures": sum(r.pre_verify_disclosures for r in rows),
        "pii_violations": sum(r.pii_violations for r in rows),
        "groups": groups,
    }
