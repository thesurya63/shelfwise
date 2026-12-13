"""Tests for adding / editing products with units and prices (app/engine/products.py).

Run with:   python -m pytest tests/test_products.py -v
"""

import json
import shutil

import pytest

from app.db.connection import connect
from app.db.load_demo import load_demo
from app.engine import products

# A 25 kg bag of loose atta: bought by the bag, sold by the kg.
LOOSE_ATTA = {
    "product_name": "Loose Chakki Atta", "brand": None, "category": "Foodgrains, Oil & Masala",
    "sale_unit": "kg", "purchase_unit": "bag", "units_per_purchase": 25,
    "cost_price_inr": 38.0, "selling_price_inr": 44.0, "mrp_inr": 46.0,
    "supplier_id": "SUP02", "reorder_level": 20, "reorder_qty": 50, "is_perishable": False,
}


@pytest.fixture(scope="module")
def base(tmp_path_factory):
    path = tmp_path_factory.mktemp("base") / "base.db"
    load_demo(path)
    return path


@pytest.fixture
def db(base, tmp_path):
    path = tmp_path / "shop.db"
    shutil.copy(base, path)
    return path


def last_event(db):
    conn = connect(db)
    try:
        return dict(conn.execute("SELECT * FROM event_log ORDER BY event_id DESC LIMIT 1").fetchone())
    finally:
        conn.close()


# ------------------------------------------------------------ checks

def test_a_good_product_has_no_problems():
    assert products.check_product(LOOSE_ATTA) == ([], [])


@pytest.mark.parametrize("change, words", [
    ({"cost_price_inr": None}, "Missing: cost_price_inr"),
    ({"selling_price_inr": ""}, "Missing: selling_price_inr"),
    ({"purchase_unit": None}, "Missing: purchase_unit"),
    ({"selling_price_inr": 50.0}, "above the MRP"),
    ({"cost_price_inr": 0}, "price above ₹0"),
    ({"units_per_purchase": 0}, "at least 1"),
    ({"units_per_purchase": 2.5}, "whole number"),
    ({"purchase_unit": "KG"}, "same unit"),          # kg in, kg out, but 25 per 'purchase'? refused
])
def test_bad_products_are_refused(change, words):
    problems, _ = products.check_product({**LOOSE_ATTA, **change})
    assert any(words in p for p in problems), problems


def test_selling_below_cost_is_a_warning_not_a_refusal():
    problems, warnings = products.check_product({**LOOSE_ATTA, "selling_price_inr": 30.0})
    assert problems == [] and "loses money" in warnings[0]


@pytest.mark.parametrize("raw", ["98480 22338", "+91-9848022338", "09848022338", "919848022338"])
def test_phone_numbers_are_cleaned(raw):
    assert products.clean_phone(raw) == "+919848022338"


@pytest.mark.parametrize("raw", ["12345", "5848022338", "", "98480-2233"])
def test_bad_phone_numbers_are_refused(raw):
    with pytest.raises(ValueError):
        products.clean_phone(raw)


# ------------------------------------------------------------ saving

def test_add_product_saves_and_logs(db):
    result = products.add_product(LOOSE_ATTA, actor="owner", db_path=db)
    assert result["sku_id"] == "KS143" and result["warnings"] == []
    event = last_event(db)
    assert (event["event_type"], event["sku_id"], event["actor"]) == ("product_added", "KS143", "owner")
    assert products.to_sale_units("KS143", 2, "bag", db_path=db) == 50      # 2 bags = 50 kg
    assert products.to_sale_units("KS143", 3, "kg", db_path=db) == 3


def test_add_refuses_missing_price_unknown_supplier_and_duplicates(db):
    with pytest.raises(ValueError, match="Missing: cost_price_inr"):
        products.add_product({**LOOSE_ATTA, "cost_price_inr": None}, db_path=db)
    with pytest.raises(ValueError, match="Unknown supplier"):
        products.add_product({**LOOSE_ATTA, "supplier_id": "SUP99"}, db_path=db)
    with pytest.raises(ValueError, match="Unknown field"):
        products.add_product({**LOOSE_ATTA, "sellng_price_inr": 44.0}, db_path=db)
    products.add_product(LOOSE_ATTA, db_path=db)
    with pytest.raises(ValueError, match="already exists as KS143"):
        products.add_product(LOOSE_ATTA, db_path=db)


def test_update_logs_old_and_new_values(db):
    """Select Atta (KS022): start buying it by the carton of 6."""
    result = products.update_product("KS022", {"purchase_unit": "carton", "units_per_purchase": 6}, db_path=db)
    assert result["changed"] == {"purchase_unit": ["pcs", "carton"], "units_per_purchase": [1, 6]}
    details = json.loads(last_event(db)["details"])
    assert details["changed"]["units_per_purchase"] == [1, 6]
    assert products.to_sale_units("KS022", 2, "carton", db_path=db) == 12


def test_update_refuses_selling_above_mrp_and_changes_nothing(db):
    with pytest.raises(ValueError, match="above the MRP"):
        products.update_product("KS022", {"selling_price_inr": 301.0}, db_path=db)   # MRP is 300
    conn = connect(db)
    try:
        assert conn.execute("SELECT selling_price_inr FROM products WHERE sku_id='KS022'").fetchone()[0] == 300.0
    finally:
        conn.close()


def test_supplier_phone_is_saved_and_logged(db):
    saved = products.set_supplier_phone("SUP06", "98480 22338", db_path=db)
    assert saved == {"supplier_id": "SUP06", "supplier_name": "Coastal Beverages", "phone": "+919848022338"}
    assert json.loads(last_event(db)["details"]) == {"supplier_id": "SUP06", "old": None, "new": "+919848022338"}


def test_unknown_unit_is_refused(db):
    with pytest.raises(ValueError, match="not 'bag'"):
        products.to_sale_units("KS022", 1, "bag", db_path=db)


# ------------------------------------------------------------ suppliers

def test_add_supplier_checks_and_logs(db):
    saved = products.add_supplier({"supplier_name": "Sri Krishna Agencies", "gstin": "36aaacs1234k1z2",
                                   "phone": "98480 22338"}, db_path=db)
    assert saved["supplier_id"] == "SUP07" and saved["gstin"] == "36AAACS1234K1Z2"
    assert saved["phone"] == "+919848022338" and saved["lead_time_days"] == 2
    assert last_event(db)["event_type"] == "supplier_added"
    with pytest.raises(ValueError, match="already exists as SUP07"):
        products.add_supplier({"supplier_name": "sri krishna agencies"}, db_path=db)
    with pytest.raises(ValueError, match="Not a GST number"):
        products.add_supplier({"supplier_name": "Another", "gstin": "12345"}, db_path=db)


def test_find_supplier_by_gstin_or_name(db):
    from app.engine import catalog
    products.add_supplier({"supplier_name": "Sri Krishna Agencies", "gstin": "36AAACS1234K1Z2"}, db_path=db)
    assert catalog.find_supplier("SKA", gstin="36AAACS1234K1Z2", db_path=db)["supplier_id"] == "SUP07"
    assert catalog.find_supplier("ANNAPURNA WHOLESALE", db_path=db)["supplier_id"] == "SUP02"
    assert catalog.find_supplier("Unknown Traders", db_path=db) is None
