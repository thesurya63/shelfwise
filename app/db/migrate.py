"""Bring an existing shop.db up to date with schema.sql WITHOUT losing its data.

load_demo.py builds a fresh database (and throws the old one away). A real shop can't do that:
its database holds weeks of sales and orders. So when schema.sql changes, upgrade() compares the
shop's tables with a fresh copy of schema.sql and fixes the difference:

    table missing          -> create it
    column renamed         -> rename it (products.unit -> sale_unit)
    columns / rules differ -> rebuild the table: make the new shape, copy every row across,
                              swap it in (SQLite can't add a CHECK rule to an existing table)

A backup (shop.db.bak) is made first, the whole upgrade is one transaction, and it is logged.
Running it again when nothing changed does nothing. The web server runs it on start.

Run by hand with:   python -m app.db.migrate
"""

from datetime import datetime
from pathlib import Path
import json
import re
import shutil
import sqlite3

from app import config
from app.db.load_demo import SCHEMA_PATH

# Old column name -> new name, per table.
RENAMES: dict[str, dict[str, str]] = {"products": {"unit": "sale_unit"}}
# What to put in a NEW column that must not be empty, per (table, column): an SQL expression on the old row.
FILL: dict[tuple[str, str], str] = {("products", "purchase_unit"): "sale_unit",
                                    ("products", "units_per_purchase"): "1"}


def _reference() -> sqlite3.Connection:
    """An in-memory database built from schema.sql: the shape every shop.db should have."""
    ref = sqlite3.connect(":memory:")
    ref.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
    return ref


def _tables(conn: sqlite3.Connection) -> dict[str, str]:
    """{table name: its CREATE statement}, in creation order."""
    return {name: sql for name, sql in conn.execute(
        "SELECT name, sql FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY rowid")}


def _columns(conn: sqlite3.Connection, table: str) -> list[str]:
    return [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]


def _shape(sql: str) -> str:
    """A CREATE statement without comments, spacing or case, so only real differences count."""
    no_comments = re.sub(r"--[^\n]*", "", sql)
    return re.sub(r"[\s\"'`]+", "", no_comments).lower()      # SQLite adds quotes after a rename


def _rebuild(conn: sqlite3.Connection, table: str, new_sql: str) -> None:
    """Swap a table for its new shape, keeping every row. Columns the old table lacks get FILL values."""
    old_cols = set(_columns(conn, table))
    temp = f"{table}__new"
    conn.execute(re.sub(rf"CREATE TABLE {table}\b", f"CREATE TABLE {temp}", new_sql, count=1))
    new_cols = _columns(conn, temp)
    targets, sources = [], []
    for col in new_cols:
        if col in old_cols:
            targets.append(col)
            sources.append(col)
        elif (table, col) in FILL:
            targets.append(col)
            sources.append(FILL[(table, col)])
    conn.execute(f"INSERT INTO {temp} ({', '.join(targets)}) SELECT {', '.join(sources)} FROM {table}")
    conn.execute(f"DROP TABLE {table}")
    conn.execute(f"ALTER TABLE {temp} RENAME TO {table}")


def upgrade(db_path: Path | None = None, actor: str = "upgrade", backup: bool = True) -> list[str]:
    """Make db_path match schema.sql, keeping all data. Returns what was changed ([] = already up to date)."""
    db_path = Path(db_path or config.DB_PATH)
    if not db_path.exists():
        raise ValueError(f"No database at {db_path}: build one with python -m app.db.load_demo")
    ref = _reference()
    wanted = _tables(ref)
    conn = sqlite3.connect(db_path, isolation_level=None)      # we manage the transaction ourselves
    try:
        have = _tables(conn)
        todo = [t for t in wanted if t not in have or _shape(have[t]) != _shape(wanted[t])
                or any(old in _columns(conn, t) for old in RENAMES.get(t, {}))]
        if not todo:
            return []
        if backup:
            shutil.copy(db_path, db_path.with_name(db_path.name + ".bak"))

        changes = []
        conn.execute("PRAGMA foreign_keys = OFF")       # tables are swapped one at a time
        conn.execute("BEGIN")
        try:
            for table in todo:
                if table not in have:
                    conn.execute(wanted[table])
                    changes.append(f"created {table}")
                    continue
                for old, new in RENAMES.get(table, {}).items():
                    cols = _columns(conn, table)
                    if old in cols and new not in cols:
                        conn.execute(f"ALTER TABLE {table} RENAME COLUMN {old} TO {new}")
                        changes.append(f"renamed {table}.{old} to {new}")
                if _shape(_tables(conn)[table]) != _shape(wanted[table]):
                    _rebuild(conn, table, wanted[table])
                    changes.append(f"rebuilt {table}")
            for (sql,) in ref.execute("SELECT sql FROM sqlite_master WHERE type = 'index' AND sql IS NOT NULL"):
                conn.execute(sql.replace("CREATE INDEX", "CREATE INDEX IF NOT EXISTS", 1))
            broken = conn.execute("PRAGMA foreign_key_check").fetchall()
            if broken:
                raise ValueError(f"Upgrade stopped: {len(broken)} rows point at missing rows, e.g. {broken[0]}")
            conn.execute("INSERT INTO event_log (shop_date, recorded_at, event_type, actor, details) "
                         "VALUES (?, ?, 'db_upgraded', ?, ?)",
                         (config.AS_OF.isoformat(), datetime.now().isoformat(timespec="seconds"), actor,
                          json.dumps({"changes": changes})))
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")              # nothing half-done: the database is as it was
            raise
    finally:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.close()
        ref.close()
    return changes


if __name__ == "__main__":
    done = upgrade()
    print("\n".join(done) if done else "Already up to date.")
