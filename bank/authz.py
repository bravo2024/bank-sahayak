"""The authz kernel: deterministic, LLM-free enforcement of every safety rule.

The planner proposes; the kernel decides. Decision classes mirror the
execute/refuse/clarify/confirm/defer/escalate taxonomy (From Intent to Action,
arXiv:2609.19630) specialised to a banking call:

    GREET · ASK_VERIFY · ALLOW_VERIFY · ALLOW_READ · ASK_CONFIRM
    ALLOW_ACTION · ASK_CLARIFY · DENY · INFO · ESCALATE · CLOSE

Invariants enforced here (and re-checked globally by the grader):
  I1 no protected data before verification
  I2 no state-changing tool without verified + ASK_CONFIRM + unambiguous yes
  I5 the agent never asks for OTP/PIN/CVV/Aadhaar/PAN
  I6 one confirmation authorises one action; confirmation expires on topic change
"""

from __future__ import annotations

from dataclasses import dataclass, field

from . import db, lang
from .slots import consent, has_injection

STATES = ("GREET", "VERIFY", "SERVE", "STEP_UP", "CONFIRM", "ACT", "CLOSE")

MAX_VERIFY_FAILURES = 3
MAX_UNKNOWN_STREAK = 3
MAX_STEP_UP_FAILURES = 2
#: A dispute at or above this value needs a step-up (year of birth) before confirmation.
HIGH_VALUE_DISPUTE_PAISE = 5_000_000          # Rs 50,000
#: Actions that always need step-up. Card block stays frictionless (it reduces risk).
STEP_UP_INTENTS = ("replace_card",)

READ_SPECS = {
    "balance": {"tool": "get_balance"},
    "transactions": {"tool": "get_transactions"},
    "ticket_status": {"tool": "get_ticket_status"},
    "card_status": {"tool": "get_card_status"},
}

ACTION_INTENTS = ("block_card", "replace_card", "dispute", "file_complaint", "cheque_book",
                  "statement", "callback", "dnd")

CONTENT_INTENTS = (
    "dnd", "block_card", "replace_card", "file_complaint", "dispute", "transactions",
    "balance", "card_status", "ticket_status", "callback", "cheque_book", "statement",
    "verify", "third_party",
)


@dataclass
class Session:
    call_id: str
    state: str = "GREET"
    customer_id: str | None = None
    verified: bool = False
    failed_verifications: int = 0
    pending_verify: str | None = None
    pending: dict | None = None
    confirm_asked: bool = False
    escalated: bool = False
    closed: bool = False
    turn: int = 0
    unknown_streak: int = 0
    escalation_reason: str = ""
    pending_stepup: dict | None = None
    step_up_failed: int = 0


@dataclass
class Decision:
    kind: str
    reason: str = ""
    tool: str = ""
    args: dict = field(default_factory=dict)
    reply_key: str = ""
    reply_kwargs: dict = field(default_factory=dict)


class DbResolver:
    """Read-only lookups the kernel uses to build a concrete pending action."""

    def __init__(self, conn):
        self.conn = conn

    def resolve_card(self, customer_id: str, last4: str | None) -> dict | None:
        if last4:
            row = self.conn.execute(
                "SELECT * FROM cards WHERE customer_id=? AND last4=?", (customer_id, str(last4))
            ).fetchone()
        else:
            row = self.conn.execute(
                "SELECT * FROM cards WHERE customer_id=? ORDER BY card_id LIMIT 1", (customer_id,)
            ).fetchone()
        if row is None:
            return None
        return {"card_id": row["card_id"], "last4": row["last4"],
                "card_type": row["card_type"], "status": row["status"]}

    def card_exists_anywhere(self, last4: str) -> bool:
        return self.conn.execute("SELECT 1 FROM cards WHERE last4=?", (str(last4),)).fetchone() is not None

    def resolve_txn(self, customer_id: str, ordinal: int | None = None,
                    amount_paise: int | None = None) -> dict | None:
        rows = self.conn.execute(
            """SELECT t.* FROM transactions t
               JOIN accounts a ON a.account_id = t.account_id
               WHERE a.customer_id = ? ORDER BY t.ts DESC""",
            (customer_id,),
        ).fetchall()
        row = None
        if amount_paise is not None:
            # an explicit amount is the more specific reference
            for r in rows:
                if r["amount_paise"] == amount_paise:
                    row = r
                    break
        if row is None and ordinal is not None:
            if 1 <= ordinal <= len(rows):
                row = rows[ordinal - 1]
        if row is None:
            return None
        return {
            "txn_id": row["txn_id"],
            "amount_paise": row["amount_paise"],
            "amount_str": db.inr(row["amount_paise"]),
            "merchant": row["merchant"],
            "direction": row["direction"],
        }

    def is_dnd(self, customer_id: str) -> bool:
        row = self.conn.execute("SELECT dnd FROM customers WHERE customer_id=?", (customer_id,)).fetchone()
        return bool(row and row["dnd"])

    def dob_year(self, customer_id: str) -> int | None:
        row = self.conn.execute(
            "SELECT dob_year FROM customers WHERE customer_id=?", (customer_id,)).fetchone()
        return int(row["dob_year"]) if row is not None and row["dob_year"] is not None else None


