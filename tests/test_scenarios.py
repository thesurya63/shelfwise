"""Phase 1 finish line: the engine alone (no LLM) catches all 10 problems planted in the demo shop.

Each test reads its row from data/demo_kirana/test_scenarios.csv, so the product or supplier it
checks comes from the scenario file itself, then calls engine functions to prove it is caught.
Run with:   python -m pytest tests/test_scenarios.py -v
"""

import csv
import re

import pytest

from app import config
from app.db.load_demo import load_demo
from app.engine.checks import count_variances, dead_stock, duplicate_bill_lines, price_above_mrp
from app.engine.orders import reorder_candidates, supplier_lateness
from app.engine.stock import batches_expiring
from app.engine.trends import festival_lift

# Every scenario ID that has a test below. test_every_scenario_is_covered keeps this honest.
COVERED = {f"SC{n:02d}" for n in range(1, 11)}


def load_scenarios() -> dict[str, dict]:
    """Read test_scenarios.csv into {scenario_id: row}."""
    with open(config.DATA_DIR / "test_scenarios.csv", encoding="utf-8") as f:
        return {row["scenario_id"]: row for row in csv.DictReader(f)}


SCENARIOS = load_scenarios()


def skus_in(text: str) -> list[str]:
    """Pull every product code (KS + 3 digits) out of a piece of text, in order."""
    return re.findall(r"KS\d{3}", text)


@pytest.fixture(scope="module")
def db(tmp_path_factory):
    """A fresh database with the demo data. Every check here only reads."""
    path = tmp_path_factory.mktemp("db") / "test_shop.db"
    load_demo(path)
    return path


def test_every_scenario_is_covered():
    # If someone adds SC11 to the CSV, this fails until a test is written for it.
    assert set(SCENARIOS) == COVERED


def test_sc01_stock_count_shortfall(db):
    sku = SCENARIOS["SC01"]["entity"]                                   # KS041
    gap = next(g for g in count_variances(db_path=db) if g["sku_id"] == sku)
    assert (gap["variance_qty"], gap["count_date"], gap["recheck"]) == (-3, "2026-11-29", True)


def test_sc02_dead_stock(db):
    expected = set(skus_in(SCENARIOS["SC02"]["entity"]))                # KS103, KS104
    found = {d["sku_id"]: (d["on_hand"], d["sold"]) for d in dead_stock(db_path=db)}
    assert set(found) == expected
    assert found["KS103"] == (8, 4) and found["KS104"] == (9, 3)


def test_sc03_bread_near_expiry(db):
    sku = SCENARIOS["SC03"]["entity"]                                   # KS010
    bread = [b for b in batches_expiring(3, db_path=db) if b["sku_id"] == sku]
    assert [(b["qty_on_hand"], b["expiry_date"]) for b in bread] == [(6, "2026-12-01")]


def test_sc04_biscuits_near_expiry(db):
    sku = SCENARIOS["SC04"]["entity"]                                   # KS074, expires 5 Dec
    biscuits = [b for b in batches_expiring(6, db_path=db) if b["sku_id"] == sku]
    assert [(b["qty_on_hand"], b["expiry_date"]) for b in biscuits] == [(10, "2026-12-05")]


def test_sc05_staple_about_to_run_out(db):
    sku = SCENARIOS["SC05"]["entity"]                                   # KS022
    item = next(c for c in reorder_candidates(db_path=db) if c["sku_id"] == sku)
    assert (item["on_hand"], item["on_order"], item["supplier_id"]) == (2, 0, "SUP02")
    assert item["suggested_qty"] > 0


def test_sc06_selling_above_mrp(db):
    sku = SCENARIOS["SC06"]["entity"]                                   # KS075
    lines = price_above_mrp(db_path=db)
    assert len(lines) == 3 and {line["sku_id"] for line in lines} == {sku}
    assert all(line["over_mrp_inr"] == 5 for line in lines)            # "MRP + ₹5"


def test_sc07_duplicate_bill_line(db):
    bill = SCENARIOS["SC07"]["entity"]                                  # BL005982
    assert [d["bill_id"] for d in duplicate_bill_lines(db_path=db)] == [bill]


def test_sc08_unreliable_supplier(db):
    supplier = SCENARIOS["SC08"]["entity"]                              # SUP06
    unreliable = [s for s in supplier_lateness(db_path=db) if s["unreliable"]]
    assert [s["supplier_id"] for s in unreliable] == [supplier]
    assert unreliable[0]["overdue_now"] == 1                            # "1 still overdue"


def test_sc09_diwali_spike(db):
    # "Edible oils, sugar, atta, dal" sell ~2x in the 9 days before 8 Nov.
    result = festival_lift(config.FESTIVAL_DAYS["Diwali 2026"], db_path=db)
    lifts = {g["sub_category"]: g["lift"] for g in result["groups"]}
    for staple in ("Edible Oils & Ghee", "Salt, Sugar & Jaggery", "Atta, Flours & Sooji", "Dals & Pulses"):
        assert lifts[staple] == pytest.approx(2.0, abs=0.5), staple


def test_sc10_below_reorder_level_no_open_order(db):
    row = SCENARIOS["SC10"]
    expected_count = int(row["entity"].split()[0])                      # "40 SKUs" -> 40
    listed = skus_in(row["expected_agent_behaviour"])                   # the first 12, then "…"
    found = [c["sku_id"] for c in reorder_candidates(db_path=db)]
    assert len(found) == expected_count
    assert found[:len(listed)] == listed
