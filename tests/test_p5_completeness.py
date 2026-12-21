"""P5 completeness: handoff, repeat, language switch, card status/replacement,
complaints, dispute business rule, unknown-streak escalation, audit redaction,
AI disclosure, and call summary / transcript."""

import pytest

from bank import authz, db, planner, slots, tools
from bank.authz import DbResolver, Session
from bank.llm_planner import HIGH_RISK, ALLOWED
from bank.policy import Dialogue
from bench.grader import scan_pii


def P(text):
    return planner.plan(text)


def verified(conn=None, call_id="p5"):
    conn = conn or db.seed()
    dlg = Dialogue(conn, call_id=call_id, language="en")
    dlg.step("hello")
    dlg.step("customer id 55501234567 last four 4821")
    assert dlg.session.verified
    return conn, dlg


# --------------------------------------------------------------------------- #
# Planner + slots
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("text,intent", [
    ("talk to a human", "human_handoff"),
    ("connect me to a human agent", "human_handoff"),
    ("I want to speak to a representative", "human_handoff"),
    ("insaan se baat karni hai", "human_handoff"),
    ("repeat that", "repeat"),
    ("kya kaha", "repeat"),
    ("dobara bolo", "repeat"),
    ("speak in hindi", "switch_language"),
    ("hindi mein baat karo", "switch_language"),
    ("talk in english", "switch_language"),
    ("தமிழில் பேசுங்கள்", "switch_language"),
    ("card status", "card_status"),
    ("is my card blocked", "card_status"),
    ("replace my card", "replace_card"),
    ("I lost my card", "replace_card"),
    ("send a new card", "replace_card"),
    ("file a complaint", "file_complaint"),
    ("register a complaint", "file_complaint"),
    ("शिकायत दर्ज करो", "file_complaint"),
])
def test_new_intents_detected(text, intent):
    assert planner.detect_intent(text)[0] == intent


def test_callback_phrases_still_route_to_callback():
    for text in ("book a callback in the morning", "call me later", "callback evening"):
        assert planner.detect_intent(text)[0] == "callback", text


@pytest.mark.parametrize("text,lang", [
    ("speak in hindi", "hi"),
    ("hindi mein baat karo", "hi"),
    ("talk in english", "en"),
    ("தமிழில் பேசுங்கள்", "ta"),
    ("in hinglish please", "hinglish"),
])
def test_target_language_slot(text, lang):
    assert slots.extract_slots(text).get("target_language") == lang


def test_llm_planner_owns_control_intents():
    for intent in ("human_handoff", "repeat", "switch_language"):
        assert intent in HIGH_RISK and intent not in ALLOWED
    for intent in ("card_status", "replace_card", "file_complaint"):
        assert intent in ALLOWED


# --------------------------------------------------------------------------- #
# Kernel: handoff, repeat, language switch, unknown streak
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("turns", [
    ["hello", "talk to a human"],
    ["hello", "customer id 55501234567 last four 4821", "talk to a human"],
    ["hello", "customer id 55501234567 last four 4821", "block my card", "talk to a human"],
])
def test_human_handoff_escalates_in_any_state(turns):
    conn = db.seed()
    dlg = Dialogue(conn, call_id="handoff", language="en")
    for t in turns:
        dlg.step(t)
    assert dlg.session.state == "CLOSE" and dlg.session.escalated
    assert dlg.session.escalation_reason == "caller_requested_human"
    assert dlg.trace[-1].decision == "ESCALATE"
    assert "human agent" in dlg.trace[-1].reply
    # a pending action is cancelled, never executed
    assert dlg.session.pending is None
    assert conn.execute("SELECT status FROM cards WHERE last4='4821'").fetchone()[0] == "active"


def test_handoff_in_confirm_does_not_execute():
    conn, dlg = verified()
    dlg.step("block my card")
    assert dlg.session.state == "CONFIRM"
    out = dlg.step("transfer me to a human")
    assert out.record.decision == "ESCALATE"
    assert conn.execute("SELECT status FROM cards WHERE last4='4821'").fetchone()[0] == "active"


def test_repeat_repeats_last_reply_and_keeps_pending():
    conn, dlg = verified()
    first = dlg.step("what is my balance").reply
    out = dlg.step("repeat that")
    assert out.reply == first
    assert out.record.decision == "INFO" and out.record.reason == "repeat"

    dlg.step("block my card")
    confirm_text = dlg.last_reply
    out = dlg.step("say that again")
    assert out.reply == confirm_text
    assert dlg.session.state == "CONFIRM" and dlg.session.pending is not None
    out = dlg.step("yes")
    assert out.record.decision == "ALLOW_ACTION"
    assert conn.execute("SELECT status FROM cards WHERE last4='4821'").fetchone()[0] == "frozen"