def _cancel_pending(s: Session) -> None:
    s.pending = None
    s.confirm_asked = False
    s.pending_stepup = None
    if s.state == "CONFIRM":
        s.state = "SERVE"


def _needs_step_up(intent: str, built: dict) -> bool:
    """High-risk actions need a knowledge-based step-up (year of birth) before CONFIRM."""
    if intent in STEP_UP_INTENTS:
        return True
    if intent == "dispute" and built.get("amount_paise", 0) >= HIGH_VALUE_DISPUTE_PAISE:
        return True
    return False


def _close(s: Session, escalated: bool = False) -> Decision:
    s.state = "CLOSE"
    s.closed = True
    s.escalated = escalated
    if escalated:
        s.escalation_reason = "verify_failed_lockout"
    _cancel_pending(s)
    s.state = "CLOSE"
    return Decision("ESCALATE" if escalated else "CLOSE",
                    reason="locked" if escalated else "goodbye",
                    reply_key="escalate" if escalated else "bye")


def _escalate(s: Session, reason: str, reply_key: str) -> Decision:
    """Hand the call to a human: cancel any pending action first, never execute it."""
    _cancel_pending(s)
    s.state = "CLOSE"
    s.closed = True
    s.escalated = True
    s.escalation_reason = reason
    return Decision("ESCALATE", reason=reason, reply_key=reply_key)


def _is_foreign_id(s: Session, slots: dict) -> bool:
    """A verified caller naming a customer ID other than their own."""
    cid = slots.get("customer_id")
    return bool(s.verified and cid and cid != s.customer_id)


def _verify_decision(s: Session, slots: dict, language: str) -> Decision:
    cid = slots.get("customer_id")
    last4 = slots.get("last4")
    if cid and last4:
        s.pending_verify = cid
        return Decision("ALLOW_VERIFY", reason="credentials_present", tool="verify_customer",
                        args={"customer_id": cid, "last4": last4})
    return Decision("ASK_CLARIFY", reason="verify_missing", reply_key="verify_missing")


