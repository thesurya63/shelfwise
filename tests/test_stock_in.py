"""Tests for reading supplier bills into receipt drafts (fake AI, no cost).

The bill answer keys (data/demo_kirana/bill_images/*.json) stand in for a perfect reading,
so these tests check everything the CODE does after the AI has read the photo.
Run with:   python -m pytest tests/test_stock_in.py -v
"""

import json

import pytest

from app import config
from app.agents import stock_in
from app.db.load_demo import load_demo
from app.engine import drafts, products
from app.engine.stock import stock_on

BILLS = sorted((config.DATA_DIR / "bill_images").glob("*.json"))


@pytest.fixture()
def db(tmp_path):
    path = tmp_path / "shop.db"
    load_demo(path)
    return path


def as_read(answer_key: dict, **changes) -> dict:
    """Turn an answer key into what the AI would return for that bill."""
    bill = {"supplier_name": answer_key["supplier_name"].upper(), "invoice_no": answer_key["invoice_no"],
            "bill_date": answer_key["date"], "grand_total_inr": answer_key["grand_total_inr"],
            "lines": [{"printed_name": l["printed_name"], "qty": l["qty"], "rate_inr": l["rate_inr"],
                       "amount_inr": l["amount_inr"], "expiry_date": l["expiry_date"]} for l in answer_key["lines"]]}
    return {**bill, **changes}


@pytest.mark.parametrize("path", BILLS, ids=lambda p: p.stem)
def test_every_bill_line_matches_its_product(db, path):
    key = json.loads(path.read_text(encoding="utf-8"))
    result = stock_in.make_draft(as_read(key), db)
    assert [l["sku_id"] for l in result["lines"]] == [l["sku_id"] for l in key["lines"]]
    assert result["draft"]["details"]["meta"]["supplier_id"] == key["supplier_id"]
    assert result["draft"]["details"]["warnings"] == []          # amounts and total all add up


def test_bill_already_entered_is_blocked(db):
    key = json.loads(BILLS[3].read_text(encoding="utf-8"))
    result = stock_in.make_draft(as_read(key), db)
    assert "already entered as GRN0187" in result["draft"]["details"]["blocked"]
    with pytest.raises(ValueError):
        drafts.approve_draft(result["draft"]["draft_id"], db_path=db)


def test_new_bill_adds_stock_when_approved(db):
    key = json.loads(BILLS[3].read_text(encoding="utf-8"))
    result = stock_in.make_draft(as_read(key, invoice_no="06/2611/9999"), db)
    assert result["draft"]["details"]["blocked"] is None
    before = stock_on("KS107", db_path=db)
    drafts.approve_draft(result["draft"]["draft_id"], db_path=db)
    assert stock_on("KS107", db_path=db) == before + 12


def test_wrong_amount_and_total_are_flagged(db):
    key = json.loads(BILLS[3].read_text(encoding="utf-8"))
    bill = as_read(key, invoice_no="X-1", grand_total_inr=9999.0)
    bill["lines"][0]["amount_inr"] = 200.0                     # 12 x 15.30 is 183.60
    warnings = " ".join(stock_in.make_draft(bill, db)["draft"]["details"]["warnings"])
    assert "Line 1" in warnings and "grand total" in warnings


def test_expiry_before_bill_date_is_flagged(db):
    key = json.loads(BILLS[0].read_text(encoding="utf-8"))
    bill = as_read(key, invoice_no="X-2")
    bill["lines"][1]["expiry_date"] = "2026-09-14"             # misread year: before the 27 Nov bill
    warnings = " ".join(stock_in.make_draft(bill, db)["draft"]["details"]["warnings"])
    assert "Line 2" in warnings and "not after the bill date" in warnings


def test_unknown_supplier_makes_no_draft(db):
    result = stock_in.make_draft({"supplier_name": "Moon Traders", "lines": []}, db)
    assert result["draft"] is None and "Moon Traders" in result["reply"]


def test_read_bill_sends_the_picture():
    sent = {}

    def fake(messages, tools=None, force_tool=None):
        sent["parts"] = messages[1]["content"]
        return {"content": None, "usage": {"cost_usd": 0.001}, "tool_calls": [
            {"id": "1", "name": "record_bill", "arguments": json.dumps({"supplier_name": "X", "lines": []})}]}

    bill = stock_in.read_bill(b"\x89PNG fake", "image/png", fake)
    assert bill["supplier_name"] == "X"
    assert sent["parts"][1]["image_url"]["url"].startswith("data:image/png;base64,")


def test_only_photos_accepted():
    assert stock_in.image_type("bill.JPG") == "image/jpeg"
    with pytest.raises(ValueError):
        stock_in.image_type("notes.txt")


# ------------------------------------------------------------ units: bags on the bill, kg on the shelf (item 2c)

def bag_bill(**line):
    """A bill from Annapurna for Select Atta (KS022), after the owner set it up as '1 bag = 25 kg'."""
    return {"supplier_name": "ANNAPURNA WHOLESALE TRADERS", "invoice_no": "02/2611/7777", "bill_date": "2026-11-29",
            "lines": [{"printed_name": "SELECT ATTA GODIHITTU", "qty": 2, "rate_inr": 1100.0, "amount_inr": 2200.0,
                       "expiry_date": "2027-05-01", **line}],
            "grand_total_inr": 2200.0}


@pytest.fixture()
def bag_db(db):
    products.update_product("KS022", {"sale_unit": "kg", "purchase_unit": "bag", "units_per_purchase": 25,
                                      "cost_price_inr": 27.3, "selling_price_inr": 30.0, "mrp_inr": 30.0}, db_path=db)
    return db


def test_bags_on_the_bill_become_kg_on_the_shelf(bag_db):
    result = stock_in.make_draft(bag_bill(), bag_db)                    # no unit printed -> purchase unit (bag)
    line = result["lines"][0]
    assert (line["sku_id"], line["qty"], line["unit_cost_inr"]) == ("KS022", 50, 44.0)   # 2 x 25 kg at ₹1,100/25
    assert (line["printed_qty"], line["printed_rate_inr"]) == (2, 1100.0)
    assert result["draft"]["details"]["warnings"] == []                 # 2 x 1,100 = 2,200 as printed
    before = stock_on("KS022", db_path=bag_db)
    drafts.approve_draft(result["draft"]["draft_id"], db_path=bag_db)
    assert stock_on("KS022", db_path=bag_db) == before + 50


def test_a_bill_printed_in_the_sale_unit_is_not_converted(bag_db):
    line = stock_in.make_draft(bag_bill(qty=5, unit="KG", rate_inr=44.0, amount_inr=220.0,), bag_db)["lines"][0]
    assert (line["qty"], line["unit_cost_inr"]) == (5, 44.0)


def test_an_unknown_unit_is_left_out_not_guessed(bag_db):
    result = stock_in.make_draft(bag_bill(unit="BOX"), bag_db)
    assert result["draft"] is None and result["lines"] == []
    assert "sold in kg and bought in bag, not 'BOX'" in result["reply"]
