"""Tests for who-changed-what and undo (app/engine/history.py), on a fresh demo shop each time.

Homogenised Toned Milk (KS007) has 8 on the shelf on 30 Nov; every case starts from there.
Run with:   python -m pytest tests/test_history.py -v
"""

from datetime import date

import pytest

from app.db.connection import connect
from app.db.load_demo import load_demo
from app.engine import history, movements, reports
from app.engine.stock import stock_on

DAY = date(2026, 11, 30)
MILK = "KS007"


@pytest.fixture()
def shop(tmp_path):
    db = tmp_path / "shop.db"
    load_demo(db)
    return db


def last_event(db, event_type):
    conn = connect(db)
    try:
        return conn.execute("SELECT event_id FROM event_log WHERE event_type = ? ORDER BY event_id DESC LIMIT 1",
                            (event_type,)).fetchone()[0]
    finally:
        conn.close()


def batch_total(db, sku):
    conn = connect(db)
    try:
        return conn.execute("SELECT COALESCE(SUM(qty_on_hand), 0) FROM stock_batches WHERE sku_id = ?", (sku,)).fetchone()[0]
    finally:
        conn.close()


# ------------------------------------------------------------ bills

def test_undo_a_bill_puts_everything_back_and_keeps_both_entries(shop):
    bill = movements.apply_bill([{"sku_id": MILK, "qty": 2}, {"sku_id": "KS013", "qty": 1}], db_path=shop)
    assert stock_on(MILK, DAY, shop) == 6
    sales_before_undo = reports.daily_sales(DAY, shop)["total_inr"]

    done = history.undo(last_event(shop, "sale"), "owner", DAY, shop)      # undoing one line undoes the bill
    assert len(done["undone"]) == 2 and bill["bill_id"] in done["reply"]
    assert stock_on(MILK, DAY, shop) == 8 and batch_total(shop, MILK) == 8
    assert reports.daily_sales(DAY, shop)["total_inr"] == round(sales_before_undo - bill["total_inr"], 2) == 0

    rows = history.history(day=DAY, db_path=shop, as_of=DAY)
    kinds = [r["type"] for r in rows]
    assert kinds.count("undo") == 2 and kinds.count("sale") == 2                # never erased, always reversed
    sale = next(r for r in rows if r["type"] == "sale")
    assert not sale["can_undo"] and sale["why_not"].startswith("Already undone")
    with pytest.raises(ValueError, match="Already undone"):
        history.undo(sale["event_id"], "owner", DAY, shop)


def test_an_undo_cannot_be_undone(shop):
    movements.apply_bill([{"sku_id": MILK, "qty": 1}], db_path=shop)
    history.undo(last_event(shop, "sale"), "owner", DAY, shop)
    check = history.can_undo(last_event(shop, "undo"), DAY, shop)
    assert not check["ok"] and "enter the right numbers" in check["reason"]


# ------------------------------------------------------------ deliveries

def test_a_delivery_can_be_undone_while_all_of_it_is_on_the_shelf(shop):
    movements.apply_receipt(MILK, 10, 50.0, "SUP01", "owner", db_path=shop)
    assert stock_on(MILK, DAY, shop) == 18
    history.undo(last_event(shop, "receipt"), "owner", DAY, shop)
    assert stock_on(MILK, DAY, shop) == 8 and batch_total(shop, MILK) == 8


def test_a_delivery_already_partly_sold_is_refused_with_the_reason(shop):
    movements.apply_receipt(MILK, 10, 50.0, "SUP01", "owner", db_path=shop)
    receipt = last_event(shop, "receipt")
    movements.apply_bill([{"sku_id": MILK, "qty": 15}], db_path=shop)        # the 8 old + 7 of the new batch
    check = history.can_undo(receipt, DAY, shop)
    assert not check["ok"] and check["reason"].startswith("Only 3 of these 10 are still on the shelf")
    with pytest.raises(ValueError, match="Only 3 of these 10"):
        history.undo(receipt, "owner", DAY, shop)
    assert stock_on(MILK, DAY, shop) == 3                                       # nothing changed


def test_undoing_a_delivery_reopens_its_order(shop):
    conn = connect(shop)
    po = conn.execute("SELECT po_id, sku_id FROM purchase_orders WHERE status = 'Open' LIMIT 1").fetchone()
    conn.close()
    movements.apply_receipt(po["sku_id"], 5, 10.0, "SUP01", "owner", po_id=po["po_id"], db_path=shop)
    history.undo(last_event(shop, "receipt"), "owner", DAY, shop)
    conn = connect(shop)
    status = conn.execute("SELECT status, grn_id FROM purchase_orders WHERE po_id = ?", (po["po_id"],)).fetchone()
    conn.close()
    assert status["status"] in ("Open", "Overdue") and status["grn_id"] is None


# ------------------------------------------------------------ wastage and orders

def test_wastage_entered_by_mistake_comes_back(shop):
    movements.apply_wastage(MILK, 3, "spoiled", "owner", db_path=shop)
    assert stock_on(MILK, DAY, shop) == 5
    history.undo(last_event(shop, "wastage"), "owner", DAY, shop)
    assert stock_on(MILK, DAY, shop) == 8 and batch_total(shop, MILK) == 8
    conn = connect(shop)
    net = conn.execute("SELECT SUM(qty) FROM wastage_log WHERE date = ? AND sku_id = ?", (DAY.isoformat(), MILK)).fetchone()[0]
    conn.close()
    assert net == 0                                                             # the month's wastage ₹ is right again


def test_an_approved_order_that_has_not_arrived_is_cancelled(shop):
    from app.engine import orders
    draft = orders.draft_purchase_order("KS041", "reorder", DAY, shop)
    orders.approve_purchase_order(draft["po_id"], "owner", as_of=DAY, db_path=shop)
    history.undo(last_event(shop, "po_approved"), "owner", DAY, shop)
    assert [o for o in orders.open_orders("KS041", shop) if o["po_id"] == draft["po_id"]] == []


# ------------------------------------------------------------ only today

def test_yesterdays_change_cannot_be_undone(shop):
    movements.apply_bill([{"sku_id": MILK, "qty": 1}], db_path=shop)
    check = history.can_undo(last_event(shop, "sale"), date(2026, 12, 1), shop)   # the next shop day
    assert not check["ok"] and "Only today's changes" in check["reason"]


def test_history_reads_in_plain_words_newest_first(shop):
    movements.apply_bill([{"sku_id": MILK, "qty": 2}], actor="counter", db_path=shop)
    movements.apply_wastage(MILK, 1, "spoiled", "owner", db_path=shop)
    rows = history.history(sku=MILK, db_path=shop, as_of=DAY)
    assert rows[0]["what"] == "Thrown away: 1 (spoiled)" and rows[0]["shelf_change"] == -1
    assert rows[1]["what"].startswith("Sold 2 on bill BL") and rows[1]["actor"] == "counter"
    assert rows[0]["product_name"] == "Homogenised Toned Milk" and rows[0]["can_undo"]
    assert history.history(actor="counter", db_path=shop, as_of=DAY)[0]["type"] == "sale"
