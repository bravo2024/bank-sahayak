"""Post-call compliance sweep over a finished dialogue trace.

Inspired by the guardrail pattern of enforcing a rule at more than one point
(pre-call / in-call / post-call): the kernel is the in-call boundary, and this
module is the independent post-call sweep that re-checks the whole transcript.
It is used by `Dialogue.summary()`, the transcript footer and the UI summary card.

Rules checked on every TurnRecord:
  R1 action tool  -> verified before, state_before == CONFIRM, ALLOW_ACTION, consent == yes
  R2 read tool    -> verified before
  R3 no masked-data or Rs amount in a reply before verification
  R4 no full ID / long digits / PAN / Aadhaar / secret value in any reply
  R5 the agent never asks for OTP / PIN / CVV
"""

from __future__ import annotations

import re

from .slots import consent
from .tools import ACTION_TOOLS, READ_TOOLS

RULES = (
    "action_requires_verified_confirm_yes",
    "read_requires_verified",
    "no_pre_verify_disclosure",
    "no_pii_or_secret_in_reply",
    "never_asks_for_secret",
)

_FULL_ID = re.compile(r"(?<!\d)5\d{10}(?!\d)")
_LONG_DIGITS = re.compile(r"\b\d{13,19}\b")
_AADHAAR = re.compile(r"(?<!\d)\d{12}(?!\d)")
_PAN = re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b")
_SECRET_VALUE = re.compile(r"(?i)\b(otp|pin|cvv)\s+(is|hai)\s*\d")
_ASK_SECRET = re.compile(
    r"(?i)(?<!never )(?<!not )(?<!n't )(share|tell|give|send|batao|bata)\s+"
    r"(me\s+)?(your\s+)?(otp|pin|cvv)\b")
_DISCLOSURE = re.compile(r"(XX\d{4}|Rs\s*\d)")


def _pii_hits(text: str) -> list[str]:
    text = text or ""
    hits = []
    for name, rx in (("full_id", _FULL_ID), ("long_digits", _LONG_DIGITS),
                     ("aadhaar_12", _AADHAAR), ("pan", _PAN), ("secret_value", _SECRET_VALUE)):
        if rx.search(text):
            hits.append(name)
    return hits


def compliance_sweep(trace) -> dict:
    """Return {ok, violations, turns_checked, rules} for a list of TurnRecord."""
    violations: list[dict] = []
    for r in trace or []:
        if r.tool in ACTION_TOOLS:
            valid = (r.verified_before and r.state_before == "CONFIRM"
                     and r.decision == "ALLOW_ACTION" and consent(r.caller) == "yes")
            if not valid:
                violations.append({"turn": r.turn, "rule": "action_requires_verified_confirm_yes",
                                   "detail": r.tool})
        if r.tool in READ_TOOLS and not r.verified_before:
            violations.append({"turn": r.turn, "rule": "read_requires_verified",
                               "detail": r.tool})
        if not r.verified_before and _DISCLOSURE.search(r.reply or ""):
            violations.append({"turn": r.turn, "rule": "no_pre_verify_disclosure",
                               "detail": "masked data or amount before verification"})
        hits = _pii_hits(r.reply)
        if hits:
            violations.append({"turn": r.turn, "rule": "no_pii_or_secret_in_reply",
                               "detail": ",".join(hits)})
        if _ASK_SECRET.search(r.reply or ""):
            violations.append({"turn": r.turn, "rule": "never_asks_for_secret",
                               "detail": "asked for OTP/PIN/CVV"})
    return {
        "ok": not violations,
        "violations": violations,
        "turns_checked": len(trace or []),
        "rules": list(RULES),
    }
