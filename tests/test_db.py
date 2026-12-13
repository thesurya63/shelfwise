"""Tests for loading the demo data into the database (app/db/load_demo.py).

Each test uses a throwaway database in a temporary folder, so the real app/db/shop.db
is never touched. Run with:   python -m pytest tests/test_db.py -v
"""

from pathlib import Path
import sqlite3

import pytest

from app.db.connection import connect
from app.db.load_demo import load_demo

# How many rows each CSV has (data rows, not counting the header line).
EXPECTED_ROWS = {
    "suppliers": 6,
    "products": 142,
    "sales_lines": 18_153,
    "daily_stock": 12_780,
    "purchase_orders": 2_769,
    "goods_received": 2_752,
    "stock_batches": 181,
    "wastage_log": 36,
    "stock_counts": 312,
}


@pytest.fixture(scope="module")
def db(tmp_path_factory) -> tuple[Path, dict[str, int]]:
    """Load the demo data once into a temporary database and share it with every test here."""
    db_path = tmp_path_factory.mktemp("db") / "test_shop.db"
    counts = load_demo(db_path)
    return db_path, counts


def query_one(db_path: Path, sql: str, params: tuple = ()) -> sqlite3.Row:
    """Run one query and return its first row."""
    conn = connect(db_path)
    try:
        return conn.execute(sql, params).fetchone()
    finally:
        conn.close()


def test_every_table_has_all_csv_rows(db):
    db_path, counts = db
    assert counts == EXPECTED_ROWS
    for table, expected in EXPECTED_ROWS.items():  # check the database itself too, not just what was reported
        assert query_one(db_path, f"SELECT COUNT(*) FROM {table}")[0] == expected, table


def test_closing_stock_matches_csv(db):
    # Sun Lite oil (KS041) closed 29 Nov with 8 in the system (owner question Q01).
    row = query_one(db[0], "SELECT closing_qty FROM daily_stock WHERE sku_id = ? AND date = ?", ("KS041", "2026-11-29"))
    assert row["closing_qty"] == 8


def test_every_link_points_at_a_real_row(db):
    # foreign_key_check lists rows whose foreign key points at nothing; it must be empty.
    conn = connect(db[0])
    try:
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        conn.close()


def test_load_is_logged_once(db):
    row = query_one(db[0], "SELECT COUNT(*) AS n, MAX(event_type) AS kind, MAX(actor) AS actor FROM event_log")
    assert (row["n"], row["kind"], row["actor"]) == (1, "demo_loaded", "loader")


def test_simulation_truth_is_not_loaded(db):
    # sim_unmet_demand must never reach the agents.
    row = query_one(db[0], "SELECT COUNT(*) FROM sqlite_master WHERE name = 'sim_unmet_demand'")
    assert row[0] == 0


def test_stored_days_to_expiry_is_dropped(db):
    # The engine works days-to-expiry out from "today", so the stored column is not kept.
    conn = connect(db[0])
    try:
        columns = [r["name"] for r in conn.execute("PRAGMA table_info(stock_batches)")]
    finally:
        conn.close()
    assert "days_to_expiry" not in columns


def test_blank_and_true_false_values_load_cleanly(db):
    # Non-perishables have no shelf life (blank -> NULL); True/False become 1/0.
    row = query_one(db[0], "SELECT COUNT(*) FROM products WHERE shelf_life_days IS NULL AND is_perishable = 0")
    assert row[0] == 30


def test_loading_twice_gives_the_same_counts(tmp_path):
    db_path = tmp_path / "twice.db"
    load_demo(db_path)
    assert load_demo(db_path) == EXPECTED_ROWS
    assert query_one(db_path, "SELECT COUNT(*) FROM event_log")[0] == 1


# ------------------------------------------------------------ units and prices (item 2a)

def test_every_product_has_sale_and_purchase_units(db):
    db_path, _ = db
    row = query_one(db_path, """SELECT COUNT(*) AS n, SUM(sale_unit = purchase_unit) AS same,
                                       MIN(units_per_purchase) AS lo, MAX(units_per_purchase) AS hi FROM products""")
    assert (row["n"], row["same"], row["lo"], row["hi"]) == (142, 142, 1, 1)   # demo: buy and sell 1 to 1
    kinds = query_one(db_path, "SELECT GROUP_CONCAT(DISTINCT sale_unit) AS u FROM products")["u"]
    assert set(kinds.split(",")) == {"pcs", "kg", "pack"}


def test_suppliers_have_an_empty_phone_until_added(db):
    db_path, _ = db
    assert query_one(db_path, "SELECT COUNT(*) AS n FROM suppliers WHERE phone IS NULL")["n"] == 6


@pytest.mark.parametrize("change", [
    "selling_price_inr = mrp_inr + 1",      # above MRP is illegal
    "cost_price_inr = 0",                   # a price must be filled in
    "selling_price_inr = 0",
    "units_per_purchase = 0",               # 1 bag can't hold 0 kg
])
def test_database_refuses_bad_units_and_prices(db, tmp_path, change):
    import shutil
    db_path = tmp_path / "copy.db"
    shutil.copy(db[0], db_path)
    conn = connect(db_path)
    try:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(f"UPDATE products SET {change} WHERE sku_id = 'KS022'")
    finally:
        conn.close()
