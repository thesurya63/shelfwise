"""Build shop.db from scratch and fill it with the demo kirana data (data/demo_kirana/*.csv).

Run it on its own with:   python -m app.db.load_demo
The CSV files are only read, never changed (ground rule 6).
"""

from datetime import datetime
from pathlib import Path
import json
import sqlite3

import pandas as pd

from app.config import AS_OF, DATA_DIR, DB_PATH
from app.db.connection import connect

SCHEMA_PATH: Path = Path(__file__).resolve().parent / "schema.sql"

# (CSV file, table) in load order. Parents come first, because a foreign key
# refuses a row that points at something not loaded yet (no sale before its product).
# Not loaded on purpose: test_scenarios, owner_questions, voice_note_samples (test material
# the tests read directly) and sim_unmet_demand (simulation truth the agents must never see).
LOAD_ORDER: list[tuple[str, str]] = [
    ("suppliers.csv", "suppliers"),
    ("products.csv", "products"),
    ("sales_lines.csv", "sales_lines"),
    ("daily_stock.csv", "daily_stock"),
    ("purchase_orders.csv", "purchase_orders"),
    ("goods_received.csv", "goods_received"),
    ("stock_batches.csv", "stock_batches"),
    ("wastage_log.csv", "wastage_log"),
    ("stock_counts.csv", "stock_counts"),
]

# The demo CSVs (read-only) still use the old column name and have no purchase units.
# Rename on the way in, and give every product "buy and sell in the same unit, 1 to 1".
COLUMN_RENAMES: dict[str, dict[str, str]] = {"products": {"unit": "sale_unit"}}


def fill_defaults(df: pd.DataFrame, table: str) -> pd.DataFrame:
    """Rename old CSV columns and fill new columns the CSV doesn't have (see COLUMN_RENAMES)."""
    df = df.rename(columns=COLUMN_RENAMES.get(table, {}))
    if table == "products":
        df["purchase_unit"] = df["sale_unit"]          # until the owner says otherwise
        df["units_per_purchase"] = 1
    return df


def create_schema(conn: sqlite3.Connection) -> None:
    """Run schema.sql: drop any old tables and create all 14 empty ones."""
    conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))


def table_columns(conn: sqlite3.Connection, table: str) -> list[str]:
    """Return the column names a table has, in order (asks SQLite, so it always matches schema.sql)."""
    return [row["name"] for row in conn.execute(f"PRAGMA table_info({table})")]


def load_table(conn: sqlite3.Connection, csv_name: str, table: str, data_dir: Path = DATA_DIR) -> int:
    """Copy one CSV into one table and return how many rows were written.

    Only columns the table has are kept, so extra CSV columns (like days_to_expiry)
    are dropped, and columns the CSV lacks (like wastage_id) are filled in by SQLite.
    """
    df = fill_defaults(pd.read_csv(data_dir / csv_name), table)
    columns = [c for c in table_columns(conn, table) if c in df.columns]
    df = df[columns]

    # SQLite can't store pandas' "blank" marker (NaN) or its number types, so turn every
    # cell into a plain Python value: blank -> None, True/False -> 1/0, numbers stay numbers.
    df = df.astype(object).where(df.notna(), None)
    rows = df.values.tolist()

    placeholders = ", ".join("?" for _ in columns)  # one ? per column, filled in safely by SQLite
    sql = f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({placeholders})"
    conn.executemany(sql, rows)
    return len(rows)


def load_demo(db_path: Path = DB_PATH, data_dir: Path = DATA_DIR) -> dict[str, int]:
    """Rebuild the database at db_path from the demo CSVs; return {table: rows loaded}.

    Any old database file is deleted first, so running this twice never doubles the data.
    """
    if db_path.exists():
        db_path.unlink()

    conn = connect(db_path)
    try:
        create_schema(conn)
        counts = {table: load_table(conn, csv_name, table, data_dir) for csv_name, table in LOAD_ORDER}

        # Ground rule 2: every change is logged — loading the data is the first change.
        conn.execute(
            "INSERT INTO event_log (shop_date, recorded_at, event_type, actor, details) VALUES (?, ?, ?, ?, ?)",
            (AS_OF.isoformat(), datetime.now().isoformat(timespec="seconds"),
             "demo_loaded", "loader", json.dumps(counts)),
        )
        conn.commit()  # save everything at once: if any table failed, nothing is half-saved
    finally:
        conn.close()
    return counts


if __name__ == "__main__":
    for table, n in load_demo().items():
        print(f"{table:<16} {n:>6,} rows")
    print(f"Saved to {DB_PATH}")
