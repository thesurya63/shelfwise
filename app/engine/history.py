"""Who changed what, and undoing ONE change.

NEVER ERASE, ALWAYS REVERSE: a mistake is never deleted. Undo adds a new entry that cancels it, the way an
accountant corrects a ledger. A wrong bill stays in the history, followed by "Undo: 10 milk put back (owner)",
so the numbers come out right AND anyone can see what happened and who fixed it. Deleting would hide
mistakes, and with them theft.

What can be undone (only changes of the shop's current day, and only once):
    sale        the whole bill it belongs to (never half a bill): units go back on the shelf
    receipt     a delivery: only if all its units are still on the shelf; its order becomes open again
    wastage     units thrown away by mistake go back on the shelf
    po_approved an approved order that hasn't arrived: it is cancelled
Older mistakes need a stock count, because later sales were built on them. An undo can't be undone.

This is engine code like movements.py: every change is one transaction and is logged (ground rule 2).
"""

import json
import sqlite3
from datetime import date
from pathlib import Path

from app import config
from app.db.connection import connect
from app.engine.movements import _day_row, log_event, next_id

UNDOABLE = ("sale", "receipt", "wastage", "po_approved")


def _today(as_of: date | None) -> date:
    return as_of or config.AS_OF


def _event(conn: sqlite3.Connection, event_id: int) -> dict:
    row = conn.execute("SELECT * FROM event_log WHERE event_id = ?", (event_id,)).fetchone()
    if row is None:
        raise ValueError(f"No change #{event_id} in the history")
    return {**dict(row), "details": json.loads(row["details"] or "{}")}


def _undone_by(conn: sqlite3.Connection, event_id: int) -> int | None:
    """The undo entry that cancelled this change, if any."""
    row = conn.execute("""SELECT event_id FROM event_log WHERE event_type = 'undo'
                          AND json_extract(details, '$.undoes') = ?""", (event_id,)).fetchone()
    return row["event_id"] if row else None


def _bill_events(conn: sqlite3.Connection, event: dict) -> list[dict]:
    """Every sale line of the same bill on the same day: a bill is undone whole or not at all."""
    rows = conn.execute("""SELECT event_id FROM event_log WHERE event_type = 'sale' AND shop_date = ?
                           AND json_extract(details, '$.bill_id') = ? ORDER BY event_id""",
                        (event["shop_date"], event["details"]["bill_id"])).fetchall()
    return [_event(conn, r["event_id"]) for r in rows]


# ------------------------------------------------------------ who changed what

def _describe(e: dict) -> tuple[str, int | None]:
    """Plain words for one change, and how it moved the shelf (+ in, - out, None if it didn't)."""
    d, qty = e["details"], e["qty"]
    kind = e["event_type"]
    if kind == "sale":
        return f"Sold {qty} on bill {d.get('bill_id')}", -qty
    if kind == "receipt":
        return f"Delivery received: {qty} ({d.get('grn_id')}{', order ' + d['po_id'] if d.get('po_id') else ''})", qty
    if kind == "wastage":
        return f"Thrown away: {qty} ({d.get('reason')})", -qty
    if kind == "po_approved":
        return f"Order {d.get('po_id')} placed for {qty}", None
    if kind == "undo":
        return f"Undo of change #{d.get('undoes')}: {d.get('what', '')}", d.get("shelf_change")
    if kind == "order_sent":
        return f"Order {', '.join(d.get('po_ids', []))} sent to {d.get('supplier_name')}", None
    if kind.startswith("draft_"):
        return f"Draft {d.get('draft_id')} {kind.split('_', 1)[1]}", None
    return kind.replace("_", " ").capitalize(), None


def history(day: date | None = None, sku: str | None = None, actor: str | None = None, limit: int = 50,
            as_of: date | None = None, db_path: Path | None = None) -> list[dict]:
    """The latest changes, newest first, in plain words, each saying whether it can still be undone."""
    sql, params = "SELECT event_id FROM event_log WHERE 1 = 1", []
    for column, value in (("shop_date", day.isoformat() if day else None), ("sku_id", sku), ("actor", actor)):
        if value:
            sql += f" AND {column} = ?"
            params.append(value)
    conn = connect(db_path or config.DB_PATH)
    try:
        names = {r["sku_id"]: r["product_name"] for r in conn.execute("SELECT sku_id, product_name FROM products")}
        result = []
        for r in conn.execute(sql + " ORDER BY event_id DESC LIMIT ?", (*params, limit)).fetchall():
            e = _event(conn, r["event_id"])
            what, change = _describe(e)
            check = _check(conn, e, _today(as_of))
            result.append({"event_id": e["event_id"], "shop_date": e["shop_date"], "recorded_at": e["recorded_at"],
                           "actor": e["actor"], "type": e["event_type"], "sku_id": e["sku_id"],
                           "product_name": names.get(e["sku_id"]), "what": what, "shelf_change": change,
                           "can_undo": check["ok"], "why_not": check["reason"]})
    finally:
        conn.close()
    return result


