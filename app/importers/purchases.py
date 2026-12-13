"""Purchase register (from Tally, Marg, Busy, Vyapar, ...) -> ONE import draft for the owner to approve.

The shop already typed each delivery into its own software. Instead of typing it again, the owner
exports the purchase register and we turn every row into a draft line, in this order:
    new_supplier  a party we don't know yet          -> products.add_supplier on approval
    new_product   an item we can't match for sure     -> products.add_product  on approval
    receipt       the delivery itself                 -> movements.apply_receipt on approval
New suppliers and products are pre-filled from the file; the owner checks them on the card.
Nothing changes until Approve (ground rule 3). Importing the same file twice adds nothing.
"""

from collections import defaultdict
from datetime import date
from math import ceil
from pathlib import Path

from app import config
from app.db.connection import connect
from app.engine import catalog, drafts, products
from app.engine.reports import format_inr
from app.importers import columns, matching

# A cost this far from the product's usual cost is flagged: often a wrong unit (a bag priced as a kg).
COST_JUMP_SHARE = 0.25


def _count(n: int, word: str) -> str:
    """'1 invoice', '4 invoices'."""
    return f"{n} {word}" + ("" if n == 1 else "s")


def _invoice_entered(supplier_id: str, invoice_no: str, db_path: Path | None) -> bool:
    """True if this supplier's invoice is already in goods_received (typed in, or a bill photo)."""
    conn = connect(db_path or config.DB_PATH)
    try:
        row = conn.execute("SELECT 1 FROM goods_received WHERE supplier_id = ? AND lower(supplier_invoice_no) = "
                           "lower(?) LIMIT 1", (supplier_id, invoice_no)).fetchone()
    finally:
        conn.close()
    return row is not None


def _product_row(sku: str, db_path: Path | None) -> dict:
    conn = connect(db_path or config.DB_PATH)
    try:
        return dict(conn.execute("SELECT * FROM products WHERE sku_id = ?", (sku,)).fetchone())
    finally:
        conn.close()


def _unit_cost(line: dict) -> float | None:
    """Cost of one PRINTED unit: the rate, or amount / qty when the export has no rate column."""
    if line["rate"] and line["rate"] > 0:
        return line["rate"]
    if line["amount"] and line["amount"] > 0:
        return round(line["amount"] / line["qty"], 2)
    return None


