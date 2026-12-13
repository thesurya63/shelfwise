"""Tests for purchase orders in app/engine/orders.py.

Read-only tests share one loaded database; tests that draft/approve/skip get a fresh copy.
Run with:   python -m pytest tests/test_orders.py -v
"""

import shutil

import pytest

from app.db.connection import connect
from app.db.load_demo import load_demo
from app.engine.orders import (
    approve_purchase_order,
    chase_list,
    draft_purchase_order,
    overdue_orders,
    reorder_candidates,
    short_while_on_order,
    skip_purchase_order,
    suggested_order_qty,
    supplier_lateness,
)


@pytest.fixture(scope="module")
def loaded_db(tmp_path_factory):
    """Load the demo data once; read-only tests use it directly."""
    path = tmp_path_factory.mktemp("base") / "base.db"
    load_demo(path)
    return path


@pytest.fixture
def db(loaded_db, tmp_path):
    """A fresh copy for tests that change orders."""
    path = tmp_path / "shop.db"
    shutil.copy(loaded_db, path)
    return path


def one(db, sql, params=()):
    conn = connect(db)
    try:
        return conn.execute(sql, params).fetchone()
    finally:
        conn.close()


# ------------------------------------------------------------ reading

def test_one_overdue_order_from_sup06(loaded_db):
    # Owner question Q05: 1 overdue order, supplier SUP06 (expected 27 Nov).
    late = overdue_orders(db_path=loaded_db)
    assert [(o["po_id"], o["supplier_id"], o["days_late"]) for o in late] == [("PO02769", "SUP06", 3)]


def test_sup06_is_the_only_unreliable_supplier(loaded_db):
    # Test scenario SC08: Coastal Beverages is often late and has an overdue order.
    report = {s["supplier_id"]: s for s in supplier_lateness(db_path=loaded_db)}
    assert [sid for sid, s in report.items() if s["unreliable"]] == ["SUP06"]
    assert report["SUP06"]["late_share"] == pytest.approx(0.36, abs=0.01)
    assert report["SUP06"]["overdue_now"] == 1


def test_suggested_quantity_atta(loaded_db):
    # 1.54/day x (2 lead + 7 cover) = 13.8 -> 14, minus 2 on hand = 12 (minimum 9).
    s = suggested_order_qty("KS022", db_path=loaded_db)
    assert (s["suggested_qty"], s["on_hand"], s["lead_time_days"], s["cover_days"]) == (12, 2, 2, 7)


def test_suggested_quantity_milk(loaded_db):
    # 27/day x (1 lead + 3 cover, perishable) = 108, nothing on hand.
    assert suggested_order_qty("KS001", db_path=loaded_db)["suggested_qty"] == 108


def test_reorder_candidates_are_sc10s_40(loaded_db):
    skus = [c["sku_id"] for c in reorder_candidates(db_path=loaded_db)]
    assert len(skus) == 40
    assert skus[:12] == ["KS001", "KS002", "KS003", "KS004", "KS006", "KS007",
                         "KS008", "KS009", "KS010", "KS011", "KS012", "KS013"]   # as listed in SC10
    assert "KS022" in skus                          # SC05
    assert not {"KS103", "KS104"} & set(skus)       # dead stock is never suggested


# ------------------------------------------------------------ draft, approve, skip

def test_draft_atta_order_to_sup02(db):
    # SC05: Select Atta has 2 units and no open order -> draft to SUP02 and wait for approval.
    draft = draft_purchase_order("KS022", actor="reorder_agent", db_path=db)
    assert (draft["po_id"], draft["supplier_id"], draft["suggested_qty"],
            draft["status"], draft["expected_date"]) == ("PO02770", "SUP02", 12, "Draft", "2026-12-02")
    po = one(db, "SELECT status, qty FROM purchase_orders WHERE po_id = 'PO02770'")
    assert tuple(po) == ("Draft", 12)


