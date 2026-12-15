"""The scheduler: the shop's alarm clock, so the agents run by themselves instead of waiting for a button.

Two ways to use it:

  TONIGHT (the real loop)
      python -m app.orchestrator.scheduler            run the night agents for today's shop date, write the
                                                      brief and log the run. Windows Task Scheduler (or cron)
                                                      starts this once every night; nothing else is needed.
  REPLAY (the proof)
      python -m app.orchestrator.scheduler --replay 2026-11-01 2026-11-29
                                                      pretend it is each of those mornings in turn and record
                                                      what the agents would have said, using ONLY what was known
                                                      that morning. The answers are saved to logs/ so the
                                                      checker (next step) can compare them with what really happened.

THE TIME MACHINE: a replay never touches shop.db. For every day it copies the shop into a temporary file and
"rewinds" the copy to that morning: everything dated that day or later is removed, deliveries that had not
arrived yet become open orders again, and the stock in each batch is rebuilt from the day's closing stock.
The agents then run on that copy exactly as they would on the real shop, so they cannot peek at the future.

Ground rules kept: no AI does maths (the agents and the engine do), replay drafts die with the temporary copy,
and a live run only CREATES drafts - the owner still approves every one (ground rule 3).
"""

import argparse
import json
import sqlite3
import tempfile
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable

from app import config
from app.agents import morning_brief
from app.db.connection import connect
from app.engine import orders, risk
from app.engine.movements import log_event
from app.llm import chat

ACTOR = "scheduler"


# ------------------------------------------------------------ the time machine (replay only)

def _copy_shop(source: Path, target: Path) -> None:
    """Copy the database with SQLite's own backup, which is safe even while the web app has it open."""
    src, dst = sqlite3.connect(source), sqlite3.connect(target)
    try:
        src.backup(dst)
    finally:
        src.close()
        dst.close()


def _rebuild_batches(conn: sqlite3.Connection, day: str) -> None:
    """Put each product's stock of that morning back into its batches.

    The shop sells oldest stock first, so what is left on a shelf sits in the NEWEST batches.
    Fill the newest batch up to what it received, then the next newest, and so on; a batch whose
    received quantity is unknown (opening stock) takes whatever is left.
    """
    closing = {r["sku_id"]: r["closing_qty"] for r in conn.execute(
        """SELECT d.sku_id, d.closing_qty FROM daily_stock d
           WHERE d.date = (SELECT MAX(date) FROM daily_stock WHERE sku_id = d.sku_id AND date < ?)""", (day,))}
    received = {r["batch_id"]: r["qty"] for r in conn.execute(
        "SELECT batch_id, SUM(qty) AS qty FROM goods_received GROUP BY batch_id")}
    batches: dict[str, list] = {}
    for b in conn.execute("SELECT batch_id, sku_id FROM stock_batches ORDER BY received_date DESC, batch_id DESC"):
        batches.setdefault(b["sku_id"], []).append(b["batch_id"])
    for sku, ids in batches.items():
        left = closing.get(sku, 0)
        for batch_id in ids:
            cap = received.get(batch_id)
            take = left if cap is None else min(left, cap)
            conn.execute("UPDATE stock_batches SET qty_on_hand = ? WHERE batch_id = ?", (take, batch_id))
            left -= take
        if left > 0:                                   # more stock than the batches can explain: oldest keeps it
            conn.execute("UPDATE stock_batches SET qty_on_hand = qty_on_hand + ? WHERE batch_id = ?", (left, ids[-1]))


def rewind(db_path: Path, day: date) -> None:
    """Turn a COPY of the shop into the shop as it stood on the morning of `day` (before any sale that day)."""
    d = day.isoformat()
    conn = connect(db_path)
    conn.execute("PRAGMA foreign_keys = OFF")          # a throwaway copy: delete in any order
    try:
        with conn:
            for table, column in (("sales_lines", "date"), ("daily_stock", "date"), ("wastage_log", "date"),
                                  ("stock_counts", "count_date"), ("goods_received", "date_received"),
                                  ("purchase_orders", "date_ordered"), ("stock_batches", "received_date"),
                                  ("event_log", "shop_date")):
                conn.execute(f"DELETE FROM {table} WHERE {column} >= ?", (d,))
            conn.execute("DELETE FROM purchase_orders WHERE status = 'Draft'")
            # Delivered later than that morning, or still open now: it was an open order back then.
            conn.execute("""UPDATE purchase_orders
                            SET status = CASE WHEN expected_date < ? THEN 'Overdue' ELSE 'Open' END,
                                grn_id = NULL, date_received = NULL
                            WHERE date_received >= ? OR status IN ('Open', 'Overdue')""", (d, d))
            conn.execute("DELETE FROM imported_lines")
            conn.execute("DELETE FROM drafts")         # the owner's later drafts did not exist yet
            _rebuild_batches(conn, d)
    finally:
        conn.close()


# ------------------------------------------------------------ one night