def new_product_fields(line: dict, cost: float, supplier: dict, as_of: date) -> tuple[dict, list[str]]:
    """Pre-fill a new product from an export line. Returns (fields, notes for the owner).

    Decisions (the owner can change any of them after approval on the Products page):
      units      the unit printed in the file, sold the same way (1 bag stays 1 bag)
      prices     selling = MRP if the file has one; else cost + IMPORT_SUGGESTED_MARGIN, flagged
      reorder    order again at a quarter of this delivery; order this delivery's size
      perishable if its expiry is within IMPORT_PERISHABLE_DAYS of today
    """
    notes = []
    unit = line["unit"] or "pcs"
    if line["mrp"] and line["mrp"] > 0:
        mrp = selling = line["mrp"]
    else:
        selling = mrp = float(ceil(cost * (1 + config.IMPORT_SUGGESTED_MARGIN)))
        notes.append(f"No MRP in the file: selling price {format_inr(selling)} is a suggestion "
                     f"(cost + {config.IMPORT_SUGGESTED_MARGIN:.0%}). Check it")
    expiry = line["expiry"]
    days_left = (expiry - as_of).days if expiry else None
    shelf_qty = line["qty"] + line["free_qty"]
    fields = {"product_name": line["item_name"], "sale_unit": unit, "purchase_unit": unit, "units_per_purchase": 1,
              "cost_price_inr": cost, "selling_price_inr": selling, "mrp_inr": mrp,
              "supplier_id": supplier.get("supplier_id"), "reorder_level": max(1, shelf_qty // 4),
              "reorder_qty": shelf_qty, "shelf_life_days": days_left if days_left and days_left > 0 else None,
              "is_perishable": int(days_left is not None and days_left <= config.IMPORT_PERISHABLE_DAYS)}
    return fields, notes


def build_draft(table: dict, mapping: dict, actor: str = "importer", as_of: date | None = None,
                db_path: Path | None = None) -> dict:
    """Turn a read purchase register into one Pending import draft (or explain why there's nothing new).

    Returns {"draft": draft or None, "summary": {...}, "warnings": [...]}.
    """
    today = as_of or config.AS_OF
    clean = columns.standard_lines(table, mapping)
    warnings = [f"Row {s['row']} left out: {s['reason']}" for s in clean["skipped"]]
    invoices: dict[tuple, list[dict]] = defaultdict(list)
    for line in clean["lines"]:
        invoices[(line["party"], line["doc_no"])].append(line)

    lines, keys = [], []
    new_suppliers: dict[str, str] = {}          # party name -> ref of its new_supplier line
    new_products: dict[str, str] = {}           # item key  -> ref of its new_product line
    counts = {"invoices": 0, "already_imported": 0, "already_entered": 0, "new_suppliers": 0,
              "new_products": 0, "deliveries": 0}

    for (party, invoice_no), rows in invoices.items():
        gstin = next((r["party_gstin"] for r in rows if r["party_gstin"]), None)
        supplier = catalog.find_supplier(party, gstin, db_path) if party else None
        if supplier and invoice_no and _invoice_entered(supplier["supplier_id"], invoice_no, db_path):
            counts["already_entered"] += 1
            warnings.append(f"{party} invoice {invoice_no} is already in your deliveries: left out")
            continue
        row_keys = [f"purchase|{columns.plain(party)}|{invoice_no.lower()}|{columns.plain(r['item_name'])}"
                    for r in rows]
        done_before = matching.already_imported(row_keys, db_path)
        fresh = [(r, k) for r, k in zip(rows, row_keys) if k not in done_before]
        if not fresh:
            counts["already_imported"] += 1
            continue
        counts["invoices"] += 1

        if supplier is None:
            if party not in new_suppliers:
                ref = f"S{len(new_suppliers) + 1}"
                new_suppliers[party] = ref
                lines.append({"type": "new_supplier", "ref": ref, "sku_id": None, "qty": 1,
                              "product_name": f"New supplier: {party}",
                              "supplier": {"supplier_name": party, "gstin": gstin}})
                counts["new_suppliers"] += 1
            supplier = {"ref": new_suppliers[party], "supplier_name": party}

        for row, key in fresh:
            receipt = _receipt_line(row, invoice_no, supplier, new_products, lines, counts, warnings, today, db_path)
            if receipt:
                lines.append({**receipt, "line_key": key})
                keys.append(key)

    summary = {**counts, "rows": len(clean["lines"]), "skipped_rows": len(clean["skipped"])}
    if not lines:
        if counts["already_imported"] and not counts["invoices"]:
            warnings.append("Everything in this file was imported before: nothing new")
        return {"draft": None, "summary": summary, "warnings": warnings}
    title = (f"Import {_count(counts['deliveries'], 'delivery line')} from {_count(counts['invoices'], 'invoice')}"
             + (f", {_count(counts['new_products'], 'new product')}" if counts["new_products"] else "")
             + (f", {_count(counts['new_suppliers'], 'new supplier')}" if counts["new_suppliers"] else ""))
    draft = drafts.create_draft("import", actor, title, lines,
                                meta={"import": "purchases", "file": table.get("file")}, warnings=warnings,
                                as_of=today, db_path=db_path)
    matching.record_imported(keys, draft["draft_id"], today, db_path)
    return {"draft": draft, "summary": summary, "warnings": warnings}


def _receipt_line(row: dict, invoice_no: str, supplier: dict, new_products: dict, lines: list, counts: dict,
                  warnings: list, today: date, db_path: Path | None) -> dict | None:
    """One delivery row -> a receipt line (adding a new_product line first if the item is new)."""
    name = row["item_name"]
    cost = _unit_cost(row)
    if cost is None:
        warnings.append(f"{name}: no rate or amount in the file, left out")
        return None
    printed = f"{row['qty']} {row['unit'] or ''} @ {format_inr(cost)}".replace("  ", " ")
    if row["free_qty"]:
        printed += f" + {row['free_qty']} free"
    base = {"type": "receipt", "invoice_no": invoice_no, "printed": printed,
            "expiry_date": row["expiry"].isoformat() if row["expiry"] else None,
            "supplier_id": supplier.get("supplier_id"), "supplier_ref": supplier.get("ref"),
            "item_keys": matching.item_keys(row)}
    total_cost = cost * row["qty"]                       # free goods lower the cost of each unit

    match = matching.match_item(row, supplier.get("supplier_id"), db_path)
    if match["sku_id"]:
        sku = match["sku_id"]
        product = _product_row(sku, db_path)
        try:
            shelf = products.to_sale_units(sku, row["qty"] + row["free_qty"], row["unit"] or product["purchase_unit"],
                                           db_path)
        except ValueError as problem:
            warnings.append(f"{name}: {problem}. Left out: fix the units on the Products page, then import again")
            return None
        unit_cost = round(total_cost / shelf, 2)
        if abs(unit_cost - product["cost_price_inr"]) > COST_JUMP_SHARE * product["cost_price_inr"]:
            warnings.append(f"{product['product_name']}: cost {format_inr(unit_cost)} per {product['sale_unit']} "
                            f"vs usual {format_inr(product['cost_price_inr'])}. Is the unit right?")
        counts["deliveries"] += 1
        return {**base, "sku_id": sku, "product_name": product["product_name"], "qty": shelf,
                "unit_cost_inr": unit_cost, "sale_unit": product["sale_unit"]}

    item_key = match["keys"][-1]
    if item_key not in new_products:
        fields, notes = new_product_fields(row, round(total_cost / (row["qty"] + row["free_qty"]), 2), supplier, today)
        problems, more = products.check_product({**fields, "supplier_id": fields["supplier_id"] or "new"})
        if problems:
            warnings.append(f"{name}: can't be added as a new product ({'; '.join(problems)}). Left out")
            return None
        ref = f"P{len(new_products) + 1}"
        new_products[item_key] = ref
        hint = f" Maybe it is {match['hint']}? If so, skip this and match it on the Products page." if match["hint"] else ""
        lines.append({"type": "new_product", "ref": ref, "sku_id": None, "qty": 1,
                      "product_name": f"New product: {name}", "product": fields,
                      "supplier_ref": supplier.get("ref"), "notes": notes + more,
                      "hint": hint.strip() or None})
        counts["new_products"] += 1
    shelf = row["qty"] + row["free_qty"]
    counts["deliveries"] += 1
    return {**base, "sku_id": None, "product_ref": new_products[item_key], "product_name": name, "qty": shelf,
            "unit_cost_inr": round(total_cost / shelf, 2), "sale_unit": row["unit"] or "pcs"}
