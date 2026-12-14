"""Tests for the night agents and the morning brief (no AI: the writer gets a fake model).

Each planted test scenario (SC01-SC10) must reach the brief through the right agent.
Run with:   python -m pytest tests/test_night_agents.py -v
"""

from datetime import date

import pytest

from app.agents import morning_brief
from app.db.load_demo import load_demo
from app.engine import drafts


@pytest.fixture(scope="module")
def night(tmp_path_factory):
    """Run the four agents once on a fresh shop (it takes a few seconds), and share the results."""
    db = tmp_path_factory.mktemp("night") / "shop.db"
    load_demo(db)
    results = {r["agent"]: r for r in morning_brief.run_night_agents(db_path=db)}
    return db, results


def text(result):
    return "\n".join(result["lines"])


def test_reorder_drafts_one_order_per_supplier(night):
    db, r = night
    reorder = r["reorder"]
    assert reorder["facts"]["products_to_order"] == 40                        # SC10
    assert len(reorder["drafts"]) == 5
    atta = [d for d in reorder["drafts"] if any(l["sku_id"] == "KS022" for l in d["details"]["lines"])]
    assert atta[0]["details"]["meta"]["supplier_id"] == "SUP02"               # SC05
    assert "Select Atta/Godihittu (2 left)" in text(reorder)
    assert "Coastal Beverages (SUP06)" in text(reorder)                       # SC08
    assert reorder["facts"]["overdue_orders"] == 1


def test_reorder_still_alerts_when_an_order_is_on_the_way(night):
    """A placed order must not hide an empty or low shelf (it used to)."""
    _, r = night
    reorder = r["reorder"]
    assert reorder["facts"]["short_while_on_order"] == 18
    assert "18 products are out or low but already have an order on the way" in text(reorder)
    assert "Hand Wash - Pure & Gentle (0 left, PO02712 due today)" in text(reorder)   # emptiest first


def test_reorder_names_the_late_supplier_to_chase(night):
    _, r = night
    reorder = r["reorder"]
    assert reorder["facts"]["suppliers_to_chase"] == ["Coastal Beverages"]
    assert "Chase late delivery: Call Coastal Beverages about PO02769 (Thums Up, 12 units, 3 days late)." \
        in reorder["lines"]


def test_reorder_twice_drafts_nothing_new(night):
    db, _ = night
    from app.agents import reorder
    again = reorder.run(db_path=db)
    assert again["drafts"] == [] and again["lines"][0] == "No new orders needed today."


def test_expiry_alerts(night):
    _, r = night
    exp = r["expiry_waste"]
    assert (exp["facts"]["urgent_batches"], exp["facts"]["urgent_units"]) == (5, 17)       # Q04
    assert "White Sandwich Bread - Safe, Preservative Free 6 (1 Dec)" in text(exp)         # SC03
    assert "10 units of 20-20 Nice Biscuits expire on 2026-12-05" in text(exp)              # SC04
    assert exp["facts"]["wastage_month_text"] == "₹1,438.64"


def test_data_checker_flags(night):
    _, r = night
    facts = r["data_checker"]["facts"]
    assert facts["recount_skus"] == ["KS041"]                                  # SC01
    assert (facts["above_mrp_skus"], facts["above_mrp_lines"]) == (["KS075"], 3)  # SC06
    assert facts["duplicate_bills"] == ["BL005982"]                            # SC07
    assert "counted 5, system says 8 (3 short)" in text(r["data_checker"])


def test_insights(night):
    _, r = night
    ins = r["insights"]
    assert ins["facts"]["dead_stock_skus"] == ["KS103", "KS104"]               # SC02
    assert "Mixed Fruit Jam (KS103): 8 on hand, 4 sold" in text(ins)
    assert set(ins["facts"]["festival_groups"]) == {"Salt, Sugar & Jaggery", "Atta, Flours & Sooji",
                                                    "Dals & Pulses", "Edible Oils & Ghee"}   # SC09
    assert "₹29,582.00 sales from 75 bills" in text(ins)


def test_plain_brief_lists_everything_and_the_approvals(night):
    db, r = night
    plain = morning_brief.plain_brief(list(r.values()), db)
    assert "Waiting for your approval (5)" in plain
    assert all(d["draft_id"] in plain for d in drafts.list_drafts(db_path=db))


def test_write_brief_uses_the_model_and_falls_back(night):
    db, r = night
    seen = []

    def fake(messages, tools=None, force_tool=None):
        seen.append(messages)
        return {"content": "Good morning!", "tool_calls": [], "usage": {"cost_usd": 0.001}}

    brief = morning_brief.write_brief(list(r.values()), fake, db)
    assert brief["text"] == "Good morning!" and brief["used_ai"]
    assert "Mixed Fruit Jam" in seen[0][1]["content"]                          # the facts went to the model

    def broken(messages, tools=None, force_tool=None):
        raise RuntimeError("OPENROUTER_API_KEY is missing")

    fallback = morning_brief.write_brief(list(r.values()), broken, db)
    assert not fallback["used_ai"] and fallback["text"] == fallback["plain"]


# ------------------------------------------------------------ money at risk, first in the brief

def test_brief_opens_with_money_at_risk(night):
    db, r = night
    plain = morning_brief.plain_brief(list(r.values()), db)
    lines = plain.splitlines()
    assert lines[2] == "[Money At Risk]"
    assert lines[3] == ("- Money at risk today: about ₹4,405.00 of sales on 15 products "
                        "(43 more low products are on the dashboard).")
    assert plain.index("[Money At Risk]") < plain.index("[Reorder]")


def test_money_at_risk_puts_each_product_in_its_group_with_its_next_step(night):
    db, _ = night
    lines = morning_brief.money_at_risk_lines(db_path=db)
    empty, soon = lines.index("Empty now:"), lines.index("Running out soon:")
    assert len(lines[empty + 1:soon]) == 5 and len(lines[soon + 1:]) == 10
    assert lines[empty + 1] == ("- Fresh Toned Milk: 0 left, about ₹891.00 of sales at risk; "
                                "in draft D0001: approve it")
    assert "- Fresh Natural Thick Curd: 1 left, about ₹604.00" in "\n".join(lines[soon + 1:])
    assert any(l.endswith("order PO02712 due today") for l in lines)          # Hand Wash, truck due today
    assert not any("20-20 Nice Biscuits" in l for l in lines)                 # ₹0 at risk: dashboard only


def test_a_late_order_tells_the_owner_whom_to_call():
    row = {"sku_id": "KS200", "po_id": "PO9", "expected_date": "2026-11-27"}
    late = {"PO9": {"days_late": 3, "supplier_name": "Coastal Beverages"}}
    step = morning_brief._next_step(row, {}, late, date(2026, 11, 30))
    assert step == "order PO9 is 3 days late: call Coastal Beverages"
    no_order = {"sku_id": "KS200", "po_id": None, "expected_date": None}
    assert morning_brief._next_step(no_order, {}, {}, date(2026, 11, 30)) == "nothing ordered yet"
