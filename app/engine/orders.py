"""Purchase orders: what to order, how much, which orders are late, and the Draft -> approve flow.

Ground rule 3: the engine only DRAFTS orders. An order becomes real (Open) only when the
owner approves it. Every draft, approval and skip is written to event_log.

Life of an order:
    Draft --approve--> Open --delivery (movements.apply_receipt)--> Delivered
      |                  |
      +--skip--> Cancelled  +--expected date passes--> shows up in overdue_orders()
"""

from datetime import date, timedelta
from pathlib import Path
import math
import sqlite3

from app import config
from app.db.connection import connect
from app.engine.checks import is_dead_stock
from app.engine.movements import log_event, next_id
from app.engine.stock import at_or_below_reorder_point, sales_velocity, stock_on

# Orders that are placed (or about to be) but haven't arrived. A product in one of these
# is never drafted again, so the owner doesn't get the same order twice.
PENDING_STATUSES = ("Draft", "Open", "Overdue")


def _today(as_of: date | None) -> date:
    """Return the date given, or the configured "today"."""
    return as_of or config.AS_OF


def _rows(sql: str, params: tuple, db_path: Path | None) -> list[sqlite3.Row]:
    """Run one read-only query and return all its rows."""
    conn = connect(db_path or config.DB_PATH)
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


# ------------------------------------------------------------ reading orders

def open_orders(sku: str | None = None, db_path: Path | None = None) -> list[dict]:
    """Orders placed but not yet delivered (Open or Overdue), optionally for one product."""
    sql = "SELECT * FROM purchase_orders WHERE status IN ('Open', 'Overdue')"
    params: tuple = ()
    if sku:
        sql += " AND sku_id = ?"
        params = (sku,)
    return [dict(r) for r in _rows(sql + " ORDER BY expected_date, po_id", params, db_path)]


def overdue_orders(as_of: date | None = None, db_path: Path | None = None) -> list[dict]:
    """Open orders whose expected delivery date is before today (owner question Q05)."""
    today = _today(as_of)
    rows = _rows(
        """SELECT o.*, s.supplier_name, s.phone, julianday(?) - julianday(o.expected_date) AS days_late
           FROM purchase_orders o JOIN suppliers s ON s.supplier_id = o.supplier_id
           WHERE o.status IN ('Open', 'Overdue') AND o.expected_date < ?
           ORDER BY o.expected_date, o.po_id""",
        (today.isoformat(), today.isoformat()), db_path)
    return [{**dict(r), "days_late": int(r["days_late"])} for r in rows]


def supplier_lateness(as_of: date | None = None, db_path: Path | None = None) -> list[dict]:
    """For each supplier: deliveries made, how many arrived late, the late share, and overdue orders.

    unreliable=True when the late share is at least LATE_SUPPLIER_SHARE (test scenario SC08).
    """
    rows = _rows(
        """SELECT s.supplier_id, s.supplier_name,
                  SUM(o.status = 'Delivered') AS delivered,
                  SUM(o.status = 'Delivered' AND o.date_received > o.expected_date) AS late
           FROM suppliers s LEFT JOIN purchase_orders o ON o.supplier_id = s.supplier_id
           GROUP BY s.supplier_id ORDER BY s.supplier_id""",
        (), db_path)
    overdue_count: dict[str, int] = {}
    for o in overdue_orders(as_of, db_path):
        overdue_count[o["supplier_id"]] = overdue_count.get(o["supplier_id"], 0) + 1

    result = []
    for r in rows:
        delivered, late = r["delivered"] or 0, r["late"] or 0
        share = late / delivered if delivered else 0.0
        result.append({
            "supplier_id": r["supplier_id"], "supplier_name": r["supplier_name"],
            "delivered": delivered, "late": late, "late_share": round(share, 3),
            "overdue_now": overdue_count.get(r["supplier_id"], 0),
            "unreliable": share >= config.LATE_SUPPLIER_SHARE,
        })
    return result


# ------------------------------------------------------------ alerts an open order must not hide
# A pending order stops us from ordering twice, but it must not silence the alarm: the shelf
# can be empty today and the delivery can still be days away, or already late.

