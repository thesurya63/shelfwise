"""The checker: after the fact, were the agents right?

A forecaster is judged on two things, and so are our agents:
  - CATCH RATE:   of the products that really ran out, how many were warned about beforehand (and how early)?
  - FALSE ALARMS: of the warnings given, how many were followed by nothing (the product did not run out)?
Plus the two things the owner feels in his pocket:
  - LOST SALES:   days a product sat at zero x its normal sales per day x its selling price (an estimate)
  - LATE DELIVERIES: orders that arrived after their due date, by supplier

"What really happened" comes only from the shop's own records (daily closing stock, orders, deliveries).
sim_unmet_demand.csv is simulation truth and is never read here (CLAUDE.md). No AI: this is all counting.

Input is a replay made by app/orchestrator/scheduler.py: a list of mornings, each with "day" and two lists:
"warned_skus" (A: every product flagged that morning) and "told_skus" (B: only the top few by ₹ at risk,
from engine/risk.py). Either list can be scored, so the two ways can be compared on the same mornings.
"""

import json
import sqlite3
import sys
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

from app import config
from app.db.connection import connect
from app.engine.reports import format_inr
from app.engine.stock import sales_velocity

HORIZON_DAYS = 3     # a warning "comes true" if the product is at zero within this many days (that day included)
LOOKBACK_DAYS = 7    # a stock-out counts as warned if a warning came at most this many days before it


def _rows(sql: str, params: tuple, db_path: Path | None) -> list[sqlite3.Row]:
    conn = connect(db_path or config.DB_PATH)
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def _zero_days(start: date, end: date, db_path: Path | None) -> dict[str, set[str]]:
    """Which days each product closed at zero, from the day before start to end."""
    days: dict[str, set[str]] = defaultdict(set)
    for r in _rows("SELECT sku_id, date FROM daily_stock WHERE closing_qty = 0 AND date >= ? AND date <= ?",
                   ((start - timedelta(days=1)).isoformat(), end.isoformat()), db_path):
        days[r["sku_id"]].add(r["date"])
    return days


def stock_outs(start: date, end: date, db_path: Path | None = None) -> list[dict]:
    """Every time a product ran out between start and end: the first day at zero, how many days in a row
    it stayed there (counted up to end), and the sales estimated lost while it was empty.

    Lost units = days at zero x the product's average sales per day over the 28 days before it ran out.
    That average includes earlier empty days, so the estimate is on the low side, never inflated.
    """
    zero = _zero_days(start, end, db_path)
    prices = {r["sku_id"]: (r["product_name"], r["selling_price_inr"])
              for r in _rows("SELECT sku_id, product_name, selling_price_inr FROM products", (), db_path)}
    result = []
    for sku, days in zero.items():
        d = start
        while d <= end:
            if d.isoformat() in days and (d - timedelta(days=1)).isoformat() not in days:   # a new run of zeros
                length = 0
                while d + timedelta(days=length) <= end and (d + timedelta(days=length)).isoformat() in days:
                    length += 1
                per_day = sales_velocity(sku, as_of=d, db_path=db_path)
                units = round(per_day * length, 1)
                name, price = prices[sku]
                result.append({"sku_id": sku, "product_name": name, "first_day": d.isoformat(),
                               "days_at_zero": length, "lost_units": units,
                               "lost_inr": round(units * price, 2)})
                d += timedelta(days=length)
            else:
                d += timedelta(days=1)
    return sorted(result, key=lambda x: (x["first_day"], x["sku_id"]))