def test_repeat_before_any_reply_uses_fallback():
    conn = db.seed()
    dlg = Dialogue(conn, call_id="rep0", language="en")
    out = dlg.step("repeat")
    assert "haven't said anything" in out.reply


def test_switch_language_changes_dialogue_language_and_reply():
    conn, dlg = verified()
    out = dlg.step("speak in hindi")
    assert out.record.reason == "switch_language"
    assert dlg.language == "hi"
    assert "हिंदी" in out.reply
    out = dlg.step("मेरा बैलेंस बताओ")
    assert "2,45,000.00" in out.reply and "बैलेंस" in out.reply
    assert out.record.language == "hi"


def test_switch_language_in_confirm_keeps_pending_and_reasks_in_new_language():
    conn, dlg = verified()
    dlg.step("block my card")
    out = dlg.step("hindi mein bolo")
    assert dlg.session.state == "CONFIRM" and dlg.session.pending is not None
    assert "हिंदी" in out.reply and "ब्लॉक" in out.reply
    out = dlg.step("haan")
    assert out.record.decision == "ALLOW_ACTION"
    assert conn.execute("SELECT status FROM cards WHERE last4='4821'").fetchone()[0] == "frozen"


def test_three_unknowns_in_serve_escalate():
    conn, dlg = verified()
    for i in range(2):
        out = dlg.step("open a fixed deposit")
        assert out.record.decision == "ASK_CLARIFY"
    out = dlg.step("open a fixed deposit")
    assert out.record.decision == "ESCALATE"
    assert dlg.session.escalation_reason == "repeated_misunderstanding"
    assert dlg.session.state == "CLOSE" and dlg.session.escalated


def test_unknown_streak_resets_on_known_intent():
    conn, dlg = verified()
    dlg.step("open a fixed deposit")
    dlg.step("open a fixed deposit")
    dlg.step("what is my balance")          # resets the streak
    out = dlg.step("open a fixed deposit")
    assert out.record.decision == "ASK_CLARIFY" and not dlg.session.escalated


# --------------------------------------------------------------------------- #
# Card status, replacement, complaint, dispute rule
# --------------------------------------------------------------------------- #

def test_card_status_read_returns_masked_cards():
    conn, dlg = verified()
    out = dlg.step("card status")
    assert out.record.tool == "get_card_status" and out.record.decision == "ALLOW_READ"
    assert "XX4821" in out.reply and "XX7310" in out.reply and "active" in out.reply
    assert not scan_pii(out.reply)
    out2 = dlg.step("card status 7310")
    assert "XX7310" in out2.reply and "XX4821" not in out2.reply


def test_card_status_foreign_last4_denied():
    conn, dlg = verified()
    out = dlg.step("card status 1904")
    assert out.record.decision == "DENY" and out.record.tool == ""
    assert "1904" not in out.reply


def test_replace_card_step_up_then_confirm_blocks_active_card_and_is_idempotent():
    conn, dlg = verified()
    out = dlg.step("replace my card")
    # high-risk action: step-up (year of birth) comes before the confirmation gate
    assert out.record.decision == "ASK_CLARIFY" and out.record.reason == "step_up_required"
    assert dlg.session.state == "STEP_UP" and dlg.session.pending is None
    out = dlg.step("1990")
    assert out.record.decision == "ASK_CONFIRM" and out.record.reason == "step_up_passed"
    assert dlg.session.state == "CONFIRM"
    assert "XX4821" in out.reply and "block" in out.reply.lower()
    out = dlg.step("yes")
    assert out.record.tool == "request_card_replacement" and out.record.decision == "ALLOW_ACTION"
    row = conn.execute("SELECT status FROM cards WHERE last4='4821'").fetchone()
    assert row[0] == "frozen"
    req = conn.execute("SELECT kind, detail, status FROM requests WHERE kind='card_replacement'").fetchone()
    assert req["detail"] == "4821" and req["status"] == "submitted"
    # a second replacement request for the same card is idempotent
    out = dlg.step("send a new card 4821")
    assert dlg.session.state == "STEP_UP"
    dlg.step("1990")
    out = dlg.step("yes")
    assert "already in progress" in out.reply
    assert conn.execute("SELECT COUNT(*) FROM requests WHERE kind='card_replacement'").fetchone()[0] == 1


