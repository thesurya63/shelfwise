"""Tests for counter billing (movements.apply_bill) and the web app's numbers (app/engine/overview.py).

The owner's example: 8 milk packets on the shelf, a customer buys 2 -> the shelf shows 6 at once.
Run with:   python -m pytest tests/test_overview.py -v
"""

import pytest

from app.db.load_demo import load_demo
from app.engine import movements, overview
from app.engine.stock import stock_on


@pytest.fixture()
def db(tmp_path):
    path = tmp_path / "shop.db"
    load_demo(path)
    return path


def item(db, sku):
    return next(s for s in overview.stock_list(db_path=db) if s["sku_id"] == sku)


def test_stock_list_matches_the_engine(db):
    items = overview.stock_list(db_path=db)
    assert len(items) == 142
    milk = item(db, "KS007")
    assert milk["on_hand"] == stock_on("KS007", db_path=db) == 8
    assert (milk["sales_per_day"], milk["status"], milk["next_expiry"]) == (13.0, "low", "2026-12-01")
    assert sum(s["status"] == "out" for s in items) + sum(s["status"] == "low" for s in items) == 58


def test_counter_bill_lowers_stock_at_once(db):
    bill = movements.apply_bill([{"sku_id": "KS007", "qty": 2}], payment_mode="UPI", db_path=db)
    assert bill["bill_id"] == "BL006170" and bill["total_text"] == "₹128.00"   # demo bills end at BL006169
    assert bill["lines"][0]["closing_qty"] == 6
    assert item(db, "KS007")["on_hand"] == 6 and item(db, "KS007")["sold_today"] == 2
    move = overview.recent_movements(1, db_path=db)[0]
    assert (move["type"], move["change"], move["stock_now"], move["reference"]) == ("sale", -2, 6, "BL006170")


def test_counter_bill_is_all_or_nothing(db):
    with pytest.raises(ValueError, match="only 8 on the shelf"):
        movements.apply_bill([{"sku_id": "KS050", "qty": 1}, {"sku_id": "KS007", "qty": 9}], db_path=db)
    assert stock_on("KS050", db_path=db) == 13 and stock_on("KS007", db_path=db) == 8   # the sugar line was undone too
    with pytest.raises(ValueError):
        movements.apply_bill([], db_path=db)
    with pytest.raises(ValueError):
        movements.apply_bill([{"sku_id": "KS050", "qty": 1}], payment_mode="Bitcoin", db_path=db)


def test_price_bill_changes_nothing(db):
    preview = overview.price_bill([{"sku_id": "KS007", "qty": 2}, {"sku_id": "KS007", "qty": 1}], db_path=db)
    line = preview["lines"][0]
    assert (line["qty"], line["left_after"], preview["total_text"], preview["can_charge"]) == (3, 5, "₹192.00", True)
    assert not overview.price_bill([{"sku_id": "KS001", "qty": 1}], db_path=db)["can_charge"]   # 0 on the shelf
    assert stock_on("KS007", db_path=db) == 8


def test_restock_needs_says_what_to_do(db):
    needs = overview.restock_needs(db_path=db)
    actions = {n["sku_id"]: n["action"] for n in needs}
    assert len(needs) == 58
    assert sum(a == "order" for a in actions.values()) == 40          # same 40 as the reorder agent (SC10)
    assert sum(a == "on_order" for a in actions.values()) == 18      # already ordered: never ordered twice
    atta = next(n for n in needs if n["sku_id"] == "KS022")
    assert atta["action"] == "order" and atta["suggested_qty"] > 0
    assert needs[0]["on_hand"] == 0                                    # emptiest shelf first


def test_overview_and_deliveries(db):
    movements.apply_bill([{"sku_id": "KS050", "qty": 2}], db_path=db)
    o = overview.shop_overview(db_path=db)
    assert (o["products"], o["out_of_stock"] + o["low_stock"]) == (142, 58)
    assert o["sales_today"]["bills"] == 1 and o["sales_yesterday"]["total_text"] == "₹29,582.00"
    assert (o["expiring_3_days_batches"], o["expiring_3_days_units"]) == (5, 17)
    latest = overview.recent_deliveries(1, db_path=db)[0]
    assert latest["lines"] and latest["total_text"].startswith("₹")


def test_on_order_products_say_when_their_order_arrives(db):
    on_order = [n for n in overview.restock_needs(db_path=db) if n["action"] == "on_order"]
    assert len(on_order) == 18 and all(n["expected_date"] for n in on_order)
    hand_wash = next(n for n in on_order if n["sku_id"] == "KS127")
    assert hand_wash["note"] == "PO02712 due today" and hand_wash["days_until_due"] == 0


def test_empty_shelf_with_an_order_shows_the_sales_lost_meanwhile(db):
    """Milk: 0 left, 27 sold a day. Once ordered, the dashboard still shows the cost of waiting."""
    from app.engine import orders
    po = orders.draft_purchase_order("KS001", actor="test", db_path=db)
    draft = next(n for n in overview.restock_needs(db_path=db) if n["sku_id"] == "KS001")
    assert draft["note"] == f"{po['po_id']} is a draft waiting for your approval"
    orders.approve_purchase_order(po["po_id"], db_path=db)
    milk = next(n for n in overview.restock_needs(db_path=db) if n["sku_id"] == "KS001")
    lost = 27 * milk["days_until_due"]
    assert milk["shortfall_units"] == lost > 0
    assert milk["note"] == f"{po['po_id']} due {po['expected_date']}, about {lost} sales missed until then"


def test_dashboard_lists_the_late_supplier_to_chase(db):
    chase = overview.shop_overview(db_path=db)["chase"]
    assert [c["supplier_name"] for c in chase] == ["Coastal Beverages"]
    assert chase[0]["message"] == "Call Coastal Beverages about PO02769 (Thums Up, 12 units, 3 days late)"