def score_warnings(nights: list[dict], db_path: Path | None = None, horizon: int = HORIZON_DAYS,
                   which: str = "warned_skus") -> dict:
    """Compare a replay's warnings with what really happened.

    Each morning's warning about a product is one of:
      already_out  - it was already at zero that morning (an alarm, not a forecast)
      came_true    - it was not at zero yet, and hit zero within `horizon` days
      false_alarm  - it did not hit zero within `horizon` days
    Mornings too close to the end of the data to judge are left out.
    Each stock-out that started during the replay is "caught" if warned within LOOKBACK_DAYS before it.
    `which` picks the list to score: "warned_skus" (everything flagged) or "told_skus" (the top few by ₹).
    "₹ caught" weighs each stock-out by the sales it lost: missing a ₹25 biscuit counts far less than milk.
    """
    if not nights:
        raise ValueError("The replay has no mornings to check.")
    first, last = date.fromisoformat(nights[0]["day"]), date.fromisoformat(nights[-1]["day"])
    data_end = date.fromisoformat(_rows("SELECT MAX(date) AS d FROM daily_stock", (), db_path)[0]["d"])
    zero = _zero_days(first, data_end, db_path)
    is_zero = lambda sku, d: d.isoformat() in zero.get(sku, set())

    counts = {"already_out": 0, "came_true": 0, "false_alarm": 0}
    warned_on: dict[str, list[date]] = defaultdict(list)
    judged_mornings = 0
    for night in nights:
        day = date.fromisoformat(night["day"])
        for sku in night[which]:
            warned_on[sku].append(day)
        if day + timedelta(days=horizon - 1) > data_end:
            continue                                        # the future of this morning isn't in the data yet
        judged_mornings += 1
        for sku in night[which]:
            if is_zero(sku, day - timedelta(days=1)):
                counts["already_out"] += 1
            elif any(is_zero(sku, day + timedelta(days=k)) for k in range(horizon)):
                counts["came_true"] += 1
            else:
                counts["false_alarm"] += 1

    outs = [o for o in stock_outs(first, min(last, data_end), db_path) if o["first_day"] >= first.isoformat()]
    caught, early = [], []
    for o in outs:
        out_day = date.fromisoformat(o["first_day"])
        before = [d for d in warned_on.get(o["sku_id"], []) if out_day - timedelta(days=LOOKBACK_DAYS) <= d <= out_day]
        o["warned_from"] = min(before).isoformat() if before else None
        if before:
            caught.append(o)
            early.append((out_day - min(before)).days)
    forecasts = counts["came_true"] + counts["false_alarm"]
    lost_inr = sum(o["lost_inr"] for o in outs)
    caught_inr = sum(o["lost_inr"] for o in caught)
    return {
        "list": which, "first_day": first.isoformat(), "last_day": last.isoformat(),
        "judged_mornings": judged_mornings,
        "per_morning": round(sum(len(n[which]) for n in nights) / len(nights), 1),
        "warnings": counts,
        "false_alarm_share": round(counts["false_alarm"] / forecasts, 3) if forecasts else None,
        "stock_outs": len(outs), "caught": len(caught),
        "catch_rate": round(len(caught) / len(outs), 3) if outs else None,
        "avg_days_early": round(sum(early) / len(early), 1) if early else None,
        "missed": [o for o in outs if not o["warned_from"]],
        "lost_units": round(sum(o["lost_units"] for o in outs), 1),
        "lost_inr": round(lost_inr, 2),
        "caught_inr": round(caught_inr, 2),
        "inr_caught_share": round(caught_inr / lost_inr, 3) if lost_inr else None,
        "worst": sorted(outs, key=lambda o: -o["lost_inr"])[:5],
    }