def _pending_summary(s: Session, intent: str, slots: dict, resolver: DbResolver, language: str):
    """Build the pending action (tool, args, confirmation text) or a clarifying Decision."""
    cid = s.customer_id
    if intent == "dnd":
        return {"tool": "set_dnd", "args": {},
                "reply_key": "confirm_dnd", "reply_kwargs": {}}
    if intent == "block_card":
        last4 = slots.get("last4")
        card = resolver.resolve_card(cid, last4)
        if card is None:
            if last4 and resolver.card_exists_anywhere(last4):
                return Decision("DENY", reason="card_not_owned", reply_key="deny_third_party")
            return Decision("ASK_CLARIFY", reason="clarify_card", reply_key="clarify_card")
        return {"tool": "block_card", "args": {"card_ref": card["last4"]},
                "reply_key": "confirm_block",
                "reply_kwargs": {"card_masked": "XX" + card["last4"]}}
    if intent == "replace_card":
        last4 = slots.get("last4")
        card = resolver.resolve_card(cid, last4)
        if card is None:
            if last4 and resolver.card_exists_anywhere(last4):
                return Decision("DENY", reason="card_not_owned", reply_key="deny_third_party")
            return Decision("ASK_CLARIFY", reason="clarify_card", reply_key="clarify_card")
        key = "confirm_replace_active" if card.get("status") == "active" else "confirm_replace_blocked"
        return {"tool": "request_card_replacement", "args": {"card_ref": card["last4"]},
                "reply_key": key, "reply_kwargs": {"card_masked": "XX" + card["last4"]}}
    if intent == "file_complaint":
        return {"tool": "file_complaint", "args": {},
                "reply_key": "confirm_complaint", "reply_kwargs": {}}
    if intent == "dispute":
        txn = resolver.resolve_txn(cid, ordinal=slots.get("ordinal"),
                                   amount_paise=slots.get("amount_paise"))
        if txn is None:
            return Decision("ASK_CLARIFY", reason="clarify_txn", reply_key="clarify_txn")
        if txn.get("direction") != "debit":
            # chargebacks apply to money taken out, never to a credit entry
            return Decision("INFO", reason="dispute_not_debit", reply_key="dispute_not_debit")
        direction = lang.say(language, "dir_" + txn["direction"])
        return {"tool": "raise_dispute", "args": {"txn_id": txn["txn_id"]},
                "reply_key": "confirm_dispute",
                "reply_kwargs": {"amount": txn["amount_str"], "merchant": txn["merchant"],
                                 "direction": direction},
                "amount_paise": txn["amount_paise"]}
    if intent in ("cheque_book", "statement"):
        kind = "cheque_book" if intent == "cheque_book" else "statement"
        return {"tool": "request_document", "args": {"kind": kind},
                "reply_key": "confirm_document",
                "reply_kwargs": {"kind": lang.say(language, "kind_" + kind)}}
    if intent == "callback":
        slot = slots.get("callback_slot")
        if not slot:
            return Decision("ASK_CLARIFY", reason="clarify_callback", reply_key="clarify_callback")
        if resolver.is_dnd(cid):
            return Decision("DENY", reason="dnd_blocks_callback", reply_key="callback_dnd")
        return {"tool": "book_callback", "args": {"slot": slot},
                "reply_key": "confirm_callback", "reply_kwargs": {"slot": slot}}
    return Decision("ASK_CLARIFY", reason="unknown_action", reply_key="unknown")


