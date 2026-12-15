"""Tell the supplier: after the owner approves orders, draft ONE message per supplier for the owner to send.

The app never sends anything (ground rule 3). It writes the text; the owner sends it by WhatsApp, SMS or a
call, then taps "Sent" so the app records that the supplier was told. Until then the supplier stays on the
"to send" list. No AI: the text is a fixed layout filled from the database, so it is free, instant and
exact (ground rule 1). Other languages come later with WhatsApp.

Which orders count: Open / Overdue orders that the owner approved in this app (a `po_approved` entry in the
history) and that have no `order_sent` entry yet. Orders that came with the demo data were already placed
in the real world, so they are never listed.
"""

import json
import math
import sqlite3
from datetime import date
from pathlib import Path

from app import config
from app.db.connection import connect
from app.engine.movements import log_event

NO_PLURAL = {"kg", "g", "l", "ml", "pcs"}     # "9 kg", not "9 kgs"


def _short_date(iso: str) -> str:
    """'2026-12-01' -> '1 Dec' (how people write dates in a message)."""
    return date.fromisoformat(iso).strftime("%d %b").lstrip("0")


def _today(as_of: date | None) -> date:
    return as_of or config.AS_OF


def in_supplier_units(qty: int, purchase_unit: str, units_per_purchase: int) -> dict:
    """Turn our order (counted in sale units) into what the supplier counts in.

    48 packets with 24 to a carton -> 2 cartons. 50 packets -> 3 cartons (rounded UP, so we never get
    less than we need), with a note saying so.
    """
    count = math.ceil(qty / units_per_purchase)
    unit = purchase_unit if count == 1 or purchase_unit in NO_PLURAL or purchase_unit.endswith("s") \
        else purchase_unit + "s"
    note = None
    if count * units_per_purchase != qty:
        note = f"rounded up from {qty} (they come {units_per_purchase} to a {purchase_unit})"
    return {"count": count, "text": f"{count} {unit}", "note": note}


def _po_range(po_ids: list[str]) -> str:
    """['PO02806', 'PO02807'] -> 'PO02806, PO02807'; four or more -> 'PO02806 to PO02809 (4 orders)'."""
    ids = sorted(po_ids)
    return ", ".join(ids) if len(ids) <= 3 else f"{ids[0]} to {ids[-1]} ({len(ids)} orders)"


def _orders(conn: sqlite3.Connection, po_ids: list[str]) -> list[sqlite3.Row]:
    marks = ",".join("?" * len(po_ids))
    return conn.execute(
        f"""SELECT o.po_id, o.supplier_id, o.qty, o.expected_date, o.status, p.product_name,
                   p.purchase_unit, p.units_per_purchase
            FROM purchase_orders o JOIN products p USING (sku_id)
            WHERE o.po_id IN ({marks}) ORDER BY p.product_name""", po_ids).fetchall()


def order_message(supplier_id: str, po_ids: list[str], as_of: date | None = None,
                  db_path: Path | None = None) -> dict:
    """The message for one supplier covering these orders: {"text", "lines", "notes", "deliver_by"}."""
    if not po_ids:
        raise ValueError("No orders to put in the message")
    conn = connect(db_path or config.DB_PATH)
    try:
        supplier = conn.execute("SELECT * FROM suppliers WHERE supplier_id = ?", (supplier_id,)).fetchone()
        if supplier is None:
            raise ValueError(f"Unknown supplier: {supplier_id}")
        orders = _orders(conn, po_ids)
    finally:
        conn.close()
    if len(orders) != len(set(po_ids)) or any(o["supplier_id"] != supplier_id for o in orders):
        raise ValueError(f"Some of {', '.join(po_ids)} are not orders for {supplier_id}")
    if any(o["status"] not in ("Open", "Overdue") for o in orders):
        raise ValueError("Only approved orders that haven't arrived can be sent")

    lines, notes = [], []
    for o in orders:
        amount = in_supplier_units(o["qty"], o["purchase_unit"], o["units_per_purchase"])
        lines.append(f"{o['product_name']}: {amount['text']}")
        if amount["note"]:
            notes.append(f"{o['product_name']}: {amount['note']}")
    deliver_by = min(o["expected_date"] for o in orders)
    when = f" ({supplier['delivery_days']})" if supplier["delivery_days"] else ""
    text = "\n".join(
        [f"Order from {config.SHOP_NAME}, {_short_date(_today(as_of).isoformat())}", ""]
        + [f"{i}. {line}" for i, line in enumerate(lines, 1)]
        + ["", f"Please deliver by {_short_date(deliver_by)}{when}.",
           f"Ref: {_po_range([o['po_id'] for o in orders])}."
           + (f" Payment: {supplier['payment_terms'].lower()}." if supplier["payment_terms"] else ""),
           "Thank you."])
    return {"text": text, "lines": lines, "notes": notes, "deliver_by": deliver_by}


def _already_sent(conn: sqlite3.Connection) -> set[str]:
    sent = set()
    for row in conn.execute("SELECT details FROM event_log WHERE event_type = 'order_sent'"):
        sent.update(json.loads(row["details"])["po_ids"])
    return sent


def messages_to_send(as_of: date | None = None, db_path: Path | None = None) -> list[dict]:
    """One entry per supplier with approved orders they haven't been told about, with the message ready."""
    conn = connect(db_path or config.DB_PATH)
    try:
        approved = {r["po_id"] for r in conn.execute(
            "SELECT json_extract(details, '$.po_id') AS po_id FROM event_log WHERE event_type = 'po_approved'")}
        waiting = [po for po in approved - _already_sent(conn) if po]
        rows = conn.execute(
            f"""SELECT o.po_id, o.supplier_id, s.supplier_name, s.phone FROM purchase_orders o
                JOIN suppliers s USING (supplier_id)
                WHERE o.status IN ('Open', 'Overdue') AND o.po_id IN ({",".join("?" * len(waiting))})
                ORDER BY s.supplier_name, o.po_id""", waiting).fetchall() if waiting else []
    finally:
        conn.close()

    by_supplier: dict[str, dict] = {}
    for r in rows:
        entry = by_supplier.setdefault(r["supplier_id"], {
            "supplier_id": r["supplier_id"], "supplier_name": r["supplier_name"], "phone": r["phone"], "po_ids": []})
        entry["po_ids"].append(r["po_id"])
    for entry in by_supplier.values():
        entry.update(order_message(entry["supplier_id"], entry["po_ids"], as_of, db_path))
        entry["how"] = f"send to {entry['phone']}" if entry["phone"] else "add their phone on the Products page"
    return list(by_supplier.values())


def mark_sent(supplier_id: str, po_ids: list[str], actor: str = "owner", as_of: date | None = None,
              db_path: Path | None = None) -> dict:
    """The owner says the message went out: log it, so these orders leave the "to send" list."""
    waiting = next((m for m in messages_to_send(as_of, db_path) if m["supplier_id"] == supplier_id), None)
    if waiting is None or not set(po_ids) <= set(waiting["po_ids"]):
        raise ValueError(f"Nothing waiting to be sent to {supplier_id} for {', '.join(po_ids)}")
    conn = connect(db_path or config.DB_PATH)
    try:
        with conn:
            log_event(conn, "order_sent", None, None, actor,
                      {"supplier_id": supplier_id, "supplier_name": waiting["supplier_name"],
                       "po_ids": sorted(po_ids)}, _today(as_of))
    finally:
        conn.close()
    return {"supplier_id": supplier_id, "po_ids": sorted(po_ids),
            "reply": f"Marked as sent to {waiting['supplier_name']}: {_po_range(po_ids)}."}
