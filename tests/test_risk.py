"""Tests for money at risk (app/engine/risk.py) on the demo shop, morning of 30 Nov 2026.

Hand-checked cases:
  KS001 Fresh Toned Milk     0 on the shelf, sells 27/day, order due in 1 day -> 27 short x ₹33 = ₹891
  KS074 20-20 Nice Biscuits  14 on the shelf, sells 3.5/day, refill in 1 day  -> shelf lasts, ₹0 ("watch")

Run with:   python -m pytest tests/test_risk.py -v
"""

from datetime import date

import pytest

from app.db.connection import connect
from app.db.load_demo import load_demo
from app.engine import risk

DAY = date(2026, 11, 30)


@pytest.fixture(scope="module")
def shop(tmp_path_factory):
    db = tmp_path_factory.mktemp("risk") / "shop.db"
    load_demo(db)
    return db


def test_milk_with_an_empty_shelf_puts_891_rupees_at_risk(shop):
    milk = risk.money_at_risk("KS001", DAY, shop)
    assert (milk["on_hand"], milk["sales_per_day"], milk["days_until_refill"]) == (0, 27.0, 1)
    assert milk["units_short"] == 27.0 and milk["price_inr"] == 33
    assert milk["inr_at_risk"] == 891


def test_a_shelf_that_lasts_until_the_refill_has_nothing_at_risk(shop):
    biscuits = risk.money_at_risk("KS074", DAY, shop)
    assert biscuits["on_hand"] == 14 and biscuits["days_until_refill"] == 1
    assert biscuits["units_short"] == 0 and biscuits["inr_at_risk"] == 0


def test_with_no_order_the_supplier_lead_time_is_used(shop):
    """Cancel milk's open order in a copy of the shop: refill now takes the supplier's lead time."""
    conn = connect(shop)
    lead = conn.execute("""SELECT s.lead_time_days FROM products p JOIN suppliers s ON s.supplier_id = p.supplier_id
                           WHERE p.sku_id = 'KS001'""").fetchone()[0]
    saved = conn.execute("SELECT po_id, status FROM purchase_orders WHERE sku_id = 'KS001' "
                         "AND status IN ('Open', 'Overdue')").fetchall()
    conn.execute("UPDATE purchase_orders SET status = 'Cancelled' WHERE sku_id = 'KS001' AND status IN ('Open', 'Overdue')")
    conn.commit()
    try:
        refill = risk.days_until_refill("KS001", DAY, shop)
        assert refill == {"days": lead, "reason": "nothing ordered", "po_id": None, "expected_date": None}
    finally:
        conn.executemany("UPDATE purchase_orders SET status = ? WHERE po_id = ?", [(s, p) for p, s in saved])
        conn.commit()
        conn.close()


def test_warnings_are_sorted_costliest_first(shop):
    rows = risk.ranked_warnings(DAY, db_path=shop)
    assert len(rows) == 58                                   # every product at or below its reorder level
    money = [r["inr_at_risk"] for r in rows]
    assert money == sorted(money, reverse=True)
    assert rows[0]["sku_id"] == "KS001"


def test_empty_shelves_and_running_out_soon_get_separate_places(shop):
    rows = risk.ranked_warnings(DAY, db_path=shop)
    by = {r["sku_id"]: r for r in rows}
    assert (by["KS001"]["group"], by["KS001"]["action"]) == ("empty now", "tell owner: empty")        # milk, 0 left
    assert (by["KS007"]["group"], by["KS007"]["action"]) == ("running out soon", "tell owner: soon")  # 8 left
    assert by["KS074"]["action"] == "watch"                                    # biscuits: ₹0 at risk
    empty = [r for r in rows if r["action"] == "tell owner: empty"]
    soon = [r for r in rows if r["action"] == "tell owner: soon"]
    assert (len(empty), len(soon)) == (5, 10)
    assert all(r["on_hand"] == 0 for r in empty) and all(r["on_hand"] > 0 for r in soon)
    assert all(r["inr_at_risk"] > 0 for r in empty + soon)
    assert sum(r["inr_at_risk"] for r in empty + soon) == 4405  # 90% of the ₹4,884 at risk that morning
    assert sum(r["inr_at_risk"] == 0 for r in rows) == 38


def test_each_group_tells_its_costliest_first(shop):
    rows = risk.ranked_warnings(DAY, db_path=shop)
    for group, action in [("empty now", "tell owner: empty"), ("running out soon", "tell owner: soon")]:
        in_group = [r for r in rows if r["group"] == group and r["inr_at_risk"] > 0]
        told = [r for r in in_group if r["action"] == action]
        assert told == in_group[:len(told)]                   # nobody cheaper is told ahead of somebody dearer


def test_smaller_limits_are_respected(shop):
    rows = risk.ranked_warnings(DAY, top_empty=2, top_soon=3, db_path=shop)
    assert sum(r["action"] == "tell owner: empty" for r in rows) == 2
    assert sum(r["action"] == "tell owner: soon" for r in rows) == 3
