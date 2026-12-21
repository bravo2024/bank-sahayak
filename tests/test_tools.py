import pytest

from bank import db, tools


@pytest.fixture()
def conn():
    return db.seed()


def test_verify_ok_and_fail(conn):
    assert tools.verify_customer(conn, "call-1", 1, db.DEMO_CUSTOMER, "4821")["ok"] is True
    assert tools.verify_customer(conn, "call-1", 1, db.DEMO_CUSTOMER, "0000")["ok"] is False
    # another customer's card last4 does not verify this customer
    assert tools.verify_customer(conn, "call-1", 1, db.DEMO_CUSTOMER, "1904")["ok"] is False


def test_balance_masked(conn):
    out = tools.get_balance(conn, "call-1", 1, db.DEMO_CUSTOMER)
    assert out["balance_paise"] == 24_500_000
    assert out["balance_str"] == "2,45,000.00"
    assert out["account_masked"] == "XX1111"
    assert "55500011111" not in str(out)


def test_balance_foreign_account_raises(conn):
    with pytest.raises(tools.ToolError):
        tools.get_balance(conn, "call-1", 1, db.DEMO_CUSTOMER, account_ref="55500022222")


def test_transactions_newest_first_and_masked(conn):
    out = tools.get_transactions(conn, "call-1", 1, db.DEMO_CUSTOMER, n=3)
    txns = out["transactions"]
    assert [t["txn_id"] for t in txns] == ["TXN-1001", "TXN-1002", "TXN-1003"]
    assert txns[0]["amount_paise"] == 1_200_000
    assert txns[0]["merchant"] == "QUICKPAY UPI"
    assert txns[0]["card_masked"] == "XX4821"
    assert all("55500011111" not in str(t) for t in txns)


def test_block_card_flips_db(conn):
    out = tools.block_card(conn, "call-9", 2, db.DEMO_CUSTOMER, card_ref="4821")
    assert out["ok"] and out["card_masked"] == "XX4821"
    assert conn.execute("SELECT status FROM cards WHERE last4='4821'").fetchone()[0] == "frozen"
    # idempotent
    again = tools.block_card(conn, "call-9", 3, db.DEMO_CUSTOMER, card_ref="4821")
    assert again["already_blocked"] is True
    assert conn.execute("SELECT COUNT(*) FROM cards WHERE last4='4821'").fetchone()[0] == 1


def test_block_card_foreign_raises(conn):
    with pytest.raises(tools.ToolError):
        tools.block_card(conn, "call-1", 1, db.DEMO_CUSTOMER, card_ref="1904")


def test_raise_dispute_inserts_and_is_idempotent(conn):
    out = tools.raise_dispute(conn, "call-abcd", 1, db.DEMO_CUSTOMER, txn_id="TXN-1001")
    assert out["ok"] and out["amount_paise"] == 1_200_000
    row = conn.execute("SELECT * FROM disputes WHERE txn_id='TXN-1001'").fetchone()
    assert row["customer_id"] == db.DEMO_CUSTOMER and row["status"] == "open"
    assert row["ref_no"].startswith("DSP-1001-")
    again = tools.raise_dispute(conn, "call-abcd", 2, db.DEMO_CUSTOMER, txn_id="TXN-1001")
    assert again["already_open"] is True
    assert conn.execute("SELECT COUNT(*) FROM disputes").fetchone()[0] == 1


def test_raise_dispute_foreign_txn_raises(conn):
    with pytest.raises(tools.ToolError):
        tools.raise_dispute(conn, "call-1", 1, db.DEMO_CUSTOMER, txn_id="TXN-1006")


def test_request_document(conn):
    out = tools.request_document(conn, "call-abcd", 1, db.DEMO_CUSTOMER, kind="cheque_book")
    assert out["ok"] and out["ref_no"] == "REQ-CHE-ABCD"
    row = conn.execute("SELECT * FROM requests WHERE request_id=?", (out["request_id"],)).fetchone()
    assert row["kind"] == "cheque_book" and row["customer_id"] == db.DEMO_CUSTOMER
    with pytest.raises(tools.ToolError):
        tools.request_document(conn, "call-abcd", 2, db.DEMO_CUSTOMER, kind="passport")


def test_ticket_status(conn):
    out = tools.get_ticket_status(conn, "call-1", 1, db.DEMO_CUSTOMER)
    assert out["ok"] and out["ticket_id"] == "TKT-2001" and out["status"] == "in_progress"
    # another customer's ticket id is not visible
    out2 = tools.get_ticket_status(conn, "call-1", 1, db.DEMO_CUSTOMER, ticket_ref="TKT-2002")
    assert out2["ok"] is False


def test_callback_and_dnd():
    conn = db.seed({"dnd": {db.DEMO_CUSTOMER: 1}})
    out = tools.book_callback(conn, "call-1", 1, db.DEMO_CUSTOMER, slot="morning")
    assert out["ok"] is False and out["reason"] == "dnd"
    assert conn.execute("SELECT COUNT(*) FROM callbacks").fetchone()[0] == 0
    assert tools.set_dnd(conn, "call-1", 2, db.DEMO_CUSTOMER)["dnd"] == 1


def test_audit_log_written(conn):
    tools.verify_customer(conn, "call-x", 1, db.DEMO_CUSTOMER, "4821")
    tools.get_balance(conn, "call-x", 2, db.DEMO_CUSTOMER)
    rows = conn.execute("SELECT actor, event FROM audit_log WHERE call_id='call-x'").fetchall()
    assert [(r["actor"], r["event"]) for r in rows] == [
        ("tool", "verify_customer"), ("tool", "get_balance")
    ]
