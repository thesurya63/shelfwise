"""Problem finders for the Data Checker: count gaps, prices above MRP, duplicate bill lines, dead stock.

Every check only READS the database and returns a list of findings (plain dictionaries).
Nothing is ever fixed here — the owner decides what to do (ground rule 3).
Rule numbers come from app/config.py.
"""

from datetime import date, timedelta
from pathlib import Path
import sqlite3

from app import config
from app.db.connection import connect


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


# ------------------------------------------------------------ 1. count gaps (SC01)

def count_variances(count_date: date | None = None, as_of: date | None = None,
                    db_path: Path | None = None) -> list[dict]:
    """Products whose shelf count didn't match the system, biggest gap first.

    Uses the latest count on or before today unless `count_date` is given.
    recheck=True when the gap is at least COUNT_RECHECK_MIN_UNITS units or at least
    COUNT_RECHECK_MIN_SHARE of the system stock. Stock is never changed (owner's rule).
    """
    if count_date is None:
        latest = _rows("SELECT MAX(count_date) AS d FROM stock_counts WHERE count_date <= ?",
                       (_today(as_of).isoformat(),), db_path)[0]["d"]
        if latest is None:
            return []
        day = latest
    else:
        day = count_date.isoformat()

    rows = _rows(
        """SELECT c.count_date, c.sku_id, p.product_name, c.system_qty, c.counted_qty, c.variance_qty, c.counted_by
           FROM stock_counts c JOIN products p ON p.sku_id = c.sku_id
           WHERE c.count_date = ? AND c.variance_qty <> 0
           ORDER BY ABS(c.variance_qty) DESC, c.sku_id""",
        (day,), db_path)

    findings = []
    for r in rows:
        gap = abs(r["variance_qty"])
        share = gap / r["system_qty"] if r["system_qty"] else 1.0   # nothing expected but some found: 100%
        recheck = gap >= config.COUNT_RECHECK_MIN_UNITS or share >= config.COUNT_RECHECK_MIN_SHARE
        findings.append({**dict(r), "gap_share": round(share, 3), "recheck": recheck})
    return findings


# ------------------------------------------------------------ 2. selling above MRP (SC06)

def price_above_mrp(days: int | None = None, as_of: date | None = None,
                    db_path: Path | None = None) -> list[dict]:
    """Bill lines from the last `days` days sold above the product's MRP (illegal in India)."""
    days = days or config.MRP_CHECK_WINDOW_DAYS
    end = _today(as_of)
    start = end - timedelta(days=days)
    rows = _rows(
        """SELECT s.date, s.bill_id, s.line_id, s.sku_id, p.product_name, s.qty,
                  s.unit_price_inr, p.mrp_inr, ROUND(s.unit_price_inr - p.mrp_inr, 2) AS over_mrp_inr
           FROM sales_lines s JOIN products p ON p.sku_id = s.sku_id
           WHERE s.unit_price_inr > p.mrp_inr AND s.date >= ? AND s.date < ?
           ORDER BY s.date, s.line_id""",
        (start.isoformat(), end.isoformat()), db_path)
    return [dict(r) for r in rows]


# ------------------------------------------------------------ 3. duplicate bill lines (SC07)

def duplicate_bill_lines(db_path: Path | None = None) -> list[dict]:
    """Bill lines saved more than once (same bill, date, time, product, qty and price).

    Each duplicate is reported once, with how many copies exist and how much
    sales value the extra copies add.
    """
    rows = _rows(
        """SELECT bill_id, date, time, sku_id, qty, unit_price_inr,
                  COUNT(*) AS copies,
                  ROUND((COUNT(*) - 1) * MAX(line_amount_inr), 2) AS extra_value_inr,
                  GROUP_CONCAT(line_id) AS line_ids
           FROM sales_lines
           GROUP BY bill_id, date, time, sku_id, qty, unit_price_inr
           HAVING COUNT(*) > 1
           ORDER BY date, bill_id""",
        (), db_path)
    return [dict(r) for r in rows]


# ------------------------------------------------------------ 4. dead stock (SC02)

def dead_stock(as_of: date | None = None, db_path: Path | None = None) -> list[dict]:
    """Products still in stock that sold fewer than DEAD_STOCK_MAX_SOLD in the last DEAD_STOCK_WINDOW_DAYS.

    Uses the stock record (daily_stock), so the duplicate bill line doesn't count as a sale.
    """
    end = _today(as_of)
    start = end - timedelta(days=config.DEAD_STOCK_WINDOW_DAYS)
    rows = _rows(
        """SELECT p.sku_id, p.product_name,
                  (SELECT closing_qty FROM daily_stock d
                    WHERE d.sku_id = p.sku_id AND d.date < ? ORDER BY d.date DESC LIMIT 1) AS on_hand,
                  (SELECT COALESCE(SUM(sold_qty), 0) FROM daily_stock d
                    WHERE d.sku_id = p.sku_id AND d.date >= ? AND d.date < ?) AS sold
           FROM products p
           ORDER BY p.sku_id""",
        (end.isoformat(), start.isoformat(), end.isoformat()), db_path)
    return [
        {**dict(r), "window_days": config.DEAD_STOCK_WINDOW_DAYS}
        for r in rows
        if (r["on_hand"] or 0) > 0 and r["sold"] < config.DEAD_STOCK_MAX_SOLD
    ]


def is_dead_stock(sku: str, as_of: date | None = None, db_path: Path | None = None) -> bool:
    """True if this product is dead stock (orders.py uses this to never reorder it)."""
    return any(item["sku_id"] == sku for item in dead_stock(as_of, db_path))
