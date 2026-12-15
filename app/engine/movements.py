"""The only code allowed to change stock: record a sale, a counter bill, a delivery (receipt) or wastage.
(The one exception is app/engine/history.py, which can reverse one of these changes the same day.)

Ground rule 2: agents never write to the database themselves; they call these functions.
Each function is one transaction — every table it touches changes together, or none do —
and each change writes one row to event_log, so there is always a record of who did what.
"""

from datetime import date, datetime
from pathlib import Path
import json
import sqlite3

from app import config
from app.db.connection import connect
from app.engine.reports import format_inr


# ------------------------------------------------------------ helpers

def next_id(conn: sqlite3.Connection, table: str, column: str, prefix: str, width: int) -> str:
    """Make the next ID in a series, e.g. L0018153 -> L0018154. IDs are fixed width, so MAX works."""
    last = conn.execute(f"SELECT MAX({column}) FROM {table} WHERE {column} LIKE ?", (prefix + "%",)).fetchone()[0]
    number = int(last[len(prefix):]) + 1 if last else 1
    return f"{prefix}{number:0{width}d}"


def _product(conn: sqlite3.Connection, sku: str) -> sqlite3.Row:
    """Return a product's row, or stop with a clear error if the SKU doesn't exist."""
    row = conn.execute("SELECT * FROM products WHERE sku_id = ?", (sku,)).fetchone()
    if row is None:
        raise ValueError(f"Unknown product: {sku}")
    return row


def _day_row(conn: sqlite3.Connection, sku: str, day: date) -> sqlite3.Row:
    """Return the stock-record row for (day, sku), creating it if this is the day's first change.

    A new row opens with the last known closing stock. Changing a day that is already
    in the past is refused, because every later day's opening stock was built on it.
    """
    latest = conn.execute(
        "SELECT MAX(date) FROM daily_stock WHERE sku_id = ?", (sku,)
    ).fetchone()[0]
    if latest and day.isoformat() < latest:
        raise ValueError(f"Can't change {day} for {sku}: the stock record already runs to {latest}")

    row = conn.execute("SELECT * FROM daily_stock WHERE date = ? AND sku_id = ?", (day.isoformat(), sku)).fetchone()
    if row is None:
        opening = conn.execute(
            "SELECT closing_qty FROM daily_stock WHERE sku_id = ? AND date < ? ORDER BY date DESC LIMIT 1",
            (sku, day.isoformat()),
        ).fetchone()
        opening_qty = opening["closing_qty"] if opening else 0
        conn.execute(
            "INSERT INTO daily_stock VALUES (?, ?, ?, 0, 0, 0, 0, ?)",
            (day.isoformat(), sku, opening_qty, opening_qty),
        )
        row = conn.execute("SELECT * FROM daily_stock WHERE date = ? AND sku_id = ?", (day.isoformat(), sku)).fetchone()
    return row


def _take_from_batches(conn: sqlite3.Connection, sku: str, qty: int, batch_id: str | None = None) -> list[dict]:
    """Remove `qty` units from the shelf's batches and return which batches they came from.

    Soonest expiry goes first (first-expiry-first-out), just as the shop puts the oldest
    packets at the front. If `batch_id` is given, units come from that batch only.
    A batch that reaches 0 is deleted: it's no longer on the shelf.
    """
    if batch_id:
        batches = conn.execute(
            "SELECT batch_id, qty_on_hand FROM stock_batches WHERE batch_id = ? AND sku_id = ?", (batch_id, sku)
        ).fetchall()
    else:
        batches = conn.execute(
            """SELECT batch_id, qty_on_hand FROM stock_batches WHERE sku_id = ?
               ORDER BY expiry_date IS NULL, expiry_date, received_date""",  # batches with no expiry go last
            (sku,),
        ).fetchall()
    if sum(b["qty_on_hand"] for b in batches) < qty:
        raise ValueError(f"Not enough units in the batches of {sku} to remove {qty}")

    taken, still_needed = [], qty
    for b in batches:
        if still_needed == 0:
            break
        use = min(still_needed, b["qty_on_hand"])
        if use == b["qty_on_hand"]:
            conn.execute("DELETE FROM stock_batches WHERE batch_id = ?", (b["batch_id"],))
        else:
            conn.execute("UPDATE stock_batches SET qty_on_hand = qty_on_hand - ? WHERE batch_id = ?",
                         (use, b["batch_id"]))
        taken.append({"batch_id": b["batch_id"], "qty": use})
        still_needed -= use
    return taken


