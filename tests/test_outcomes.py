"""Tests for the checker (app/engine/outcomes.py) on the demo shop, using cases checked by hand:

  KS009 Creamy Thick Curd  closing stock 15-22 Nov: 0, 2, 0, 0, 0, 2, 0, 2  -> empty on the morning of 16 Nov
                           ("already out"), then ran out again on 17 Nov for 3 days
  KS013 Bread - Healthy Slice  closing 15-19 Nov: 1, 3, 0, 3, 0      -> in stock on 16 Nov, out on 17 Nov
  KS005                    never below 5 units from 15 to 19 Nov          -> a warning about it is a false alarm
  KS001 Fresh Toned Milk   already 0 at closing on 15 and 16 Nov          -> a warning on 16 Nov is "already out"

The replays here are written by hand (a few lines), so every expected number can be worked out on paper.
Run with:   python -m pytest tests/test_outcomes.py -v
"""

from datetime import date

import pytest

from app.db.load_demo import load_demo
from app.engine import outcomes
from app.engine.stock import sales_velocity


@pytest.fixture(scope="module")
def shop(tmp_path_factory):
    db = tmp_path_factory.mktemp("outcomes") / "shop.db"
    load_demo(db)
    return db


def night(day, *skus):
    return {"day": day, "warned_skus": list(skus)}


def test_stock_outs_finds_each_run_of_empty_days_and_prices_the_lost_sales(shop):
    outs = [o for o in outcomes.stock_outs(date(2026, 11, 16), date(2026, 11, 22), shop) if o["sku_id"] == "KS009"]
    assert [(o["first_day"], o["days_at_zero"]) for o in outs] == [("2026-11-17", 3), ("2026-11-21", 1)]
    first = outs[0]
    per_day = sales_velocity("KS009", as_of=date(2026, 11, 17), db_path=shop)
    assert first["lost_units"] == round(per_day * 3, 1)
    assert first["lost_inr"] > 0


def test_a_run_already_going_at_the_start_is_not_a_new_stock_out(shop):
    """KS001 was empty on 15 Nov already, so 16 Nov is not the day it ran out."""
    outs = outcomes.stock_outs(date(2026, 11, 16), date(2026, 11, 16), shop)
    assert "KS001" not in [o["sku_id"] for o in outs]


def test_each_warning_is_judged_true_false_or_already_out(shop):
    score = outcomes.score_warnings([night("2026-11-16", "KS013", "KS005", "KS001", "KS009")], shop)
    assert score["warnings"] == {"already_out": 2, "came_true": 1, "false_alarm": 1}   # KS001, KS009 / KS013 / KS005
    assert score["false_alarm_share"] == 0.5          # 1 false of the 2 real forecasts


def test_a_stock_out_counts_as_caught_only_if_warned_before_it(shop):
    nights = [night("2026-11-16", "KS013"), night("2026-11-17")]
    score = outcomes.score_warnings(nights, shop)
    assert score["caught"] == 1                                  # only the bread was warned about
    assert "KS013" not in [o["sku_id"] for o in score["missed"]]
    assert score["stock_outs"] == score["caught"] + len(score["missed"])
    assert score["avg_days_early"] == 1.0                        # warned 16 Nov, ran out 17 Nov
    nothing_warned = outcomes.score_warnings([night("2026-11-16"), night("2026-11-17")], shop)
    assert nothing_warned["caught"] == 0 and nothing_warned["catch_rate"] == 0


def test_mornings_whose_future_is_not_in_the_data_are_not_judged(shop):
    """Data ends 29 Nov: a warning on 29 Nov can't be checked 3 days ahead yet."""
    score = outcomes.score_warnings([night("2026-11-29", "KS005")], shop)
    assert score["judged_mornings"] == 0
    assert score["warnings"] == {"already_out": 0, "came_true": 0, "false_alarm": 0}


def test_an_empty_replay_is_refused(shop):
    with pytest.raises(ValueError):
        outcomes.score_warnings([], shop)


def test_deliveries_add_up_per_supplier(shop):
    rows = outcomes.delivery_outcomes(date(2026, 11, 1), date(2026, 11, 29), shop)
    assert rows and all(r["due"] == r["on_time"] + r["late"] + r["not_arrived"] for r in rows)
    coastal = [r for r in rows if r["supplier_id"] == "SUP06"][0]
    assert coastal["late"] > 0 and coastal["avg_days_late"] > 0       # the planted late supplier (SC08)


def test_summary_speaks_in_rupees_and_counts(shop):
    score = outcomes.score_warnings([night("2026-11-16", "KS013", "KS005")], shop)
    text = "\n".join(outcomes.summary_lines(score, outcomes.delivery_outcomes(date(2026, 11, 16), date(2026, 11, 16), shop)))
    assert "times a product ran out" in text and "₹" in text and "false alarms" in text


# ------------------------------------------------------------ list A vs list B, and ₹ caught

def test_either_list_can_be_scored_on_the_same_mornings(shop):
    """A flags the bread and KS005; B (the short list) only KS005. Only A catches the bread."""
    nights = [{"day": "2026-11-16", "warned_skus": ["KS013", "KS005"], "told_skus": ["KS005"]},
              {"day": "2026-11-17", "warned_skus": [], "told_skus": []}]
    a = outcomes.score_warnings(nights, shop)
    b = outcomes.score_warnings(nights, shop, which="told_skus")
    assert (a["list"], a["caught"], a["per_morning"]) == ("warned_skus", 1, 1.0)
    assert (b["list"], b["caught"], b["per_morning"]) == ("told_skus", 0, 0.5)
    assert b["warnings"] == {"already_out": 0, "came_true": 0, "false_alarm": 1}


def test_rupees_caught_weighs_each_stock_out_by_the_sales_it_lost(shop):
    score = outcomes.score_warnings([night("2026-11-16", "KS013"), night("2026-11-17")], shop)
    bread = [o for o in outcomes.stock_outs(date(2026, 11, 16), date(2026, 11, 17), shop)
             if o["sku_id"] == "KS013"][0]
    assert score["caught_inr"] == bread["lost_inr"]
    assert score["inr_caught_share"] == round(bread["lost_inr"] / score["lost_inr"], 3)
    assert 0 < score["inr_caught_share"] < 1
    text = "\n".join(outcomes.summary_lines(score, []))
    assert "was on a warning beforehand" in text
