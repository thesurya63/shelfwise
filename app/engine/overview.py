"""READ ONLY numbers for the web app's pages: stock left, what to order, live movements, deliveries.

Everything is worked out here (ground rule 1); the web page only shows it. These functions are
built to be fast (one query for all 142 products) because the stock page refreshes every few seconds.
"""

from datetime import date, timedelta
from pathlib import Path
import json
import math
import sqlite3

from app import config
from app.db.connection import connect
from app.engine import checks, orders, reports, stock
from app.engine.reports import format_inr

LIVE_EVENTS = ("sale", "receipt", "wastage")      # the changes that move stock


def _today(as_of: date | None) -> date:
    return as_of or config.AS_OF


def _rows(sql: str, params: tuple, db_path: Path | None) -> list[sqlite3.Row]:
    conn = connect(db_path or config.DB_PATH)
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


# ------------------------------------------------------------ stock left (the Stock page)

def stock_list(as_of: date | None = None, db_path: Path | None = None) -> list[dict]:
    """Every product with its stock now, sales speed, days of cover, open orders and status.

    status: 'out' (0 left), 'low' (at or below the reorder level) or 'ok'.
    Speeds and cover use the same rules as app/engine/stock.py (28-day window, today not counted).
    """
    today = _today(as_of)
    start = today - timedelta(days=config.VELOCITY_WINDOW_DAYS)
    rows = _rows(
        """SELECT p.sku_id, p.product_name, p.brand, p.category, p.sale_unit, p.reorder_level,
                  p.selling_price_inr, p.cost_price_inr, p.is_perishable, p.supplier_id,
                  (SELECT closing_qty FROM daily_stock d WHERE d.sku_id = p.sku_id AND d.date <= ?
                    ORDER BY d.date DESC LIMIT 1) AS on_hand,
                  (SELECT COALESCE(SUM(sold_qty), 0) FROM daily_stock d
                    WHERE d.sku_id = p.sku_id AND d.date >= ? AND d.date < ?) AS sold_in_window,
                  (SELECT COALESCE(SUM(sold_qty), 0) FROM daily_stock d
                    WHERE d.sku_id = p.sku_id AND d.date = ?) AS sold_today,
                  (SELECT COALESCE(SUM(qty), 0) FROM purchase_orders o
                    WHERE o.sku_id = p.sku_id AND o.status IN ('Open', 'Overdue')) AS on_order,
                  (SELECT MIN(expiry_date) FROM stock_batches b
                    WHERE b.sku_id = p.sku_id AND b.qty_on_hand > 0) AS next_expiry
           FROM products p ORDER BY p.sku_id""",
        (today.isoformat(), start.isoformat(), today.isoformat(), today.isoformat()), db_path)

    result = []
    for r in rows:
        on_hand = r["on_hand"] or 0
        speed = r["sold_in_window"] / config.VELOCITY_WINDOW_DAYS
        status = "out" if on_hand == 0 else "low" if on_hand <= r["reorder_level"] else "ok"
        value = round(on_hand * r["cost_price_inr"], 2)
        result.append({
            **{k: r[k] for k in ("sku_id", "product_name", "brand", "category", "sale_unit", "reorder_level",
                                 "selling_price_inr", "supplier_id", "sold_today", "on_order", "next_expiry")},
            "is_perishable": bool(r["is_perishable"]),
            "on_hand": on_hand,
            "sales_per_day": round(speed, 2),
            "days_of_cover": round(on_hand / speed, 1) if speed else None,
            "status": status,
            "value_at_cost_inr": value,
            "value_text": format_inr(value),
        })
    return result


# ------------------------------------------------------------ what to order (the Dashboard)