def short_while_on_order(as_of: date | None = None, db_path: Path | None = None) -> list[dict]:
    """Products that are out or low AND already have a pending order (Draft, Open or Overdue).

    For each: units left, sales per day, the order, days until it is due, and the units customers
    will likely ask for and not find before it arrives (shortfall). Emptiest shelf first.
    """
    today = _today(as_of)
    pending: dict[str, list[sqlite3.Row]] = {}
    for o in _rows(f"""SELECT o.*, s.supplier_name FROM purchase_orders o
                       JOIN suppliers s ON s.supplier_id = o.supplier_id
                       WHERE o.status IN {PENDING_STATUSES} ORDER BY o.expected_date, o.po_id""", (), db_path):
        pending.setdefault(o["sku_id"], []).append(o)

    result = []
    for item in at_or_below_reorder_point(today, db_path):
        sku = item["sku_id"]
        if sku not in pending:
            continue                       # no order yet: the normal reorder agent handles it
        first = pending[sku][0]            # the earliest delivery is the one that refills the shelf
        speed = sales_velocity(sku, as_of=today, db_path=db_path)
        days_until = (date.fromisoformat(first["expected_date"]) - today).days
        # Days we keep selling from the shelf before the truck comes: today up to the day before
        # delivery. If the order is already late we can't count days, so the shortfall is per day.
        selling_days = max(days_until, 0)
        shortfall = max(0.0, speed * selling_days - item["stock"])
        result.append({
            "sku_id": sku, "product_name": item["product_name"],
            "on_hand": item["stock"], "reorder_level": item["reorder_level"],
            "status": "out" if item["stock"] == 0 else "low",
            "sales_per_day": round(speed, 2),
            "po_id": first["po_id"], "po_status": first["status"], "order_qty": first["qty"],
            "supplier_id": first["supplier_id"], "supplier_name": first["supplier_name"],
            "expected_date": first["expected_date"], "days_until_due": days_until,
            "overdue": days_until < 0,
            "shortfall_units": math.ceil(round(shortfall, 6)),
            "other_pending": [o["po_id"] for o in pending[sku][1:]],
        })
    return sorted(result, key=lambda r: (r["on_hand"], -r["sales_per_day"], r["sku_id"]))


def chase_list(as_of: date | None = None, db_path: Path | None = None) -> list[dict]:
    """Overdue orders grouped by supplier, so the owner knows whom to call and about what.

    Each supplier gets its overdue orders (product, qty, days late, units left on the shelf now).
    The most urgent supplier comes first: an empty shelf before a low one, then most days late.
    """
    today = _today(as_of)
    by_supplier: dict[str, dict] = {}
    for o in overdue_orders(today, db_path):
        product = _rows("SELECT product_name FROM products WHERE sku_id = ?", (o["sku_id"],), db_path)[0]
        line = {
            "po_id": o["po_id"], "sku_id": o["sku_id"], "product_name": product["product_name"],
            "qty": o["qty"], "date_ordered": o["date_ordered"], "expected_date": o["expected_date"],
            "days_late": o["days_late"], "on_hand": stock_on(o["sku_id"], today, db_path),
        }
        group = by_supplier.setdefault(o["supplier_id"], {
            "supplier_id": o["supplier_id"], "supplier_name": o["supplier_name"], "phone": o["phone"],
            "orders": []})
        group["orders"].append(line)

    for g in by_supplier.values():
        g["orders"].sort(key=lambda x: (x["on_hand"], -x["days_late"]))
        g["most_days_late"] = max(x["days_late"] for x in g["orders"])
        g["any_shelf_empty"] = any(x["on_hand"] == 0 for x in g["orders"])
        g["message"] = f"Call {g['supplier_name']} about " + "; ".join(
            f"{x['po_id']} ({x['product_name']}, {x['qty']} units, {x['days_late']} days late)"
            for x in g["orders"])
    return sorted(by_supplier.values(),
                  key=lambda g: (not g["any_shelf_empty"], -g["most_days_late"], g["supplier_id"]))


# ------------------------------------------------------------ how much to order

def suggested_order_qty(sku: str, as_of: date | None = None, db_path: Path | None = None) -> dict:
    """How many units to order, with every number behind it so an agent can explain it.

    need  = sales speed x (supplier lead time + days of cover) - on hand - already on order
    order = need rounded up; never below the product's reorder_qty; 0 if nothing is needed.
    """
    rows = _rows("""SELECT p.*, s.lead_time_days FROM products p
                    JOIN suppliers s ON s.supplier_id = p.supplier_id WHERE p.sku_id = ?""", (sku,), db_path)
    if not rows:
        raise ValueError(f"Unknown product: {sku}")
    p = rows[0]

    speed = sales_velocity(sku, as_of=as_of, db_path=db_path)
    cover = config.COVER_DAYS_PERISHABLE if p["is_perishable"] else config.COVER_DAYS_OTHER
    on_hand = stock_on(sku, as_of, db_path)
    on_order = sum(o["qty"] for o in open_orders(sku, db_path))

    need = speed * (p["lead_time_days"] + cover) - on_hand - on_order
    # round(..., 6) first so 108.00000001 (a computer rounding wobble) doesn't become 109
    qty = math.ceil(round(need, 6)) if need > 0 else 0
    if qty > 0:
        qty = max(qty, p["reorder_qty"])

    return {
        "sku_id": sku, "product_name": p["product_name"], "supplier_id": p["supplier_id"],
        "sales_per_day": round(speed, 2), "lead_time_days": p["lead_time_days"], "cover_days": cover,
        "on_hand": on_hand, "on_order": on_order, "min_order": p["reorder_qty"], "suggested_qty": qty,
    }