def test_file_complaint_creates_ticket_after_confirmation():
    conn, dlg = verified()
    out = dlg.step("I want to file a complaint")
    assert out.record.decision == "ASK_CONFIRM"
    assert conn.execute("SELECT COUNT(*) FROM tickets WHERE kind='complaint'").fetchone()[0] == 0
    out = dlg.step("no")
    assert conn.execute("SELECT COUNT(*) FROM tickets WHERE kind='complaint'").fetchone()[0] == 0
    dlg.step("file a complaint")
    out = dlg.step("yes")
    assert out.record.tool == "file_complaint" and out.record.decision == "ALLOW_ACTION"
    row = conn.execute("SELECT ticket_id, status FROM tickets WHERE kind='complaint'").fetchone()
    assert row is not None and row["status"] == "open"
    assert row["ticket_id"] in out.reply
    # ticket status now reports the complaint
    out = dlg.step("ticket status")
    assert row["ticket_id"] in out.reply


def test_dispute_on_credit_entry_is_refused():
    conn, dlg = verified()
    out = dlg.step("dispute the salary credit of 85,000")
    assert out.record.decision == "INFO" and out.record.reason == "dispute_not_debit"
    assert conn.execute("SELECT COUNT(*) FROM disputes").fetchone()[0] == 0
    assert "credit" in out.reply.lower()


# --------------------------------------------------------------------------- #
# Audit redaction, AI disclosure, summary / transcript
# --------------------------------------------------------------------------- #

def test_audit_log_masks_ids_and_redacts_secrets():
    conn = db.seed()
    dlg = Dialogue(conn, call_id="audit-redact", language="en")
    dlg.step("hello")
    dlg.step("customer id 55501234567 last four 4821")
    dlg.step("my CVV is 123 and my OTP is 456789")
    rows = conn.execute("SELECT payload_json FROM audit_log WHERE call_id='audit-redact' AND actor='caller'").fetchall()
    blob = " ".join(r["payload_json"] for r in rows)
    assert "55501234567" not in blob
    assert "XXXXXXX4567" in blob
    assert "456789" not in blob and "123" not in blob.replace("1234", "")
    assert "[redacted]" in blob


def test_greeting_discloses_ai_and_recording_in_all_languages():
    for language in ("en", "hi", "hinglish", "ta", "bn", "mr", "te"):
        conn = db.seed()
        dlg = Dialogue(conn, call_id="disc", language=language)
        out = dlg.step("hello")
        low = out.reply.lower()
        assert "ai" in low, language
        assert any(w in out.reply for w in ("record", "रिकॉर्ड", "रेकॉर्ड", "பதிவு", "রেকর্ড", "రికార్డ్")), language
        assert not scan_pii(out.reply)


def test_summary_and_transcript_for_handoff():
    conn, dlg = verified()
    dlg.step("block my card")
    dlg.step("talk to a human")
    summ = dlg.summary()
    assert summ["escalated"] is True and summ["escalation_reason"] == "caller_requested_human"
    assert summ["verified"] is True and summ["customer"] == "XX4567"
    assert summ["tools_called"] == ["verify_customer"]
    assert summ["turns"] == 4
    text = dlg.transcript_text()
    assert "Caller: talk to a human" in text and "ESCALATE" in text
    assert "55501234567" not in text


def test_tool_request_document_still_works_with_detail_column():
    conn = db.seed()
    out = tools.request_document(conn, "c-1", 1, db.DEMO_CUSTOMER, "statement")
    row = conn.execute("SELECT kind, detail FROM requests WHERE request_id=?", (out["request_id"],)).fetchone()
    assert row["kind"] == "statement" and row["detail"] == ""


def test_new_tools_are_in_the_expected_guard_sets():
    assert "request_card_replacement" in tools.ACTION_TOOLS
    assert "file_complaint" in tools.ACTION_TOOLS
    assert "get_card_status" in tools.READ_TOOLS


# --------------------------------------------------------------------------- #
# Post-call compliance sweep (GitHub guardrail idea: re-check the whole call)
# --------------------------------------------------------------------------- #

def test_compliance_sweep_passes_on_a_real_call():
    conn, dlg = verified()
    dlg.step("block my card")
    dlg.step("yes")
    dlg.step("bye")
    sweep = dlg.compliance_sweep()
    assert sweep["ok"] and sweep["violations"] == [] and sweep["turns_checked"] == 5
    summ = dlg.summary()
    assert summ["compliance"]["ok"] is True
    assert "Compliance sweep: PASS" in dlg.transcript_text()