def log_event(conn: sqlite3.Connection, event_type: str, sku: str | None, qty: int | None,
              actor: str, details: dict, day: date) -> None:
    """Write one row to event_log. Called inside the same transaction as the change it records."""
    conn.execute(
        "INSERT INTO event_log (shop_date, recorded_at, event_type, sku_id, qty, actor, details) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (day.isoformat(), datetime.now().isoformat(timespec="seconds"),  # real clock: audit trail only
         event_type, sku, qty, actor, json.dumps(details)),
    )


def _check_qty(qty: int) -> None:
    """Stop if the quantity isn't a whole number above zero."""
    if not isinstance(qty, int) or qty <= 0:
        raise ValueError(f"Quantity must be a whole number above 0, got {qty!r}")


# ------------------------------------------------------------ the three changes

def _sell(conn: sqlite3.Connection, sku: str, qty: int, actor: str, bill: str, day: date,
          unit_price: float | None = None, payment_mode: str | None = None) -> dict:
    """Sell one line inside an open transaction: stock down, bill line added, change logged.

    Shared by apply_sale (one line) and apply_bill (a counter bill with many lines).
    """
    _check_qty(qty)
    product = _product(conn, sku)
    row = _day_row(conn, sku, day)
    if qty > row["closing_qty"]:
        raise ValueError(f"Can't sell {qty} of {sku}: only {row['closing_qty']} on the shelf")

    price = product["selling_price_inr"] if unit_price is None else unit_price
    line_id = next_id(conn, "sales_lines", "line_id", "L", 7)
    conn.execute(
        "UPDATE daily_stock SET sold_qty = sold_qty + ?, closing_qty = closing_qty - ? "
        "WHERE date = ? AND sku_id = ?", (qty, qty, day.isoformat(), sku))
    batches = _take_from_batches(conn, sku, qty)
    conn.execute(
        "INSERT INTO sales_lines (line_id, bill_id, date, time, sku_id, qty, unit_price_inr, "
        "line_amount_inr, payment_mode) VALUES (?, ?, ?, NULL, ?, ?, ?, ?, ?)",
        (line_id, bill, day.isoformat(), sku, qty, price, round(price * qty, 2), payment_mode))
    details = {"bill_id": bill, "line_id": line_id, "unit_price_inr": price, "batches": batches}
    log_event(conn, "sale", sku, qty, actor, details, day)
    return {"sku_id": sku, "product_name": product["product_name"], "qty": qty,
            "closing_qty": row["closing_qty"] - qty, **details}


def apply_sale(sku: str, qty: int, actor: str, unit_price: float | None = None, bill_id: str | None = None,
               as_of: date | None = None, db_path: Path | None = None) -> dict:
    """Record a sale of `qty` units: stock goes down, a bill line is added, the change is logged.

    Selling more than the shelf holds is refused and nothing changes (owner's rule) — the
    gap usually means a missed delivery or a typo the owner should see.
    A sale without a bill (e.g. a voice note) gets a labelled bill ID like VOICE-2026-11-30-001.
    """
    _check_qty(qty)
    day = as_of or config.AS_OF
    conn = connect(db_path or config.DB_PATH)
    try:
        with conn:  # one transaction: commit if everything works, undo everything if anything fails
            bill = bill_id or next_id(conn, "sales_lines", "bill_id", f"VOICE-{day.isoformat()}-", 3)
            line = _sell(conn, sku, qty, actor, bill, day, unit_price)
    finally:
        conn.close()
    return {k: line[k] for k in ("sku_id", "qty", "bill_id", "line_id", "unit_price_inr", "batches")}


PAYMENT_MODES = ("Cash", "UPI", "Card", "Credit")   # Credit = the customer pays later (khata)


def apply_bill(lines: list[dict], actor: str = "counter", payment_mode: str = "Cash",
               as_of: date | None = None, db_path: Path | None = None) -> dict:
    """Bill a customer at the counter: every line sold at the shelf price, all in ONE transaction.

    The shop owner (or cashier) makes this bill themselves, so it isn't an agent draft: it changes
    stock at once. If any line is refused (e.g. 3 asked, only 2 on the shelf), the WHOLE bill is
    undone, so a half-saved bill can never happen.
    lines: [{"sku_id": "KS007", "qty": 2}, ...]; a line may carry its own "unit_price_inr" (a bill
    imported from the shop's software keeps the price it was really sold at).
    """
    if not lines:
        raise ValueError("A bill needs at least one line")
    if payment_mode not in PAYMENT_MODES:
        raise ValueError(f"Payment must be one of {', '.join(PAYMENT_MODES)}, got {payment_mode!r}")
    day = as_of or config.AS_OF
    conn = connect(db_path or config.DB_PATH)
    try:
        with conn:
            bill = next_id(conn, "sales_lines", "bill_id", "BL", 6)
            sold = [_sell(conn, line["sku_id"], line["qty"], actor, bill, day,
                          unit_price=line.get("unit_price_inr"), payment_mode=payment_mode)
                    for line in lines]
    finally:
        conn.close()
    total = round(sum(line["qty"] * line["unit_price_inr"] for line in sold), 2)
    return {"bill_id": bill, "date": day.isoformat(), "payment_mode": payment_mode, "lines": sold,
            "total_inr": total, "total_text": format_inr(total)}


