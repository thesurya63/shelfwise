"""Owner-facing summaries: a day's sales, top sellers, wastage in a month, and ₹ formatting.

Read-only. These answer owner questions Q02, Q03 and Q06 with numbers worked out in code,
so the AI only has to read them out (ground rule 1).
"""

from datetime import date, timedelta
from pathlib import Path
import sqlite3

from app import config
from app.db.connection import connect


# ------------------------------------------------------------ helpers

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


def format_inr(amount: float) -> str:
    """Show money the Indian way (ground rule 4): 123456.5 -> '₹1,23,456.50'.

    Indian grouping puts the first comma after 3 digits from the right, then every 2:
    1,23,45,678 (one crore twenty-three lakh ...), not 12,345,678.
    """
    sign = "-" if amount < 0 else ""
    rupees, paise = f"{abs(amount):.2f}".split(".")
    last3, rest = rupees[-3:], rupees[:-3]
    groups = []
    while len(rest) > 2:
        groups.insert(0, rest[-2:])
        rest = rest[:-2]
    if rest:
        groups.insert(0, rest)
    return f"{sign}₹{','.join(groups + [last3])}.{paise}"


def parse_day(text: str | None, as_of: date | None = None) -> date:
    """Turn 'today', 'yesterday' or '2026-11-29' into a date. Date maths stays in code, not the AI."""
    today = _today(as_of)
    word = (text or "today").strip().lower()
    if word == "today":
        return today
    if word == "yesterday":
        return today - timedelta(days=1)
    try:
        return date.fromisoformat(word)
    except ValueError:
        raise ValueError(f"Day must be 'today', 'yesterday' or YYYY-MM-DD, got {text!r}") from None


# ------------------------------------------------------------ Q02: a day's sales

def daily_sales(day: date, db_path: Path | None = None) -> dict:
    """Total sales on one day: money, number of bills, bill lines and units."""
    row = _rows(
        """SELECT COALESCE(SUM(line_amount_inr), 0) AS total, COUNT(DISTINCT bill_id) AS bills,
                  COUNT(*) AS lines, COALESCE(SUM(qty), 0) AS units
           FROM sales_lines WHERE date = ?""",
        (day.isoformat(),), db_path)[0]
    total = round(row["total"], 2)
    return {
        "date": day.isoformat(),
        "total_inr": total,
        "total_text": format_inr(total),
        "bills": row["bills"],
        "bill_lines": row["lines"],
        "units": row["units"],
    }


# ------------------------------------------------------------ Q03: top sellers

def top_sellers(days: int = 7, count: int = 3, as_of: date | None = None,
                db_path: Path | None = None) -> list[dict]:
    """The `count` products that sold the most units in the `days` days before today.

    Uses the stock record (daily_stock), so the duplicate bill line doesn't count.
    """
    end = _today(as_of)
    start = end - timedelta(days=days)
    rows = _rows(
        """SELECT d.sku_id, p.product_name, SUM(d.sold_qty) AS units
           FROM daily_stock d JOIN products p ON p.sku_id = d.sku_id
           WHERE d.date >= ? AND d.date < ?
           GROUP BY d.sku_id ORDER BY units DESC, d.sku_id LIMIT ?""",
        (start.isoformat(), end.isoformat(), count), db_path)
    return [{"rank": i + 1, **dict(r)} for i, r in enumerate(rows)]


# ------------------------------------------------------------ Q06: wastage in a month

def wastage_for_month(month: str, db_path: Path | None = None) -> dict:
    """Stock thrown away in one month ('YYYY-MM'), valued at cost, with a split by reason."""
    try:
        date.fromisoformat(month + "-01")
    except ValueError:
        raise ValueError(f"Month must look like 2026-11, got {month!r}") from None

    rows = _rows(
        """SELECT reason, COUNT(*) AS lines, SUM(qty) AS units, SUM(value_at_cost_inr) AS value
           FROM wastage_log WHERE substr(date, 1, 7) = ?
           GROUP BY reason ORDER BY value DESC""",
        (month,), db_path)
    total = round(sum(r["value"] for r in rows), 2)
    return {
        "month": month,
        "value_at_cost_inr": total,
        "value_text": format_inr(total),
        "units": sum(r["units"] for r in rows),
        "by_reason": [
            {"reason": r["reason"], "units": r["units"], "value_text": format_inr(round(r["value"], 2))}
            for r in rows
        ],
    }
