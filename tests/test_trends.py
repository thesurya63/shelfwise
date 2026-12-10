"""Tests for sales trends in app/engine/trends.py (festival planning, test scenario SC09).

Run with:   python -m pytest tests/test_trends.py -v
"""

from datetime import date

import pytest

from app import config
from app.db.load_demo import load_demo
from app.engine.trends import festival_lift, sales_lift, sales_per_day

DIWALI = config.FESTIVAL_DAYS["Diwali 2026"]
STAPLES = {"Edible Oils & Ghee", "Salt, Sugar & Jaggery", "Atta, Flours & Sooji", "Dals & Pulses"}


@pytest.fixture(scope="module")
def db(tmp_path_factory):
    """A fresh database with the demo data (trends only read)."""
    path = tmp_path_factory.mktemp("db") / "test_shop.db"
    load_demo(path)
    return path


@pytest.fixture(scope="module")
def diwali(db):
    return festival_lift(DIWALI, db_path=db)


def test_festival_staples_sell_about_double(diwali):
    # SC09: oils, sugar, atta and dal sell ~2x in the 9 days before Diwali.
    lifts = {g["sub_category"]: g["lift"] for g in diwali["groups"]}
    for staple in STAPLES:
        assert 2.0 <= lifts[staple] <= 2.5, staple
    top_four = {g["sub_category"] for g in diwali["groups"][:4]}
    assert top_four == STAPLES


def test_rice_and_masalas_barely_move(diwali):
    lifts = {g["sub_category"]: g["lift"] for g in diwali["groups"]}
    assert lifts["Rice & Rice Products"] < 1.5
    assert lifts["Masalas & Spices"] < 1.5


def test_stretches_touch_but_do_not_overlap(diwali):
    assert diwali["festival_stretch"] == ("2026-10-30", "2026-11-07")
    assert diwali["normal_stretch"] == ("2026-09-01", "2026-10-29")


def test_per_day_is_total_divided_by_days(db):
    # Salt, sugar & jaggery: units sold over the 9 festival days / 9 = about 21.4 a day.
    rate = sales_per_day(date(2026, 10, 30), date(2026, 11, 7), db_path=db)["Salt, Sugar & Jaggery"]
    assert rate == pytest.approx(21.4, abs=0.1)


def test_group_by_product(db):
    rates = sales_per_day(date(2026, 11, 2), date(2026, 11, 29), group_by="sku_id", db_path=db)
    assert rates["KS041"] == pytest.approx(58 / 28)     # matches stock.sales_velocity


def test_empty_range_and_bad_group(db):
    assert sales_per_day(date(2026, 11, 7), date(2026, 11, 1), db_path=db) == {}
    assert sales_lift(date(2026, 11, 7), date(2026, 11, 1), date(2026, 11, 7), date(2026, 11, 1), db_path=db) == []
    with pytest.raises(ValueError):
        sales_per_day(date(2026, 11, 1), date(2026, 11, 7), group_by="price; DROP TABLE products", db_path=db)