def _on_order_note(order: dict | None, pending: list[str]) -> dict:
    """The words and fields for a product that already has an order, so the order can't hide it.

    order is the product's row from orders.short_while_on_order() (None if that list doesn't have it,
    e.g. the shelf changed since). pending is the plain 'PO02770 (Open)' list, used as a fallback.
    """
    if order is None:
        return {"note": "Order pending: " + ", ".join(pending), "expected_date": None,
                "days_until_due": None, "overdue": False, "shortfall_units": 0}
    if order["po_status"] == "Draft":
        note = f"{order['po_id']} is a draft waiting for your approval"
    elif order["overdue"]:
        note = f"{order['po_id']} {-order['days_until_due']} days late, chase {order['supplier_name']}"
    else:
        when = "due today" if order["days_until_due"] == 0 else f"due {order['expected_date']}"
        note = f"{order['po_id']} {when}"
        if order["shortfall_units"]:
            note += f", about {order['shortfall_units']} sales missed until then"
    return {"note": note, "expected_date": order["expected_date"], "days_until_due": order["days_until_due"],
            "overdue": order["overdue"], "shortfall_units": order["shortfall_units"]}


def restock_needs(as_of: date | None = None, db_path: Path | None = None) -> list[dict]:
    """Every out-of-stock or low product, with what to do about it, emptiest first.

    action: 'order'    -> order `suggested_qty` (same sum as the reorder agent: orders.suggested_order_qty)
            'on_order' -> an order is already placed or drafted; wait for it
            'dead'     -> dead stock: don't reorder, clear it
            'none'     -> low but nothing sells, so nothing to order
    """
    low = [s for s in stock_list(as_of, db_path) if s["status"] != "ok"]
    dead = {d["sku_id"] for d in checks.dead_stock(as_of, db_path)}            # worked out once, not per product
    pending: dict[str, list[str]] = {}
    for r in _rows(f"SELECT sku_id, po_id, status FROM purchase_orders WHERE status IN {orders.PENDING_STATUSES}",
                   (), db_path):
        pending.setdefault(r["sku_id"], []).append(f"{r['po_id']} ({r['status']})")
    # When each pending order arrives and what we lose meanwhile (step 1's engine sum, not redone here)
    on_way = {o["sku_id"]: o for o in orders.short_while_on_order(as_of, db_path)}

    result = []
    for s in low:
        item = {k: s[k] for k in ("sku_id", "product_name", "on_hand", "reorder_level", "sales_per_day",
                                  "days_of_cover", "status", "supplier_id")}
        if s["sku_id"] in dead:
            item.update(action="dead", suggested_qty=0, note="Dead stock: clear it, don't reorder")
        elif s["sku_id"] in pending:
            item.update(action="on_order", suggested_qty=0, **_on_order_note(on_way.get(s["sku_id"]),
                                                                             pending[s["sku_id"]]))
        else:
            qty = orders.suggested_order_qty(s["sku_id"], as_of, db_path)["suggested_qty"]
            item.update(action="order" if qty else "none", suggested_qty=qty,
                        note=f"Order {qty}" if qty else "Nothing sells, so nothing to order")
        result.append(item)
    result.sort(key=lambda i: (i["on_hand"], i["days_of_cover"] if i["days_of_cover"] is not None else math.inf))
    return result


def shop_overview(as_of: date | None = None, db_path: Path | None = None) -> dict:
    """The dashboard's headline numbers."""
    today = _today(as_of)
    items = stock_list(as_of, db_path)
    value = round(sum(s["value_at_cost_inr"] for s in items), 2)
    expiring = stock.batches_expiring(3, as_of, db_path)
    sales_today = reports.daily_sales(today, db_path)
    sales_yesterday = reports.daily_sales(today - timedelta(days=1), db_path)
    pending_drafts = _rows("SELECT COUNT(*) AS n FROM drafts WHERE status = 'Pending'", (), db_path)[0]["n"]
    return {
        "today": today.isoformat(),
        "products": len(items),
        "out_of_stock": sum(s["status"] == "out" for s in items),
        "low_stock": sum(s["status"] == "low" for s in items),
        "stock_value_text": format_inr(value),
        "units_on_shelf": sum(s["on_hand"] for s in items),
        "expiring_3_days_batches": len(expiring),
        "expiring_3_days_units": sum(b["qty_on_hand"] for b in expiring),
        "sales_today": sales_today,
        "sales_yesterday": sales_yesterday,
        "open_orders": len(orders.open_orders(db_path=db_path)),
        "overdue_orders": len(orders.overdue_orders(as_of, db_path)),
        "pending_approvals": pending_drafts,
        "chase": orders.chase_list(as_of, db_path),       # late deliveries: whom to call, about what
    }


