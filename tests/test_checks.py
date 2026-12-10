"""Tests for the problem finders in app/engine/checks.py.

Each check must find exactly the problem planted in the demo data, and nothing else.
Run with:   python -m pytest tests/test_checks.py -v
"""

import pytest

from app.db.connection import connect
from app.db.load_demo import load_demo
from app.engine.checks import (
    count_variances,
    dead_stock,
    duplicate_bill_lines,
    is_dead_stock,
    price_above_mrp,
)


@pytest.fixture(scope="module")
def db(tmp_path_factory):
    """A fresh database with the demo data, shared by every test in this file (checks only read)."""
    path = tmp_path_factory.mktemp("db") / "test_shop.db"
    load_demo(path)
    return path


def test_count_gaps_on_29_nov(db):
    # SC01: Sun Lite oil counted 3 below the system; KS092 is a small 1-unit gap.
    gaps = count_variances(db_path=db)
    assert [(g["sku_id"], g["variance_qty"], g["recheck"]) for g in gaps] == [
        ("KS041", -3, True),
        ("KS092", -1, False),
    ]
    assert gaps[0]["count_date"] == "2026-11-29"


def test_selling_above_mrp(db):
    # SC06: 3 bill lines of KS075 at ₹48 when MRP is ₹43.
    lines = price_above_mrp(db_path=db)
    assert len(lines) == 3
    assert {line["sku_id"] for line in lines} == {"KS075"}
    assert all(line["over_mrp_inr"] == 5 for line in lines)


def test_duplicate_bill_line(db):
    # SC07: bill BL005982 has the same KS031 line saved twice.
    dups = duplicate_bill_lines(db_path=db)
    assert len(dups) == 1
    d = dups[0]
    assert (d["bill_id"], d["sku_id"], d["copies"], d["extra_value_inr"]) == ("BL005982", "KS031", 2, 600.0)


def test_dead_stock(db):
    # SC02: Mixed Fruit Jam (8 on hand, 4 sold) and Red Pepper Sauce (9 on hand, 3 sold).
    dead = dead_stock(db_path=db)
    assert [(d["sku_id"], d["on_hand"], d["sold"]) for d in dead] == [("KS103", 8, 4), ("KS104", 9, 3)]
    assert is_dead_stock("KS103", db_path=db) is True
    assert is_dead_stock("KS041", db_path=db) is False


def test_checks_change_nothing(db):
    conn = connect(db)
    try:
        before = conn.execute("SELECT COUNT(*) FROM event_log").fetchone()[0]
        count_variances(db_path=db), price_above_mrp(db_path=db)
        duplicate_bill_lines(db_path=db), dead_stock(db_path=db)
        after = conn.execute("SELECT COUNT(*) FROM event_log").fetchone()[0]
    finally:
        conn.close()
    assert before == after == 1   # only the load event
