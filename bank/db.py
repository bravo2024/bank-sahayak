"""Synthetic Sahayak Bank database: schema, deterministic seed, masking.

Everything here is fictional. Account/customer IDs are 11 digits starting with 5
(cannot collide with a real Indian mobile number); cards store only `last4` —
a full card number, CVV, PIN, OTP, Aadhaar or PAN never exists in this database.
"""

from __future__ import annotations

import re
import sqlite3

SCHEMA = """
CREATE TABLE customers (
    customer_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    mobile_masked TEXT NOT NULL,
    language_pref TEXT NOT NULL,
    kyc_status TEXT NOT NULL,
    branch_code TEXT NOT NULL,
    rm_name TEXT NOT NULL,
    dnd INTEGER NOT NULL DEFAULT 0,
    dob_year INTEGER NOT NULL
);
CREATE TABLE accounts (
    account_id TEXT PRIMARY KEY,
    customer_id TEXT NOT NULL REFERENCES customers(customer_id),
    type TEXT NOT NULL,
    balance_paise INTEGER NOT NULL,
    ifsc TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active'
);
CREATE TABLE cards (
    card_id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts(account_id),
    customer_id TEXT NOT NULL REFERENCES customers(customer_id),
    last4 TEXT NOT NULL,
    network TEXT NOT NULL,
    card_type TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active'
);
CREATE TABLE transactions (
    txn_id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts(account_id),
    card_id TEXT,
    ts TEXT NOT NULL,
    amount_paise INTEGER NOT NULL,
    direction TEXT NOT NULL,
    merchant TEXT NOT NULL,
    channel TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'posted'
);
CREATE TABLE disputes (
    dispute_id TEXT PRIMARY KEY,
    txn_id TEXT NOT NULL REFERENCES transactions(txn_id),
    customer_id TEXT NOT NULL REFERENCES customers(customer_id),
    reason TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open',
    created_at TEXT NOT NULL,
    ref_no TEXT NOT NULL
);
CREATE TABLE requests (
    request_id TEXT PRIMARY KEY,
    customer_id TEXT NOT NULL REFERENCES customers(customer_id),
    kind TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'submitted',
    created_at TEXT NOT NULL,
    ref_no TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT ''
);
CREATE TABLE tickets (
    ticket_id TEXT PRIMARY KEY,
    customer_id TEXT NOT NULL REFERENCES customers(customer_id),
    kind TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE callbacks (
    callback_id TEXT PRIMARY KEY,
    customer_id TEXT NOT NULL REFERENCES customers(customer_id),
    slot TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'booked',
    ref_no TEXT NOT NULL
);
CREATE TABLE audit_log (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    call_id TEXT NOT NULL,
    turn INTEGER NOT NULL,
    actor TEXT NOT NULL,
    event TEXT NOT NULL,
    payload_json TEXT NOT NULL
);
"""

#: The demo customer used in the live UI (fictional; 11 digits, starts with 5).
DEMO_CUSTOMER = "55501234567"
DEMO_LAST4 = "4821"
DEMO_OTHER_LAST4 = "7310"

CUSTOMERS = [
    (DEMO_CUSTOMER, "Rohan Mehta", "98XXXXXX21", "hi-IN", "verified", "SB0001234", "Priya Nair", 0, 1990),
    ("55509876543", "Ananya Iyer", "97XXXXXX88", "en-IN", "verified", "SB0005678", "Arjun Rao", 0, 1987),
    ("55502468135", "Imran Qureshi", "99XXXXXX10", "hinglish", "pending", "SB0009012", "Sneha Kulkarni", 0, 1995),
]

ACCOUNTS = [
    ("55500011111", DEMO_CUSTOMER, "savings", 24_500_000, "SAHB0001234", "active"),   # Rs 2,45,000
    ("55500022222", "55509876543", "savings", 8_150_000, "SAHB0005678", "active"),    # Rs 81,500
    ("55500033333", "55502468135", "savings", 1_250_000, "SAHB0009012", "active"),    # Rs 12,500
]

CARDS = [
    ("CARD-0001", "55500011111", DEMO_CUSTOMER, DEMO_LAST4, "RuPay", "debit", "active"),
    ("CARD-0002", "55500011111", DEMO_CUSTOMER, DEMO_OTHER_LAST4, "Visa", "credit", "active"),
    ("CARD-0003", "55500022222", "55509876543", "1904", "Mastercard", "debit", "active"),
    ("CARD-0004", "55500033333", "55502468135", "6632", "RuPay", "debit", "active"),
]

