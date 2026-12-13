"""Expiry & Waste agent (night run): what will expire soon, and what has already been wasted.

No AI here. Rules (owner's settings in config):
  - Perishables (milk, bread, curd) are flagged EXPIRY_ALERT_DAYS_PERISHABLE days ahead: "sell first or discount".
  - Packaged goods are flagged EXPIRY_ALERT_DAYS_OTHER days ahead: "move to the front or discount".
  - A batch already past its date gets a WASTAGE DRAFT (remove it from the shelf) for the owner to approve.
"""

from datetime import date
from pathlib import Path

from app import config
from app.db.connection import connect
from app.engine import drafts, reports, stock

AGENT = "expiry_waste"


def _perishable_skus(db_path: Path | None) -> set[str]:
    conn = connect(db_path or config.DB_PATH)
    try:
        return {r["sku_id"] for r in conn.execute("SELECT sku_id FROM products WHERE is_perishable = 1")}
    finally:
        conn.close()


def _short_date(iso: str) -> str:
    """'2026-12-01' -> '1 Dec'."""
    d = date.fromisoformat(iso)
    return f"{d.day} {d.strftime('%b')}"


def expiry_alerts(as_of: date | None = None, db_path: Path | None = None) -> dict:
    """Split near-expiry batches into urgent perishables, packaged goods, and already expired."""
    perishable = _perishable_skus(db_path)
    longest = max(config.EXPIRY_ALERT_DAYS_PERISHABLE, config.EXPIRY_ALERT_DAYS_OTHER)
    urgent, packaged, expired = [], [], []
    for b in stock.batches_expiring(longest, as_of, db_path):
        if b["expired"]:
            expired.append(b)
        elif b["sku_id"] in perishable:
            if b["days_left"] < config.EXPIRY_ALERT_DAYS_PERISHABLE:
                urgent.append(b)
        else:
            packaged.append(b)            # already limited to EXPIRY_ALERT_DAYS_OTHER by the query
    return {"urgent": urgent, "packaged": packaged, "expired": expired}


def run(as_of: date | None = None, db_path: Path | None = None) -> dict:
    """Expiry alerts, a removal draft for expired batches, and this month's wastage so far."""
    today = as_of or config.AS_OF
    alerts = expiry_alerts(as_of, db_path)
    lines, made = [], []

    urgent = alerts["urgent"]
    if urgent:
        units = sum(b["qty_on_hand"] for b in urgent)
        items = ", ".join(f"{b['product_name']} {b['qty_on_hand']} ({_short_date(b['expiry_date'])})" for b in urgent)
        lines.append(f"Sell first or discount today: {len(urgent)} batches, {units} units of perishables expire "
                     f"in the next {config.EXPIRY_ALERT_DAYS_PERISHABLE} days: {items}.")
    for b in alerts["packaged"]:
        lines.append(f"{b['qty_on_hand']} units of {b['product_name']} expire on {b['expiry_date']} "
                     f"({b['days_left']} days): move them to the front or offer a discount.")

    if alerts["expired"]:
        expired_lines = [{"sku_id": b["sku_id"], "product_name": b["product_name"], "qty": b["qty_on_hand"],
                          "reason": "expired", "batch_id": b["batch_id"]} for b in alerts["expired"]]
        units = sum(line["qty"] for line in expired_lines)
        d = drafts.create_draft("wastage", AGENT, f"Remove {units} expired units from the shelf", expired_lines,
                                as_of=as_of, db_path=db_path)
        made.append(d)
        lines.append(f"{d['draft_id']}: {units} units are past their date and still on the shelf. "
                     f"Approve to record them as wastage.")

    month = reports.wastage_for_month(today.strftime("%Y-%m"), db_path)
    lines.append(f"Wastage this month so far: {month['value_text']} at cost ({month['units']} units).")

    facts = {"urgent_batches": len(urgent), "urgent_units": sum(b["qty_on_hand"] for b in urgent),
             "packaged_near_expiry": [b["sku_id"] for b in alerts["packaged"]],
             "expired_batches": len(alerts["expired"]), "wastage_month_text": month["value_text"]}
    return {"agent": AGENT, "lines": lines, "facts": facts, "drafts": made}
