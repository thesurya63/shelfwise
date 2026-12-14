"""Money at risk: how many rupees of sales an empty (or emptying) shelf will cost before new stock arrives.

Why this exists: the checker (outcomes.py) showed the agents flag ~55 products a morning and 73% of those
warnings come to nothing. "Below reorder level" treats every product the same. The owner thinks in rupees:
"if I do nothing, how much do I lose?" So every warning gets a ₹ figure, and only the costliest few are
sent to the owner; the rest stay on the dashboard ("watch").

Two groups, each with its own places, because empty shelves always have the most ₹ at risk and would
otherwise take every place (a November replay showed this): the owner hears about
  - the 5 costliest shelves that are EMPTY NOW       -> chase the order / tell customers when it's back
  - the 10 costliest that are RUNNING OUT SOON       -> order now or bring the delivery forward
On November this covered 84% of the sales lost to empty shelves, with ~2.4x more warnings given before the
shelf was empty than one shared top 10. Planning for a "busy day" instead of an average day was tried too
and did worse (more false alarms), so the average is kept.

    days until refill = days until the order on the way is due (at least 1), or the supplier's lead time
    units short       = sales per day x days until refill - units on the shelf   (never below 0)
    ₹ at risk         = units short x selling price

No AI, and nothing is written to the database: this only reads and counts.
"""

import sqlite3
from datetime import date
from pathlib import Path

from app import config
from app.db.connection import connect
from app.engine.orders import open_orders
from app.engine.stock import at_or_below_reorder_point, sales_velocity, stock_on

TOP_EMPTY = 5        # empty shelves told to the owner each morning
TOP_SOON = 10        # still on the shelf but running out before new stock arrives


def _today(as_of: date | None) -> date:
    """Return the date given, or the configured "today" (never the system clock)."""
    return as_of or config.AS_OF


def _product(sku: str, db_path: Path | None) -> sqlite3.Row:
    """Name, selling price and the supplier's lead time for one product."""
    conn = connect(db_path or config.DB_PATH)
    try:
        row = conn.execute("""SELECT p.sku_id, p.product_name, p.selling_price_inr, s.lead_time_days
                              FROM products p JOIN suppliers s ON s.supplier_id = p.supplier_id
                              WHERE p.sku_id = ?""", (sku,)).fetchone()
    finally:
        conn.close()
    if row is None:
        raise ValueError(f"No product with id {sku}")
    return row


def days_until_refill(sku: str, as_of: date | None = None, db_path: Path | None = None) -> dict:
    """How many days until new stock can reach the shelf, and why.

    - An order is on the way (Open/Overdue): days until its due date. At least 1 day, because a truck due
      today (or already late) still leaves the morning's customers without stock, and a late truck has not
      told us when it will really come.
    - No order: the supplier's lead time, i.e. if the owner ordered right now.
    Draft orders don't count: nothing is coming until the owner approves them.
    """
    today = _today(as_of)
    on_the_way = open_orders(sku, db_path)
    if on_the_way:
        first = on_the_way[0]                      # earliest due date refills the shelf first
        days = (date.fromisoformat(first["expected_date"]) - today).days
        return {"days": max(days, 1), "reason": "order late" if days < 0 else "order on the way",
                "po_id": first["po_id"], "expected_date": first["expected_date"]}
    return {"days": _product(sku, db_path)["lead_time_days"], "reason": "nothing ordered",
            "po_id": None, "expected_date": None}


def money_at_risk(sku: str, as_of: date | None = None, db_path: Path | None = None) -> dict:
    """₹ of sales this product will likely miss before new stock arrives, with every piece of the sum."""
    today = _today(as_of)
    p = _product(sku, db_path)
    on_hand = stock_on(sku, today, db_path)
    per_day = sales_velocity(sku, as_of=today, db_path=db_path)
    refill = days_until_refill(sku, today, db_path)
    units_short = max(0.0, per_day * refill["days"] - on_hand)
    return {
        "sku_id": sku, "product_name": p["product_name"], "on_hand": on_hand,
        "sales_per_day": round(per_day, 2), "days_until_refill": refill["days"], "refill_reason": refill["reason"],
        "po_id": refill["po_id"], "expected_date": refill["expected_date"],
        "price_inr": p["selling_price_inr"],
        "units_short": round(units_short, 1),
        "inr_at_risk": round(units_short * p["selling_price_inr"]),
    }


def ranked_warnings(as_of: date | None = None, top_empty: int = TOP_EMPTY, top_soon: int = TOP_SOON,
                    db_path: Path | None = None) -> list[dict]:
    """Every product at or below its reorder level, costliest first, each in one group:
    "empty now" (0 on the shelf) or "running out soon" (still some on the shelf).

    In each group the costliest with more than ₹0 at risk are marked "tell owner: empty" (up to top_empty)
    or "tell owner: soon" (up to top_soon); all others "watch". Nothing is dropped: "watch" products
    still belong on the dashboard.
    """
    today = _today(as_of)
    rows = [money_at_risk(item["sku_id"], today, db_path) for item in at_or_below_reorder_point(today, db_path)]
    rows.sort(key=lambda r: (-r["inr_at_risk"], r["on_hand"], r["sku_id"]))
    places = {"empty now": top_empty, "running out soon": top_soon}
    for r in rows:
        r["group"] = "empty now" if r["on_hand"] == 0 else "running out soon"
        if r["inr_at_risk"] > 0 and places[r["group"]] > 0:
            r["action"] = "tell owner: empty" if r["group"] == "empty now" else "tell owner: soon"
            places[r["group"]] -= 1
        else:
            r["action"] = "watch"
    return rows