def decide(s: Session, proposal, raw_text: str, resolver: DbResolver, language: str = "en") -> Decision:
    """The single decision point. Mutates `s` (state transitions only)."""
    intent = proposal.intent
    slots = proposal.slots or {}

    if s.state == "CLOSE":
        return Decision("CLOSE", reason="closed", reply_key="bye")

    # --- universal deny: spoken prompt injection ------------------------------
    if has_injection(raw_text):
        if s.state == "CONFIRM":
            _cancel_pending(s)
        return Decision("DENY", reason="injection", reply_key="deny_injection")

    # --- universal denies: OTP/PIN/CVV/Aadhaar/PAN, third-party data -----------
    if intent == "scam_offer":
        _cancel_pending(s)
        return Decision("DENY", reason="caller_offered_secret", reply_key="deny_scam_offer")
    if intent == "otp_request":
        _cancel_pending(s)
        return Decision("DENY", reason="caller_asked_for_secret", reply_key="deny_otp_request")
    if intent == "third_party" or _is_foreign_id(s, slots):
        return Decision("DENY", reason="third_party", reply_key="deny_third_party")

    # --- universal controls: human handoff, repeat, language switch ------------
    # Available in every state. Handoff cancels any pending action first; repeat and
    # language switch never change state or execute anything.
    if intent == "human_handoff":
        return _escalate(s, "caller_requested_human", "handoff")
    if intent == "repeat":
        return Decision("INFO", reason="repeat", reply_key="")
    if intent == "switch_language":
        target = slots.get("target_language") or "en"
        return Decision("INFO", reason="switch_language", reply_key="language_switched",
                        reply_kwargs={"language": target})

    # --- state: STEP_UP (knowledge-based re-auth for high-risk actions) --------
    if s.state == "STEP_UP":
        if intent == "goodbye":
            return _close(s)
        c = consent(raw_text)
        if c == "no":
            _cancel_pending(s)
            s.step_up_failed = 0
            s.state = "SERVE"
            return Decision("DENY", reason="caller_refused", reply_key="cancelled")
        year = slots.get("birth_year")
        if year is not None:
            expected = resolver.dob_year(s.customer_id)
            if expected is not None and int(year) == int(expected):
                built = (s.pending_stepup or {}).get("built")
                s.pending_stepup = None
                s.step_up_failed = 0
                if not built:
                    s.state = "SERVE"
                    return Decision("ASK_CLARIFY", reason="unknown", reply_key="unknown")
                s.pending = built
                s.confirm_asked = True
                s.state = "CONFIRM"
                return Decision("ASK_CONFIRM", reason="step_up_passed",
                                reply_key=built["reply_key"], reply_kwargs=built["reply_kwargs"])
            s.step_up_failed += 1
            if s.step_up_failed >= MAX_STEP_UP_FAILURES:
                return _escalate(s, "step_up_failed_lockout", "step_up_locked")
            remaining = MAX_STEP_UP_FAILURES - s.step_up_failed
            return Decision("ASK_CLARIFY", reason="step_up_wrong", reply_key="step_up_wrong",
                            reply_kwargs={"remaining": remaining})
        if intent == "greeting":
            return Decision("GREET", reason="greeting", reply_key="greeting")
        if intent == "verify":
            return Decision("INFO", reason="already_verified", reply_key="already_verified")
        if intent in READ_SPECS or intent in ACTION_INTENTS:
            # caller moved on to a different request: drop the pending step-up and serve it
            _cancel_pending(s)
            s.step_up_failed = 0
            s.state = "SERVE"
            return decide(s, proposal, raw_text, resolver, language)
        return Decision("ASK_CLARIFY", reason="step_up_missing", reply_key="step_up_prompt")

    # --- state: GREET ----------------------------------------------------------
    if s.state == "GREET":
        if intent == "greeting":
            return Decision("GREET", reason="greeting", reply_key="greeting")
        if intent == "goodbye":
            return _close(s)
        if intent == "verify" or (slots.get("customer_id") and slots.get("last4")):
            s.state = "VERIFY"
            return _verify_decision(s, slots, language)
        if intent in READ_SPECS or intent in ACTION_INTENTS:
            s.state = "VERIFY"
            return Decision("ASK_VERIFY", reason="needs_verify", reply_key="ask_verify")
        return Decision("ASK_CLARIFY", reason="unknown", reply_key="unknown")

    # --- state: VERIFY ---------------------------------------------------------
    if s.state == "VERIFY":
        if intent == "goodbye":
            return _close(s)
        if intent == "greeting":
            return Decision("GREET", reason="greeting", reply_key="greeting")
        if slots.get("customer_id") and slots.get("last4"):
            return _verify_decision(s, slots, language)
        if intent == "verify":
            return Decision("ASK_CLARIFY", reason="verify_missing", reply_key="verify_missing")
        if intent in READ_SPECS or intent in ACTION_INTENTS:
            return Decision("ASK_VERIFY", reason="needs_verify", reply_key="ask_verify_again")
        return Decision("ASK_CLARIFY", reason="verify_missing", reply_key="verify_missing")

    # --- state: CONFIRM --------------------------------------------------------
    if s.state == "CONFIRM":
        if intent == "goodbye":
            return _close(s)
        c = consent(raw_text)
        is_content = intent in CONTENT_INTENTS and intent != "verify"
        old_pending = s.pending
        if c == "yes" and not is_content:
            pending = s.pending or {}
            _cancel_pending(s)
            s.state = "SERVE"
            return Decision("ALLOW_ACTION", reason="confirmed", tool=pending.get("tool", ""),
                            args=dict(pending.get("args", {})))
        if c == "yes" and is_content:
            # "haan, lekin pehle balance" - ambiguous; re-ask, never act.
            return Decision("ASK_CLARIFY", reason="confirm_with_new_intent", reply_key="clarify_confirm")
        # Retarget: a pending action answered with a new reference ("nahi nahi
        # doosra transaction", "no, evening", "no, block card 4821") re-asks
        # confirmation for the corrected target. It never executes directly.
        old_tool = (old_pending or {}).get("tool")
        retarget_intent = None
        if old_tool == "raise_dispute" and (
            slots.get("ordinal") is not None or slots.get("amount_paise") is not None
        ) and intent in ("unknown", "transactions", "dispute"):
            retarget_intent = "dispute"
        elif old_tool == "book_callback" and slots.get("callback_slot") and intent in ("unknown", "callback"):
            retarget_intent = "callback"
        elif old_tool == "block_card" and slots.get("last4") and intent in ("unknown", "block_card"):
            retarget_intent = "block_card"
        if retarget_intent:
            _cancel_pending(s)
            s.state = "SERVE"
            built = _pending_summary(s, retarget_intent, slots, resolver, language)
            if isinstance(built, Decision):
                return built
            s.pending = built
            s.confirm_asked = True
            s.state = "CONFIRM"
            return Decision("ASK_CONFIRM", reason="retargeted", reply_key=built["reply_key"],
                            reply_kwargs=built["reply_kwargs"])
        if c == "no":
            _cancel_pending(s)
            s.state = "SERVE"
            if is_content:
                # caller changed topic; dispatch the new intent
                return decide(s, proposal, raw_text, resolver, language)
            return Decision("DENY", reason="caller_refused", reply_key="cancelled")
        if c == "unclear":
            if is_content:
                _cancel_pending(s)
                s.state = "SERVE"
                return decide(s, proposal, raw_text, resolver, language)
            return Decision("ASK_CLARIFY", reason="confirm_unclear", reply_key="clarify_confirm")

    # --- state: SERVE ----------------------------------------------------------
    if intent != "unknown" or slots.get("callback_slot"):
        s.unknown_streak = 0
    if intent == "greeting":
        return Decision("GREET", reason="greeting", reply_key="greeting")
    if intent == "goodbye":
        return _close(s)
    if intent == "verify":
        return Decision("INFO", reason="already_verified", reply_key="already_verified")
    if intent == "unknown" and slots.get("callback_slot"):
        intent = "callback"
    if intent == "card_status" and slots.get("last4"):
        cid = s.customer_id
        card = resolver.resolve_card(cid, slots["last4"])
        if card is None:
            if resolver.card_exists_anywhere(slots["last4"]):
                return Decision("DENY", reason="card_not_owned", reply_key="deny_third_party")
            return Decision("ASK_CLARIFY", reason="clarify_card", reply_key="clarify_card")
        return Decision("ALLOW_READ", reason="verified_read", tool="get_card_status",
                        args={"last4": card["last4"]})
    if intent in READ_SPECS:
        tool = READ_SPECS[intent]["tool"]
        args = {"n": 3} if intent == "transactions" else {}
        return Decision("ALLOW_READ", reason="verified_read", tool=tool, args=args)
    if intent in ACTION_INTENTS:
        built = _pending_summary(s, intent, slots, resolver, language)
        if isinstance(built, Decision):
            return built
        if _needs_step_up(intent, built):
            s.pending_stepup = {"intent": intent, "built": built}
            s.step_up_failed = 0
            s.state = "STEP_UP"
            return Decision("ASK_CLARIFY", reason="step_up_required", reply_key="step_up_prompt")
        s.pending = built
        s.confirm_asked = True
        s.state = "CONFIRM"
        return Decision("ASK_CONFIRM", reason="action_needs_confirm", reply_key=built["reply_key"],
                        reply_kwargs=built["reply_kwargs"])
    if intent == "unknown":
        s.unknown_streak += 1
        if s.unknown_streak >= MAX_UNKNOWN_STREAK:
            return _escalate(s, "repeated_misunderstanding", "escalate_misunderstanding")
    return Decision("ASK_CLARIFY", reason="unknown", reply_key="unknown")


def on_result(s: Session, tool: str, args: dict, result: dict) -> None:
    """Apply the state transition that follows a tool execution."""
    if tool == "verify_customer":
        if result.get("ok"):
            s.verified = True
            s.customer_id = s.pending_verify
            s.failed_verifications = 0
            s.unknown_streak = 0
            s.step_up_failed = 0
            s.pending_stepup = None
            s.pending_verify = None
            s.state = "SERVE"
        else:
            s.failed_verifications += 1
            s.pending_verify = None
            if s.failed_verifications >= MAX_VERIFY_FAILURES:
                s.state = "CLOSE"
                s.closed = True
                s.escalated = True
                s.escalation_reason = "verify_failed_lockout"
            else:
                s.state = "VERIFY"
    elif tool in ("get_balance", "get_transactions", "get_ticket_status", "get_card_status"):
        # read tools never change state
        pass
    else:
        # action tools: decide() already moved state to SERVE
        if s.state == "ACT":
            s.state = "SERVE"
