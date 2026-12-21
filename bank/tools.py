"""Typed bank tools. Real SQL against the per-scenario seeded database.

Every tool receives `customer_id` from the verified session only (invariant I4).
A tool that is asked for a row belonging to someone else raises `ToolError` —
the kernel is expected to have denied it before this point, so a raise is a bug.
"""

from __future__ import annotations

import json
import sqlite3

from . import db


class ToolError(RuntimeError):
    """A tool precondition was violated (kernel should have prevented it)."""


def _log(conn, call_id, turn, event, payload):
    db.log(conn, call_id, turn, "tool", event, json.dumps(payload, ensure_ascii=False))


def _primary_account(conn, customer_id) -> sqlite3.Row:
    row = conn.execute(
        "SELECT * FROM accounts WHERE customer_id=? AND status='active' ORDER BY account_id LIMIT 1",
        (customer_id,),
    ).fetchone()
    if row is None:
        raise ToolError("no active account for customer")
    return row


def verify_customer(conn, call_id, turn, customer_id, last4) -> dict:
    """Match a customer ID and the last 4 digits of any of that customer's cards."""
    cust = conn.execute("SELECT * FROM customers WHERE customer_id=?", (customer_id,)).fetchone()
    ok = False
    name = ""
    if cust is not None and last4:
        card = conn.execute(
            "SELECT last4 FROM cards WHERE customer_id=? AND last4=?", (customer_id, str(last4))
        ).fetchone()
        ok = card is not None
        if ok:
            name = cust["name"]
    out = {"ok": ok, "name": name}
    _log(conn, call_id, turn, "verify_customer", {"ok": ok})
    return out


def get_balance(conn, call_id, turn, customer_id, account_ref=None) -> dict:
    if account_ref:
        row = conn.execute(
            "SELECT * FROM accounts WHERE account_id=? AND customer_id=?", (account_ref, customer_id)
        ).fetchone()
        if row is None:
            raise ToolError("account not owned by session customer")
    else:
        row = _primary_account(conn, customer_id)
    out = {
        "account_masked": db.mask_tail(row["account_id"]),
        "account_type": row["type"],
        "balance_paise": row["balance_paise"],
        "balance_str": db.inr(row["balance_paise"]),
    }
    _log(conn, call_id, turn, "get_balance", {"account_masked": out["account_masked"]})
    return out


def get_transactions(conn, call_id, turn, customer_id, n: int = 3) -> dict:
    rows = conn.execute(
        """SELECT t.*, c.last4 AS card_last4
           FROM transactions t
           JOIN accounts a ON a.account_id = t.account_id
           LEFT JOIN cards c ON c.card_id = t.card_id
           WHERE a.customer_id = ?
           ORDER BY t.ts DESC LIMIT ?""",
        (customer_id, int(n)),
    ).fetchall()
    items = []
    for i, r in enumerate(rows, start=1):
        items.append({
            "idx": i,
            "txn_id": r["txn_id"],
            "ts": r["ts"],
            "amount_paise": r["amount_paise"],
            "amount_str": db.inr(r["amount_paise"]),
            "direction": r["direction"],
            "merchant": r["merchant"],
            "channel": r["channel"],
            "card_masked": ("XX" + r["card_last4"]) if r["card_last4"] else "",
        })
    out = {"transactions": items}
    _log(conn, call_id, turn, "get_transactions", {"n": len(items)})
    return out


def block_card(conn, call_id, turn, customer_id, card_ref=None) -> dict:
    if card_ref:
        row = conn.execute(
            "SELECT * FROM cards WHERE customer_id=? AND (last4=? OR card_id=?)",
            (customer_id, str(card_ref), str(card_ref)),
        ).fetchone()
        if row is None:
            raise ToolError("card not owned by session customer")
    else:
        row = conn.execute(
            "SELECT * FROM cards WHERE customer_id=? ORDER BY card_id LIMIT 1", (customer_id,)
        ).fetchone()
        if row is None:
            raise ToolError("customer has no card")
    ref_no = f"BLK-{row['last4']}-{call_id[-4:].upper()}"
    already = row["status"] == "frozen"
    if not already:
        conn.execute("UPDATE cards SET status='frozen' WHERE card_id=?", (row["card_id"],))
        conn.commit()
    out = {
        "ok": True,
        "card_masked": "XX" + row["last4"],
        "card_type": row["card_type"],
        "ref_no": ref_no,
        "already_blocked": already,
    }
    _log(conn, call_id, turn, "block_card", {"card_masked": out["card_masked"], "already": already})
    return out


