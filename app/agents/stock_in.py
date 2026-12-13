"""Stock-In agent: reads a photo of a supplier's bill and DRAFTS the delivery (a receipt).

    bill photo
      -> AI copies what is printed: supplier, invoice no., lines (name, qty, unit, rate, amount, expiry)  (read_bill)
      -> code checks it:  which supplier? which product is each line? does qty x rate = amount?
                          do the lines add up to the grand total? was this bill entered before?  (make_draft)
      -> code converts units: a bill counts in what the supplier sells (2 bags at ₹1,100), the shelf
                          counts in what the customer buys (50 kg at ₹44.00)                (_to_sale_units)
      -> owner approves:  movements.apply_receipt adds each line to stock as a new batch

The AI only reads; all matching and maths are code (ground rule 1). A bill that was already
entered is BLOCKED: approving it would count the same delivery twice.
"""

import base64
import json
from datetime import date
from pathlib import Path
from typing import Callable

from app import config
from app.db.connection import connect
from app.engine import catalog, drafts, orders, products
from app.engine.catalog import words
from app.engine.reports import format_inr
from app.llm import chat

AGENT = "stock_in"
PROMPT_PATH: Path = config.PROJECT_ROOT / "app" / "prompts" / "stock_in.txt"
IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}

RECORD_BILL_TOOL = {
    "type": "function",
    "function": {
        "name": "record_bill",
        "description": "Record everything printed on the supplier bill.",
        "parameters": {
            "type": "object",
            "properties": {
                "supplier_name": {"type": "string"},
                "invoice_no": {"type": "string"},
                "bill_date": {"type": "string", "description": "YYYY-MM-DD"},
                "lines": {"type": "array", "items": {
                    "type": "object",
                    "properties": {"printed_name": {"type": "string"}, "qty": {"type": "integer"},
                                   "unit": {"type": "string", "description": "unit printed for the qty, e.g. BAG, KG, "
                                            "CTN, PCS; empty if none is printed"},
                                   "rate_inr": {"type": "number"}, "amount_inr": {"type": "number"},
                                   "expiry_date": {"type": "string", "description": "YYYY-MM-DD or empty"}},
                    "required": ["printed_name", "qty", "rate_inr"]}},
                "grand_total_inr": {"type": "number"},
            },
            "required": ["supplier_name", "lines"],
        },
    },
}


def read_bill(image: bytes, mime: str = "image/png", chat_fn: Callable = chat) -> dict:
    """Ask the AI to copy the bill. Returns what it read plus "usage"."""
    picture = f"data:{mime};base64,{base64.b64encode(image).decode()}"
    messages = [
        {"role": "system", "content": PROMPT_PATH.read_text(encoding="utf-8")},
        {"role": "user", "content": [{"type": "text", "text": "Read this supplier bill."},
                                     {"type": "image_url", "image_url": {"url": picture}}]},
    ]
    response = chat_fn(messages, [RECORD_BILL_TOOL], "record_bill")
    if not response["tool_calls"]:
        raise ValueError("The bill could not be read. Please send a clearer photo.")
    bill = json.loads(response["tool_calls"][0]["arguments"] or "{}")
    return {**bill, "usage": response["usage"]}


def _already_entered(invoice_no: str | None, supplier_id: str, db_path: Path | None) -> dict | None:
    """The earlier delivery with the same supplier and invoice number, if there is one."""
    if not invoice_no:
        return None
    conn = connect(db_path or config.DB_PATH)
    try:
        row = conn.execute("SELECT grn_id, date_received FROM goods_received WHERE supplier_id = ? "
                           "AND supplier_invoice_no = ? LIMIT 1", (supplier_id, invoice_no)).fetchone()
    finally:
        conn.close()
    return dict(row) if row else None


def _iso_or_none(text: str | None) -> str | None:
    try:
        return date.fromisoformat(text).isoformat() if text else None
    except ValueError:
        return None


def _to_sale_units(sku: str, qty: int, rate: float, printed_unit: str | None,
                   db_path: Path | None) -> tuple[int, float]:
    """Turn a bill line (qty and rate in the bill's unit) into shelf units: (qty, cost per sale unit).

    No printed unit -> the supplier's purchase unit (a supplier bills what it sells).
    2 bags at ₹1,100.00 of a '1 bag = 25 kg' product -> (50, 44.0). Raises for a unit the product
    doesn't use, so the line is left out instead of guessed.
    """
    if printed_unit and printed_unit.strip():
        shelf_qty = products.to_sale_units(sku, qty, printed_unit, db_path)
    else:
        conn = connect(db_path or config.DB_PATH)
        try:
            buy_unit = conn.execute("SELECT purchase_unit FROM products WHERE sku_id = ?", (sku,)).fetchone()[0]
        finally:
            conn.close()
        shelf_qty = products.to_sale_units(sku, qty, buy_unit, db_path)
    per_unit = shelf_qty // qty                    # sale units in one bill unit (1 if not converted)
    return shelf_qty, round(rate / per_unit, 2)


