"""Find products by the words the owner uses ("Sun Lite oil", "mixed fruit jam") instead of codes.

Read-only. Simple word matching on product name and brand: each word of the question that
appears in a product's name or brand scores one point. Best matches come first.
Phase 4 will add Hindi / Tamil / Telugu words (doodh = milk, etc.).
"""

from pathlib import Path
import re

from app import config
from app.db.connection import connect

# Words too common to help tell products apart.
IGNORE_WORDS = {"the", "a", "of", "and", "how", "much", "many", "is", "left", "pcs", "pack", "kg"}


def _words(text: str) -> set[str]:
    """Split text into lowercase words, dropping very common ones."""
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in IGNORE_WORDS}


def find_products(text: str, limit: int = 5, db_path: Path | None = None) -> list[dict]:
    """Products whose name or brand share the most words with `text`, best first.

    A product code like 'KS041' is matched directly. Returns [] if nothing matches.
    """
    conn = connect(db_path or config.DB_PATH)
    try:
        products = conn.execute("SELECT sku_id, product_name, brand, unit FROM products").fetchall()
    finally:
        conn.close()

    code = text.strip().upper()
    exact = [dict(p) for p in products if p["sku_id"] == code]
    if exact:
        return [{**exact[0], "match_score": 1.0}]

    wanted = _words(text)
    if not wanted:
        return []
    scored = []
    for p in products:
        have = _words(f"{p['product_name']} {p['brand'] or ''}")
        hits = len(wanted & have)
        if hits:
            scored.append({**dict(p), "match_score": round(hits / len(wanted), 2)})
    scored.sort(key=lambda p: (-p["match_score"], p["sku_id"]))
    return scored[:limit]
