"""Tests for the nightly clock (app/orchestrator/clock.py).

The clock is tested with made-up times (5:59, 6:00, 9:30), never the real computer clock, so the tests
give the same answer whenever they run. Real runs use the plain brief (no AI, free).
Run with:   python -m pytest tests/test_clock.py -v
"""

import threading
from datetime import date, datetime, time

import pytest

from app.db.load_demo import load_demo
from app.orchestrator import clock, scheduler

DAY = date(2026, 11, 30)
AT = lambda h, m: datetime(2026, 11, 30, h, m)          # a made-up "now" on the computer clock
SIX = time(6, 0)


@pytest.fixture()
def shop(tmp_path):
    db = tmp_path / "shop.db"
    load_demo(db)
    return db


def free_run(day, db_path=None, by="clock"):
    """The real night, with the plain brief instead of the AI (no cost, no internet)."""
    return scheduler.run_day(day, use_ai=False, db_path=db_path, by=by)


# ------------------------------------------------------------ the rule

def test_nothing_is_due_before_the_morning_run_time():
    assert not clock.run_is_due(AT(5, 59), None, SIX)
    assert clock.run_is_due(AT(6, 0), None, SIX)


def test_it_runs_once_every_real_day():
    assert not clock.run_is_due(AT(9, 30), AT(6, 0), SIX)                         # already ran this morning
    assert clock.run_is_due(datetime(2026, 12, 1, 6, 0), AT(6, 0), SIX)           # next real day: due again


# ------------------------------------------------------------ running

def test_before_six_the_agents_are_not_woken(shop):
    calls = []
    assert clock.run_if_due(AT(5, 59), DAY, lambda d, db_path=None, by=None: calls.append(d), shop) is None
    assert calls == []


def test_pc_off_at_six_catches_up_when_the_app_opens_and_runs_only_once(shop):
    first = clock.run_if_due(AT(9, 30), DAY, free_run, shop)            # app opened at 9:30
    assert first["day"] == "2026-11-30" and first["drafts"]             # the night ran: drafts are waiting
    assert scheduler.last_run(shop)["shop_date"] == "2026-11-30"        # ... and it is on record
    assert scheduler.last_run(shop)["by"] == "clock"
    assert clock.run_if_due(AT(9, 40), DAY, free_run, shop) is None     # ten minutes later: nothing
    assert clock.run_if_due(AT(23, 0), DAY, free_run, shop) is None     # nor that night


def test_the_button_never_blocks_the_clock(shop):
    free_run(DAY, shop, by="button")                                    # owner pressed it at 00:30
    assert clock.last_clock_run(shop) is None
    assert clock.run_if_due(AT(6, 0), DAY, free_run, shop)["day"] == "2026-11-30"   # 6:00 still fires


def test_a_broken_night_is_reported_not_crashed(shop):
    def broken(day, db_path=None, by=None):
        raise RuntimeError("database is locked")
    result = clock.run_if_due(AT(6, 0), DAY, broken, shop)
    assert result["error"] == "RuntimeError: database is locked"
    assert scheduler.last_run(shop) is None                             # nothing logged: it will try again


# ------------------------------------------------------------ the background loop

def test_the_background_clock_checks_at_once_and_can_be_stopped(shop):
    results, seen = [], threading.Event()

    def record(result):
        results.append(result)
        seen.set()

    stop = clock.start(every_minutes=10, now_fn=lambda: AT(9, 30),
                       run_fn=lambda d, db_path=None, by=None: {"day": d.isoformat()}, db_path=shop, on_result=record)
    try:
        assert seen.wait(10), "the clock did not check straight away"
        assert results == [{"day": "2026-11-30"}]
    finally:
        stop.set()
