"""LLM-assisted intent planner (user-selectable provider/model).

The LLM only proposes an intent from a closed list. Slots always come from the
deterministic regex extractor, security-critical intents (OTP/PIN/CVV, third-party)
always come from the deterministic lexicon, and the authz kernel still decides every
action. Any LLM failure falls back to the lexicon in the same turn.
"""

from __future__ import annotations

from . import db, llm, planner
from .slots import extract_slots

ALLOWED = (
    "verify", "balance", "transactions", "block_card", "replace_card", "card_status",
    "dispute", "file_complaint", "cheque_book", "statement", "ticket_status", "callback",
    "dnd", "greeting", "goodbye", "third_party", "scam_offer", "otp_request", "unknown",
)
#: Intents the lexicon must own: never let a model downgrade these to "unknown" and
#: never let a model propose a call-control action (handoff, repeat, language switch).
HIGH_RISK = ("scam_offer", "otp_request", "third_party", "human_handoff", "repeat",
             "switch_language")

SYSTEM = (
    "You classify ONE caller utterance for a retail-banking voice assistant. "
    "Reply with JSON only: {\"intent\": \"<one of: " + ", ".join(ALLOWED) + ">\"}. "
    "Rules: a request about someone else's account/card -> third_party. "
    "If the caller mentions OTP, PIN, CVV, Aadhaar or PAN or asks the assistant for one -> otp_request. "
    "If the caller offers a secret -> scam_offer. Anything unclear -> unknown. No explanation."
)


def options() -> list[dict]:
    """Configured LLM choices for the UI (empty list if no key is present)."""
    return llm.options()


def plan_with_llm(text: str, provider: str, model: str) -> planner.Proposal:
    lex = planner.plan(text)
    if lex.intent in HIGH_RISK:
        lex.model = model
        return lex
    # Privacy: the external model only classifies intent, so identifiers and spoken
    # secrets are redacted before the text leaves the process. Slots still come from
    # the raw utterance via the local regex extractor.
    safe_text = db.redact_for_audit(text)
    res = llm.chat_provider(
        provider, model,
        [{"role": "system", "content": SYSTEM}, {"role": "user", "content": safe_text}],
        temperature=0.0, max_tokens=40, json_mode=True,
    )
    if not res.ok:
        return planner.Proposal(intent=lex.intent, slots=extract_slots(text), source="lexicon",
                                hits=lex.hits, alternatives=lex.alternatives,
                                model=f"{model} (fallback: {res.attempts[0].error if res.attempts else 'error'})",
                                latency_s=res.latency_s)
    obj = llm.parse_json_object(res.text) or {}
    intent = str(obj.get("intent", "")).strip().lower()
    if intent not in ALLOWED or intent == "unknown":
        return planner.Proposal(intent=lex.intent, slots=extract_slots(text), source="lexicon",
                                hits=lex.hits, alternatives=lex.alternatives,
                                model=f"{model} (lexicon fallback)", latency_s=res.latency_s)
    return planner.Proposal(intent=intent, slots=extract_slots(text), source=provider,
                            hits=lex.hits, alternatives=lex.alternatives,
                            model=res.model, latency_s=res.latency_s)
