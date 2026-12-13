"""Tests for upgrading an existing shop.db to the current schema without losing data (app/db/migrate.py).

Run with:   python -m pytest tests/test_migrate.py -v
"""

import sqlite3

import pytest

from app.db import migrate
from app.db.load_demo import load_demo


def make_old_shop(path):
    """A demo shop in the OLD layout (before units, phones and imports), with one approved draft in it."""
    load_demo(path)
    conn = sqlite3.connect(path)
    conn.executescript("""
        PRAGMA foreign_keys = OFF;
        DROP TABLE imported_lines; DROP TABLE external_items; DROP TABLE import_profiles;
        ALTER TABLE products RENAME COLUMN sale_unit TO unit;
        CREATE TABLE p_old AS SELECT sku_id, product_name, brand, category, sub_category, unit, mrp_inr,
               selling_price_inr, cost_price_inr, supplier_id, shelf_life_days, is_perishable, reorder_level,
               reorder_qty, source_bb_index FROM products;
        DROP TABLE products; ALTER TABLE p_old RENAME TO products;
        ALTER TABLE suppliers DROP COLUMN gstin; ALTER TABLE suppliers DROP COLUMN phone;
        DROP TABLE drafts;
        CREATE TABLE drafts (draft_id TEXT PRIMARY KEY, shop_date TEXT NOT NULL,
            kind TEXT NOT NULL CHECK (kind IN ('purchase_order', 'sale', 'wastage', 'receipt')),
            agent TEXT NOT NULL, title TEXT NOT NULL, details TEXT NOT NULL,
            status TEXT NOT NULL CHECK (status IN ('Pending', 'Approved', 'Skipped')), decided_by TEXT, result TEXT);
        INSERT INTO drafts VALUES ('D0001', '2026-11-30', 'sale', 'sales_sync', 'Sell 2 milk', '{}', 'Approved', 'owner', '{}');
    """)
    conn.commit()
    conn.close()


def test_old_shop_is_upgraded_and_keeps_its_data(tmp_path):
    db = tmp_path / "shop.db"
    make_old_shop(db)
    changes = migrate.upgrade(db)
    assert "renamed products.unit to sale_unit" in changes
    assert {"created imported_lines", "rebuilt drafts", "rebuilt products", "rebuilt suppliers"} <= set(changes)
    assert (tmp_path / "shop.db.bak").exists()

    conn = sqlite3.connect(db)
    try:
        assert conn.execute("SELECT COUNT(*), MIN(units_per_purchase), SUM(purchase_unit = sale_unit) "
                            "FROM products").fetchone() == (142, 1, 142)
        assert conn.execute("SELECT title FROM drafts WHERE draft_id='D0001'").fetchone() == ("Sell 2 milk",)
        assert conn.execute("SELECT COUNT(*) FROM sales_lines").fetchone()[0] == 18_153
        # the new rules now hold in the upgraded copy too
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("UPDATE products SET selling_price_inr = mrp_inr + 1 WHERE sku_id = 'KS022'")
        conn.execute("INSERT INTO drafts VALUES ('D0002','2026-11-30','import','importer','t','{}','Pending',NULL,NULL)")
        assert conn.execute("SELECT event_type FROM event_log ORDER BY event_id DESC LIMIT 1").fetchone() == ("db_upgraded",)
    finally:
        conn.close()


def test_upgrade_twice_changes_nothing(tmp_path):
    db = tmp_path / "shop.db"
    make_old_shop(db)
    migrate.upgrade(db)
    assert migrate.upgrade(db) == []


def test_a_fresh_shop_needs_no_upgrade(tmp_path):
    db = tmp_path / "shop.db"
    load_demo(db)
    assert migrate.upgrade(db) == []
    assert not (tmp_path / "shop.db.bak").exists()
