"""Read-only stock maths: how much is on the shelf, how fast it sells, how long it lasts, what expires.

Nothing here changes the database (that is app/engine/movements.py's job).
Every function takes "today" from app.config.AS_OF unless you pass another date,
and never looks at the computer's clock (ground rule 5).
"""

from datetime import date, timedelta
from pathlib import Path
import sqlite3

from app import config
from app.db.connection import connect


# ------------------------------------------------------------ small helpers

def _today(as_of: date | None) -> date:
    """Return the date given, or the configured "today" if none was given."""
    # Read config.AS_OF here (not at import time) so a test can change "today".
    return as_of or config.AS_OF


def _rows(sql: str, params: tuple, db_path: Path | None) -> list[sqlite3.Row]:
    """Run one read-only query and return all its rows."""
    conn = connect(db_path or config.DB_PATH)
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def _product(sku: str, db_path: Path | None) -> sqlite3.Row:
    """Return one product's row, or stop with a clear error if the SKU doesn't exist."""
    rows = _rows("SELECT * FROM products WHERE sku_id = ?", (sku,), db_path)
    if not rows:
        raise ValueError(f"Unknown product: {sku}")
    return rows[0]


# ------------------------------------------------------------ stock and speed

def stock_on(sku: str, day: date | None = None, db_path: Path | None = None) -> int:
    """Units of a product on the shelf at closing time on `day` (default: today).

    If `day` has no row yet (e.g. 30 Nov, before any sale is recorded), the last
    known closing before it is used — stock doesn't change on a day nothing happens.
    """
    _product(sku, db_path)  # fail loudly on a typo instead of answering 0
    rows = _rows(
        "SELECT closing_qty FROM daily_stock WHERE sku_id = ? AND date <= ? ORDER BY date DESC LIMIT 1",
        (sku, _today(day).isoformat()),
        db_path,
    )
    return rows[0]["closing_qty"] if rows else 0


def sales_velocity(sku: str, days: int | None = None, as_of: date | None = None,
                   db_path: Path | None = None) -> float:
    """Average units sold per day over the `days` days before today (default 28).

    Uses daily_stock.sold_qty, the shop's stock record, so the planted duplicate
    bill line in sales_lines does not inflate the speed.
    """
    days = days or config.VELOCITY_WINDOW_DAYS
    end = _today(as_of)                 # today is not counted: its sales aren't finished yet
    start = end - timedelta(days=days)
    rows = _rows(
        "SELECT COALESCE(SUM(sold_qty), 0) AS sold FROM daily_stock WHERE sku_id = ? AND date >= ? AND date < ?",
        (sku, start.isoformat(), end.isoformat()),
        db_path,
    )
    return rows[0]["sold"] / days


def days_of_cover(sku: str, as_of: date | None = None, db_path: Path | None = None) -> float | None:
    """How many days the current stock lasts at the current sales speed.

    Returns None when nothing sold in the window: the stock would "last forever",
    and dividing by zero would crash.
    """
    speed = sales_velocity(sku, as_of=as_of, db_path=db_path)
    if speed == 0:
        return None
    return stock_on(sku, as_of, db_path) / speed


# ------------------------------------------------------------ reorder trigger

def reorder_point(sku: str, db_path: Path | None = None) -> int:
    """The stock level at which this product must be reordered (the shop's reorder_level)."""
    return _product(sku, db_path)["reorder_level"]


def at_or_below_reorder_point(day: date | None = None, db_path: Path | None = None) -> list[dict]:
    """Every product whose stock on `day` is at or below its reorder point, lowest SKU first.

    Open orders are NOT taken into account here; app/engine/orders.py removes those.
    """
    rows = _rows(
        """
        SELECT p.sku_id, p.product_name, p.reorder_level, d.closing_qty AS stock
        FROM products p
        JOIN daily_stock d ON d.sku_id = p.sku_id
        WHERE d.date = (SELECT MAX(date) FROM daily_stock WHERE sku_id = p.sku_id AND date <= ?)
          AND d.closing_qty <= p.reorder_level
        ORDER BY p.sku_id
        """,
        (_today(day).isoformat(),),
        db_path,
    )
    return [dict(r) for r in rows]


# ------------------------------------------------------------ expiry

def batches_expiring(within_days: int = 3, as_of: date | None = None, db_path: Path | None = None) -> list[dict]:
    """Batches on the shelf that expire within the next `within_days` days, soonest first.

    "Within 3 days" means today, tomorrow and the day after (days_left 0, 1, 2).
    Batches already past their date are included too, marked expired=True.
    days_left is worked out from today every time, never read from a stored column.
    """
    today = _today(as_of)
    last_day = today + timedelta(days=within_days - 1)
    rows = _rows(
        """
        SELECT b.sku_id, p.product_name, b.batch_id, b.qty_on_hand, b.expiry_date
        FROM stock_batches b JOIN products p ON p.sku_id = b.sku_id
        WHERE b.expiry_date IS NOT NULL AND b.expiry_date <= ? AND b.qty_on_hand > 0
        ORDER BY b.expiry_date, b.sku_id
        """,
        (last_day.isoformat(),),
        db_path,
    )
    result = []
    for r in rows:
        days_left = (date.fromisoformat(r["expiry_date"]) - today).days
        result.append({**dict(r), "days_left": days_left, "expired": days_left < 0})
    return result
