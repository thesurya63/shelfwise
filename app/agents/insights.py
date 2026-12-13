"""Insights agent (night run): yesterday's sales, dead stock, and what the last festival taught us.

No AI here, and no drafts: dead stock is never reordered (the reorder agent already leaves it out);
the owner decides whether to discount or return it.
"""

from datetime import date, timedelta
from pathlib import Path

from app import config
from app.engine import checks, reports, trends

AGENT = "insights"


def _last_festival(today: date) -> tuple[str, date] | None:
    """The most recent festival in config.FESTIVAL_DAYS that is already over."""
    past = [(name, day) for name, day in config.FESTIVAL_DAYS.items() if day < today]
    return max(past, key=lambda item: item[1]) if past else None


def run(as_of: date | None = None, db_path: Path | None = None) -> dict:
    """Yesterday's sales, dead stock to clear, and the festival lesson."""
    today = as_of or config.AS_OF
    lines = []

    yesterday = reports.daily_sales(today - timedelta(days=1), db_path)
    lines.append(f"Yesterday ({yesterday['date']}): {yesterday['total_text']} sales from {yesterday['bills']} bills.")

    dead = checks.dead_stock(as_of, db_path)
    if dead:
        items = "; ".join(f"{d['product_name']} ({d['sku_id']}): {d['on_hand']} on hand, {d['sold']} sold"
                          for d in dead)
        lines.append(f"Dead stock (fewer than {config.DEAD_STOCK_MAX_SOLD} sold in "
                     f"{config.DEAD_STOCK_WINDOW_DAYS} days): {items}. Offer a discount or return them to the "
                     f"supplier; don't reorder.")

    festival = _last_festival(today)
    big = []
    if festival:
        name, day = festival
        lift = trends.festival_lift(day, db_path=db_path)
        big = [g for g in lift["groups"] if (g["lift"] or 0) >= config.FESTIVAL_LIFT_HIGHLIGHT]
        if big:
            groups = ", ".join(f"{g['sub_category']} {g['lift']}x" for g in big)
            lines.append(f"{name}: in the {config.FESTIVAL_DAYS_BEFORE} days before it, these sold at least "
                         f"{config.FESTIVAL_LIFT_HIGHLIGHT:g}x their normal pace: {groups}. Stock up on them before "
                         f"the next festival.")

    facts = {"yesterday_text": yesterday["total_text"], "yesterday_bills": yesterday["bills"],
             "dead_stock_skus": [d["sku_id"] for d in dead], "festival_groups": [g["sub_category"] for g in big]}
    return {"agent": AGENT, "lines": lines, "facts": facts, "drafts": []}