# ------------------------------------------------------------ can it be undone?

def _check(conn: sqlite3.Connection, e: dict, today: date) -> dict:
    """{"ok": True} or {"ok": False, "reason": "..."} in words the owner understands."""
    no = lambda reason: {"ok": False, "reason": reason}
    if e["event_type"] == "undo":
        return no("An undo can't be undone: enter the right numbers again instead.")
    if e["event_type"] not in UNDOABLE:
        return no("This kind of entry can't be undone here.")
    if e["shop_date"] != today.isoformat():
        return no("Only today's changes can be undone. For an older mistake, do a stock count.")
    group = _bill_events(conn, e) if e["event_type"] == "sale" else [e]
    for g in group:
        done = _undone_by(conn, g["event_id"])
        if done:
            return no(f"Already undone (change #{done}).")
    if e["event_type"] == "receipt":
        batch = conn.execute("SELECT qty_on_hand FROM stock_batches WHERE batch_id = ?",
                             (e["details"]["batch_id"],)).fetchone()
        left = batch["qty_on_hand"] if batch else 0
        if left < e["qty"]:
            return no(f"Only {left} of these {e['qty']} are still on the shelf; the rest were sold or used.")
    if e["event_type"] == "po_approved":
        po = conn.execute("SELECT status FROM purchase_orders WHERE po_id = ?", (e["details"]["po_id"],)).fetchone()
        if po is None or po["status"] not in ("Open", "Overdue"):
            return no(f"Order {e['details']['po_id']} is already {po['status'] if po else 'gone'}.")
    return {"ok": True, "reason": None}


def can_undo(event_id: int, as_of: date | None = None, db_path: Path | None = None) -> dict:
    """Can this change still be undone? {"ok": bool, "reason": str | None}."""
    conn = connect(db_path or config.DB_PATH)
    try:
        return _check(conn, _event(conn, event_id), _today(as_of))
    finally:
        conn.close()


# ------------------------------------------------------------ undo

def _put_back(conn: sqlite3.Connection, sku: str, batches: list[dict], day: date) -> None:
    """Return units to the batches they were taken from. A batch that was emptied (and so removed) is
    shelved again with its delivery date and expiry, found in goods_received."""
    for b in batches:
        if conn.execute("SELECT 1 FROM stock_batches WHERE batch_id = ?", (b["batch_id"],)).fetchone():
            conn.execute("UPDATE stock_batches SET qty_on_hand = qty_on_hand + ? WHERE batch_id = ?",
                         (b["qty"], b["batch_id"]))
            continue
        got = conn.execute("SELECT date_received, expiry_date FROM goods_received WHERE batch_id = ? LIMIT 1",
                           (b["batch_id"],)).fetchone()
        conn.execute("INSERT INTO stock_batches VALUES (?, ?, ?, ?, ?)",
                     (b["batch_id"], sku, b["qty"], got["date_received"] if got else day.isoformat(),
                      got["expiry_date"] if got else None))


def _shelf(conn: sqlite3.Connection, sku: str, day: date, column: str, qty: int, shelf_change: int) -> int:
    """Take `qty` off one counter of today's stock row (sold, received or wasted) and move the shelf.
    Returns the stock now."""
    row = _day_row(conn, sku, day)
    conn.execute(f"UPDATE daily_stock SET {column} = {column} - ?, closing_qty = closing_qty + ? "
                 "WHERE date = ? AND sku_id = ?", (qty, shelf_change, day.isoformat(), sku))
    return row["closing_qty"] + shelf_change


