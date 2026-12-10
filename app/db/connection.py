"""Open the shop database. Every file that reads or writes shop.db gets its connection here."""

from pathlib import Path
import sqlite3

from app.config import DB_PATH


def connect(db_path: Path = DB_PATH) -> sqlite3.Connection:
    """Open the SQLite database at db_path and return the connection.

    Two settings are switched on for every connection:
    - foreign keys: SQLite leaves them OFF by default, so without this line a sale
      for a product that doesn't exist would be accepted silently.
    - Row factory: lets code read a column by name (row["sku_id"]) instead of by
      position (row[0]), which is easier to read and harder to get wrong.
    """
    db_path.parent.mkdir(parents=True, exist_ok=True)  # make app/db/ if it's missing
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.row_factory = sqlite3.Row
    return conn