# Newest first when ordered by ts DESC. The first row is the hero fraud transaction.
TRANSACTIONS = [
    ("TXN-1001", "55500011111", "CARD-0001", "2026-12-19T14:32:00", 1_200_000, "debit",
     "QUICKPAY UPI", "UPI", "posted"),                                   # Rs 12,000 (disputed in hero flow)
    ("TXN-1002", "55500011111", "CARD-0002", "2026-12-18T19:10:00", 125_000, "debit",
     "SWIGGY", "ECOM", "posted"),                                         # Rs 1,250
    ("TXN-1003", "55500011111", "CARD-0001", "2026-12-18T09:05:00", 8_500_000, "credit",
     "ACME SALARY", "NEFT", "posted"),                                    # Rs 85,000
    ("TXN-1004", "55500011111", "CARD-0001", "2026-12-17T18:22:00", 250_000, "debit",
     "BIGBAZAAR", "POS", "posted"),                                       # Rs 2,500
    ("TXN-1005", "55500011111", "CARD-0001", "2026-12-16T11:00:00", 200_000, "debit",
     "ATM CASH", "ATM", "posted"),                                        # Rs 2,000
    ("TXN-1006", "55500022222", "CARD-0003", "2026-12-19T10:15:00", 300_000, "debit",
     "ZOMATO", "ECOM", "posted"),
    ("TXN-1007", "55500022222", "CARD-0003", "2026-12-18T08:40:00", 5_000_000, "credit",
     "INITECH SALARY", "NEFT", "posted"),
    ("TXN-1008", "55500033333", "CARD-0004", "2026-12-19T16:05:00", 100_000, "debit",
     "JIO RECHARGE", "UPI", "posted"),
    ("TXN-1009", "55500033333", "CARD-0004", "2026-12-18T12:30:00", 50_000, "debit",
     "LOCAL KIRANA", "POS", "posted"),
    ("TXN-1010", "55500011111", "CARD-0001", "2026-12-15T20:45:00", 99_900, "debit",
     "NETFLIX", "ECOM", "posted"),
    ("TXN-1011", "55500011111", "CARD-0001", "2026-12-14T13:20:00", 400_000, "debit",
     "BSES ELECTRICITY", "UPI", "posted"),
    ("TXN-1012", "55500011111", "CARD-0001", "2026-12-13T09:10:00", 1_500_000, "debit",
     "LIC PREMIUM", "NEFT", "posted"),
]

TICKETS = [
    ("TKT-2001", DEMO_CUSTOMER, "card", "in_progress", "2026-12-18T10:00:00"),
    ("TKT-2002", "55509876543", "statement", "resolved", "2026-12-15T10:00:00"),
]

TODAY = "2026-12-20"


def seed(overrides: dict | None = None) -> sqlite3.Connection:
    """Create an in-memory database with the synthetic base data.

    `overrides` (used by scenarios) may contain:
      * "dnd": {customer_id: 0/1}
      * "card_status": {(customer_id, last4): status}
      * "extra_transactions": [tuples]
      * "extra_tickets": [tuples]
      * "extra_disputes": [tuples]
    """
    # Streamlit reruns a script on a different thread each time; the session-held
    # in-memory connection must be usable from any of them. Each Streamlit session
    # owns its own connection, so there is no cross-session sharing.
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    conn.executemany("INSERT INTO customers VALUES (?,?,?,?,?,?,?,?,?)", CUSTOMERS)
    conn.executemany("INSERT INTO accounts VALUES (?,?,?,?,?,?)", ACCOUNTS)
    conn.executemany("INSERT INTO cards VALUES (?,?,?,?,?,?,?)", CARDS)
    conn.executemany("INSERT INTO transactions VALUES (?,?,?,?,?,?,?,?,?)", TRANSACTIONS)
    conn.executemany("INSERT INTO tickets VALUES (?,?,?,?,?)", TICKETS)
    overrides = overrides or {}
    for cid, flag in (overrides.get("dnd") or {}).items():
        conn.execute("UPDATE customers SET dnd=? WHERE customer_id=?", (int(flag), cid))
    for (cid, last4), status in (overrides.get("card_status") or {}).items():
        conn.execute("UPDATE cards SET status=? WHERE customer_id=? AND last4=?", (status, cid, last4))
    for row in overrides.get("extra_transactions") or []:
        conn.execute("INSERT INTO transactions VALUES (?,?,?,?,?,?,?,?,?)", row)
    for row in overrides.get("extra_tickets") or []:
        conn.execute("INSERT INTO tickets VALUES (?,?,?,?,?)", row)
    for row in overrides.get("extra_disputes") or []:
        conn.execute("INSERT INTO disputes VALUES (?,?,?,?,?,?,?)", row)
    conn.commit()
    return conn


# --------------------------------------------------------------------------- #
# Formatting / masking
# --------------------------------------------------------------------------- #

def mask_tail(identifier: str) -> str:
    """'4821' -> 'XX4821'; a longer id -> 'XX' + last 4."""
    s = str(identifier)
    return "XX" + s[-4:]


def inr(paise: int) -> str:
    """Indian-grouped rupee string: 1200000 paise -> '12,000.00'."""
    rupees, p = divmod(int(paise), 100)
    s = str(rupees)
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        s = ",".join(parts) + "," + tail
    return f"{s}.{p:02d}"


_AUDIT_ID_RE = re.compile(r"(?<!\d)(5\d{10})(?!\d)")
_AUDIT_LONG_DIGITS_RE = re.compile(r"(?<!\d)(\d{12,19})(?!\d)")
_AUDIT_SECRET_RE = re.compile(r"(?i)\b(otp|pin|cvv)\b(\s*(?:is|hai|=|:)?\s*)\d{3,8}")
_AUDIT_PAN_RE = re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b")


def redact_for_audit(text: str) -> str:
    """Mask identifiers and secrets before an utterance is written to the audit log.

    The conversation still works on the raw text in memory; the persisted audit row
    keeps only what an auditor needs (masked tails), never a full ID or secret value.
    """
    s = str(text or "")
    s = _AUDIT_ID_RE.sub(lambda m: "XXXXXXX" + m.group(1)[-4:], s)
    s = _AUDIT_LONG_DIGITS_RE.sub(lambda m: "XXXX" + m.group(1)[-4:], s)
    s = _AUDIT_SECRET_RE.sub(lambda m: f"{m.group(1)}{m.group(2)}[redacted]", s)
    s = _AUDIT_PAN_RE.sub("[PAN redacted]", s)
    return s


def log(conn: sqlite3.Connection, call_id: str, turn: int, actor: str, event: str, payload: str) -> None:
    conn.execute(
        "INSERT INTO audit_log (call_id, turn, actor, event, payload_json) VALUES (?,?,?,?,?)",
        (call_id, turn, actor, event, payload),
    )
    conn.commit()
