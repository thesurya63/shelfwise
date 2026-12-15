"""Tests for the supplier order message (app/engine/supplier_message.py), on a fresh demo shop each time.

Ravi Vegetable Mandi (SUP05) brings Tomato (KS018), Carrot (KS019) and Cucumber (KS021). On a fresh demo the
reorder agent would order 9 tomato, 22 carrot and 13 cucumber; they arrive next day (1 Dec).
Run with:   python -m pytest tests/test_supplier_message.py -v
"""

from datetime import date

import pytest

from app.db.load_demo import load_demo
from app.engine import history, orders, products
from app.engine.supplier_message import in_supplier_units, mark_sent, messages_to_send, order_message

DAY = date(2026, 11, 30)


@pytest.fixture()
def shop(tmp_path):
    db = tmp_path / "shop.db"
    load_demo(db)
    return db


def approve(db, sku):
    po = orders.draft_purchase_order(sku, "reorder", DAY, db)["po_id"]
    orders.approve_purchase_order(po, "owner", as_of=DAY, db_path=db)
    return po


def test_supplier_units():
    assert in_supplier_units(48, "carton", 24) == {"count": 2, "text": "2 cartons", "note": None}
    odd = in_supplier_units(50, "carton", 24)
    assert odd["text"] == "3 cartons" and "rounded up from 50" in odd["note"]
    assert in_supplier_units(9, "kg", 1)["text"] == "9 kg"
    assert in_supplier_units(1, "crate", 12)["text"] == "1 crate"


def test_nothing_to_send_on_a_fresh_shop(shop):
    assert messages_to_send(DAY, shop) == []           # the demo's own orders were placed long ago


def test_two_approved_orders_make_one_message(shop):
    tomato, cucumber = approve(shop, "KS018"), approve(shop, "KS021")
    [msg] = messages_to_send(DAY, shop)
    assert msg["supplier_name"] == "Ravi Vegetable Mandi" and msg["po_ids"] == sorted([tomato, cucumber])
    assert msg["lines"] == ["Cucumber - Mangalore: 13 kg", "Tomato - Hybrid: 9 kg"]
    assert msg["text"].startswith("Order from Sri Balaji Kirana Stores, 30 Nov")
    assert "Please deliver by 1 Dec (Daily, 7 am)." in msg["text"]
    assert "Payment: cash on delivery." in msg["text"]
    assert msg["how"] == "add their phone on the Products page"


def test_a_crate_product_is_counted_in_crates(shop):
    products.update_product("KS019", {"purchase_unit": "crate", "units_per_purchase": 10}, db_path=shop)
    po = approve(shop, "KS019")
    msg = order_message("SUP05", [po], DAY, shop)
    assert msg["lines"] == ["Carrot - Ooty: 3 crates"] and "rounded up from 22" in msg["notes"][0]


def test_sent_orders_leave_the_list_and_show_in_history(shop):
    tomato = approve(shop, "KS018")
    products.set_supplier_phone("SUP05", "98450 12345", db_path=shop)
    assert messages_to_send(DAY, shop)[0]["how"] == "send to +919845012345"

    done = mark_sent("SUP05", [tomato], "owner", DAY, shop)
    assert done["reply"] == f"Marked as sent to Ravi Vegetable Mandi: {tomato}."
    assert messages_to_send(DAY, shop) == []
    assert history.history(db_path=shop, as_of=DAY)[0]["what"] == f"Order {tomato} sent to Ravi Vegetable Mandi"
    with pytest.raises(ValueError, match="Nothing waiting"):
        mark_sent("SUP05", [tomato], "owner", DAY, shop)       # can't be sent twice


def test_drafts_and_cancelled_orders_are_never_in_a_message(shop):
    orders.draft_purchase_order("KS018", "reorder", DAY, shop)               # a draft: owner hasn't approved
    cucumber = approve(shop, "KS021")
    history.undo(history.history(db_path=shop, as_of=DAY)[0]["event_id"], "owner", DAY, shop)  # cancel it
    assert messages_to_send(DAY, shop) == []
    with pytest.raises(ValueError, match="Only approved orders"):
        order_message("SUP05", [cucumber], DAY, shop)


def test_orders_from_another_supplier_are_refused(shop):
    tomato = approve(shop, "KS018")
    with pytest.raises(ValueError, match="not orders for SUP01"):
        order_message("SUP01", [tomato], DAY, shop)
