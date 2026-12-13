"""Which column of an export means what, and turning its rows into clean standard lines.

Three ways to know a column, tried in this order:
    1. the shop's saved PROFILE for this exact file layout (confirmed by the owner before)
    2. KNOWN NAMES: the names Tally, Marg, Busy, Vyapar, GoFrugal, myBillBook ... use ("Qty", "Quantity", ...)
    3. an AI HINT for what is still missing: it sees only the column names and 3 sample rows, and
       its guess is shown to the owner to confirm. It never reads numbers into the shop.
After the mapping is known, standard_lines() is plain code: same file in, same lines out.
"""

from datetime import date
from pathlib import Path
from typing import Callable
import hashlib
import json
import re

from app import config
from app.db.connection import connect
from app.importers.read_file import split_qty, to_date, to_expiry, to_number, to_unit

# Our standard fields and the names billing programs give them (lower case, punctuation removed).
# Order matters twice: a field earlier in this list gets first pick of a column, and within a field
# the earlier name wins (Tally's "Supplier Invoice No." is preferred over its own "Voucher No.").
KNOWN_NAMES: dict[str, list[str]] = {
    "date":        ["date", "bill date", "invoice date", "inv date", "vch date", "voucher date", "txn date",
                    "transaction date", "doc date"],
    "doc_no":      ["supplier invoice no", "supplier inv no", "supplier bill no", "invoice no", "inv no",
                    "invoice number", "bill no", "bill number", "vch bill no", "vch no", "voucher no",
                    "voucher number", "ref no", "doc no", "receipt no"],
    "party":       ["party name", "party", "supplier name", "supplier", "vendor name", "vendor", "particulars",
                    "ledger name", "ledger", "customer name", "customer", "account name"],
    "party_gstin": ["gstin uin", "gstin", "gst no", "gst number", "party gstin", "gstin no"],
    "item_name":   ["item name", "stock item", "item", "product name", "product", "item description",
                    "description", "particulars", "name of item", "item details"],
    "item_code":   ["item code", "product code", "code", "sku", "barcode", "item id", "hsn code item"],
    "qty":         ["qty", "quantity", "billed qty", "billed quantity", "actual qty", "closing quantity",
                    "closing qty", "closing balance", "closing stock", "stock qty", "balance qty", "nos"],
    "free_qty":    ["free", "free qty", "scheme qty", "free quantity", "sch qty"],
    "unit":        ["unit", "uom", "units", "unit name"],
    "rate":        ["rate", "price", "price unit", "purchase rate", "purc rate", "pur rate", "cost",
                    "unit price", "sale rate", "sales rate", "selling price", "basic rate"],
    "amount":      ["amount", "value", "net amount", "line total", "total", "net value", "item total"],
    "mrp":         ["mrp", "m r p", "max retail price"],
    "gst_rate":    ["tax", "gst", "gst rate", "tax rate", "igst", "gst percent"],
    "batch":       ["batch", "batch no", "batch number", "lot no"],
    "expiry":      ["expiry", "expiry date", "exp", "exp date", "best before", "expiry dt", "exp dt"],
    "payment":     ["payment type", "payment mode", "mode of payment", "pay mode", "payment"],
}

# Which fields each kind of export can use, and which it must have.
FIELDS = {
    "purchases": ["date", "doc_no", "party", "party_gstin", "item_name", "item_code", "qty", "free_qty", "unit",
                  "rate", "amount", "mrp", "gst_rate", "batch", "expiry"],
    "sales":     ["date", "doc_no", "item_name", "item_code", "qty", "unit", "rate", "amount", "payment"],
    "stock":     ["item_name", "item_code", "qty", "unit"],
}
REQUIRED = {
    "purchases": ["doc_no", "party", "item_name", "qty"],
    "sales":     ["doc_no", "item_name", "qty"],
    "stock":     ["item_name", "qty"],
}


def plain(name: str) -> str:
    """'Vch/Bill No' -> 'vch bill no', 'Qty.' -> 'qty', 'Price/Unit' -> 'price unit', 'Tax %' -> 'tax'."""
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", str(name).lower())).strip()


def fingerprint(kind: str, headers: list[str]) -> str:
    """A short ID for a file layout: the same columns (any order) give the same ID."""
    text = kind + "|" + "|".join(sorted(plain(h) for h in headers))
    return hashlib.sha1(text.encode()).hexdigest()[:16]


# ------------------------------------------------------------ finding the columns

def detect(kind: str, headers: list[str]) -> dict:
    """Map our fields to the export's columns using the known names.

    Returns {"mapping": {field: column}, "missing": [required fields not found], "unused": [columns]}.
    """
    if kind not in FIELDS:
        raise ValueError(f"Unknown export kind {kind!r}: use purchases, sales or stock")
    by_plain = {plain(h): h for h in headers}
    mapping, taken = {}, set()
    for field in FIELDS[kind]:
        for name in KNOWN_NAMES[field]:
            column = by_plain.get(name)
            if column and column not in taken:
                mapping[field] = column
                taken.add(column)
                break
    return _summary(kind, headers, mapping)


def _summary(kind: str, headers: list[str], mapping: dict) -> dict:
    missing = [f for f in REQUIRED[kind] if f not in mapping]
    if kind == "purchases" and "rate" not in mapping and "amount" not in mapping:
        missing.append("rate")                                   # a delivery needs a cost
    return {"mapping": mapping, "missing": missing, "unused": [h for h in headers if h not in mapping.values()]}