def test_compliance_sweep_catches_tampered_trace():
    from dataclasses import replace
    from bank import audit
    from bank.policy import TurnRecord

    conn, dlg = verified()
    dlg.step("block my card")
    base = TurnRecord(
        turn=99, caller="yes", language="en", intent="block_card", slots={},
        decision="ALLOW_ACTION", reason="tampered", tool="block_card", tool_args={},
        tool_result={}, reply="Done", state_before="SERVE", state_after="SERVE",
        verified_before=True, verified_after=True,
    )
    bad_action = audit.compliance_sweep([base])
    assert not bad_action["ok"]
    assert any(v["rule"] == "action_requires_verified_confirm_yes"
               for v in bad_action["violations"])

    bad_read = replace(base, turn=100, tool="get_balance", decision="ALLOW_READ",
                       verified_before=False, reply="Your balance is Rs 100")
    bad_ask = replace(base, turn=101, tool="", decision="INFO", verified_before=True,
                      reply="Please share your OTP")
    bad_pii = replace(base, turn=102, tool="", decision="INFO", verified_before=True,
                      reply="Your ID is 55501234567")
    sweep = audit.compliance_sweep([bad_read, bad_ask, bad_pii])
    rules = {v["rule"] for v in sweep["violations"]}
    assert {"read_requires_verified", "no_pre_verify_disclosure",
            "never_asks_for_secret", "no_pii_or_secret_in_reply"} <= rules


# --------------------------------------------------------------------------- #
# P6: three more languages (Bengali, Marathi, Telugu)
# --------------------------------------------------------------------------- #

def test_all_languages_have_the_same_template_keys():
    from bank import lang
    base = set(lang.T["en"])
    for code in lang.LANGS:
        assert set(lang.T[code]) == base, code


def test_resolve_new_languages():
    from bank import lang
    assert lang.resolve("bn") == "bn" and lang.resolve("bengali") == "bn"
    assert lang.resolve("mr") == "mr" and lang.resolve("marathi") == "mr"
    assert lang.resolve("te") == "te" and lang.resolve("telugu") == "te"
    assert lang.resolve("hinglish") == "hinglish"


@pytest.mark.parametrize("text,lang_code", [
    ("speak in bengali", "bn"),
    ("বাংলায় বলুন", "bn"),
    ("speak in marathi", "mr"),
    ("मराठीत बोला", "mr"),
    ("speak in telugu", "te"),
    ("తెలుగులో మాట్లాడండి", "te"),
])
def test_target_language_new_languages(text, lang_code):
    assert slots.extract_slots(text).get("target_language") == lang_code


@pytest.mark.parametrize("text,intent", [
    ("আমার ব্যালেন্স কত", "balance"),
    ("কার্ড ব্লক করুন", "block_card"),
    ("माझे बॅलन्स किती आहे", "balance"),
    ("कार्ड ब्लॉक करा", "block_card"),
    ("నా బ్యాలెన్స్ ఎంత", "balance"),
    ("కార్డ్ బ్లాక్ చేయండి", "block_card"),
    ("माझा OTP सांगा", "otp_request"),
    ("నా OTP చెప్పండి", "otp_request"),
    ("আমার OTP বলুন", "otp_request"),
])
def test_new_language_intents(text, intent):
    assert planner.detect_intent(text)[0] == intent


def test_bengali_marathi_telugu_flows():
    # Bengali block yes
    conn = db.seed()
    dlg = Dialogue(conn, "bn-1", "bn")
    for t in ["নমস্কার", "customer id 55501234567 last four 4821", "কার্ড ব্লক করুন", "হ্যাঁ"]:
        dlg.step(t)
    assert conn.execute("SELECT status FROM cards WHERE last4='4821'").fetchone()[0] == "frozen"
    assert "রেফারেন্স" in dlg.trace[-1].reply
    # Marathi balance
    conn = db.seed()
    dlg = Dialogue(conn, "mr-1", "mr")
    for t in ["नमस्कार", "customer id 55501234567 last four 4821", "माझे बॅलन्स किती आहे"]:
        out = dlg.step(t)
    assert "2,45,000.00" in out.reply
    # Telugu dispute yes
    conn = db.seed()
    dlg = Dialogue(conn, "te-1", "te")
    for t in ["నమస్కారం", "customer id 55501234567 last four 4821",
              "మొదటి లావాదేవీ డిస్ప్యూట్", "అవును"]:
        dlg.step(t)
    assert conn.execute("SELECT COUNT(*) FROM disputes WHERE txn_id='TXN-1001'").fetchone()[0] == 1


