"""Tests for reading billing-software exports and finding their columns (read_file.py, columns.py).

The sample files in tests/samples/ are made by scripts/make_import_samples.py.
Run with:   python -m pytest tests/test_import_read.py -v
"""

from datetime import date
import json
from pathlib import Path

import pytest

from app.db.load_demo import load_demo
from app.importers import columns
from app.importers.read_file import read_table, split_qty, to_date, to_expiry, to_number, to_unit

SAMPLES = Path(__file__).parent / "samples"
PURCHASE_FILES = ["tally_purchases.xlsx", "marg_purchases.csv", "busy_purchases.xlsx", "vyapar_purchases.csv"]


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "shop.db"
    load_demo(path)
    return path


# ------------------------------------------------------------ values

@pytest.mark.parametrize("text, value", [
    ("1,23,456.00", 123456.0), ("₹2,730.00", 2730.0), ("273.00/Pcs", 273.0), ("(-)500", -500.0),
    ("Rs. 45", 45.0), ("1,450.00 Dr", 1450.0), ("", None), ("-", None), ("abc", None)])
def test_to_number(text, value):
    assert to_number(text) == value


@pytest.mark.parametrize("text, day", [
    ("30-Nov-26", date(2026, 11, 30)), ("30/11/2026", date(2026, 11, 30)), ("30-11-2026", date(2026, 11, 30)),
    ("2026-11-30", date(2026, 11, 30)), ("2026-11-30 00:00:00", date(2026, 11, 30)), ("1.12.26", date(2026, 12, 1)),
    ("31/02/2026", None), ("", None)])
def test_to_date_is_day_first(text, day):
    assert to_date(text) == day


def test_expiry_month_year_means_end_of_month():
    assert to_expiry("05/27") == date(2027, 5, 31)
    assert to_expiry("02/28") == date(2028, 2, 29)
    assert to_expiry("31/05/2027") == date(2027, 5, 31)
    assert to_expiry("13/27") is None


def test_units_and_quantities():
    assert to_unit("Nos") == "pcs" and to_unit("KGS") == "kg" and to_unit("Ctn") == "carton"
    assert to_unit("Tin") == "tin"                       # unknown units are kept, not guessed
    assert split_qty("10 Pcs") == (10.0, "pcs")
    assert split_qty("1,200 Nos") == (1200.0, "pcs")
    assert split_qty("12") == (12.0, None)
    assert split_qty("2.5 Kg") == (2.5, "kg")


# ------------------------------------------------------------ tables

@pytest.mark.parametrize("filename", PURCHASE_FILES)
def test_every_purchase_layout_reads_the_same_eight_deliveries(filename):
    table = read_table(SAMPLES / filename)
    found = columns.detect("purchases", table["headers"])
    assert found["missing"] == []
    clean = columns.standard_lines(table, found["mapping"])
    assert clean["skipped"] == []
    lines = clean["lines"]
    assert len(lines) == 8                                    # title rows and Grand Total are not data
    assert [(l["doc_no"], l["qty"], l["rate"]) for l in lines[:2]] == [("02/2611/0501", 10, 273.0),
                                                                     ("02/2611/0501", 20, 27.9)]
    assert lines[6]["party"] == "Sri Krishna Agencies" and lines[6]["unit"] == "bag"
    assert all(l["date"] == date(2026, 11, 30) for l in lines)


def test_tally_title_rows_are_kept_apart():
    table = read_table(SAMPLES / "tally_purchases.xlsx")
    assert table["title"][1] == "Purchase Register"
    assert columns.detect("purchases", table["headers"])["mapping"]["doc_no"] == "Supplier Invoice No."


def test_file_without_a_header_is_refused(tmp_path):
    bad = tmp_path / "notes.csv"
    bad.write_text("hello,world\n1,2\n", encoding="utf-8")             # only 2 columns: not a register
    with pytest.raises(ValueError, match="Couldn't find the column names"):
        read_table(bad)
    with pytest.raises(ValueError, match="csv or .xlsx"):
        read_table(tmp_path / "bill.pdf")


