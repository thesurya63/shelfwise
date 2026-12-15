"""The nightly clock: wakes the agents up once a day, by itself, so nobody has to press a button.

Every few minutes (config.CLOCK_CHECK_MINUTES) the clock asks three questions:
  1. Is it past the morning run time (config.NIGHTLY_RUN_AT, 6:00) on the computer's clock?
  2. What is the shop's day? (config.AS_OF, as everywhere else: ground rule 5)
  3. Has the CLOCK already run today, on the real calendar? (each run is logged as 'loop_run', by "clock")
Past the time + not yet run today -> run the night once (scheduler.run_day). Otherwise do nothing.
So it fires every real morning, whatever the shop day is; pressing the button never blocks it.

Why a clock inside the app and not Windows Task Scheduler: no setup on each PC, and if the PC was off at
6:00 the run simply happens when the app opens ("catch-up"). Because it checks "already ran today?", it
never runs twice on the same day, even after a restart.

The computer's clock decides only WHEN to wake up. Which day the agents look at never comes from it.
A run does exactly what the Morning brief button does: drafts and a brief; nothing is ordered without
the owner's approval (ground rule 3).
"""

import threading
import traceback
from datetime import date, datetime, time
from pathlib import Path
from typing import Callable

from app import config
from app.db.connection import connect
from app.orchestrator import scheduler


def last_clock_run(db_path: Path | None = None) -> datetime | None:
    """When the CLOCK last ran the night (real computer time), or None. Runs from the button don't count:
    pressing "Morning brief" never stops the clock's own morning run."""
    conn = connect(db_path or config.DB_PATH)
    try:
        row = conn.execute("""SELECT recorded_at FROM event_log WHERE event_type = 'loop_run'
                              AND json_extract(details, '$.by') = 'clock'
                              ORDER BY event_id DESC LIMIT 1""").fetchone()
    finally:
        conn.close()
    return datetime.fromisoformat(row["recorded_at"]) if row else None


def run_is_due(now: datetime, last_clock: datetime | None, run_at: time | None = None) -> bool:
    """Plain calendar rule: once every real day, from the run time. Due if it's past 6:00 and the clock
    hasn't run yet on today's (real) date."""
    if now.time() < (run_at or config.NIGHTLY_RUN_AT):
        return False
    return last_clock is None or last_clock.date() < now.date()


def run_if_due(now: datetime, shop_day: date | None = None, run_fn: Callable | None = None,
               db_path: Path | None = None) -> dict | None:
    """Run the night once if it's due. Returns what the run produced, {"error": ...} if it broke,
    or None if nothing was due."""
    if not run_is_due(now, last_clock_run(db_path)):
        return None
    run = run_fn or scheduler.run_day
    try:
        # run_day already falls back to the plain brief when the AI can't be reached, so an
        # internet problem still gives the owner a brief. This catch is for anything worse.
        return run(shop_day or config.AS_OF, db_path=db_path, by="clock")
    except Exception as problem:            # never let one bad night stop the clock for good
        return {"error": f"{type(problem).__name__}: {problem}", "trace": traceback.format_exc()}


def start(every_minutes: int | None = None, now_fn: Callable[[], datetime] = datetime.now,
          run_fn: Callable | None = None, db_path: Path | None = None,
          on_result: Callable[[dict], None] | None = None) -> threading.Event:
    """Start the clock in the background while the app is open. Checks once straight away (catch-up),
    then every `every_minutes`. Returns an Event: call .set() on it to stop the clock."""
    stop = threading.Event()
    wait_seconds = 60 * (every_minutes or config.CLOCK_CHECK_MINUTES)

    def loop() -> None:
        while not stop.is_set():
            result = run_if_due(now_fn(), run_fn=run_fn, db_path=db_path)
            if result is not None and on_result:
                on_result(result)
            stop.wait(wait_seconds)          # sleeps, but wakes at once if the app is closing

    threading.Thread(target=loop, name="nightly-clock", daemon=True).start()
    return stop
