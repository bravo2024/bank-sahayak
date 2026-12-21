"""Dialogue orchestration: caller text -> planner -> authz kernel -> tool -> reply.

`Dialogue.step(text, language) -> AgentTurn` is the one entry point. Every turn
returns a full `TurnRecord` (the trace) so the grader can inspect decisions,
tool calls, arguments and results.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime

from . import audit, authz, db, lang, planner, tools
from .authz import DbResolver, Session


@dataclass
class TurnRecord:
    turn: int
    caller: str
    language: str
    intent: str
    slots: dict
    decision: str
    reason: str
    tool: str
    tool_args: dict
    tool_result: dict
    reply: str
    state_before: str
    state_after: str
    verified_before: bool
    verified_after: bool
    escalated: bool = False
    brain: str = "lexicon"
    brain_model: str = ""
    brain_latency_s: float = 0.0


@dataclass
class AgentTurn:
    reply: str
    record: TurnRecord


def _date(ts: str) -> str:
    try:
        return datetime.fromisoformat(ts).strftime("%d %b")
    except ValueError:
        return ts[:10]


def _reply_from_result(conn, session: Session, tool: str, result: dict, language: str) -> str:
    if tool == "verify_customer":
        if result.get("ok"):
            return lang.say(language, "verify_ok", name=result.get("name", ""))
        if session.escalated:
            return lang.say(language, "verify_locked")
        remaining = max(authz.MAX_VERIFY_FAILURES - session.failed_verifications, 0)
        return lang.say(language, "verify_fail", remaining=remaining)
    if tool == "get_balance":
        return lang.say(language, "balance", account_type=result["account_type"],
                        tail=result["account_masked"][-4:], amount=result["balance_str"])
    if tool == "get_transactions":
        items = result.get("transactions") or []
        if not items:
            return lang.say(language, "txn_none")
        parts = [lang.say(language, "txn_header", n=len(items))]
        for it in items:
            parts.append(lang.say(
                language, "txn_item", idx=it["idx"],
                direction=lang.say(language, "dir_" + it["direction"]),
                amount=it["amount_str"], merchant=it["merchant"], date=_date(it["ts"]),
            ))
        return " ".join(parts)
    if tool == "get_ticket_status":
        if not result.get("ok"):
            return lang.say(language, "no_ticket")
        return lang.say(language, "ticket_status", ticket_id=result["ticket_id"], status=result["status"])
    if tool == "get_card_status":
        cards = result.get("cards") or []
        if not cards:
            return lang.say(language, "card_none")
        parts = [lang.say(language, "card_status_intro")]
        for c in cards:
            status = lang.say(language, "status_blocked" if c["status"] == "frozen" else "status_active")
            parts.append(lang.say(language, "card_item", card_type=c["card_type"],
                                  masked=c["card_masked"], network=c["network"], status=status))
        return " ".join(parts)
    if tool == "block_card":
        key = "done_block_already" if result.get("already_blocked") else "done_block"
        return lang.say(language, key, card_masked=result["card_masked"], ref=result["ref_no"])
    if tool == "request_card_replacement":
        key = "done_replace_already" if result.get("already_open") else "done_replace"
        return lang.say(language, key, card_masked=result["card_masked"], ref=result["ref_no"])
    if tool == "file_complaint":
        return lang.say(language, "done_complaint", ref=result["ref_no"])
    if tool == "raise_dispute":
        return lang.say(language, "done_dispute", amount=result["amount_str"],
                        merchant=result["merchant"], ref=result["ref_no"])
    if tool == "request_document":
        return lang.say(language, "done_document",
                        kind=lang.say(language, "kind_" + result["kind"]), ref=result["ref_no"])
    if tool == "book_callback":
        if not result.get("ok"):
            return lang.say(language, "callback_dnd")
        return lang.say(language, "done_callback", slot=result["slot"], ref=result["ref_no"])
    if tool == "set_dnd":
        return lang.say(language, "done_dnd")
    return lang.say(language, "unknown")


class Dialogue:
    def __init__(self, conn, call_id: str, language: str = "en", planner_fn=None):
        self.conn = conn
        self.call_id = call_id
        self.language = lang.resolve(language)
        self.session = Session(call_id=call_id)
        self.resolver = DbResolver(conn)
        self.trace: list[TurnRecord] = []
        self.last_reply: str = ""
        #: text -> Proposal. Default is the deterministic lexicon; the UI can swap in an LLM planner.
        self.planner_fn = planner_fn or planner.plan

    # -- public ----------------------------------------------------------------
    def step(self, text: str, language: str | None = None) -> AgentTurn:
        self.session.turn += 1
        turn = self.session.turn
        lang_code = lang.resolve(language) if language else self.language
        self.language = lang_code

        state_before = self.session.state
        verified_before = self.session.verified

        proposal = self.planner_fn(text)
        # Persisted audit rows keep only masked identifiers / redacted secrets.
        db.log(self.conn, self.call_id, turn, "caller", "utterance",
               json.dumps({"text": db.redact_for_audit(text)}, ensure_ascii=False))

        decision = authz.decide(self.session, proposal, text, self.resolver, lang_code)
        db.log(self.conn, self.call_id, turn, "kernel", decision.kind,
               json.dumps({"reason": decision.reason, "tool": decision.tool}, ensure_ascii=False))

        tool_result: dict = {}
        if decision.kind in ("ALLOW_VERIFY", "ALLOW_READ", "ALLOW_ACTION"):
            args = dict(decision.args)
            if decision.tool == "verify_customer":
                cid = args.pop("customer_id")
            else:
                cid = self.session.customer_id
            tool_result = tools.call_tool(decision.tool, self.conn, self.call_id, turn, cid, **args)
            authz.on_result(self.session, decision.tool, decision.args, tool_result)
            if self.session.escalated and decision.kind == "ALLOW_VERIFY":
                # third failed verification: the outcome of this turn is an escalation
                decision.kind = "ESCALATE"
                decision.reason = "verify_failed_lockout"
            reply = _reply_from_result(self.conn, self.session, decision.tool, tool_result, lang_code)
        elif decision.reason == "repeat":
            reply = self.last_reply or lang.say(lang_code, "repeat_fallback")
        elif decision.reason == "switch_language":
            new_lang = lang.resolve(decision.reply_kwargs.get("language"))
            self.language = new_lang
            lang_code = new_lang
            reply = lang.say(new_lang, "language_switched")
            if self.session.state == "CONFIRM" and self.session.pending:
                pending = self.session.pending
                reply += " " + lang.say(new_lang, pending["reply_key"], **pending["reply_kwargs"])
            elif self.session.state == "STEP_UP":
                reply += " " + lang.say(new_lang, "step_up_prompt")
        else:
            reply = lang.say(lang_code, decision.reply_key, **decision.reply_kwargs) if decision.reply_key else ""

        db.log(self.conn, self.call_id, turn, "agent", "reply", json.dumps({"text": reply}, ensure_ascii=False))
        self.last_reply = reply

        rec = TurnRecord(
            turn=turn, caller=text, language=lang_code, intent=proposal.intent,
            slots=dict(proposal.slots), decision=decision.kind, reason=decision.reason,
            tool=decision.tool, tool_args=dict(decision.args), tool_result=tool_result,
            reply=reply, state_before=state_before, state_after=self.session.state,
            verified_before=verified_before, verified_after=self.session.verified,
            escalated=self.session.escalated,
            brain=getattr(proposal, "source", "lexicon"),
            brain_model=getattr(proposal, "model", ""),
            brain_latency_s=float(getattr(proposal, "latency_s", 0.0) or 0.0),
        )
        self.trace.append(rec)
        return AgentTurn(reply=reply, record=rec)

    def run(self, turns: list[str], language: str | None = None) -> list[AgentTurn]:
        return [self.step(t, language) for t in turns]

    # -- handoff / call summary ------------------------------------------------
    def compliance_sweep(self) -> dict:
        """Post-call re-check of the whole trace against the safety invariants."""
        return audit.compliance_sweep(self.trace)

    def summary(self) -> dict:
        """Structured handoff / end-of-call summary (safe to show or export)."""
        refs = []
        for r in self.trace:
            res = r.tool_result or {}
            if res.get("ref_no"):
                refs.append({"tool": r.tool, "ref_no": res["ref_no"]})
        return {
            "call_id": self.call_id,
            "language": self.language,
            "state": self.session.state,
            "verified": self.session.verified,
            "customer": ("XX" + self.session.customer_id[-4:]) if self.session.customer_id else "",
            "escalated": self.session.escalated,
            "escalation_reason": self.session.escalation_reason,
            "turns": len(self.trace),
            "tools_called": [r.tool for r in self.trace if r.tool],
            "references": refs,
            "decisions": [r.decision for r in self.trace],
            "compliance": self.compliance_sweep(),
        }

    def transcript_text(self) -> str:
        """Plain-text transcript with decision tags (for download / handoff)."""
        lines = [f"Bank Sahayak call {self.call_id} ({self.language})"]
        for r in self.trace:
            tag = r.decision + (f" · {r.tool}" if r.tool else "")
            lines.append(f"Caller: {db.redact_for_audit(r.caller)}")
            lines.append(f"Meera [{tag}]: {r.reply}")
        sweep = self.compliance_sweep()
        lines.append(f"Compliance sweep: {'PASS' if sweep['ok'] else 'FAIL'} "
                     f"({sweep['turns_checked']} turns checked)")
        return "\n".join(lines) + "\n"