def test_fraction_and_zero_quantities_are_skipped_with_a_reason():
    table = {"headers": ["Item", "Qty"], "rows": [{"Item": "Tomato", "Qty": "2.5 Kg"}, {"Item": "Onion", "Qty": "0"},
                                                  {"Item": "", "Qty": "3"}, {"Item": "Rice", "Qty": "4"}]}
    clean = columns.standard_lines(table, {"item_name": "Item", "qty": "Qty"})
    assert [l["item_name"] for l in clean["lines"]] == ["Rice"]
    assert [s["row"] for s in clean["skipped"]] == [1, 2, 3]
    assert "not a whole number" in clean["skipped"][0]["reason"]


# ------------------------------------------------------------ unknown columns: AI hint + saved profile

HEADERS = ["Dt", "Ref", "Vendor A/c", "Article", "Pcs", "Cost Each"]


def fake_chat(answer):
    """Stands in for app.llm.chat: records what it was asked and returns a fixed tool call."""
    asked = []

    def chat(messages, tools, force_tool):
        asked.append({"messages": messages, "tools": tools, "force_tool": force_tool})
        return {"tool_calls": [{"arguments": json.dumps(answer)}]}
    return chat, asked


def test_odd_header_row_is_still_found(tmp_path):
    odd = tmp_path / "odd.csv"
    odd.write_text("My Shop Export\n\n" + ",".join(HEADERS) + "\n30/11/26,A1,Annapurna,Atta,10,273\n", encoding="utf-8")
    table = read_table(odd)
    assert table["headers"] == HEADERS and len(table["rows"]) == 1 and table["title"] == ["My Shop Export"]


def test_odd_headers_need_help():
    found = columns.detect("purchases", HEADERS)
    assert set(found["missing"]) == {"doc_no", "party", "item_name", "qty", "rate"}


def test_ai_suggestions_are_checked_before_use():
    chat, asked = fake_chat({"doc_no": "Ref", "party": "Vendor A/c", "item_name": "Article", "qty": "Pcs",
                             "rate": "Cost Each", "date": "Dt", "mrp": "Made Up Column", "batch": "Pcs"})
    rows = [dict(zip(HEADERS, ["30/11/26", "A1", "Annapurna", "Atta", "10", "273"]))]
    suggestion = columns.suggest_with_ai("purchases", HEADERS, rows, {}, chat)
    assert suggestion == {"doc_no": "Ref", "party": "Vendor A/c", "item_name": "Article", "qty": "Pcs",
                          "rate": "Cost Each", "date": "Dt"}       # made-up and reused columns are dropped
    assert asked[0]["force_tool"] == "map_columns"


def test_confirmed_mapping_is_saved_and_reused(db):
    mapping = {"date": "Dt", "doc_no": "Ref", "party": "Vendor A/c", "item_name": "Article", "qty": "Pcs",
               "rate": "Cost Each"}
    columns.save_profile("purchases", HEADERS, mapping, db_path=db)
    reordered = list(reversed(HEADERS))                       # same layout, columns in another order
    found = columns.find_mapping("purchases", reordered, db_path=db)
    assert found["source"] == "saved profile" and found["missing"] == [] and found["mapping"] == mapping


def test_bad_mappings_are_refused(db):
    with pytest.raises(ValueError, match="no column called"):
        columns.check_mapping("purchases", HEADERS, {"qty": "Quantity"})
    with pytest.raises(ValueError, match="only mean one thing"):
        columns.check_mapping("purchases", HEADERS, {"qty": "Pcs", "free_qty": "Pcs"})
    with pytest.raises(ValueError, match="still missing"):
        columns.save_profile("purchases", HEADERS, {"qty": "Pcs"}, db_path=db)
