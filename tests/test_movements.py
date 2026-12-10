"""Tests for the stock-changing functions in app/engine/movements.py.

The demo data is loaded once; every test then gets its own fresh copy of that database,
so one test's sale can't affect another test. Run with:  python -m pytest tests/test_movements.py -v
"""

from datetime import date
import shutil

import pytest

from app.db.connection import connect
from app.db.load_demo import load_demo
from app.engine.movements import apply_receipt, apply_sale, apply_wastage
from app.engine.stock import stock_on

TODAY = date(2026, 11, 30)


@pytest.fixture(scope="module")
def loaded_db(tmp_path_factory):
    """Load the demo data once (slow part)."""
    path = tmp_path_factory.mktemp("base") / "base.db"
    load_demo(path)
    return path


@pytest.fixture
def db(loaded_db, tmp_path):
    """A fresh copy of the loaded database for each test (fast)."""
    path = tmp_path / "shop.db"
    shutil.copy(loaded_db, path)
    return path


def one(db, sql, params=()):
    """Run one query and return its first row."""
    conn = connect(db)
    try:
        return conn.execute(sql, params).fetchone()
    finally:
        conn.close()


def batch_total(db, sku):
    return one(db, "SELECT COALESCE(SUM(qty_on_hand), 0) FROM stock_batches WHERE sku_id = ?", (sku,))[0]


def event_count(db):
    return one(db, "SELECT COUNT(*) FROM event_log")[0]


# ------------------------------------------------------------ sales

def test_sale_lowers_stock_and_opens_todays_row(db):
    apply_sale("KS041", 3, actor="owner", db_path=db)
    assert stock_on("KS041", TODAY, db) == 5
    row = one(db, "SELECT * FROM daily_stock WHERE date = '2026-11-30' AND sku_id = 'KS041'")
    assert (row["opening_qty"], row["sold_qty"], row["closing_qty"]) == (8, 3, 5)


def test_sale_takes_soonest_expiry_first(db):
    # KS023 has batch B02637 (1 unit, expires 5 Feb) and B02424 (5 units, expires 11 Feb).
    result = apply_sale("KS023", 3, actor="owner", db_path=db)
    assert result["batches"] == [{"batch_id": "B02637", "qty": 1}, {"batch_id": "B02424", "qty": 2}]
    assert one(db, "SELECT COUNT(*) FROM stock_batches WHERE batch_id = 'B02637'")[0] == 0   # empty batch removed
    assert one(db, "SELECT qty_on_hand FROM stock_batches WHERE batch_id = 'B02424'")[0] == 3


def test_sale_adds_bill_line_and_one_log_row(db):
    before = event_count(db)
    result = apply_sale("KS041", 2, actor="sales_sync", bill_id="BL009999", db_path=db)
    line = one(db, "SELECT * FROM sales_lines WHERE line_id = ?", (result["line_id"],))
    assert (line["bill_id"], line["qty"], line["line_amount_inr"]) == ("BL009999", 2, 2 * line["unit_price_inr"])
    assert result["line_id"] == "L0018154"                     # next after the demo's last line
    assert event_count(db) == before + 1
    assert one(db, "SELECT event_type, actor FROM event_log ORDER BY event_id DESC")[:] == ("sale", "sales_sync")


def test_sale_without_bill_gets_voice_bill_id(db):
    # A voice note ("sold 1 oil") has no bill number, so one is made up and labelled.
    first = apply_sale("KS041", 1, actor="owner", db_path=db)
    second = apply_sale("KS041", 1, actor="owner", db_path=db)
    assert (first["bill_id"], second["bill_id"]) == ("VOICE-2026-11-30-001", "VOICE-2026-11-30-002")


def test_overselling_is_refused_and_nothing_changes(db):
    before = event_count(db)
    with pytest.raises(ValueError, match="only 8 on the shelf"):
        apply_sale("KS041", 10, actor="owner", db_path=db)
    assert stock_on("KS041", TODAY, db) == 8
    assert event_count(db) == before
    assert one(db, "SELECT COUNT(*) FROM daily_stock WHERE date = '2026-11-30'")[0] == 0   # undone too


def test_bad_quantity_and_unknown_product_are_refused(db):
    with pytest.raises(ValueError):
        apply_sale("KS041", 0, actor="owner", db_path=db)
    with pytest.raises(ValueError):
        apply_sale("KS9999", 1, actor="owner", db_path=db)


def test_changing_a_past_day_is_refused(db):
    apply_sale("KS041", 1, actor="owner", db_path=db)                     # record now runs to 30 Nov
    with pytest.raises(ValueError, match="already runs to"):
        apply_sale("KS041", 1, actor="owner", as_of=date(2026, 11, 29), db_path=db)


# ------------------------------------------------------------ receipts

def test_receipt_adds_stock_and_a_new_batch(db):
    result = apply_receipt("KS022", 10, unit_cost=45.0, supplier_id="SUP02", actor="stock_in",
                           expiry_date=date(2027, 3, 1), db_path=db)
    assert stock_on("KS022", TODAY, db) == 12                              # 2 + 10
    assert (result["grn_id"], result["batch_id"]) == ("GRN0483", "B02895")
    batch = one(db, "SELECT * FROM stock_batches WHERE batch_id = 'B02895'")
    assert (batch["qty_on_hand"], batch["expiry_date"]) == (10, "2027-03-01")


def test_receipt_against_an_order_marks_it_delivered(db):
    apply_receipt("KS023", 21, unit_cost=50.0, supplier_id="SUP02", actor="stock_in",
                  po_id="PO02757", db_path=db)
    po = one(db, "SELECT status, date_received FROM purchase_orders WHERE po_id = 'PO02757'")
    assert tuple(po) == ("Delivered", "2026-11-30")


def test_receipt_against_wrong_order_is_refused(db):
    with pytest.raises(ValueError, match="not an open order"):
        apply_receipt("KS041", 5, unit_cost=100.0, supplier_id="SUP02", actor="stock_in",
                      po_id="PO02757", db_path=db)                         # PO02757 is for KS023
    assert stock_on("KS041", TODAY, db) == 8


# ------------------------------------------------------------ wastage

def test_wastage_is_valued_at_cost(db):
    cost = one(db, "SELECT cost_price_inr FROM products WHERE sku_id = 'KS010'")[0]
    result = apply_wastage("KS010", 2, reason="Spoiled", actor="owner", db_path=db)  # voice sample V08
    assert result["value_at_cost_inr"] == round(2 * cost, 2)
    assert stock_on("KS010", TODAY, db) == 4
    last = one(db, "SELECT qty, reason, batch_id FROM wastage_log ORDER BY wastage_id DESC")
    assert tuple(last) == (2, "Spoiled", "B02893")


# ------------------------------------------------------------ the record always adds up

def test_batches_always_match_closing_stock(db):
    apply_sale("KS023", 3, actor="owner", db_path=db)
    apply_receipt("KS023", 21, unit_cost=50.0, supplier_id="SUP02", actor="stock_in", po_id="PO02757", db_path=db)
    apply_wastage("KS023", 1, reason="Damaged / spilled", actor="owner", db_path=db)
    assert batch_total(db, "KS023") == stock_on("KS023", TODAY, db) == 6 - 3 + 21 - 1
    row = one(db, "SELECT * FROM daily_stock WHERE date = '2026-11-30' AND sku_id = 'KS023'")
    assert row["opening_qty"] + row["received_qty"] - row["sold_qty"] - row["wasted_qty"] == row["closing_qty"]