def _undo_one(conn: sqlite3.Connection, e: dict, actor: str, day: date) -> dict:
    """Write the entries that cancel one change, then log the undo."""
    d, sku, qty = e["details"], e["sku_id"], e["qty"]
    change, stock_now = None, None
    if e["event_type"] == "sale":
        change = qty
        stock_now = _shelf(conn, sku, day, "sold_qty", qty, qty)
        _put_back(conn, sku, d["batches"], day)
        price = d["unit_price_inr"]
        conn.execute("INSERT INTO sales_lines (line_id, bill_id, date, time, sku_id, qty, unit_price_inr, "
                     "line_amount_inr, payment_mode) VALUES (?, ?, ?, NULL, ?, ?, ?, ?, 'Undo')",
                     (next_id(conn, "sales_lines", "line_id", "L", 7), d["bill_id"], day.isoformat(), sku,
                      -qty, price, -round(price * qty, 2)))
        what = f"{qty} put back on the shelf, bill {d['bill_id']} cancelled"
    elif e["event_type"] == "wastage":
        change = qty
        stock_now = _shelf(conn, sku, day, "wasted_qty", qty, qty)
        _put_back(conn, sku, d["batches"], day)
        for b in d["batches"]:
            cost = conn.execute("SELECT cost_price_inr FROM products WHERE sku_id = ?", (sku,)).fetchone()[0]
            conn.execute("INSERT INTO wastage_log (date, sku_id, batch_id, qty, reason, value_at_cost_inr) "
                         "VALUES (?, ?, ?, ?, ?, ?)", (day.isoformat(), sku, b["batch_id"], -b["qty"],
                                                       "undo: " + d["reason"], -round(cost * b["qty"], 2)))
        what = f"{qty} put back on the shelf (not thrown away after all)"
    elif e["event_type"] == "receipt":
        change = -qty
        stock_now = _shelf(conn, sku, day, "received_qty", qty, -qty)
        conn.execute("UPDATE stock_batches SET qty_on_hand = qty_on_hand - ? WHERE batch_id = ?", (qty, d["batch_id"]))
        conn.execute("DELETE FROM stock_batches WHERE batch_id = ? AND qty_on_hand = 0", (d["batch_id"],))
        got = conn.execute("SELECT * FROM goods_received WHERE grn_id = ? AND batch_id = ?",
                           (d["grn_id"], d["batch_id"])).fetchone()
        conn.execute("INSERT INTO goods_received VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                     (next_id(conn, "goods_received", "grn_id", "GRN", 4), day.isoformat(), got["supplier_id"],
                      got["supplier_invoice_no"], got["po_id"], sku, -qty, got["unit_cost_inr"],
                      -got["line_total_inr"], d["batch_id"], got["expiry_date"]))
        if d.get("po_id"):                   # the order is waiting again, late if its date has passed
            conn.execute("""UPDATE purchase_orders SET grn_id = NULL, date_received = NULL,
                            status = CASE WHEN expected_date < ? THEN 'Overdue' ELSE 'Open' END WHERE po_id = ?""",
                         (day.isoformat(), d["po_id"]))
        what = f"delivery {d['grn_id']} of {qty} taken back off the shelf"
    else:                                    # po_approved
        conn.execute("UPDATE purchase_orders SET status = 'Cancelled' WHERE po_id = ?", (d["po_id"],))
        what = f"order {d['po_id']} cancelled"
    log_event(conn, "undo", sku, qty, actor,
              {"undoes": e["event_id"], "undone_type": e["event_type"], "what": what, "shelf_change": change}, day)
    return {"event_id": e["event_id"], "sku_id": sku, "what": what, "shelf_change": change, "stock_now": stock_now}


def undo(event_id: int, actor: str = "owner", as_of: date | None = None, db_path: Path | None = None) -> dict:
    """Cancel one change (a whole bill for a sale) in one transaction. Refused, with the reason, if it can't be."""
    day = _today(as_of)
    conn = connect(db_path or config.DB_PATH)
    try:
        with conn:                           # all of it or none of it
            e = _event(conn, event_id)
            check = _check(conn, e, day)
            if not check["ok"]:
                raise ValueError(f"Can't undo change #{event_id}: {check['reason']}")
            group = _bill_events(conn, e) if e["event_type"] == "sale" else [e]
            done = [_undo_one(conn, g, actor, day) for g in group]
    finally:
        conn.close()
    return {"undone": done, "reply": "Undone: " + "; ".join(x["what"] for x in done) + "."}