def test_approve_makes_it_open_with_owners_qty(db):
    draft = draft_purchase_order("KS022", actor="reorder_agent", db_path=db)
    approved = approve_purchase_order(draft["po_id"], qty=15, db_path=db)
    assert (approved["status"], approved["qty"]) == ("Open", 15)
    with pytest.raises(ValueError, match="not a draft"):
        approve_purchase_order(draft["po_id"], db_path=db)      # can't approve twice


def test_skip_cancels_the_draft(db):
    draft = draft_purchase_order("KS022", actor="reorder_agent", db_path=db)
    skip_purchase_order(draft["po_id"], db_path=db)
    assert one(db, "SELECT status FROM purchase_orders WHERE po_id = ?", (draft["po_id"],))[0] == "Cancelled"


def test_dead_stock_is_never_drafted(db):
    # Owner question Q07: "Should I order Mixed Fruit Jam?" -> No, it's dead stock.
    with pytest.raises(ValueError, match="dead stock"):
        draft_purchase_order("KS103", actor="reorder_agent", db_path=db)


def test_no_second_order_while_one_is_pending(db):
    draft_purchase_order("KS022", actor="reorder_agent", db_path=db)
    with pytest.raises(ValueError, match="already has a pending order"):
        draft_purchase_order("KS022", actor="reorder_agent", db_path=db)
    with pytest.raises(ValueError, match="already has a pending order"):
        draft_purchase_order("KS023", actor="reorder_agent", db_path=db)   # PO02757 is Open


def test_every_step_is_logged(db):
    before = one(db, "SELECT COUNT(*) FROM event_log")[0]
    draft = draft_purchase_order("KS022", actor="reorder_agent", db_path=db)
    approve_purchase_order(draft["po_id"], db_path=db)
    conn = connect(db)
    try:
        rows = conn.execute("SELECT event_type, actor FROM event_log WHERE event_id > 1 ORDER BY event_id").fetchall()
    finally:
        conn.close()
    assert [tuple(r) for r in rows] == [("po_drafted", "reorder_agent"), ("po_approved", "owner")]
    assert one(db, "SELECT COUNT(*) FROM event_log")[0] == before + 2


# ------------------------------------------------------------ alerts an open order must not hide

def test_out_of_stock_still_alerts_with_an_order_pending(db):
    """Milk (KS001) is empty and sells 27 a day. Ordering it must not silence the alert."""
    assert "KS001" not in {r["sku_id"] for r in short_while_on_order(db_path=db)}   # no order yet
    po = draft_purchase_order("KS001", actor="test", db_path=db)
    approve_purchase_order(po["po_id"], db_path=db)
    milk = next(r for r in short_while_on_order(db_path=db) if r["sku_id"] == "KS001")
    assert (milk["status"], milk["on_hand"], milk["po_id"], milk["po_status"]) == ("out", 0, po["po_id"], "Open")
    assert milk["sales_per_day"] == 27.0 and not milk["overdue"]
    # empty shelf, so every day until delivery is lost sales: 27 x days until due
    assert milk["shortfall_units"] == 27 * milk["days_until_due"] > 0


def test_short_list_only_holds_out_or_low_products_with_an_order(loaded_db):
    rows = short_while_on_order(db_path=loaded_db)
    assert len(rows) == 18                                    # the 18 "already ordered" on the dashboard
    assert all(r["status"] in ("out", "low") and r["po_id"] for r in rows)
    assert [r["on_hand"] for r in rows] == sorted(r["on_hand"] for r in rows)   # emptiest first


def test_overdue_order_becomes_a_chase_by_supplier_name(loaded_db):
    chases = chase_list(db_path=loaded_db)
    assert [c["supplier_name"] for c in chases] == ["Coastal Beverages"]
    order = chases[0]["orders"][0]
    assert (order["po_id"], order["product_name"], order["qty"], order["days_late"]) == ("PO02769", "Thums Up", 12, 3)
    assert chases[0]["message"] == "Call Coastal Beverages about PO02769 (Thums Up, 12 units, 3 days late)"


def test_nothing_to_chase_before_the_due_date(loaded_db):
    from datetime import date
    assert chase_list(as_of=date(2026, 11, 27), db_path=loaded_db) == []      # due 27 Nov: not late yet