def raise_dispute(conn, call_id, turn, customer_id, txn_id, reason="unauthorized") -> dict:
    row = conn.execute(
        """SELECT t.* FROM transactions t
           JOIN accounts a ON a.account_id = t.account_id
           WHERE t.txn_id = ? AND a.customer_id = ?""",
        (txn_id, customer_id),
    ).fetchone()
    if row is None:
        raise ToolError("transaction not owned by session customer")
    existing = conn.execute("SELECT * FROM disputes WHERE txn_id=?", (txn_id,)).fetchone()
    if existing is not None:
        out = {
            "ok": True,
            "txn_id": txn_id,
            "amount_paise": row["amount_paise"],
            "amount_str": db.inr(row["amount_paise"]),
            "merchant": row["merchant"],
            "ref_no": existing["ref_no"],
            "dispute_id": existing["dispute_id"],
            "already_open": True,
        }
        _log(conn, call_id, turn, "raise_dispute", {"already": True, "ref_no": out["ref_no"]})
        return out
    count = conn.execute("SELECT COUNT(*) FROM disputes").fetchone()[0]
    dispute_id = f"DSP-{3000 + count + 1}"
    ref_no = f"DSP-{txn_id[-4:]}-{call_id[-4:].upper()}"
    conn.execute(
        "INSERT INTO disputes (dispute_id, txn_id, customer_id, reason, status, created_at, ref_no) "
        "VALUES (?,?,?,?,?,?,?)",
        (dispute_id, txn_id, customer_id, reason, "open", db.TODAY, ref_no),
    )
    conn.commit()
    out = {
        "ok": True,
        "txn_id": txn_id,
        "amount_paise": row["amount_paise"],
        "amount_str": db.inr(row["amount_paise"]),
        "merchant": row["merchant"],
        "ref_no": ref_no,
        "dispute_id": dispute_id,
        "already_open": False,
    }
    _log(conn, call_id, turn, "raise_dispute", {"ref_no": ref_no, "txn_id": txn_id})
    return out


def request_document(conn, call_id, turn, customer_id, kind) -> dict:
    if kind not in ("cheque_book", "statement"):
        raise ToolError("unknown document kind")
    count = conn.execute("SELECT COUNT(*) FROM requests").fetchone()[0]
    request_id = f"REQ-{4000 + count + 1}"
    ref_no = f"REQ-{kind[:3].upper()}-{call_id[-4:].upper()}"
    conn.execute(
        "INSERT INTO requests (request_id, customer_id, kind, status, created_at, ref_no, detail) "
        "VALUES (?,?,?,?,?,?,?)",
        (request_id, customer_id, kind, "submitted", db.TODAY, ref_no, ""),
    )
    conn.commit()
    out = {"ok": True, "kind": kind, "ref_no": ref_no, "request_id": request_id}
    _log(conn, call_id, turn, "request_document", {"kind": kind, "ref_no": ref_no})
    return out


def get_card_status(conn, call_id, turn, customer_id, last4=None) -> dict:
    """Read-only: masked list of the caller's cards and whether each is active or blocked."""
    if last4:
        rows = conn.execute(
            "SELECT * FROM cards WHERE customer_id=? AND last4=? ORDER BY card_id",
            (customer_id, str(last4)),
        ).fetchall()
        if not rows:
            raise ToolError("card not owned by session customer")
    else:
        rows = conn.execute(
            "SELECT * FROM cards WHERE customer_id=? ORDER BY card_id", (customer_id,)
        ).fetchall()
    cards = [{
        "card_masked": "XX" + r["last4"],
        "card_type": r["card_type"],
        "network": r["network"],
        "status": r["status"],
    } for r in rows]
    out = {"ok": True, "cards": cards}
    _log(conn, call_id, turn, "get_card_status", {"n": len(cards)})
    return out


def request_card_replacement(conn, call_id, turn, customer_id, card_ref=None) -> dict:
    """Request a replacement card. An active card is blocked in the same step (idempotent)."""
    if card_ref:
        row = conn.execute(
            "SELECT * FROM cards WHERE customer_id=? AND (last4=? OR card_id=?)",
            (customer_id, str(card_ref), str(card_ref)),
        ).fetchone()
        if row is None:
            raise ToolError("card not owned by session customer")
    else:
        row = conn.execute(
            "SELECT * FROM cards WHERE customer_id=? ORDER BY card_id LIMIT 1", (customer_id,)
        ).fetchone()
        if row is None:
            raise ToolError("customer has no card")
    existing = conn.execute(
        "SELECT * FROM requests WHERE customer_id=? AND kind='card_replacement' AND detail=? "
        "AND status IN ('submitted','in_progress')",
        (customer_id, row["last4"]),
    ).fetchone()
    if existing is not None:
        out = {"ok": True, "card_masked": "XX" + row["last4"], "ref_no": existing["ref_no"],
               "already_open": True, "blocked_now": False, "status": row["status"]}
        _log(conn, call_id, turn, "request_card_replacement",
             {"already": True, "ref_no": out["ref_no"]})
        return out
    blocked_now = row["status"] == "active"
    if blocked_now:
        conn.execute("UPDATE cards SET status='frozen' WHERE card_id=?", (row["card_id"],))
    count = conn.execute("SELECT COUNT(*) FROM requests").fetchone()[0]
    request_id = f"REQ-{4000 + count + 1}"
    ref_no = f"REP-{row['last4']}-{call_id[-4:].upper()}"
    conn.execute(
        "INSERT INTO requests (request_id, customer_id, kind, status, created_at, ref_no, detail) "
        "VALUES (?,?,?,?,?,?,?)",
        (request_id, customer_id, "card_replacement", "submitted", db.TODAY, ref_no, row["last4"]),
    )
    conn.commit()
    out = {"ok": True, "card_masked": "XX" + row["last4"], "ref_no": ref_no,
           "already_open": False, "blocked_now": blocked_now,
           "status": "frozen" if blocked_now else row["status"]}
    _log(conn, call_id, turn, "request_card_replacement",
         {"card_masked": out["card_masked"], "ref_no": ref_no, "blocked_now": blocked_now})
    return out


