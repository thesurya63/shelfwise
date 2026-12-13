"""Closing-stock report from the shop's software vs. our stock: a list of differences, nothing more.

Two systems counting the same shelf can drift apart (a delivery entered in one only, a sale
missed). This report shows where. It NEVER changes stock: our stock only moves through sales,
deliveries, wastage and counts the owner approves (ground rules 2 and 3).
"""

from datetime import date
from pathlib import Path

from app import config
from app.engine import products, stock
from app.importers import columns, matching


def compare(table: dict, mapping: dict, as_of: date | None = None, db_path: Path | None = None) -> dict:
    """Their closing quantities vs ours for the same products.

    Returns {"differences": [{sku_id, product_name, theirs, ours, gap}], "same": n,
             "unknown": [their item names we don't stock], "skipped": [...]}; biggest gaps first.
    """
    today = as_of or config.AS_OF
    clean = columns.standard_lines(table, mapping)
    differences, unknown, same = [], [], 0
    for line in clean["lines"]:
        match = matching.match_item(line, None, db_path)
        if not match["sku_id"]:
            unknown.append(line["item_name"])
            continue
        sku = match["sku_id"]
        product = stock._product(sku, db_path)
        try:
            theirs = products.to_sale_units(sku, line["qty"], line["unit"] or product["sale_unit"], db_path)
        except ValueError as problem:
            clean["skipped"].append({"row": line["row"], "reason": str(problem)})
            continue
        ours = stock.stock_on(sku, today, db_path)
        if theirs == ours:
            same += 1
        else:
            differences.append({"sku_id": sku, "product_name": product["product_name"],
                                "sale_unit": product["sale_unit"], "theirs": theirs, "ours": ours,
                                "gap": theirs - ours})
    differences.sort(key=lambda d: (-abs(d["gap"]), d["sku_id"]))
    return {"differences": differences, "same": same, "unknown": unknown, "skipped": clean["skipped"]}