def reorder_candidates(as_of: date | None = None, db_path: Path | None = None) -> list[dict]:
    """Products that need an order now: at or below their reorder point, no pending order,
    and not dead stock (test scenario SC10). Each comes with its suggested quantity."""
    pending = {r["sku_id"] for r in _rows(
        f"SELECT DISTINCT sku_id FROM purchase_orders WHERE status IN {PENDING_STATUSES}", (), db_path)}
    result = []
    for item in at_or_below_reorder_point(as_of, db_path):
        sku = item["sku_id"]
        if sku in pending or is_dead_stock(sku, as_of, db_path):
            continue
        result.append(suggested_order_qty(sku, as_of, db_path))
    return result


# ------------------------------------------------------------ Draft -> approve / skip

def draft_purchase_order(sku: str, actor: str, as_of: date | None = None, db_path: Path | None = None) -> dict:
    """Create a Draft order with the suggested quantity. Nothing is ordered until the owner approves.

    Refused for dead stock (never reorder it) and for products that already have a pending order.
    """
    if is_dead_stock(sku, as_of, db_path):
        raise ValueError(f"{sku} is dead stock: suggest clearing it, never reorder")
    suggestion = suggested_order_qty(sku, as_of, db_path)
    if suggestion["suggested_qty"] == 0:
        raise ValueError(f"{sku} doesn't need an order: stock and open orders already cover it")

    today = _today(as_of)
    expected = today + timedelta(days=suggestion["lead_time_days"])
    conn = connect(db_path or config.DB_PATH)
    try:
        with conn:  # one transaction: the draft and its log row are saved together
            existing = conn.execute(
                f"SELECT po_id FROM purchase_orders WHERE sku_id = ? AND status IN {PENDING_STATUSES}", (sku,)
            ).fetchone()
            if existing:
                raise ValueError(f"{sku} already has a pending order: {existing['po_id']}")
            po_id = next_id(conn, "purchase_orders", "po_id", "PO", 5)
            conn.execute(
                "INSERT INTO purchase_orders (po_id, date_ordered, supplier_id, sku_id, qty, expected_date, status) "
                "VALUES (?, ?, ?, ?, ?, ?, 'Draft')",
                (po_id, today.isoformat(), suggestion["supplier_id"], sku, suggestion["suggested_qty"],
                 expected.isoformat()))
            log_event(conn, "po_drafted", sku, suggestion["suggested_qty"], actor,
                      {"po_id": po_id, **suggestion}, today)
    finally:
        conn.close()
    return {"po_id": po_id, "status": "Draft", "expected_date": expected.isoformat(), **suggestion}


def _change_draft(po_id: str, new_status: str, event_type: str, actor: str, qty: int | None,
                  as_of: date | None, db_path: Path | None) -> dict:
    """Move a Draft order to Open (approve) or Cancelled (skip), and log it."""
    if qty is not None and (not isinstance(qty, int) or qty <= 0):
        raise ValueError(f"Quantity must be a whole number above 0, got {qty!r}")
    today = _today(as_of)
    conn = connect(db_path or config.DB_PATH)
    try:
        with conn:
            po = conn.execute("SELECT * FROM purchase_orders WHERE po_id = ?", (po_id,)).fetchone()
            if po is None or po["status"] != "Draft":
                raise ValueError(f"{po_id} is not a draft order")
            final_qty = qty or po["qty"]
            conn.execute("UPDATE purchase_orders SET status = ?, qty = ? WHERE po_id = ?",
                         (new_status, final_qty, po_id))
            log_event(conn, event_type, po["sku_id"], final_qty, actor,
                      {"po_id": po_id, "drafted_qty": po["qty"]}, today)
    finally:
        conn.close()
    return {"po_id": po_id, "sku_id": po["sku_id"], "status": new_status, "qty": final_qty}


def approve_purchase_order(po_id: str, actor: str = "owner", qty: int | None = None,
                           as_of: date | None = None, db_path: Path | None = None) -> dict:
    """Owner approves a draft: it becomes Open (a real order). The owner may change the quantity."""
    return _change_draft(po_id, "Open", "po_approved", actor, qty, as_of, db_path)


def skip_purchase_order(po_id: str, actor: str = "owner", as_of: date | None = None,
                        db_path: Path | None = None) -> dict:
    """Owner skips a draft: it becomes Cancelled and is never sent."""
    return _change_draft(po_id, "Cancelled", "po_skipped", actor, None, as_of, db_path)
