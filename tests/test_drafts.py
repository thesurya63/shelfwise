"""Tests for the approval gate (app/engine/drafts.py): nothing changes until the owner approves.

Run with:   python -m pytest tests/test_drafts.py -v
"""

import pytest

from app.db.connection import connect
from app.db.load_demo import load_demo
from app.engine import drafts, orders
from app.engine.stock import stock_on


@pytest.fixture()
def db(tmp_path):
    path = tmp_path / "shop.db"
    load_demo(path)
    return path


def one(db, sql, params=()):
    conn = connect(db)
    try:
        return conn.execute(sql, params).fetchone()
    finally:
        conn.close()


def sale_draft(db, qty=2):
    return drafts.create_draft("sale", "test", "Sell sugar", [{"sku_id": "KS050", "product_name": "Sugar", "qty": qty}],
                               db_path=db)


def test_draft_changes_nothing_until_approved(db):
    before = stock_on("KS050", db_path=db)
    d = sale_draft(db)
    assert d["draft_id"] == "D0001" and d["status"] == "Pending"
    assert stock_on("KS050", db_path=db) == before
    result = drafts.approve_draft(d["draft_id"], db_path=db)
    assert result["status"] == "Approved" and len(result["done"]) == 1
    assert stock_on("KS050", db_path=db) == before - 2


def test_skip_changes_nothing(db):
    before = stock_on("KS050", db_path=db)
    d = sale_draft(db)
    assert drafts.skip_draft(d["draft_id"], db_path=db)["status"] == "Skipped"
    assert stock_on("KS050", db_path=db) == before
    assert drafts.list_drafts(db_path=db) == []


def test_owner_can_change_quantity_or_leave_a_line_out(db):
    before = stock_on("KS050", db_path=db)
    d = drafts.create_draft("sale", "test", "Two lines", [
        {"sku_id": "KS050", "product_name": "Sugar", "qty": 5},
        {"sku_id": "KS118", "product_name": "Vim", "qty": 1}], db_path=db)
    result = drafts.approve_draft(d["draft_id"], changes={0: 1, 1: 0}, db_path=db)
    assert stock_on("KS050", db_path=db) == before - 1
    assert result["left_out"] == ["KS118"]


def test_refused_line_is_reported_others_still_done(db):
    d = drafts.create_draft("sale", "test", "Milk and sugar", [
        {"sku_id": "KS001", "product_name": "Milk", "qty": 20},       # 0 on the shelf: refused
        {"sku_id": "KS050", "product_name": "Sugar", "qty": 1}], db_path=db)
    result = drafts.approve_draft(d["draft_id"], db_path=db)
    assert len(result["done"]) == 1
    assert "only 0 on the shelf" in result["refused"][0]["reason"]


def test_cannot_decide_twice(db):
    d = sale_draft(db)
    drafts.approve_draft(d["draft_id"], db_path=db)
    with pytest.raises(ValueError, match="already approved"):
        drafts.skip_draft(d["draft_id"], db_path=db)


def test_blocked_draft_can_only_be_skipped(db):
    d = drafts.create_draft("receipt", "test", "Old bill", [{"sku_id": "KS050", "product_name": "Sugar", "qty": 5,
                            "unit_cost_inr": 40.0}], {"supplier_id": "SUP02"}, blocked="already entered", db_path=db)
    with pytest.raises(ValueError, match="already entered"):
        drafts.approve_draft(d["draft_id"], db_path=db)
    assert drafts.skip_draft(d["draft_id"], db_path=db)["status"] == "Skipped"


def test_purchase_order_draft_approve_and_skip(db):
    po1 = orders.draft_purchase_order("KS022", "test", db_path=db)
    po2 = orders.draft_purchase_order("KS001", "test", db_path=db)
    lines = [{"sku_id": p["sku_id"], "product_name": p["product_name"], "qty": p["suggested_qty"], "po_id": p["po_id"]}
             for p in (po1, po2)]
    d = drafts.create_draft("purchase_order", "test", "Orders", lines, db_path=db)
    drafts.approve_draft(d["draft_id"], changes={1: 0}, db_path=db)
    status = lambda po: one(db, "SELECT status FROM purchase_orders WHERE po_id = ?", (po,))[0]
    assert status(po1["po_id"]) == "Open"
    assert status(po2["po_id"]) == "Cancelled"          # left out = cancelled, not left hanging as Draft


def test_receipt_draft_adds_stock_and_closes_order(db):
    open_po = orders.open_orders(db_path=db)[0]
    before = stock_on(open_po["sku_id"], db_path=db)
    d = drafts.create_draft("receipt", "test", "Delivery", [
        {"sku_id": open_po["sku_id"], "product_name": "x", "qty": 3, "unit_cost_inr": 10.0,
         "expiry_date": "2027-01-31", "po_id": open_po["po_id"]}],
        {"supplier_id": open_po["supplier_id"], "invoice_no": "NEW-1"}, db_path=db)
    drafts.approve_draft(d["draft_id"], db_path=db)
    assert stock_on(open_po["sku_id"], db_path=db) == before + 3
    assert one(db, "SELECT status FROM purchase_orders WHERE po_id = ?", (open_po["po_id"],))[0] == "Delivered"


def test_every_decision_is_logged(db):
    d = sale_draft(db)
    drafts.approve_draft(d["draft_id"], db_path=db)
    kinds = [r[0] for r in connect(db).execute("SELECT event_type FROM event_log ORDER BY event_id")]
    assert kinds[-3:] == ["draft_created", "sale", "draft_approved"]


def test_bad_input_refused(db):
    with pytest.raises(ValueError):
        drafts.create_draft("gift", "test", "x", [{"sku_id": "KS050", "qty": 1}], db_path=db)
    with pytest.raises(ValueError):
        drafts.approve_draft("D9999", db_path=db)
    d = sale_draft(db)
    with pytest.raises(ValueError):
        drafts.approve_draft(d["draft_id"], changes={0: -1}, db_path=db)
    with pytest.raises(ValueError):
        drafts.approve_draft(d["draft_id"], changes={5: 1}, db_path=db)
