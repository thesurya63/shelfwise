"""Sales register from the shop's own billing software -> ONE import draft of bills.

A shop that bills on its own computer already has every sale. The owner exports the day's
sales register; each of their bills becomes one `bill` line. On approval each bill runs through
movements.apply_bill (all of its items, or none), at the price it was really sold at.
Items we don't stock are listed as warnings, never guessed. Importing the same bills twice adds nothing.
"""

from collections import defaultdict
from datetime import date
from pathlib import Path

from app import config
from app.engine import drafts, products, stock
from app.engine.movements import PAYMENT_MODES
from app.engine.reports import format_inr
from app.importers import columns, matching

# How billing programs write the payment, mapped to ours (Cash, UPI, Card, Credit).
PAYMENT_WORDS = {
    "UPI": ("upi", "gpay", "google pay", "phonepe", "phone pe", "paytm", "bhim", "qr"),
    "Card": ("card", "debit", "pos", "swipe"),
    "Credit": ("credit", "khata", "udhaar", "udhar", "due", "on account"),
    "Cash": ("cash",),
}


def payment_mode(text: str | None) -> tuple[str, bool]:
    """Their payment words -> (our mode, sure?). 'PhonePe' -> ('UPI', True). Blank -> ('Cash', False)."""
    t = (text or "").strip().lower()
    for mode in ("Card", "UPI", "Cash", "Credit"):     # 'credit card' is a card, so cards are checked first
        if any(word in t for word in PAYMENT_WORDS[mode]):
            return mode, True
    return "Cash", False


def build_draft(table: dict, mapping: dict, actor: str = "importer", as_of: date | None = None,
                db_path: Path | None = None) -> dict:
    """Turn a read sales register into one Pending import draft. Returns {"draft", "summary", "warnings"}."""
    today = as_of or config.AS_OF
    clean = columns.standard_lines(table, mapping)
    warnings = [f"Row {s['row']} left out: {s['reason']}" for s in clean["skipped"]]
    bills: dict[tuple, list[dict]] = defaultdict(list)
    for line in clean["lines"]:
        bills[(line["doc_no"], line["date"])].append(line)

    lines, keys, unknown = [], [], set()
    counts = {"bills": 0, "already_imported": 0, "items": 0, "unknown_items": 0}
    for (bill_no, day), rows in bills.items():
        key = f"sale|{bill_no.lower()}|{day.isoformat() if day else ''}"
        if not bill_no:
            warnings.append(f"{len(rows)} rows have no bill number: left out")
            continue
        if matching.already_imported([key], db_path):
            counts["already_imported"] += 1
            continue
        items = []
        for row in rows:
            item = _bill_item(row, bill_no, warnings, db_path)
            if item is None:
                unknown.add(row["item_name"])
                counts["unknown_items"] += 1
            elif item:
                items.append(item)
        if not items:
            warnings.append(f"Bill {bill_no}: none of its items could be matched, left out")
            continue
        mode, sure = payment_mode(rows[0]["payment"])
        if rows[0]["payment"] and not sure:
            warnings.append(f"Bill {bill_no}: payment {rows[0]['payment']!r} not understood, saved as Cash")
        total = round(sum(i["qty"] * i["unit_price_inr"] for i in items), 2)
        counts["bills"] += 1
        counts["items"] += len(items)
        lines.append({"type": "bill", "bill_no": bill_no, "payment_mode": mode, "items": items, "sku_id": None,
                      "qty": sum(i["qty"] for i in items), "line_key": key,
                      "product_name": f"Bill {bill_no}: {len(items)} item{'s' if len(items) > 1 else ''}, "
                                      f"{format_inr(total)} {mode}"})
        keys.append(key)

    for name in sorted(unknown):
        warnings.append(f"'{name}' isn't one of your products: left out of its bill. Add it on the Products page")
    summary = {**counts, "rows": len(clean["lines"]), "skipped_rows": len(clean["skipped"])}
    if not lines:
        if counts["already_imported"]:
            warnings.append("Every bill in this file was imported before: nothing new")
        return {"draft": None, "summary": summary, "warnings": warnings}
    title = f"Import {counts['bills']} bill{'s' if counts['bills'] != 1 else ''} from your billing software"
    draft = drafts.create_draft("import", actor, title, lines, meta={"import": "sales", "file": table.get("file")},
                                warnings=warnings, as_of=today, db_path=db_path)
    matching.record_imported(keys, draft["draft_id"], today, db_path)
    return {"draft": draft, "summary": summary, "warnings": warnings}


def _bill_item(row: dict, bill_no: str, warnings: list, db_path: Path | None) -> dict | None | bool:
    """One sold row -> a bill item. None = an item we don't stock; False = known but unusable (warned)."""
    match = matching.match_item(row, None, db_path)
    if not match["sku_id"]:
        return None
    sku = match["sku_id"]
    product = stock._product(sku, db_path)
    try:
        qty = products.to_sale_units(sku, row["qty"], row["unit"] or product["sale_unit"], db_path)
    except ValueError as problem:
        warnings.append(f"Bill {bill_no}: {problem}. Left out")
        return False
    if row["rate"] and row["rate"] > 0:
        price = round(row["rate"] * row["qty"] / qty, 2)
    elif row["amount"] and row["amount"] > 0:
        price = round(row["amount"] / qty, 2)
    else:
        price = product["selling_price_inr"]                     # no price in the file: shelf price
    on_shelf = stock.stock_on(sku, None, db_path)
    if qty > on_shelf:
        warnings.append(f"Bill {bill_no}: {product['product_name']} sold {qty} but we show only {on_shelf} "
                        f"on the shelf. This bill will be refused unless the delivery is entered first")
    return {"sku_id": sku, "qty": qty, "unit_price_inr": price, "product_name": product["product_name"],
            "item_keys": match["keys"]}


assert set(PAYMENT_WORDS) == set(PAYMENT_MODES)      # every mode we map to must be one the engine accepts
