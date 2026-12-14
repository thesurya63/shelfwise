"""Tests for the scheduler: the nightly run, its log line, and the replay's time machine.

The big promise to check: a replayed morning can never see the future, and replaying never
changes the real shop. No AI is used (a fake writer stands in where the AI would be).
Run with:   python -m pytest tests/test_scheduler.py -v
"""

import hashlib
import json
from datetime import date

import pytest

from app.db.connection import connect
from app.db.load_demo import load_demo
from app.orchestrator import scheduler

DAY = date(2026, 11, 10)


@pytest.fixture(scope="module")
def shop(tmp_path_factory):
    """One fresh demo shop shared by the tests that only read it."""
    db = tmp_path_factory.mktemp("shop") / "shop.db"
    load_demo(db)
    return db


@pytest.fixture(scope="module")
def rewound(shop, tmp_path_factory):
    """A copy of the shop turned back to the morning of 10 Nov."""
    copy = tmp_path_factory.mktemp("rewound") / "shop.db"
    scheduler._copy_shop(shop, copy)
    scheduler.rewind(copy, DAY)
    return copy


@pytest.fixture(scope="module")
def replay(shop, tmp_path_factory):
    """Replay two mornings (29 and 30 Nov) and keep the fingerprint of shop.db from before."""
    before = hashlib.sha256(shop.read_bytes()).hexdigest()
    out = tmp_path_factory.mktemp("logs") / "replay.json"
    nights = scheduler.run_range(date(2026, 11, 29), date(2026, 11, 30), source=shop, save_to=out)
    return {"nights": nights, "file": out, "before": before}


def one(db, sql, params=()):
    conn = connect(db)
    try:
        return conn.execute(sql, params).fetchone()[0]
    finally:
        conn.close()


# ------------------------------------------------------------ the time machine

def test_rewind_removes_everything_from_that_day_on(rewound):
    d = DAY.isoformat()
    assert one(rewound, "SELECT MAX(date) FROM sales_lines") < d
    assert one(rewound, "SELECT MAX(date) FROM daily_stock") == "2026-11-09"
    assert one(rewound, "SELECT COUNT(*) FROM purchase_orders WHERE date_ordered >= ?", (d,)) == 0
    assert one(rewound, "SELECT COUNT(*) FROM goods_received WHERE date_received >= ?", (d,)) == 0
    assert one(rewound, "SELECT COUNT(*) FROM drafts") == 0


def test_rewind_turns_later_deliveries_back_into_open_orders(rewound):
    """An order that arrived after that morning was still on its way then."""
    assert one(rewound, "SELECT COUNT(*) FROM purchase_orders WHERE date_received >= ?", (DAY.isoformat(),)) == 0
    assert one(rewound, "SELECT COUNT(*) FROM purchase_orders WHERE status IN ('Open', 'Overdue')") > 0
    late = one(rewound, """SELECT COUNT(*) FROM purchase_orders
                           WHERE status = 'Overdue' AND expected_date >= ?""", (DAY.isoformat(),))
    assert late == 0                                      # 'Overdue' only when it was really late that day


def test_rewind_puts_each_products_stock_back_into_its_batches(rewound):
    """Units in the batches add up to the closing stock of the day before, for every product."""
    conn = connect(rewound)
    try:
        wrong = conn.execute("""
            SELECT b.sku_id FROM stock_batches b
            JOIN daily_stock d ON d.sku_id = b.sku_id AND d.date = '2026-11-09'
            GROUP BY b.sku_id HAVING SUM(b.qty_on_hand) != MAX(d.closing_qty)""").fetchall()
    finally:
        conn.close()
    assert wrong == []


# ------------------------------------------------------------ replay

def test_replay_of_the_last_morning_matches_the_real_night_agents(replay):
    last = replay["nights"][-1]
    assert last["day"] == "2026-11-30"
    assert last["agents"]["reorder"]["facts"]["products_to_order"] == 40     # same as tests/test_night_agents.py
    assert last["agents"]["reorder"]["facts"]["short_while_on_order"] == 18
    assert len(last["warned_skus"]) == 58


def test_replay_keeps_the_short_told_list_next_to_the_full_one(replay):
    """The A/B test: same morning, the full list (A) and the short list (B): 5 empty + 10 running out soon."""
    last = replay["nights"][-1]
    assert len(last["told_skus"]) == 15
    assert last["told_skus"][0] == "KS001"                    # milk, ₹891 at risk (tests/test_risk.py)
    assert last["inr_at_risk"]["KS001"] == 891
    assert set(last["told_skus"]) <= set(last["warned_skus"])     # B is a short slice of A, never new products
    assert set(last["inr_at_risk"]) == set(last["warned_skus"])   # every flagged product has a ₹ figure
    assert sum(last["inr_at_risk"][s] for s in last["told_skus"]) == 4405


def test_replay_writes_each_morning_with_its_own_date(replay):
    first = replay["nights"][0]
    assert first["day"] == "2026-11-29"
    assert "29 Nov 2026" in first["brief"]
    saved = json.loads(replay["file"].read_text(encoding="utf-8"))
    assert [n["day"] for n in saved["nights"]] == ["2026-11-29", "2026-11-30"]
    assert saved["used_ai"] is False and all(n["cost_usd"] == 0 for n in saved["nights"])


def test_replay_never_changes_the_real_shop(shop, replay):
    assert hashlib.sha256(shop.read_bytes()).hexdigest() == replay["before"]


def test_replay_refuses_an_end_before_its_start(shop):
    with pytest.raises(ValueError):
        scheduler.run_range(date(2026, 11, 5), date(2026, 11, 1), source=shop)


# ------------------------------------------------------------ tonight's run on the real shop

def fake_writer(messages, tools=None, force_tool=None):
    return {"content": "Good morning from the fake writer.", "tool_calls": [],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "cost_usd": 0.0001}}


def test_tonights_run_makes_drafts_and_logs_itself(tmp_path):
    db = tmp_path / "shop.db"
    load_demo(db)
    assert scheduler.last_run(db) is None
    night = scheduler.run_day(use_ai=True, chat_fn=fake_writer, db_path=db)
    assert night["brief"] == "Good morning from the fake writer." and night["cost_usd"] == 0.0001
    assert len(night["drafts"]) >= 5                       # the reorder drafts wait for the owner
    assert one(db, "SELECT COUNT(*) FROM drafts WHERE status = 'Pending'") == len(night["drafts"])
    last = scheduler.last_run(db)
    assert last["shop_date"] == "2026-11-30" and last["drafts"] == [d["draft_id"] for d in night["drafts"]]

    again = scheduler.run_day(use_ai=False, db_path=db)    # a second run the same night orders nothing twice
    assert not [d for d in again["drafts"] if d["kind"] == "purchase_order"]
