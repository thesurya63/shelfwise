"""Find products by the words the owner uses ("Sun Lite oil", "mixed fruit jam") instead of codes.

Read-only. Simple word matching on product name and brand: each word of the question that
appears in a product's name or brand scores one point. Best matches come first.
Phase 4 will add Hindi / Tamil / Telugu words (doodh = milk, etc.).
"""

from pathlib import Path
import re

from app import config
from app.db.connection import connect
from app.engine.stock import sales_velocity, stock_on

# Words too common to help tell products apart.
IGNORE_WORDS = {"the", "a", "of", "and", "how", "much", "many", "is", "left", "pcs", "pack", "kg"}


def words(text: str) -> set[str]:
    """Split text into lowercase words, dropping very common ones."""
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in IGNORE_WORDS}


def find_products(text: str, limit: int = 5, db_path: Path | None = None) -> list[dict]:
    """Products whose name or brand share the most words with `text`, best first.

    A product code like 'KS041' is matched directly. Returns [] if nothing matches.
    """
    conn = connect(db_path or config.DB_PATH)
    try:
        products = conn.execute("SELECT sku_id, product_name, brand, sale_unit FROM products").fetchall()
    finally:
        conn.close()

    code = text.strip().upper()
    exact = [dict(p) for p in products if p["sku_id"] == code]
    if exact:
        return [{**exact[0], "match_score": 1.0}]

    wanted = words(text)
    if not wanted:
        return []
    scored = []
    for p in products:
        have = words(f"{p['product_name']} {p['brand'] or ''}")
        hits = len(wanted & have)
        if hits:
            scored.append({**dict(p), "match_score": round(hits / len(wanted), 2)})
    scored.sort(key=lambda p: (-p["match_score"], p["sku_id"]))
    return scored[:limit]


def best_match(text: str, qty: int = 1, supplier_id: str | None = None, unit_cost: float | None = None,
               db_path: Path | None = None) -> dict:
    """Pick ONE product for words like 'bread' or 'BRITANNIA DAILY FRESH DAHI', and say how sure we are.

    Used by the agents that turn messages and bills into drafts. Rules, in order:
      1. Only products from `supplier_id` if given (a bill only lists that supplier's goods).
      2. Accept a product only if all words matched, or at least half matched including its brand
         ('vim bar' -> Vim). Otherwise it's unmatched ('Maggi noodles': we don't stock Maggi).
      3. If several are equally good: the brand-matched one; then (bills) the one whose cost price
         is nearest the bill's rate; then one with at least `qty` in stock; then the best seller.
    Returns {"sku_id", "product_name", "sure": bool, "alternatives": [...]} or {"sku_id": None, ...}.
    """
    conn = connect(db_path or config.DB_PATH)
    try:
        sql = "SELECT sku_id, product_name, brand, cost_price_inr FROM products"
        products = conn.execute(sql + (" WHERE supplier_id = ?" if supplier_id else ""),
                                (supplier_id,) if supplier_id else ()).fetchall()
    finally:
        conn.close()

    wanted = words(text)
    candidates = []
    for p in products:
        hits = wanted & words(f"{p['product_name']} {p['brand'] or ''}")
        brand_hit = bool(hits & words(p["brand"] or ""))
        score = len(hits) / len(wanted) if wanted else 0
        if score == 1 or (score >= 0.5 and brand_hit):
            candidates.append({**dict(p), "score": score, "brand_hit": brand_hit})
    if not candidates:
        return {"text": text, "sku_id": None, "product_name": None, "sure": False, "alternatives": []}

    def preference(c: dict) -> tuple:
        price_gap = abs(c["cost_price_inr"] - unit_cost) if unit_cost is not None else 0
        in_stock = stock_on(c["sku_id"], db_path=db_path) >= qty
        return (-c["score"], not c["brand_hit"], price_gap, not in_stock,
                -sales_velocity(c["sku_id"], db_path=db_path), c["sku_id"])

    candidates.sort(key=preference)
    best = candidates[0]
    # "Sure" = nothing else came close on words and brand (a price or stock tie-break is still a guess,
    # except on a bill, where the printed rate is strong evidence).
    rivals = [c for c in candidates[1:] if (c["score"], c["brand_hit"]) == (best["score"], best["brand_hit"])]
    sure = not rivals or (unit_cost is not None and abs(best["cost_price_inr"] - unit_cost) < 0.01)
    return {"text": text, "sku_id": best["sku_id"], "product_name": best["product_name"], "sure": sure,
            "alternatives": [{"sku_id": c["sku_id"], "product_name": c["product_name"]} for c in rivals[:4]]}


def find_supplier(name: str, gstin: str | None = None, db_path: Path | None = None) -> dict | None:
    """The supplier a printed or exported name means, or None.

    A GST number is exact, so it wins. Otherwise the supplier whose name shares the most words
    with `name` (at least half of the supplier's own words) is picked.
    """
    conn = connect(db_path or config.DB_PATH)
    try:
        suppliers = [dict(r) for r in conn.execute("SELECT supplier_id, supplier_name, gstin FROM suppliers")]
    finally:
        conn.close()
    if gstin:
        exact = [s for s in suppliers if s["gstin"] and s["gstin"].upper() == gstin.strip().upper()]
        if exact:
            return exact[0]
    printed = words(name or "")
    best, best_share = None, 0.0
    for s in suppliers:
        theirs = words(s["supplier_name"])
        share = len(printed & theirs) / len(theirs) if theirs else 0
        if share > best_share:
            best, best_share = s, share
    return best if best_share >= 0.5 else None