def apply_receipt(sku: str, qty: int, unit_cost: float, supplier_id: str, actor: str,
                  expiry_date: date | None = None, po_id: str | None = None, invoice_no: str | None = None,
                  as_of: date | None = None, db_path: Path | None = None) -> dict:
    """Record a delivery: stock goes up, a new batch is shelved, a goods-received line is added.

    If the delivery fills an order (po_id), that order is marked Delivered.
    """
    _check_qty(qty)
    day = as_of or config.AS_OF
    conn = connect(db_path or config.DB_PATH)
    try:
        with conn:
            _product(conn, sku)
            if po_id:
                po = conn.execute("SELECT * FROM purchase_orders WHERE po_id = ?", (po_id,)).fetchone()
                if po is None or po["sku_id"] != sku or po["status"] not in ("Open", "Overdue"):
                    raise ValueError(f"{po_id} is not an open order for {sku}")

            _day_row(conn, sku, day)
            grn_id = next_id(conn, "goods_received", "grn_id", "GRN", 4)
            batch_id = next_id(conn, "goods_received", "batch_id", "B", 5)
            expiry = expiry_date.isoformat() if expiry_date else None

            conn.execute(
                "UPDATE daily_stock SET received_qty = received_qty + ?, closing_qty = closing_qty + ? "
                "WHERE date = ? AND sku_id = ?", (qty, qty, day.isoformat(), sku))
            conn.execute("INSERT INTO stock_batches VALUES (?, ?, ?, ?, ?)",
                         (batch_id, sku, qty, day.isoformat(), expiry))
            conn.execute("INSERT INTO goods_received VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (grn_id, day.isoformat(), supplier_id, invoice_no, po_id, sku, qty,
                          unit_cost, round(unit_cost * qty, 2), batch_id, expiry))
            if po_id:
                conn.execute("UPDATE purchase_orders SET status = 'Delivered', grn_id = ?, date_received = ? "
                             "WHERE po_id = ?", (grn_id, day.isoformat(), po_id))
            details = {"grn_id": grn_id, "batch_id": batch_id, "po_id": po_id, "unit_cost_inr": unit_cost}
            log_event(conn, "receipt", sku, qty, actor, details, day)
    finally:
        conn.close()
    return {"sku_id": sku, "qty": qty, **details}


def apply_wastage(sku: str, qty: int, reason: str, actor: str, batch_id: str | None = None,
                  as_of: date | None = None, db_path: Path | None = None) -> dict:
    """Record stock thrown away: stock goes down, the loss is valued at cost price and logged."""
    _check_qty(qty)
    day = as_of or config.AS_OF
    conn = connect(db_path or config.DB_PATH)
    try:
        with conn:
            product = _product(conn, sku)
            row = _day_row(conn, sku, day)
            if qty > row["closing_qty"]:
                raise ValueError(f"Can't waste {qty} of {sku}: only {row['closing_qty']} on the shelf")

            value = round(product["cost_price_inr"] * qty, 2)
            conn.execute(
                "UPDATE daily_stock SET wasted_qty = wasted_qty + ?, closing_qty = closing_qty - ? "
                "WHERE date = ? AND sku_id = ?", (qty, qty, day.isoformat(), sku))
            batches = _take_from_batches(conn, sku, qty, batch_id)
            for b in batches:  # one wastage line per batch the units came from
                conn.execute(
                    "INSERT INTO wastage_log (date, sku_id, batch_id, qty, reason, value_at_cost_inr) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (day.isoformat(), sku, b["batch_id"], b["qty"], reason,
                     round(product["cost_price_inr"] * b["qty"], 2)))
            details = {"reason": reason, "value_at_cost_inr": value, "batches": batches}
            log_event(conn, "wastage", sku, qty, actor, details, day)
    finally:
        conn.close()
    return {"sku_id": sku, "qty": qty, **details}
