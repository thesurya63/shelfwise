"""Data Checker agent (night run): problems in the shop's records that the owner should fix.

No AI here, and no drafts: these need the owner to look (recount a shelf, fix a price,
delete a duplicate line), so the agent only flags them. Checks come from app/engine/checks.py.
"""

from collections import defaultdict
from datetime import date
from pathlib import Path

from app.engine import checks
from app.engine.reports import format_inr

AGENT = "data_checker"


def run(as_of: date | None = None, db_path: Path | None = None) -> dict:
    """Shelf-count gaps worth a recount, sales above MRP, and duplicate bill lines."""
    lines = []

    gaps = [g for g in checks.count_variances(as_of=as_of, db_path=db_path) if g["recheck"]]
    for g in gaps:
        direction = "short" if g["variance_qty"] < 0 else "extra"
        lines.append(f"Shelf count on {g['count_date']}: {g['product_name']} ({g['sku_id']}) counted "
                     f"{g['counted_qty']}, system says {g['system_qty']} ({abs(g['variance_qty'])} {direction}). "
                     f"Please recount: it could be theft or wastage that wasn't recorded.")

    above = checks.price_above_mrp(as_of=as_of, db_path=db_path)
    by_sku: dict[str, list[dict]] = defaultdict(list)
    for line in above:
        by_sku[line["sku_id"]].append(line)
    for sku, sold in by_sku.items():
        over = max(s["over_mrp_inr"] for s in sold)
        lines.append(f"{sold[0]['product_name']} ({sku}) was sold above its MRP on {len(sold)} bill lines in the "
                     f"last week (up to {format_inr(over)} over). Selling above MRP is illegal: fix the price.")

    dups = checks.duplicate_bill_lines(db_path)
    for d in dups:
        lines.append(f"Bill {d['bill_id']} ({d['date']}) has the same line saved {d['copies']} times, adding "
                     f"{format_inr(d['extra_value_inr'])} of sales that didn't happen. Remove the copy.")

    if not lines:
        lines.append("No problems found in the records.")
    facts = {"recount_skus": [g["sku_id"] for g in gaps], "above_mrp_skus": sorted(by_sku),
             "above_mrp_lines": len(above), "duplicate_bills": [d["bill_id"] for d in dups]}
    return {"agent": AGENT, "lines": lines, "facts": facts, "drafts": []}