def check_mapping(kind: str, headers: list[str], mapping: dict) -> dict:
    """Check a mapping the owner confirmed (or edited): every column must exist and be used once."""
    unknown_fields = set(mapping) - set(FIELDS[kind])
    if unknown_fields:
        raise ValueError(f"Unknown field(s) for {kind}: {', '.join(sorted(unknown_fields))}")
    clean = {f: c for f, c in mapping.items() if c}
    for f, c in clean.items():
        if c not in headers:
            raise ValueError(f"{f}: there is no column called {c!r} in this file")
    if len(set(clean.values())) != len(clean):
        raise ValueError("Each column can only mean one thing")
    return _summary(kind, headers, clean)


def suggest_with_ai(kind: str, headers: list[str], sample_rows: list[dict], mapping: dict,
                    chat_fn: Callable) -> dict:
    """Ask the AI which leftover column fits each missing field. Returns ONLY valid suggestions:
    {field: column}, each column real and not already used. The owner confirms them on screen."""
    todo = [f for f in FIELDS[kind] if f not in mapping]
    free = [h for h in headers if h not in mapping.values()]
    if not todo or not free:
        return {}
    tool = {"type": "function", "function": {
        "name": "map_columns",
        "description": "Say which column of the export holds each field. Use \"\" if no column fits.",
        "parameters": {"type": "object", "properties": {
            f: {"type": "string", "enum": free + [""], "description": KNOWN_NAMES[f][0]} for f in todo}}}}
    examples = [{h: r.get(h, "") for h in free} for r in sample_rows[:3]]
    messages = [{"role": "system", "content": "You map the columns of an Indian shop's billing-software export "
                 f"({kind} register) to standard fields. Only choose a column when its name or values clearly fit."},
                {"role": "user", "content": json.dumps({"columns": free, "sample_rows": examples}, ensure_ascii=False)}]
    response = chat_fn(messages, [tool], "map_columns")
    if not response["tool_calls"]:
        return {}
    guess = json.loads(response["tool_calls"][0]["arguments"] or "{}")
    result, used = {}, set(mapping.values())
    for field, column in guess.items():
        if field in todo and column in free and column not in used:
            result[field] = column
            used.add(column)
    return result


# ------------------------------------------------------------ saved profiles

def load_profile(kind: str, headers: list[str], db_path: Path | None = None) -> dict | None:
    """The mapping the owner confirmed earlier for this exact layout, or None."""
    conn = connect(db_path or config.DB_PATH)
    try:
        row = conn.execute("SELECT mapping FROM import_profiles WHERE fingerprint = ?",
                           (fingerprint(kind, headers),)).fetchone()
    finally:
        conn.close()
    return json.loads(row["mapping"]) if row else None


def save_profile(kind: str, headers: list[str], mapping: dict, actor: str = "owner",
                 as_of: date | None = None, db_path: Path | None = None) -> str:
    """Remember a confirmed mapping for this layout (replacing an older one). Returns the fingerprint."""
    check = check_mapping(kind, headers, mapping)
    if check["missing"]:
        raise ValueError("Can't save: still missing " + ", ".join(check["missing"]))
    fp = fingerprint(kind, headers)
    conn = connect(db_path or config.DB_PATH)
    try:
        with conn:
            conn.execute("INSERT OR REPLACE INTO import_profiles VALUES (?, ?, ?, ?, ?)",
                         (fp, kind, json.dumps(check["mapping"]), actor, (as_of or config.AS_OF).isoformat()))
    finally:
        conn.close()
    return fp


def find_mapping(kind: str, headers: list[str], db_path: Path | None = None) -> dict:
    """The best mapping without AI: the saved profile if there is one, else the known names."""
    saved = load_profile(kind, headers, db_path)
    if saved:
        return {**check_mapping(kind, headers, saved), "source": "saved profile"}
    return {**detect(kind, headers), "source": "known names"}


# ------------------------------------------------------------ clean standard lines

def standard_lines(table: dict, mapping: dict) -> dict:
    """Turn the export's rows into clean lines using the mapping. Plain code, no AI.

    Returns {"lines": [...], "skipped": [{"row": n, "reason": ...}]}. Row numbers count data rows from 1.
    A quantity must be a whole number: the shelf is counted in whole units (sell 500 g as 0.5 kg isn't
    supported yet), so a fraction is skipped with a clear reason instead of being rounded.
    """
    lines, skipped = [], []
    get = lambda row, f: row.get(mapping[f], "") if f in mapping else ""   # noqa: E731
    for n, row in enumerate(table["rows"], start=1):
        name = get(row, "item_name").strip()
        qty, unit_in_qty = split_qty(get(row, "qty"))
        if not name:
            skipped.append({"row": n, "reason": "no item name"})
            continue
        if qty is None or qty <= 0:
            skipped.append({"row": n, "reason": f"{name}: quantity {get(row, 'qty')!r} is not above 0"})
            continue
        if qty != int(qty):
            skipped.append({"row": n, "reason": f"{name}: quantity {qty:g} is not a whole number"})
            continue
        free, _ = split_qty(get(row, "free_qty"))
        lines.append({
            "row": n,
            "date": to_date(get(row, "date")),
            "doc_no": get(row, "doc_no").strip(),
            "party": get(row, "party").strip(),
            "party_gstin": get(row, "party_gstin").strip().upper() or None,
            "item_name": name,
            "item_code": get(row, "item_code").strip() or None,
            "qty": int(qty),
            "free_qty": int(free) if free and free == int(free) and free > 0 else 0,
            "unit": to_unit(get(row, "unit")) or unit_in_qty,
            "rate": to_number(get(row, "rate")),
            "amount": to_number(get(row, "amount")),
            "mrp": to_number(get(row, "mrp")),
            "batch": get(row, "batch").strip() or None,
            "expiry": to_expiry(get(row, "expiry")),
            "payment": get(row, "payment").strip() or None,
        })
    return {"lines": lines, "skipped": skipped}
