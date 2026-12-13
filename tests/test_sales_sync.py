"""Tests for turning the owner's messages into sale / wastage drafts (fake AI, no cost).

Run with:   python -m pytest tests/test_sales_sync.py -v
"""

import json

import pytest

from app.agents import sales_sync
from app.db.load_demo import load_demo
from app.engine.catalog import best_match


@pytest.fixture(scope="module")
def db(tmp_path_factory):
    path = tmp_path_factory.mktemp("sync") / "shop.db"
    load_demo(path)
    return path


@pytest.mark.parametrize("words, qty, sku, sure", [
    ("sugar", 6, "KS050", True),
    ("Surf Excel", 3, "KS113", True),
    ("Vim bar", 2, "KS118", True),       # brand matched, so "bar" alone doesn't pull in soap bars
    ("milk", 20, "KS001", False),        # several milks: best seller picked, marked as a guess
    ("bread", 5, "KS010", False),        # several breads: the one with 5 in stock
    ("Maggi noodles", 4, None, False),   # the shop doesn't stock Maggi
])
def test_best_match(db, words, qty, sku, sure):
    m = best_match(words, qty, db_path=db)
    assert (m["sku_id"], m["sure"]) == (sku, sure)


def test_best_match_on_a_bill_uses_supplier_and_price(db):
    # Both dahis print as "BRITANNIA DAILY FRESH DAHI"; the bill's rate tells them apart.
    assert best_match("BRITANNIA DAILY FRESH DAHI", 5, "SUP01", 9.3, db)["sku_id"] == "KS002"
    assert best_match("BRITANNIA DAILY FRESH DAHI", 5, "SUP01", 18.6, db)["sku_id"] == "KS008"


def fake_reader(intent, items):
    def chat_fn(messages, tools=None, force_tool=None):
        assert force_tool == "read_message"
        return {"content": None, "usage": {"cost_usd": 0.0001},
                "tool_calls": [{"id": "1", "name": "read_message",
                                "arguments": json.dumps({"intent": intent, "items": items})}]}
    return chat_fn


def test_understand_returns_clean_items():
    read = sales_sync.understand("Aaj bees doodh bike", fake_reader("sale", [
        {"product": "milk", "qty": 20}, {"product": "junk", "qty": 0}]))
    assert read["intent"] == "sale" and read["items"] == [{"product": "milk", "qty": 20}]


def test_sale_draft_with_warnings(db):
    result = sales_sync.make_draft("sale", [{"product": "milk", "qty": 20}, {"product": "sugar", "qty": 6},
                                            {"product": "Maggi noodles", "qty": 4}], db)
    draft = result["draft"]
    assert draft["kind"] == "sale" and [l["sku_id"] for l in draft["details"]["lines"]] == ["KS001", "KS050"]
    assert result["unmatched"] == ["Maggi noodles"]
    warnings = " ".join(draft["details"]["warnings"])
    assert "Only 0 Fresh Toned Milk" in warnings and "Maggi noodles" in warnings
    assert draft["draft_id"] in result["reply"]


def test_wastage_draft_keeps_reason(db):
    result = sales_sync.make_draft("wastage", [{"product": "bread", "qty": 2, "reason": "spoiled"}], db)
    line = result["draft"]["details"]["lines"][0]
    assert result["draft"]["kind"] == "wastage" and line["reason"] == "spoiled" and line["sku_id"] == "KS010"


def test_nothing_matched_makes_no_draft(db):
    result = sales_sync.make_draft("sale", [{"product": "Maggi noodles", "qty": 4}], db)
    assert result["draft"] is None and "Maggi" in result["reply"]