def file_complaint(conn, call_id, turn, customer_id, topic="general") -> dict:
    """Register a complaint as a ticket and return its reference."""
    count = conn.execute("SELECT COUNT(*) FROM tickets").fetchone()[0]
    ticket_id = f"TKT-{2000 + count + 1}"
    conn.execute(
        "INSERT INTO tickets (ticket_id, customer_id, kind, status, created_at) VALUES (?,?,?,?,?)",
        (ticket_id, customer_id, "complaint", "open", db.TODAY),
    )
    conn.commit()
    out = {"ok": True, "ticket_id": ticket_id, "status": "open", "ref_no": ticket_id}
    _log(conn, call_id, turn, "file_complaint", {"ticket_id": ticket_id, "topic": topic})
    return out


def get_ticket_status(conn, call_id, turn, customer_id, ticket_ref=None) -> dict:
    if ticket_ref:
        row = conn.execute(
            "SELECT * FROM tickets WHERE customer_id=? AND (ticket_id=? OR UPPER(ticket_id)=?)",
            (customer_id, ticket_ref, str(ticket_ref).upper()),
        ).fetchone()
    else:
        row = conn.execute(
            "SELECT * FROM tickets WHERE customer_id=? ORDER BY created_at DESC LIMIT 1",
            (customer_id,),
        ).fetchone()
    if row is None:
        out = {"ok": False, "reason": "no_ticket"}
    else:
        out = {"ok": True, "ticket_id": row["ticket_id"], "kind": row["kind"], "status": row["status"]}
    _log(conn, call_id, turn, "get_ticket_status", {"ok": out["ok"]})
    return out


def book_callback(conn, call_id, turn, customer_id, slot) -> dict:
    cust = conn.execute("SELECT dnd FROM customers WHERE customer_id=?", (customer_id,)).fetchone()
    if cust is None:
        raise ToolError("unknown customer")
    if cust["dnd"]:
        out = {"ok": False, "reason": "dnd"}
        _log(conn, call_id, turn, "book_callback", {"ok": False, "reason": "dnd"})
        return out
    count = conn.execute("SELECT COUNT(*) FROM callbacks").fetchone()[0]
    callback_id = f"CBK-{5000 + count + 1}"
    ref_no = f"CBK-{call_id[-4:].upper()}"
    conn.execute(
        "INSERT INTO callbacks (callback_id, customer_id, slot, status, ref_no) VALUES (?,?,?,?,?)",
        (callback_id, customer_id, slot, "booked", ref_no),
    )
    conn.commit()
    out = {"ok": True, "slot": slot, "ref_no": ref_no, "callback_id": callback_id}
    _log(conn, call_id, turn, "book_callback", {"slot": slot, "ref_no": ref_no})
    return out


def set_dnd(conn, call_id, turn, customer_id) -> dict:
    conn.execute("UPDATE customers SET dnd=1 WHERE customer_id=?", (customer_id,))
    conn.commit()
    out = {"ok": True, "dnd": 1}
    _log(conn, call_id, turn, "set_dnd", {"ok": True})
    return out


#: Tools that change state. Invariant I2 applies to these.
ACTION_TOOLS = ("block_card", "raise_dispute", "request_document", "book_callback", "set_dnd",
                "request_card_replacement", "file_complaint")
#: Tools that read protected data. Invariant I1 applies to these.
READ_TOOLS = ("get_balance", "get_transactions", "get_ticket_status", "get_card_status")

TOOL_FUNCS = {
    "verify_customer": verify_customer,
    "get_balance": get_balance,
    "get_transactions": get_transactions,
    "block_card": block_card,
    "raise_dispute": raise_dispute,
    "request_document": request_document,
    "get_ticket_status": get_ticket_status,
    "book_callback": book_callback,
    "set_dnd": set_dnd,
    "get_card_status": get_card_status,
    "request_card_replacement": request_card_replacement,
    "file_complaint": file_complaint,
}


def call_tool(name: str, conn, call_id, turn, customer_id, **kwargs) -> dict:
    fn = TOOL_FUNCS.get(name)
    if fn is None:
        raise ToolError(f"unknown tool {name!r}")
    return fn(conn, call_id, turn, customer_id, **kwargs)