# ------------------------------------------------------------ live feed

def recent_movements(limit: int = 20, after_id: int = 0, db_path: Path | None = None) -> list[dict]:
    """The latest stock changes (sales, deliveries, wastage), newest first, with stock left now.

    after_id: only events newer than this one (the page asks "anything new since #57?").
    """
    rows = _rows(
        f"""SELECT e.event_id, e.shop_date, e.recorded_at, e.event_type, e.sku_id, e.qty, e.actor, e.details,
                   p.product_name
            FROM event_log e JOIN products p ON p.sku_id = e.sku_id
            WHERE e.event_type IN {LIVE_EVENTS} AND e.event_id > ?
            ORDER BY e.event_id DESC LIMIT ?""",
        (after_id, limit), db_path)
    result = []
    for r in rows:
        details = json.loads(r["details"] or "{}")
        result.append({
            "event_id": r["event_id"], "shop_date": r["shop_date"], "time": r["recorded_at"][11:16],
            "type": r["event_type"], "sku_id": r["sku_id"], "product_name": r["product_name"],
            "change": -r["qty"] if r["event_type"] in ("sale", "wastage") else r["qty"],
            "actor": r["actor"], "reference": details.get("bill_id") or details.get("grn_id") or details.get("reason"),
            "stock_now": stock.stock_on(r["sku_id"], db_path=db_path),
        })
    return result


# ------------------------------------------------------------ supplier bills (the Bills page)

def recent_deliveries(limit: int = 20, db_path: Path | None = None) -> list[dict]:
    """The latest deliveries (one per goods-received note), newest first, with their lines."""
    heads = _rows(
        """SELECT g.grn_id, g.date_received, g.supplier_id, s.supplier_name, g.supplier_invoice_no,
                  COUNT(*) AS line_count, ROUND(SUM(g.line_total_inr), 2) AS total
           FROM goods_received g JOIN suppliers s ON s.supplier_id = g.supplier_id
           GROUP BY g.grn_id ORDER BY g.date_received DESC, g.grn_id DESC LIMIT ?""",
        (limit,), db_path)
    result = []
    for h in heads:
        lines = _rows(
            """SELECT g.sku_id, p.product_name, g.qty, g.unit_cost_inr, g.line_total_inr, g.expiry_date, g.po_id
               FROM goods_received g JOIN products p ON p.sku_id = g.sku_id WHERE g.grn_id = ? ORDER BY g.sku_id""",
            (h["grn_id"],), db_path)
        result.append({**dict(h), "total_text": format_inr(h["total"]), "lines": [dict(l) for l in lines]})
    return result


# ------------------------------------------------------------ counter bill preview (the Billing page)

def price_bill(lines: list[dict], as_of: date | None = None, db_path: Path | None = None) -> dict:
    """Price a bill BEFORE it is charged: each line's amount, the total, and whether the shelf has enough.

    Read-only: nothing is sold. movements.apply_bill does the real sale and refuses the same lines.
    lines: [{"sku_id": "KS007", "qty": 2}, ...]
    """
    wanted: dict[str, int] = {}
    for line in lines:                                   # the same product twice counts together
        wanted[line["sku_id"]] = wanted.get(line["sku_id"], 0) + int(line["qty"])
    shelf = {s["sku_id"]: s for s in stock_list(as_of, db_path)}
    priced = []
    for sku, qty in wanted.items():
        if sku not in shelf:
            raise ValueError(f"Unknown product: {sku}")
        s = shelf[sku]
        amount = round(qty * s["selling_price_inr"], 2)
        priced.append({"sku_id": sku, "product_name": s["product_name"], "qty": qty,
                       "unit_price_inr": s["selling_price_inr"], "amount_text": format_inr(amount), "amount_inr": amount,
                       "on_hand": s["on_hand"], "left_after": s["on_hand"] - qty, "enough": qty <= s["on_hand"]})
    total = round(sum(p["amount_inr"] for p in priced), 2)
    return {"lines": priced, "total_inr": total, "total_text": format_inr(total),
            "can_charge": bool(priced) and all(p["enough"] for p in priced)}
