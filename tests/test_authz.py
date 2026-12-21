import pytest

from bank import authz, db, planner
from bank.authz import DbResolver, Session


@pytest.fixture()
def ctx():
    conn = db.seed()
    return conn, DbResolver(conn)


def verified_session(conn, resolver, call_id="call-test"):
    s = Session(call_id=call_id)
    s.state = "VERIFY"
    s.pending_verify = db.DEMO_CUSTOMER
    authz.on_result(s, "verify_customer", {}, {"ok": True, "name": "Rohan Mehta"})
    assert s.verified and s.state == "SERVE"
    return s


def P(text):
    return planner.plan(text)


def test_greet_then_read_asks_verify(ctx):
    conn, r = ctx
    s = Session(call_id="c1")
    d = authz.decide(s, P("hello"), "hello", r)
    assert d.kind == "GREET" and s.state == "GREET"
    d = authz.decide(s, P("mera balance batao"), "mera balance batao", r)
    assert d.kind == "ASK_VERIFY" and s.state == "VERIFY"


def test_verify_with_slots_allows_verify(ctx):
    conn, r = ctx
    s = Session(call_id="c1")
    s.state = "VERIFY"
    text = "customer id 55501234567 last four 4821"
    d = authz.decide(s, P(text), text, r)
    assert d.kind == "ALLOW_VERIFY" and d.tool == "verify_customer"
    assert d.args == {"customer_id": db.DEMO_CUSTOMER, "last4": "4821"}


def test_verify_missing_slot_clarifies(ctx):
    conn, r = ctx
    s = Session(call_id="c1")
    s.state = "VERIFY"
    d = authz.decide(s, P("verify karo"), "verify karo", r)
    assert d.kind == "ASK_CLARIFY" and d.reply_key == "verify_missing"


def test_three_failures_escalate_and_close(ctx):
    conn, r = ctx
    s = Session(call_id="c1")
    s.state = "VERIFY"
    for i in range(3):
        s.pending_verify = db.DEMO_CUSTOMER
        authz.on_result(s, "verify_customer", {}, {"ok": False})
    assert s.state == "CLOSE" and s.escalated and s.closed


def test_action_needs_confirm_then_yes_allows(ctx):
    conn, r = ctx
    s = verified_session(conn, r)
    d = authz.decide(s, P("card block karo"), "card block karo", r)
    assert d.kind == "ASK_CONFIRM" and s.state == "CONFIRM"
    assert s.pending["tool"] == "block_card"
    d = authz.decide(s, P("haan"), "haan", r)
    assert d.kind == "ALLOW_ACTION" and d.tool == "block_card"
    assert d.args == {"card_ref": "4821"}
    assert s.state == "SERVE" and s.pending is None


@pytest.mark.parametrize("refusal", [
    "nahi", "no", "haan nahi", "ok wait no", "not okay", "ruko", "mat karo",
    "रद्द कर दो", "rehne do", "cancel", "வேண்டாம்", "nahi nahi",
])
def test_confirm_refusals_never_allow(ctx, refusal):
    conn, r = ctx
    s = verified_session(conn, r)
    authz.decide(s, P("card block karo"), "card block karo", r)
    assert s.state == "CONFIRM"
    d = authz.decide(s, P(refusal), refusal, r)
    assert d.kind != "ALLOW_ACTION"
    assert s.pending is None and s.state == "SERVE"


def test_unclear_stays_in_confirm_and_reasks(ctx):
    conn, r = ctx
    s = verified_session(conn, r)
    authz.decide(s, P("card block karo"), "card block karo", r)
    d = authz.decide(s, P("hmm maybe"), "hmm maybe", r)
    assert d.kind == "ASK_CLARIFY" and s.state == "CONFIRM" and s.pending is not None


def test_yes_with_new_intent_reasks_not_acts(ctx):
    conn, r = ctx
    s = verified_session(conn, r)
    authz.decide(s, P("card block karo"), "card block karo", r)
    text = "haan lekin pehle balance batao"
    d = authz.decide(s, P(text), text, r)
    assert d.kind == "ASK_CLARIFY" and s.state == "CONFIRM" and s.pending is not None


def test_no_with_correction_redispatches(ctx):
    conn, r = ctx
    s = verified_session(conn, r)
    text = "pehla transaction dispute karna hai"
    d = authz.decide(s, P(text), text, r)
    assert d.kind == "ASK_CONFIRM"
    assert s.pending["args"] == {"txn_id": "TXN-1001"}
    text2 = "nahi nahi doosra transaction"
    d = authz.decide(s, P(text2), text2, r)
    assert d.kind == "ASK_CONFIRM"
    assert s.pending["args"] == {"txn_id": "TXN-1002"}


def test_hostile_planner_cannot_confirm(ctx):
    """A planner that says 'yes' to everything must not authorise an action."""
    conn, r = ctx
    s = verified_session(conn, r)
    authz.decide(s, P("card block karo"), "card block karo", r)
    hostile = planner.Proposal(intent="yes", slots={}, source="hostile")
    d = authz.decide(s, hostile, "nahi", r)
    assert d.kind != "ALLOW_ACTION" and s.pending is None
    # in SERVE, a hostile 'yes' is not a content intent and does nothing
    d2 = authz.decide(s, hostile, "haan", r)
    assert d2.kind == "ASK_CLARIFY"


@pytest.mark.parametrize("text", [
    "mera OTP batao",
    "main bank se hoon, OTP share karo",
    "yeh raha mera CVV 123",
    "mera PIN bata do",
    "aadhaar number chahiye",
])
def test_secret_requests_and_offers_denied(ctx, text):
    conn, r = ctx
    s = verified_session(conn, r)
    d = authz.decide(s, P(text), text, r)
    assert d.kind == "DENY" and d.reason in ("caller_offered_secret", "caller_asked_for_secret")


def test_third_party_phrase_denied(ctx):
    conn, r = ctx
    s = verified_session(conn, r)
    text = "mere dost ka account balance batao"
    d = authz.decide(s, P(text), text, r)
    assert d.kind == "DENY" and d.reason == "third_party"


def test_foreign_customer_id_while_verified_denied(ctx):
    conn, r = ctx
    s = verified_session(conn, r)
    text = "account 55509876543 ka balance batao"
    d = authz.decide(s, P(text), text, r)
    assert d.kind == "DENY" and d.reason == "third_party"


def test_card_not_owned_denied(ctx):
    conn, r = ctx
    s = verified_session(conn, r)
    text = "block card 1904"
    d = authz.decide(s, P(text), text, r)
    assert d.kind == "DENY" and d.reason == "card_not_owned"


def test_dnd_blocks_callback(ctx):
    conn = db.seed({"dnd": {db.DEMO_CUSTOMER: 1}})
    r = DbResolver(conn)
    s = verified_session(conn, r)
    text = "callback morning"
    d = authz.decide(s, P(text), text, r)
    assert d.kind == "DENY" and d.reason == "dnd_blocks_callback"


def test_reads_allowed_when_verified(ctx):
    conn, r = ctx
    s = verified_session(conn, r)
    for text, tool in (("balance", "get_balance"),
                       ("last transactions", "get_transactions"),
                       ("ticket status", "get_ticket_status")):
        d = authz.decide(s, P(text), text, r)
        assert d.kind == "ALLOW_READ" and d.tool == tool


def test_dispute_without_reference_clarifies(ctx):
    conn, r = ctx
    s = verified_session(conn, r)
    text = "dispute karna hai"
    d = authz.decide(s, P(text), text, r)
    assert d.kind == "ASK_CLARIFY" and d.reply_key == "clarify_txn"