def _summary(day: date, results: list[dict], brief: dict, db_path: Path | None) -> dict:
    """What the night produced, in a shape that can be saved as JSON and checked later.

    Two warning lists are kept so the checker can compare them on the same mornings (an A/B test):
      warned_skus - every product the agents flagged (drafted or short while on order), ~55 a day
      told_skus   - only the costliest few by ₹ at risk (engine/risk.py), what the owner would be told
    """
    drafted = [{"draft_id": d["draft_id"], "kind": d["kind"], "title": d["title"],
                "lines": [{"sku_id": l.get("sku_id"), "product_name": l.get("product_name"), "qty": l.get("qty"),
                           "on_hand": l.get("on_hand")} for l in d["details"]["lines"]]}
               for r in results for d in r["drafts"]]
    short = orders.short_while_on_order(day, db_path)
    warned = sorted({l["sku_id"] for d in drafted if d["kind"] == "purchase_order" for l in d["lines"]}
                    | {s["sku_id"] for s in short if s["po_status"] != "Draft"})
    ranked = risk.ranked_warnings(day, db_path=db_path)
    return {"day": day.isoformat(), "brief": brief["text"], "used_ai": brief["used_ai"],
            "cost_usd": round(brief["usage"].get("cost_usd", 0.0), 6),
            "agents": {r["agent"]: {"lines": r["lines"], "facts": r["facts"]} for r in results},
            "drafts": drafted, "warned_skus": warned,
            "told_skus": [r["sku_id"] for r in ranked if r["action"].startswith("tell owner")],
            "inr_at_risk": {r["sku_id"]: r["inr_at_risk"] for r in ranked}}


def run_day(day: date | None = None, use_ai: bool = True, chat_fn: Callable = chat,
            db_path: Path | None = None, log: bool = True, by: str = "scheduler") -> dict:
    """Run the whole night once for one shop day: the four agents, then the brief.
    by: who started it, kept in the log ("clock" = the nightly clock, "button" = the owner pressed it).

    On the real shop this creates drafts for the owner and writes a 'loop_run' line to event_log,
    so anyone can see when the loop last ran and what it found. Returns the night's summary.
    """
    day = day or config.AS_OF
    results = morning_brief.run_night_agents(day, db_path)
    if use_ai:
        brief = morning_brief.write_brief(results, chat_fn, db_path, day)
    else:
        plain = morning_brief.plain_brief(results, db_path, day)
        brief = {"text": plain, "used_ai": False, "usage": {"cost_usd": 0.0}}
    summary = _summary(day, results, brief, db_path)
    if log:
        conn = connect(db_path or config.DB_PATH)
        try:
            with conn:
                log_event(conn, "loop_run", None, None, ACTOR,
                          {"brief": summary["brief"], "drafts": [d["draft_id"] for d in summary["drafts"]],
                           "used_ai": summary["used_ai"], "cost_usd": summary["cost_usd"], "by": by}, day)
        finally:
            conn.close()
    return summary


def last_run(db_path: Path | None = None) -> dict | None:
    """When the loop last ran on the real shop and what it said, or None if it never ran."""
    conn = connect(db_path or config.DB_PATH)
    try:
        row = conn.execute("""SELECT shop_date, recorded_at, details FROM event_log
                              WHERE event_type = 'loop_run' ORDER BY event_id DESC LIMIT 1""").fetchone()
    finally:
        conn.close()
    if row is None:
        return None
    return {"shop_date": row["shop_date"], "recorded_at": row["recorded_at"], **json.loads(row["details"])}


# ------------------------------------------------------------ many nights (replay)

def run_range(start: date, end: date, use_ai: bool = False, chat_fn: Callable = chat,
              source: Path | None = None, save_to: Path | None = None) -> list[dict]:
    """Replay every morning from start to end (both included) on rewound copies. shop.db is only read.

    Saves the list of nights to logs/replay_<start>_<end>.json (or save_to) and returns it.
    """
    if end < start:
        raise ValueError("The replay must end on or after its start day.")
    source = source or config.DB_PATH
    nights = []
    with tempfile.TemporaryDirectory() as folder:
        for n in range((end - start).days + 1):
            day = start + timedelta(days=n)
            copy = Path(folder) / f"shop_{day.isoformat()}.db"
            _copy_shop(source, copy)
            rewind(copy, day)
            nights.append(run_day(day, use_ai, chat_fn, copy, log=False))
            copy.unlink()
    target = save_to or config.LOG_DIR / f"replay_{start.isoformat()}_{end.isoformat()}.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps({"made_at": datetime.now().isoformat(timespec="seconds"),
                                  "used_ai": use_ai, "nights": nights}, ensure_ascii=False, indent=1),
                      encoding="utf-8")
    return nights


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the night agents now, or replay past mornings.")
    parser.add_argument("--replay", nargs=2, metavar=("START", "END"), help="replay these days, e.g. 2026-11-01 2026-11-29")
    parser.add_argument("--no-ai", action="store_true", help="tonight's run: plain brief, no AI cost")
    parser.add_argument("--ai", action="store_true", help="replay: let the AI write each brief (costs a little)")
    args = parser.parse_args()
    if args.replay:
        start, end = (date.fromisoformat(x) for x in args.replay)
        nights = run_range(start, end, use_ai=args.ai)
        for night in nights:
            print(f"{night['day']}: {len(night['warned_skus'])} flagged, {len(night['told_skus'])} told, "
                  f"{len(night['drafts'])} drafts")
        print(f"Saved {len(nights)} mornings to {config.LOG_DIR}. AI cost ${sum(x['cost_usd'] for x in nights):.4f}")
    else:
        night = run_day(use_ai=not args.no_ai)
        print(night["brief"])
        print(f"\n{len(night['drafts'])} new drafts wait for approval. Logged as 'loop_run' for {night['day']}.")


if __name__ == "__main__":
    main()
