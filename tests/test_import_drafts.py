"""Tests for turning exports into import drafts and approving them
(purchases.py, sales.py, stock_check.py, apply.py, matching.py).

Run with:   python -m pytest tests/test_import_drafts.py -v
"""

from pathlib import Path
import sqlite3

import pytest

from app.db.load_demo import load_demo
from app.engine import drafts, products, stock
from app.importers import columns, matching, purchases, sales, stock_check
from app.importers.read_file import read_table

SAMPLES = Path(__file__).parent / "samples"


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "shop.db"
    load_demo(path)
    return path


def read(filename: str, kind: str) -> tuple[dict, dict]:
    table = read_table(SAMPLES / filename)
    return table, columns.detect(kind, table["headers"])["mapping"]


def import_purchases(db, filename="marg_purchases.csv"):
    table, mapping = read(filename, "purchases")
    return purchases.build_draft(table, mapping, db_path=db)


def query(db, sql, params=()):
    conn = sqlite3.connect(db)
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


# ------------------------------------------------------------ purchases

def test_purchase_register_becomes_one_ordered_draft(db):
    before = stock.stock_on("KS022", db_path=db)
    result = import_purchases(db)
    draft = result["draft"]
    assert draft["kind"] == "import" and draft["status"] == "Pending"
    assert draft["title"] == "Import 8 delivery lines from 4 invoices, 2 new products, 1 new supplier"
    types = [l["type"] for l in draft["details"]["lines"]]
    # a new supplier comes before its new products, and a new product before its delivery
    assert types == ["receipt"] * 6 + ["new_supplier", "new_product", "receipt", "new_product", "receipt"]
    rice = draft["details"]["lines"][7]["product"]
    assert rice["sale_unit"] == "bag" and rice["mrp_inr"] == 1600 and rice["selling_price_inr"] == 1600
    assert rice["reorder_qty"] == 2 and rice["reorder_level"] == 1 and rice["is_perishable"] == 0
    assert stock.stock_on("KS022", db_path=db) == before        # nothing moves before approval
    # an unsure look-alike is shown as a hint, never used as the match
    assert draft["details"]["lines"][7]["hint"].startswith("Maybe it is KS028 Sona Masoori Boiled Rice?")


def test_approving_adds_supplier_products_and_stock(db):
    draft = import_purchases(db)["draft"]
    before = stock.stock_on("KS022", db_path=db)
    result = drafts.approve_draft(draft["draft_id"], db_path=db)
    assert result["refused"] == [] and len(result["done"]) == 11
    assert stock.stock_on("KS022", db_path=db) == before + 10
    assert query(db, "SELECT supplier_name FROM suppliers WHERE supplier_id = 'SUP07'") == [("Sri Krishna Agencies",)]
    assert query(db, "SELECT product_name, supplier_id FROM products WHERE sku_id = 'KS143'") == \
        [("Sona Masoori Rice 25kg", "SUP07")]
    assert stock.stock_on("KS143", db_path=db) == 2
    assert query(db, "SELECT COUNT(*) FROM goods_received WHERE supplier_invoice_no = 'SKA/1123'") == [(2,)]
    # the new products are remembered: the next import matches them exactly
    assert matching.match_item({"item_name": "Sona Masoori Rice 25kg"}, db_path=db)["how"] == "learned"


def test_same_deliveries_are_never_imported_twice(db):
    first = import_purchases(db)
    again = import_purchases(db)                               # first draft still Pending
    assert again["draft"] is None and again["summary"]["already_imported"] == 4
    drafts.approve_draft(first["draft"]["draft_id"], db_path=db)
    other_program = import_purchases(db, "tally_purchases.xlsx")   # same invoices, another export
    assert other_program["draft"] is None and other_program["summary"]["already_entered"] == 4


def test_a_skipped_import_can_be_imported_again(db):
    first = import_purchases(db)
    drafts.skip_draft(first["draft"]["draft_id"], db_path=db)
    assert import_purchases(db)["draft"] is not None


def test_leaving_out_a_new_product_refuses_its_delivery(db):
    draft = import_purchases(db)["draft"]
    result = drafts.approve_draft(draft["draft_id"], changes={7: 0}, db_path=db)   # line 7 = new rice product
    assert result["left_out"] == ["New product: Sona Masoori Rice 25kg"]
    assert result["refused"] == [{"sku_id": None, "product_name": "Sona Masoori Rice 25kg",
                                  "reason": "its new product wasn't added"}]
    assert query(db, "SELECT COUNT(*) FROM products WHERE product_name = 'Sona Masoori Rice 25kg'") == [(0,)]