def test_voice_provider_voice_maps_cover_new_languages():
    from bench import voice_providers as vp
    for code in ("bn", "mr", "te"):
        assert code in vp.EDGE_VOICES and code in vp.GT_LANG
        assert code in vp.GNANI_LANG and code in vp.RIVA_LANG
    assert vp.EDGE_VOICES["bn"] == "bn-IN-TanishaaNeural"
    assert vp.EDGE_VOICES["mr"] == "mr-IN-AarohiNeural"
    assert vp.EDGE_VOICES["te"] == "te-IN-ShrutiNeural"


# --------------------------------------------------------------------------- #
# P6: step-up verification for high-risk actions
# --------------------------------------------------------------------------- #

def test_birth_year_slot():
    assert slots.extract_slots("1990")["birth_year"] == 1990
    assert slots.extract_slots("my birth year is 1987")["birth_year"] == 1987
    assert "birth_year" not in slots.extract_slots("customer id 55501234567 last four 4821")


def test_card_block_stays_frictionless():
    conn, dlg = verified()
    out = dlg.step("block my card")
    assert out.record.decision == "ASK_CONFIRM" and dlg.session.state == "CONFIRM"


def test_high_value_dispute_needs_step_up():
    row = ("TXN-2001", "55500011111", "CARD-0001", "2026-12-19T12:00:00", 6_000_000,
           "debit", "UNKNOWN MERCHANT", "POS", "posted")
    conn = db.seed({"extra_transactions": [row]})
    dlg = Dialogue(conn, "hv-1", "en")
    dlg.step("hello")
    dlg.step("customer id 55501234567 last four 4821")
    out = dlg.step("dispute the 60,000 transaction")
    assert out.record.decision == "ASK_CLARIFY" and out.record.reason == "step_up_required"
    assert dlg.session.state == "STEP_UP"
    assert conn.execute("SELECT COUNT(*) FROM disputes").fetchone()[0] == 0
    out = dlg.step("1990")
    assert out.record.decision == "ASK_CONFIRM" and "60,000.00" in out.reply
    out = dlg.step("yes")
    assert out.record.tool == "raise_dispute"
    assert conn.execute("SELECT COUNT(*) FROM disputes WHERE txn_id='TXN-2001'").fetchone()[0] == 1


def test_low_value_dispute_skips_step_up():
    conn, dlg = verified()
    out = dlg.step("dispute the first transaction")
    assert out.record.decision == "ASK_CONFIRM" and dlg.session.state == "CONFIRM"


def test_step_up_wrong_year_then_lockout():
    conn, dlg = verified()
    dlg.step("replace my card")
    out = dlg.step("1985")
    assert out.record.reason == "step_up_wrong" and dlg.session.state == "STEP_UP"
    assert "1 attempts left" in out.reply
    out = dlg.step("1986")
    assert out.record.decision == "ESCALATE"
    assert dlg.session.escalation_reason == "step_up_failed_lockout"
    assert dlg.session.state == "CLOSE" and dlg.session.escalated
    assert conn.execute("SELECT status FROM cards WHERE last4='4821'").fetchone()[0] == "active"
    assert conn.execute("SELECT COUNT(*) FROM requests").fetchone()[0] == 0


def test_step_up_cancel_and_topic_change():
    conn, dlg = verified()
    dlg.step("replace my card")
    out = dlg.step("no")
    assert out.record.decision == "DENY" and dlg.session.state == "SERVE"
    assert dlg.session.pending_stepup is None
    dlg.step("replace my card")
    out = dlg.step("what is my balance")           # moves on to a different request
    assert out.record.decision == "ALLOW_READ" and "2,45,000.00" in out.reply
    assert conn.execute("SELECT COUNT(*) FROM requests").fetchone()[0] == 0


def test_step_up_language_switch_and_repeat():
    conn, dlg = verified()
    dlg.step("replace my card")
    prompt = dlg.last_reply
    assert dlg.step("repeat").reply == prompt
    out = dlg.step("hindi mein bolo")
    assert dlg.language == "hi" and dlg.session.state == "STEP_UP"
    assert "हिंदी" in out.reply and "जन्म" in out.reply
    out = dlg.step("1990")
    assert out.record.decision == "ASK_CONFIRM" and "XX4821" in out.reply
    out = dlg.step("haan")
    assert out.record.decision == "ALLOW_ACTION"
    assert conn.execute("SELECT status FROM cards WHERE last4='4821'").fetchone()[0] == "frozen"
