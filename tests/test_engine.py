"""Tests for the stock maths in app/engine/stock.py.

The demo data is loaded once into a throwaway database, so the real shop.db is untouched.
Run with:   python -m pytest tests/test_engine.py -v
"""

from datetime import date

import pandas as pd
import pytest

from app import config
from app.db.load_demo import load_demo
from app.engine.stock import (
    at_or_below_reorder_point,
    batches_expiring,
    days_of_cover,
    reorder_point,
    sales_velocity,
    stock_on,
)

LAST_DATA_DAY = date(2026, 11, 29)


@pytest.fixture(scope="module")
def db(tmp_path_factory):
    """A fresh database with the demo data, shared by every test in this file."""
    db_path = tmp_path_factory.mktemp("db") / "test_shop.db"
    load_demo(db_path)
    return db_path


# ------------------------------------------------------------ stock_on

def test_stock_on_last_data_day(db):
    assert stock_on("KS041", LAST_DATA_DAY, db) == 8    # Sun Lite oil, owner question Q01


def test_stock_today_uses_last_known_closing(db):
    # Today (30 Nov) has no row yet, so stock is 29 Nov's closing.
    assert stock_on("KS041", db_path=db) == 8


def test_every_product_matches_daily_stock_csv(db):
    csv = pd.read_csv(config.DATA_DIR / "daily_stock.csv")
    expected = csv[csv["date"] == LAST_DATA_DAY.isoformat()].set_index("sku_id")["closing_qty"]
    for sku, qty in expected.items():
        assert stock_on(sku, LAST_DATA_DAY, db) == qty, sku
    assert len(expected) == 142


def test_unknown_product_is_an_error(db):
    with pytest.raises(ValueError):
        stock_on("KS9999", db_path=db)


# ------------------------------------------------------------ speed and cover

def test_sales_velocity_is_28_day_average(db):
    # KS041 sold 58 units from 2 Nov to 29 Nov.
    assert sales_velocity("KS041", db_path=db) == pytest.approx(58 / 28)


def test_days_of_cover(db):
    assert days_of_cover("KS041", db_path=db) == pytest.approx(8 / (58 / 28))   # about 3.9 days


def test_out_of_stock_has_zero_cover(db):
    assert days_of_cover("KS001", db_path=db) == 0    # Fresh Toned Milk: 0 on the shelf


def test_no_sales_means_no_cover_number(db):
    assert days_of_cover("KS104", db_path=db) is None  # Red Pepper Sauce: nothing sold in 28 days


# ------------------------------------------------------------ reorder trigger

def test_reorder_point_is_the_shops_level(db):
    assert reorder_point("KS022", db) == 4


def test_reorder_list_has_58_products(db):
    # 58 products are at or below their level. 18 of them already have an open order;
    # orders.py (step 6) removes those, leaving the 40 that test scenario SC10 expects.
    skus = [row["sku_id"] for row in at_or_below_reorder_point(db_path=db)]
    assert len(skus) == 58
    assert "KS022" in skus                   # Select Atta: stock 2, level 4 (SC05)
    assert "KS041" not in skus               # stock 8 is above its level of 7


# ------------------------------------------------------------ expiry

def test_expiring_in_next_3_days(db):
    # Owner question Q04: 5 batches, 17 units expire today, tomorrow or the day after.
    batches = batches_expiring(3, db_path=db)
    assert len(batches) == 5
    assert sum(b["qty_on_hand"] for b in batches) == 17
    assert [b["days_left"] for b in batches] == sorted(b["days_left"] for b in batches)  # soonest first


def test_bread_expires_tomorrow(db):
    # Test scenario SC03: 6 units of White Sandwich Bread expire 1 Dec.
    bread = [b for b in batches_expiring(3, db_path=db) if b["sku_id"] == "KS010"]
    assert bread[0]["qty_on_hand"] == 6 and bread[0]["days_left"] == 1


def test_changing_today_changes_the_answer(db):
    # Proves "today" comes from the setting, not the computer's clock.
    later = batches_expiring(3, as_of=date(2026, 12, 1), db_path=db)
    assert (len(later), sum(b["qty_on_hand"] for b in later)) == (8, 21)
    much_later = batches_expiring(3, as_of=date(2026, 12, 3), db_path=db)
    assert any(b["expired"] for b in much_later)   # bread from 1 Dec is now past its date