def test_purchase_units_are_converted_and_cost_jumps_flagged(db):
    products.update_product("KS022", {"sale_unit": "kg", "purchase_unit": "bag", "units_per_purchase": 25,
                                      "cost_price_inr": 27.3, "selling_price_inr": 30, "mrp_inr": 30}, db_path=db)
    table = {"file": "t.csv", "headers": ["Bill No", "Party", "Item", "Qty", "Rate"],
             "rows": [{"Bill No": "A9", "Party": "Annapurna Wholesale Traders", "Item": "Aashirvaad Select Atta/Godihittu",
                       "Qty": "2 Bag", "Rate": "1100"},
                      {"Bill No": "A9", "Party": "Annapurna Wholesale Traders", "Item": "bb Royal Roasted Sooji/Rava",
                       "Qty": "3 Box", "Rate": "80"}]}
    mapping = {"doc_no": "Bill No", "party": "Party", "item_name": "Item", "qty": "Qty", "rate": "Rate"}
    result = purchases.build_draft(table, mapping, db_path=db)
    atta = result["draft"]["details"]["lines"][0]
    assert (atta["qty"], atta["unit_cost_inr"], atta["printed"]) == (50, 44.0, "2 bag @ ₹1,100.00")
    assert any("cost ₹44.00 per kg vs usual ₹27.30" in w for w in result["warnings"])
    assert any("not 'box'" in w for w in result["warnings"])   # unknown unit: left out, never guessed
    assert len(result["draft"]["details"]["lines"]) == 1


def test_free_goods_lower_the_unit_cost(db):
    table = {"file": "t.csv", "headers": ["Bill No", "Party", "Item", "Qty", "Free", "Rate"],
             "rows": [{"Bill No": "F1", "Party": "Sri Lakshmi Dairy Agency", "Item": "Amul Malai Paneer",
                       "Qty": "10", "Free": "2", "Rate": "69.75"}]}
    mapping = {"doc_no": "Bill No", "party": "Party", "item_name": "Item", "qty": "Qty", "free_qty": "Free",
               "rate": "Rate"}
    line = purchases.build_draft(table, mapping, db_path=db)["draft"]["details"]["lines"][0]
    assert (line["qty"], line["unit_cost_inr"]) == (12, 58.12)


# ------------------------------------------------------------ sales

def test_sales_register_becomes_bills(db):
    table, mapping = read("vyapar_sales.csv", "sales")
    result = sales.build_draft(table, mapping, db_path=db)
    lines = result["draft"]["details"]["lines"]
    assert [l["product_name"] for l in lines] == ["Bill S-1001: 2 items, ₹158.00 UPI", "Bill S-1002: 1 item, ₹300.00 Cash"]
    assert any("'Paan Masala Sweet' isn't one of your products" in w for w in result["warnings"])
    before = stock.stock_on("KS007", db_path=db)
    done = drafts.approve_draft(result["draft"]["draft_id"], db_path=db)["done"]
    assert [d["their_bill_no"] for d in done] == ["S-1001", "S-1002"]
    assert stock.stock_on("KS007", db_path=db) == before - 2
    assert query(db, "SELECT payment_mode, unit_price_inr FROM sales_lines WHERE bill_id = ? AND sku_id = 'KS007'",
                 (done[0]["bill_id"],)) == [("UPI", 64.0)]
    table, mapping = read("tally_sales.xlsx", "sales")                # the same bills from Tally
    assert sales.build_draft(table, mapping, db_path=db)["draft"] is None


@pytest.mark.parametrize("text, mode", [("PhonePe", ("UPI", True)), ("Credit Card", ("Card", True)),
                                        ("Khata", ("Credit", True)), ("", ("Cash", False)),
                                        ("Cheque", ("Cash", False))])
def test_payment_words(text, mode):
    assert sales.payment_mode(text) == mode


def test_a_bill_selling_more_than_the_shelf_is_refused_whole(db):
    table = {"file": "t.csv", "headers": ["Bill No", "Item", "Qty"],
             "rows": [{"Bill No": "X1", "Item": "Amul Malai Paneer", "Qty": "999"},
                      {"Bill No": "X1", "Item": "Amul Fresh Toned Milk", "Qty": "1"}]}
    result = sales.build_draft(table, {"doc_no": "Bill No", "item_name": "Item", "qty": "Qty"}, db_path=db)
    assert any("will be refused" in w for w in result["warnings"])
    before = stock.stock_on("KS001", db_path=db)
    approved = drafts.approve_draft(result["draft"]["draft_id"], db_path=db)
    assert len(approved["refused"]) == 1 and stock.stock_on("KS001", db_path=db) == before


# ------------------------------------------------------------ closing stock

def test_closing_stock_shows_only_the_differences(db):
    table, mapping = read("tally_stock.xlsx", "stock")
    report = stock_check.compare(table, mapping, db_path=db)
    assert [(d["sku_id"], d["gap"]) for d in report["differences"]] == [("KS041", -3), ("KS105", 2)]
    assert report["same"] == 3 and report["unknown"] == ["Paan Masala Sweet"]
    assert query(db, "SELECT COUNT(*) FROM drafts") == [(0,)]           # a report only: nothing drafted
