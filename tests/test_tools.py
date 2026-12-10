"""Tests for the AI's tool menu (app/tools/registry.py). No AI is called here — free and fast.

Each owner question's numbers must already be in a tool's result, so the model only reads them out.
Run with:   python -m pytest tests/test_tools.py -v
"""

import json

import pytest

from app.db.connection import connect
from app.db.load_demo import load_demo
from app.tools.registry import FUNCTIONS, TOOLS, as_json, run_tool


@pytest.fixture(scope="module")
def db(tmp_path_factory):
    path = tmp_path_factory.mktemp("db") / "test_shop.db"
    load_demo(path)
    return path


def test_every_tool_has_a_function_and_valid_schema():
    names = [t["function"]["name"] for t in TOOLS]
    assert sorted(names) == sorted(FUNCTIONS)
    for t in TOOLS:
        params = t["function"]["parameters"]
        assert t["type"] == "function" and params["type"] == "object"
        assert set(params["required"]) <= set(params["properties"])
        assert t["function"]["description"]


def test_q01_oil_stock_and_count(db):
    r = run_tool("product_status", '{"sku": "KS041"}', db)
    assert r["on_shelf_in_system"] == 8
    assert (r["latest_shelf_count"]["count_date"], r["latest_shelf_count"]["counted_qty"]) == ("2026-11-29", 5)


def test_q02_yesterdays_sales(db):
    r = run_tool("sales_summary", {"day": "yesterday"}, db)
    assert (r["total_text"], r["bills"], r["date"]) == ("₹29,582.00", 75, "2026-11-29")


def test_q03_top_sellers(db):
    r = run_tool("top_sellers", {}, db)
    assert [p["units"] for p in r["products"]] == [178, 70, 40]


def test_q04_expiring_totals_are_precounted(db):
    r = run_tool("expiring_soon", {"within_days": 3}, db)
    assert (r["batch_count"], r["total_units"]) == (5, 17)


def test_q05_overdue(db):
    r = run_tool("overdue_orders", {}, db)
    assert r["overdue_count"] == 1 and r["suppliers"] == ["SUP06 (Coastal Beverages)"]


def test_q06_wastage(db):
    assert run_tool("wastage_for_month", {"month": "2026-11"}, db)["value_text"] == "₹1,438.64"


def test_q07_jam_is_not_reordered(db):
    r = run_tool("reorder_advice", {"sku": "KS103"}, db)
    assert (r["should_order"], r["reason"], r["on_hand"], r["sold_in_window"]) == (False, "dead stock", 8, 4)


def test_atta_should_be_ordered(db):
    r = run_tool("reorder_advice", {"sku": "KS022"}, db)
    assert (r["should_order"], r["suggested_qty"]) == (True, 12)


def test_mistakes_come_back_as_errors_not_crashes(db):
    assert "error" in run_tool("no_such_tool", {}, db)
    assert "error" in run_tool("product_status", {"sku": "KS9999"}, db)
    assert "error" in run_tool("sales_summary", {"day": "last tuesday"}, db)
    assert "error" in run_tool("top_sellers", "{not json", db)
    assert "error" in run_tool("top_sellers", {"bogus": 1}, db)


def test_tools_change_nothing(db):
    conn = connect(db)
    try:
        before = conn.execute("SELECT COUNT(*) FROM event_log").fetchone()[0]
        for name in FUNCTIONS:
            args = {"sku": "KS041"} if name in ("product_status", "reorder_advice") else {}
            args |= {"query": "oil"} if name == "find_product" else {}
            args |= {"day": "yesterday"} if name == "sales_summary" else {}
            args |= {"month": "2026-11"} if name == "wastage_for_month" else {}
            result = run_tool(name, args, db)
            assert "error" not in result, name
            json.loads(as_json(result))            # every result can be sent to the model as JSON
        after = conn.execute("SELECT COUNT(*) FROM event_log").fetchone()[0]
    finally:
        conn.close()
    assert before == after
