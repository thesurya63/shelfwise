"""Sales trends: compare how fast things sell in one stretch of days against another.

Main use: festival planning (test scenario SC09). "Lift" = sales per day in a special
stretch / sales per day in a normal stretch. A lift of 2.0 means twice as much as usual.
Read-only. Counts units from the stock record (daily_stock), so the duplicate bill line
doesn't count as a sale.
"""

from datetime import date, timedelta
from pathlib import Path

from app import config
from app.db.connection import connect

# The only columns we allow grouping by. The name is placed into SQL text, so it must
# come from this fixed list, never straight from a user's message.
GROUP_COLUMNS = {"category", "sub_category", "sku_id"}


def sales_per_day(start: date, end: date, group_by: str = "sub_category",
                  db_path: Path | None = None) -> dict[str, float]:
    """Average units sold per day from `start` to `end` (both days included), for each group.

    Returns {} if the range is empty (end before start).
    """
    if group_by not in GROUP_COLUMNS:
        raise ValueError(f"group_by must be one of {sorted(GROUP_COLUMNS)}, got {group_by!r}")
    days = (end - start).days + 1
    if days <= 0:
        return {}

    conn = connect(db_path or config.DB_PATH)
    try:
        rows = conn.execute(
            f"""SELECT p.{group_by} AS grp, SUM(d.sold_qty) AS sold
                FROM daily_stock d JOIN products p ON p.sku_id = d.sku_id
                WHERE d.date BETWEEN ? AND ?
                GROUP BY p.{group_by}""",
            (start.isoformat(), end.isoformat()),
        ).fetchall()
    finally:
        conn.close()
    return {r["grp"]: r["sold"] / days for r in rows}


def sales_lift(special_start: date, special_end: date, normal_start: date, normal_end: date,
               group_by: str = "sub_category", db_path: Path | None = None) -> list[dict]:
    """Compare a special stretch with a normal one, biggest lift first.

    lift is None when the group sold nothing in the normal stretch (can't divide by 0).
    """
    special = sales_per_day(special_start, special_end, group_by, db_path)
    normal = sales_per_day(normal_start, normal_end, group_by, db_path)

    result = []
    for group in sorted(set(special) | set(normal)):
        normal_rate, special_rate = normal.get(group, 0.0), special.get(group, 0.0)
        lift = round(special_rate / normal_rate, 2) if normal_rate else None
        result.append({
            group_by: group,
            "normal_per_day": round(normal_rate, 2),
            "special_per_day": round(special_rate, 2),
            "lift": lift,
        })
    # Biggest lift first; groups with no normal sales (lift None) go last.
    result.sort(key=lambda r: (r["lift"] is None, -(r["lift"] or 0)))
    return result


def first_data_day(db_path: Path | None = None) -> date:
    """The first day in the stock record (1 Sep 2026 for the demo shop)."""
    conn = connect(db_path or config.DB_PATH)
    try:
        return date.fromisoformat(conn.execute("SELECT MIN(date) FROM daily_stock").fetchone()[0])
    finally:
        conn.close()


def festival_lift(festival_day: date, days_before: int | None = None, group_by: str = "sub_category",
                  db_path: Path | None = None) -> dict:
    """How much more sold in the days before a festival than in normal days.

    Festival stretch: the `days_before` days just before the festival (Diwali 8 Nov -> 30 Oct to 7 Nov).
    Normal stretch:   from the first day of data up to the day before the festival stretch.
    """
    days_before = days_before or config.FESTIVAL_DAYS_BEFORE
    special_start = festival_day - timedelta(days=days_before)
    special_end = festival_day - timedelta(days=1)
    normal_start = first_data_day(db_path)
    normal_end = special_start - timedelta(days=1)
    return {
        "festival_day": festival_day.isoformat(),
        "festival_stretch": (special_start.isoformat(), special_end.isoformat()),
        "normal_stretch": (normal_start.isoformat(), normal_end.isoformat()),
        "groups": sales_lift(special_start, special_end, normal_start, normal_end, group_by, db_path),
    }
