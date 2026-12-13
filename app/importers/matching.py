"""Which of our products an exported line means, and whether a line was imported before.

Matching an item, most exact first:
    1. external_items: their item CODE, then their item NAME, learned on an earlier approved import
    2. the exact full name of exactly one product ('Thums Up', or brand + name 'Amul Malai Paneer')
    3. catalog.best_match on the name, accepted only when it is SURE (all words, or half + the brand)
    4. otherwise: a NEW product. If best_match had an unsure guess, it is passed on as a hint
       ("maybe KS022?") so the owner can see it before approving.
A wrong match would move the wrong product's stock, so unsure never counts as a match.
"""

from datetime import date
from pathlib import Path
import sqlite3

from app import config
from app.db.connection import connect
from app.engine import catalog
from app.importers.columns import plain


def item_keys(line: dict) -> list[str]:
    """The keys an exported item is remembered by: its code (if any) and its name."""
    keys = [f"code:{line['item_code'].strip().upper()}"] if line.get("item_code") else []
    return keys + [f"name:{plain(line['item_name'])}"]


def _known(keys: list[str], db_path: Path | None) -> str | None:
    conn = connect(db_path or config.DB_PATH)
    try:
        for key in keys:
            row = conn.execute("SELECT sku_id FROM external_items WHERE ext_key = ?", (key,)).fetchone()
            if row:
                return row["sku_id"]
    finally:
        conn.close()
    return None


def _exact_name(name: str, db_path: Path | None) -> str | None:
    """The one product whose name, or brand + name, is exactly this name (ignoring case and punctuation)."""
    wanted = plain(name)
    conn = connect(db_path or config.DB_PATH)
    try:
        rows = conn.execute("SELECT sku_id, product_name, coalesce(brand, '') AS brand FROM products").fetchall()
    finally:
        conn.close()
    hits = {r["sku_id"] for r in rows
            if wanted in (plain(r["product_name"]), plain(f"{r['brand']} {r['product_name']}"))}
    return hits.pop() if len(hits) == 1 else None


def match_item(line: dict, supplier_id: str | None = None, db_path: Path | None = None) -> dict:
    """{"sku_id": ... or None, "how": "learned" / "name" / None, "hint": unsure guess or None}."""
    keys = item_keys(line)
    learned = _known(keys, db_path)
    if learned:
        return {"sku_id": learned, "how": "learned", "hint": None, "keys": keys}
    exact = _exact_name(line["item_name"], db_path)
    if exact:
        return {"sku_id": exact, "how": "name", "hint": None, "keys": keys}
    guess = catalog.best_match(line["item_name"], line.get("qty") or 1, supplier_id, line.get("rate"), db_path)
    if guess["sku_id"] and guess["sure"]:
        return {"sku_id": guess["sku_id"], "how": "name", "hint": None, "keys": keys}
    if guess["sku_id"]:
        hint = f"{guess['sku_id']} {guess['product_name']}"
    else:                                   # no guess at all: the closest look-alike, if any word matched
        alike = catalog.find_products(line["item_name"], limit=1, db_path=db_path)
        hint = f"{alike[0]['sku_id']} {alike[0]['product_name']}" if alike and alike[0]["match_score"] >= 0.5 else None
    return {"sku_id": None, "how": None, "hint": hint, "keys": keys}


def remember(conn: sqlite3.Connection, keys: list[str], sku: str, day: date) -> None:
    """Learn 'their item = our sku' inside the approval's transaction. An existing key is left alone."""
    for key in keys:
        conn.execute("INSERT OR IGNORE INTO external_items VALUES (?, ?, ?)", (key, sku, day.isoformat()))


def already_imported(keys: list[str], db_path: Path | None = None) -> set[str]:
    """The keys already in an import draft that wasn't skipped (a skipped import may be imported again)."""
    if not keys:
        return set()
    conn = connect(db_path or config.DB_PATH)
    try:
        marks = ", ".join("?" for _ in keys)
        rows = conn.execute(f"""SELECT i.line_key FROM imported_lines i JOIN drafts d ON d.draft_id = i.draft_id
                                WHERE d.status != 'Skipped' AND i.line_key IN ({marks})""", keys).fetchall()
    finally:
        conn.close()
    return {r["line_key"] for r in rows}


def record_imported(keys: list[str], draft_id: str, as_of: date | None = None, db_path: Path | None = None) -> None:
    """Note every line key that went into a draft, so importing the same file again adds nothing."""
    conn = connect(db_path or config.DB_PATH)
    try:
        with conn:
            conn.executemany("INSERT OR REPLACE INTO imported_lines VALUES (?, ?, ?)",
                             [(k, draft_id, (as_of or config.AS_OF).isoformat()) for k in keys])
    finally:
        conn.close()
