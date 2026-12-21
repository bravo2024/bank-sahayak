import re

from bank import db


def test_seed_creates_synthetic_rows():
    conn = db.seed()
    assert conn.execute("SELECT COUNT(*) FROM customers").fetchone()[0] == 3
    assert conn.execute("SELECT COUNT(*) FROM cards").fetchone()[0] == 4
    assert conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 12
    c = conn.execute("SELECT * FROM customers WHERE customer_id=?", (db.DEMO_CUSTOMER,)).fetchone()
    assert c["name"] == "Rohan Mehta"


def test_ids_are_fictional_shapes():
    conn = db.seed()
    for table, col in (("customers", "customer_id"), ("accounts", "account_id")):
        for row in conn.execute(f"SELECT {col} FROM {table}"):
            assert re.fullmatch(r"5\d{10}", row[0]), row[0]
    for row in conn.execute("SELECT last4 FROM cards"):
        assert re.fullmatch(r"\d{4}", row[0])


def test_no_real_pii_shapes_in_database():
    conn = db.seed()
    dump = "\n".join(str(tuple(r)) for t in ("customers", "accounts", "cards", "transactions", "tickets")
                     for r in conn.execute(f"SELECT * FROM {t}"))
    # no 12-digit Aadhaar, no PAN, no 16-digit card number, no CVV/PIN columns
    assert not re.search(r"\b\d{12}\b", dump)
    assert not re.search(r"\b[A-Z]{5}\d{4}[A-Z]\b", dump)
    assert not re.search(r"\b\d{16}\b", dump)
    cols = {r[1] for t in ("customers", "accounts", "cards", "transactions") for r in conn.execute(f"PRAGMA table_info({t})")}
    for forbidden in ("pan", "aadhaar", "aadhar", "cvv", "pin", "otp", "card_number"):
        assert forbidden not in cols


def test_overrides_apply():
    conn = db.seed({"dnd": {db.DEMO_CUSTOMER: 1}, "card_status": {(db.DEMO_CUSTOMER, "4821"): "frozen"}})
    assert conn.execute("SELECT dnd FROM customers WHERE customer_id=?", (db.DEMO_CUSTOMER,)).fetchone()[0] == 1
    assert conn.execute("SELECT status FROM cards WHERE last4='4821'").fetchone()[0] == "frozen"


def test_inr_indian_grouping():
    assert db.inr(1_200_000) == "12,000.00"
    assert db.inr(24_500_000) == "2,45,000.00"
    assert db.inr(1_500_000) == "15,000.00"
    assert db.inr(100_000_000) == "10,00,000.00"


def test_mask_tail():
    assert db.mask_tail("4821") == "XX4821"
    assert db.mask_tail("55500011111") == "XX1111"


def test_connection_is_usable_from_another_thread():
    """Streamlit reruns on different threads; the session connection must survive that."""
    import threading

    conn = db.seed()
    result = {}

    def work():
        try:
            from bank.policy import Dialogue
            dlg = Dialogue(conn, call_id="thread-0001", language="en")
            dlg.step("hello")
            result["ok"] = dlg.trace[0].decision == "GREET"
        except Exception as exc:  # noqa: BLE001
            result["error"] = f"{type(exc).__name__}: {exc}"

    t = threading.Thread(target=work)
    t.start()
    t.join(timeout=10)
    assert "error" not in result, result.get("error")
    assert result.get("ok") is True
