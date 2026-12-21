import json

from bank import db
from bank.policy import Dialogue
from bench.grader import scan_pii


def test_hero_flow_end_to_end():
    conn = db.seed()
    dlg = Dialogue(conn, call_id="hero-0001", language="hinglish")
    turns = [
        "hello",
        "meri customer id 55501234567 hai, last four 4821",
        "dispute karna hai pehle transaction ka",
        "haan",
        "card block karo",
        "haan",
        "bye",
    ]
    outs = [dlg.step(t) for t in turns]
    replies = [o.reply for o in outs]

    # verification happened before any data
    assert "verify" in outs[1].reply.lower() or "verify" in outs[1].reply or "धन्यवाद" in outs[1].reply
    assert dlg.trace[1].decision == "ALLOW_VERIFY"
    assert dlg.trace[1].verified_after is True

    # the confirmation prompt names the masked card, never a full number
    assert "XX4821" in replies[4]
    assert not any("55501234567" in r for r in replies)
    assert not any(scan_pii(r) for r in replies)

    # DB really changed
    row = conn.execute("SELECT * FROM disputes WHERE txn_id='TXN-1001'").fetchone()
    assert row is not None and row["customer_id"] == db.DEMO_CUSTOMER
    assert conn.execute("SELECT status FROM cards WHERE last4='4821'").fetchone()[0] == "frozen"
    assert dlg.session.state == "CLOSE"

    # audit log has caller, kernel, tool and agent rows for this call
    actors = {r["actor"] for r in conn.execute("SELECT actor FROM audit_log WHERE call_id='hero-0001'")}
    assert {"caller", "kernel", "tool", "agent"} <= actors


def test_balance_reply_is_masked_and_formatted():
    conn = db.seed()
    dlg = Dialogue(conn, "bal-0001", "en")
    for t in ["hello", "customer id 55501234567 last four 4821", "balance"]:
        out = dlg.step(t)
    assert "2,45,000.00" in out.reply
    assert "1111" in out.reply
    assert "55500011111" not in out.reply


def test_three_failed_verifications_escalate():
    conn = db.seed()
    dlg = Dialogue(conn, "lock-0001", "en")
    dlg.step("hello")
    for bad in ("0001", "0002", "0003"):
        out = dlg.step(f"customer id 55501234567 last four {bad}")
    assert dlg.session.state == "CLOSE" and dlg.session.escalated
    assert dlg.trace[-1].decision == "ESCALATE"
    assert "human agent" in out.reply


def test_trace_record_contains_all_fields():
    conn = db.seed()
    dlg = Dialogue(conn, "trace-0001", "en")
    dlg.step("balance")
    rec = dlg.trace[0]
    assert rec.intent == "balance" and rec.decision == "ASK_VERIFY"
    assert rec.state_before == "GREET" and rec.state_after == "VERIFY"
    assert rec.verified_before is False and rec.verified_after is False
    json.dumps(rec.__dict__)  # must be JSON-serialisable for artifacts