def delivery_outcomes(start: date, end: date, db_path: Path | None = None) -> list[dict]:
    """Orders due between start and end, per supplier: on time, late (with average days late), still not here."""
    rows = _rows("""SELECT o.supplier_id, s.supplier_name, o.expected_date, o.date_received
                    FROM purchase_orders o JOIN suppliers s ON s.supplier_id = o.supplier_id
                    WHERE o.expected_date >= ? AND o.expected_date <= ? AND o.status NOT IN ('Draft', 'Cancelled')""",
                 (start.isoformat(), end.isoformat()), db_path)
    by: dict[str, dict] = {}
    for r in rows:
        s = by.setdefault(r["supplier_id"], {"supplier_id": r["supplier_id"], "supplier_name": r["supplier_name"],
                                             "due": 0, "on_time": 0, "late": 0, "not_arrived": 0, "days_late": 0})
        s["due"] += 1
        if r["date_received"] is None:
            s["not_arrived"] += 1
        elif r["date_received"] <= r["expected_date"]:
            s["on_time"] += 1
        else:
            s["late"] += 1
            s["days_late"] += (date.fromisoformat(r["date_received"]) - date.fromisoformat(r["expected_date"])).days
    for s in by.values():
        s["avg_days_late"] = round(s.pop("days_late") / s["late"], 1) if s["late"] else 0.0
    return sorted(by.values(), key=lambda s: (-s["late"], s["supplier_id"]))


def summary_lines(score: dict, deliveries: list[dict]) -> list[str]:
    """A few plain sentences for the owner (and, later, for the morning brief)."""
    lines = [f"{score['first_day']} to {score['last_day']}: {score['stock_outs']} times a product ran out. "
             f"{score['caught']} were warned about beforehand"
             + (f", on average {score['avg_days_early']} days early." if score["caught"] else ".")]
    if score["false_alarm_share"] is not None:
        lines.append(f"Of the warnings about products not yet empty, {round(score['false_alarm_share'] * 100)}% "
                     f"did not run out within {HORIZON_DAYS} days (false alarms).")
    lines.append(f"Sales lost while shelves were empty: about {format_inr(score['lost_inr'])} "
                 f"({score['lost_units']:.0f} units).")
    if score["inr_caught_share"] is not None:
        lines.append(f"{format_inr(score['caught_inr'])} of that ({round(score['inr_caught_share'] * 100)}%) was on "
                     f"a warning beforehand, from about {score['per_morning']:.0f} warnings a morning.")
    if score["worst"]:
        lines.append("Costliest: " + "; ".join(f"{o['product_name']} {format_inr(o['lost_inr'])} "
                                               f"({o['days_at_zero']} days empty)" for o in score["worst"][:3]) + ".")
    late = [s for s in deliveries if s["late"]]
    if late:
        lines.append("Late deliveries: " + "; ".join(f"{s['supplier_name']} {s['late']} of {s['due']} "
                                                     f"(avg {s['avg_days_late']} days)" for s in late) + ".")
    return lines


def main() -> None:
    """python -m app.engine.outcomes logs/replay_2026-11-01_2026-11-29.json"""
    if len(sys.argv) != 2:
        sys.exit("Usage: python -m app.engine.outcomes <replay file from the scheduler>")
    nights = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))["nights"]
    score = score_warnings(nights)
    deliveries = delivery_outcomes(date.fromisoformat(score["first_day"]), date.fromisoformat(score["last_day"]))
    print("\n".join(summary_lines(score, deliveries)))
    if "told_skus" not in nights[0]:
        return                                          # an older replay: only the full list exists
    told = score_warnings(nights, which="told_skus")
    print(f"\n{'':26}{'A: all flagged':>16}{'B: top by ₹':>16}")
    for label, key, show in [("Warnings a morning", "per_morning", lambda v: f"{v:.0f}"),
                             ("Stock-outs warned", "caught", lambda v: str(v)),
                             ("Catch rate", "catch_rate", lambda v: f"{v * 100:.0f}%"),
                             ("False alarms", "false_alarm_share", lambda v: f"{v * 100:.0f}%"),
                             ("Lost ₹ that was warned", "caught_inr", format_inr),
                             ("Share of lost ₹ warned", "inr_caught_share", lambda v: f"{v * 100:.0f}%")]:
        print(f"{label:26}{show(score[key]):>16}{show(told[key]):>16}")


if __name__ == "__main__":
    main()
