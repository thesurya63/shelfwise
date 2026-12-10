"""Tests for owner summaries (app/engine/reports.py) and product search (app/engine/catalog.py).

Run with:   python -m pytest tests/test_reports.py -v
"""

from datetime import date

import pytest

from app.db.load_demo import load_demo
from app.engine.catalog import find_products
from app.engine.reports import daily_sales, format_inr, parse_day, top_sellers, wastage_for_month


@pytest.fixture(scope="module")
def db(tmp_path_factory):
    path = tmp_path_factory.mktemp("db") / "test_shop.db"
    load_demo(path)
    return path


# ------------------------------------------------------------ ₹ and dates

@pytest.mark.parametrize("amount, text", [
    (123456, "₹1,23,456.00"),
    (1438.64, "₹1,438.64"),
    (999, "₹999.00"),
    (0, "₹0.00"),
    (10_000_000, "₹1,00,00,000.00"),     # one crore
    (-5, "-₹5.00"),
])
def test_indian_digit_grouping(amount, text):
    assert format_inr(amount) == text


def test_parse_day():
    today = date(2026, 11, 30)
    assert parse_day("yesterday", today) == date(2026, 11, 29)
    assert parse_day("Today", today) == today
    assert parse_day("2026-11-01", today) == date(2026, 11, 1)
    with pytest.raises(ValueError):
        parse_day("last tuesday", today)


# ------------------------------------------------------------ owner questions

def test_q02_yesterdays_sales(db):
    s = daily_sales(date(2026, 11, 29), db)
    assert (s["total_text"], s["bills"]) == ("₹29,582.00", 75)


def test_q03_top_three_last_7_days(db):
    top = top_sellers(7, 3, db_path=db)
    assert [(t["product_name"], t["units"]) for t in top] == [
        ("Fresh Toned Milk", 178), ("Homogenised Toned Milk", 70), ("Malai Paneer", 40)]


def test_q06_november_wastage(db):
    w = wastage_for_month("2026-11", db)
    assert w["value_text"] == "₹1,438.64"
    assert sum(r["units"] for r in w["by_reason"]) == w["units"]
    with pytest.raises(ValueError):
        wastage_for_month("November", db)


# ------------------------------------------------------------ product search

def test_find_by_owners_words(db):
    assert find_products("Sun Lite oil", db_path=db)[0]["sku_id"] == "KS041"
    assert find_products("mixed fruit jam", db_path=db)[0]["sku_id"] == "KS103"


def test_find_by_code_and_nothing_found(db):
    assert [p["sku_id"] for p in find_products("ks041", db_path=db)] == ["KS041"]
    assert find_products("xyzzy", db_path=db) == []