def make_draft(bill: dict, db_path: Path | None = None) -> dict:
    """Check what was read and save a receipt draft. Returns {"draft", "reply", "lines"}."""
    supplier = catalog.find_supplier(bill.get("supplier_name", ""), db_path=db_path)
    if supplier is None:
        return {"draft": None, "lines": [],
                "reply": f"I don't know the supplier '{bill.get('supplier_name')}'. Add it first, then resend."}
    sid = supplier["supplier_id"]
    warnings, lines, unmatched = [], [], []

    for n, printed in enumerate(bill.get("lines") or [], start=1):
        qty, rate = printed.get("qty"), printed.get("rate_inr")
        if not isinstance(qty, int) or qty <= 0 or rate is None:
            warnings.append(f"Line {n} ({printed.get('printed_name')}): quantity or rate unreadable, left out.")
            continue
        match = catalog.best_match(printed["printed_name"], qty, sid, rate, db_path)
        if match["sku_id"] is None:
            unmatched.append(printed["printed_name"])
            continue
        amount = printed.get("amount_inr")
        if amount is not None and abs(qty * rate - amount) > config.BILL_AMOUNT_TOLERANCE_INR:
            warnings.append(f"Line {n}: {qty} x {format_inr(rate)} is {format_inr(qty * rate)}, but the bill says "
                            f"{format_inr(amount)}. Check this line with the supplier.")
        expiry, bill_day = _iso_or_none(printed.get("expiry_date")), _iso_or_none(bill.get("bill_date"))
        if expiry and bill_day and expiry <= bill_day:     # goods can't expire before they were billed
            warnings.append(f"Line {n} ({printed['printed_name']}): expiry {expiry} is not after the bill date "
                            f"{bill_day}. Check the date on the bill.")
        try:
            shelf_qty, unit_cost = _to_sale_units(match["sku_id"], qty, rate, printed.get("unit"), db_path)
        except ValueError as problem:
            warnings.append(f"Line {n} ({printed['printed_name']}): {problem}. Left out.")
            continue
        pending = [o for o in orders.open_orders(match["sku_id"], db_path) if o["supplier_id"] == sid]
        lines.append({"sku_id": match["sku_id"], "product_name": match["product_name"], "qty": shelf_qty,
                      "unit_cost_inr": unit_cost, "printed_name": printed["printed_name"], "sure": match["sure"],
                      "printed_qty": qty, "printed_unit": printed.get("unit") or None, "printed_rate_inr": rate,
                      "expiry_date": expiry,
                      "po_id": pending[0]["po_id"] if pending else None})

    if unmatched:
        warnings.append(f"Couldn't match: {', '.join(unmatched)}. Those lines are left out.")
    line_sum = round(sum(line["printed_qty"] * line["printed_rate_inr"] for line in lines), 2)   # as on paper
    total = bill.get("grand_total_inr")
    if total is not None and not unmatched and abs(line_sum - total) > config.BILL_AMOUNT_TOLERANCE_INR:
        warnings.append(f"Lines add up to {format_inr(line_sum)}, but the grand total says {format_inr(total)}.")
    if not lines:
        reply = "I couldn't add any line on this bill to your products."
        return {"draft": None, "lines": [], "reply": reply + "".join(f"\n⚠ {w}" for w in warnings)}

    earlier = _already_entered(bill.get("invoice_no"), sid, db_path)
    blocked = (f"invoice {bill.get('invoice_no')} was already entered as {earlier['grn_id']} on "
               f"{earlier['date_received']}; approving it would count the delivery twice") if earlier else None
    meta = {"supplier_id": sid, "supplier_name": supplier["supplier_name"], "invoice_no": bill.get("invoice_no"),
            "bill_date": _iso_or_none(bill.get("bill_date")), "lines_total_text": format_inr(line_sum),
            "grand_total_text": format_inr(total) if total is not None else None}
    title = f"Receive {len(lines)} lines from {supplier['supplier_name']} ({format_inr(line_sum)})"
    draft = drafts.create_draft("receipt", AGENT, title, lines, meta, warnings, blocked, db_path=db_path)

    reply = f"Bill from {supplier['supplier_name']}, invoice {bill.get('invoice_no')}: {len(lines)} lines, " \
            f"{format_inr(line_sum)}. Saved as {draft['draft_id']}."
    reply += f"\n⛔ Can't add it: {blocked}." if blocked else " Approve it to add the stock."
    if warnings:
        reply += "\n" + "\n".join(f"⚠ {w}" for w in warnings)
    return {"draft": draft, "lines": lines, "reply": reply}


def image_type(filename: str) -> str:
    """The picture type from a file name, e.g. 'bill.png' -> 'image/png'. Refuses other files."""
    suffix = Path(filename).suffix.lower()
    if suffix not in IMAGE_TYPES:
        raise ValueError(f"Please send a photo (PNG, JPG or WEBP), not {suffix or 'this file'}")
    return IMAGE_TYPES[suffix]
