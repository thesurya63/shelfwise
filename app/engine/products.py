"""Products and suppliers: add or edit a product with its units and prices; add suppliers, save phones.

Item 2 of the owner's list. Nothing is saved unless it passes every check below, and every
change is written to event_log with who made it and what it was before (ground rule 2).

Units: stock is ALWAYS counted in the product's sale unit. A delivery counted in purchase
units is multiplied by units_per_purchase (1 bag of atta = 25 kg) -- see to_sale_units().
"""

from datetime import date
from pathlib import Path
import re
import sqlite3

from app import config
from app.db.connection import connect
from app.engine.movements import log_event, next_id

# Every new product must say all of these. Optional ones (brand, category, ...) may be left out.
REQUIRED = ("product_name", "sale_unit", "purchase_unit", "units_per_purchase", "cost_price_inr",
            "selling_price_inr", "mrp_inr", "supplier_id", "reorder_level", "reorder_qty", "is_perishable")
OPTIONAL = ("brand", "category", "sub_category", "shelf_life_days")
EDITABLE = REQUIRED + OPTIONAL
PRICES = ("cost_price_inr", "selling_price_inr", "mrp_inr")
WHOLE_NUMBERS = ("units_per_purchase", "reorder_level", "reorder_qty", "shelf_life_days")


def _today(as_of: date | None) -> date:
    return as_of or config.AS_OF


# ------------------------------------------------------------ checks (no database needed)

def check_product(p: dict) -> tuple[list[str], list[str]]:
    """Check one product's fields. Returns (problems, warnings).

    problems -> the product must NOT be saved (missing price, selling above MRP, bad unit...)
    warnings -> it may be saved, but the owner should know (e.g. selling below cost = a loss)
    """
    problems, warnings = [], []
    missing = [f for f in REQUIRED if p.get(f) in (None, "")]
    if missing:
        problems.append("Missing: " + ", ".join(missing))

    for f in PRICES:
        v = p.get(f)
        if v not in (None, "") and (not isinstance(v, (int, float)) or isinstance(v, bool) or v <= 0):
            problems.append(f"{f} must be a price above ₹0, got {v!r}")
    for f in WHOLE_NUMBERS:
        v = p.get(f)
        if v not in (None, "") and (not isinstance(v, int) or isinstance(v, bool) or v < 0):
            problems.append(f"{f} must be a whole number, got {v!r}")
    if isinstance(p.get("units_per_purchase"), int) and p["units_per_purchase"] < 1:
        problems.append("units_per_purchase must be at least 1 (1 bag holds at least 1 sale unit)")

    sale, buy = str(p.get("sale_unit") or "").strip(), str(p.get("purchase_unit") or "").strip()
    if sale and buy and sale.lower() == buy.lower() and p.get("units_per_purchase") not in (None, "", 1):
        problems.append(f"Bought and sold in the same unit ({sale}), so units_per_purchase must be 1")

    sell, mrp, cost = p.get("selling_price_inr"), p.get("mrp_inr"), p.get("cost_price_inr")
    if all(isinstance(x, (int, float)) and x > 0 for x in (sell, mrp)) and sell > mrp:
        problems.append(f"Selling price ₹{sell} is above the MRP ₹{mrp}: selling above MRP is illegal")
    if all(isinstance(x, (int, float)) and x > 0 for x in (sell, cost)) and sell < cost:
        warnings.append(f"Selling price ₹{sell} is below the cost ₹{cost}: every sale loses money")
    return problems, warnings


def clean_phone(phone: str) -> str:
    """Turn an Indian mobile number into one form: +91 and 10 digits. Raises if it isn't one.

    '98480 22338', '+91-9848022338' and '09848022338' all become '+919848022338'.
    """
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    elif len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    if len(digits) != 10 or digits[0] not in "6789":
        raise ValueError(f"Not an Indian mobile number: {phone!r} (10 digits starting 6-9)")
    return "+91" + digits


# ------------------------------------------------------------ saving (checked and logged)

def _fail_if_problems(problems: list[str]) -> None:
    if problems:
        raise ValueError("Not saved. " + " | ".join(problems))


def _check_supplier(conn: sqlite3.Connection, supplier_id: str) -> None:
    if conn.execute("SELECT 1 FROM suppliers WHERE supplier_id = ?", (supplier_id,)).fetchone() is None:
        raise ValueError(f"Not saved. Unknown supplier: {supplier_id}")


def add_product(data: dict, actor: str = "owner", as_of: date | None = None,
                db_path: Path | None = None) -> dict:
    """Add a new product after every check passes. Returns {sku_id, product, warnings}.

    The product gets the next code (KS143, KS144, ...). Unknown fields are refused, not ignored,
    so a typo like 'sellng_price_inr' can't silently drop a price.
    """
    unknown = set(data) - set(EDITABLE)
    _fail_if_problems([f"Unknown field(s): {', '.join(sorted(unknown))}"] if unknown else [])
    product = {f: data.get(f) for f in EDITABLE}
    product["is_perishable"] = int(bool(product["is_perishable"])) if product["is_perishable"] is not None else None
    problems, warnings = check_product(product)
    _fail_if_problems(problems)

    conn = connect(db_path or config.DB_PATH)
    try:
        with conn:   # the product and its log row are saved together, or not at all
            _check_supplier(conn, product["supplier_id"])
            same = conn.execute("SELECT sku_id FROM products WHERE lower(product_name) = lower(?) AND "
                                "coalesce(lower(brand), '') = coalesce(lower(?), '')",
                                (product["product_name"], product["brand"])).fetchone()
            if same:
                raise ValueError(f"Not saved. {product['product_name']} already exists as {same['sku_id']}")
            sku = next_id(conn, "products", "sku_id", "KS", 3)
            columns = ["sku_id", *EDITABLE]
            conn.execute(f"INSERT INTO products ({', '.join(columns)}) VALUES ({', '.join('?' for _ in columns)})",
                         [sku, *(product[c] for c in EDITABLE)])
            log_event(conn, "product_added", sku, None, actor, {**product, "warnings": warnings}, _today(as_of))
    finally:
        conn.close()
    return {"sku_id": sku, "product": product, "warnings": warnings}


def update_product(sku: str, changes: dict, actor: str = "owner", as_of: date | None = None,
                   db_path: Path | None = None) -> dict:
    """Change some fields of a product. The whole product, after the change, must pass every check.

    The log keeps each changed field's old and new value, so any edit can be traced or reversed.
    Returns {sku_id, changed: {field: [old, new]}, warnings}.
    """
    unknown = set(changes) - set(EDITABLE)
    _fail_if_problems([f"Unknown or locked field(s): {', '.join(sorted(unknown))}"] if unknown else [])
    conn = connect(db_path or config.DB_PATH)
    try:
        with conn:
            row = conn.execute("SELECT * FROM products WHERE sku_id = ?", (sku,)).fetchone()
            if row is None:
                raise ValueError(f"Unknown product: {sku}")
            before = dict(row)
            after = {**before, **changes}
            if "is_perishable" in changes:
                after["is_perishable"] = int(bool(changes["is_perishable"]))
            problems, warnings = check_product(after)
            _fail_if_problems(problems)
            if "supplier_id" in changes:
                _check_supplier(conn, after["supplier_id"])
            changed = {f: [before[f], after[f]] for f in changes if before[f] != after[f]}
            if changed:
                conn.execute(f"UPDATE products SET {', '.join(f'{f} = ?' for f in changed)} WHERE sku_id = ?",
                             [after[f] for f in changed] + [sku])
                log_event(conn, "product_updated", sku, None, actor,
                          {"changed": changed, "warnings": warnings}, _today(as_of))
    finally:
        conn.close()
    return {"sku_id": sku, "changed": changed, "warnings": warnings}


GSTIN_PATTERN = re.compile(r"\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]")   # e.g. 36AAACS1234K1Z2


def clean_gstin(gstin: str | None) -> str | None:
    """A GST number in capitals, or None if blank. Raises if it isn't 15 characters of the GST pattern."""
    g = (gstin or "").strip().upper()
    if not g:
        return None
    if not GSTIN_PATTERN.fullmatch(g):
        raise ValueError(f"Not a GST number: {gstin!r} (15 characters, like 36AAACS1234K1Z2)")
    return g


def add_supplier(data: dict, actor: str = "owner", as_of: date | None = None,
                 db_path: Path | None = None) -> dict:
    """Add a supplier (name required; GST number and phone optional but checked). Returns the saved row.

    Refused if a supplier with the same name or the same GST number already exists.
    Delivery time defaults to config.NEW_SUPPLIER_LEAD_DAYS until the owner says otherwise.
    """
    allowed = {"supplier_name", "gstin", "phone", "lead_time_days", "supplies", "delivery_days", "payment_terms"}
    unknown = set(data) - allowed
    _fail_if_problems([f"Unknown field(s): {', '.join(sorted(unknown))}"] if unknown else [])
    name = (data.get("supplier_name") or "").strip()
    _fail_if_problems([] if name else ["Missing: supplier_name"])
    lead = data.get("lead_time_days", config.NEW_SUPPLIER_LEAD_DAYS)
    if not isinstance(lead, int) or isinstance(lead, bool) or lead < 0:
        raise ValueError(f"Not saved. lead_time_days must be a whole number of days, got {lead!r}")
    row = {"supplier_name": name, "gstin": clean_gstin(data.get("gstin")),
           "phone": clean_phone(data["phone"]) if data.get("phone") else None, "lead_time_days": lead,
           "supplies": data.get("supplies"), "delivery_days": data.get("delivery_days"),
           "payment_terms": data.get("payment_terms")}
    conn = connect(db_path or config.DB_PATH)
    try:
        with conn:
            same = conn.execute("SELECT supplier_id FROM suppliers WHERE lower(supplier_name) = lower(?) "
                                "OR (gstin IS NOT NULL AND gstin = ?)", (name, row["gstin"])).fetchone()
            if same:
                raise ValueError(f"Not saved. {name} already exists as {same['supplier_id']}")
            sid = next_id(conn, "suppliers", "supplier_id", "SUP", 2)
            cols = ["supplier_id", *row]
            conn.execute(f"INSERT INTO suppliers ({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)})",
                         [sid, *row.values()])
            log_event(conn, "supplier_added", None, None, actor, {"supplier_id": sid, **row}, _today(as_of))
    finally:
        conn.close()
    return {"supplier_id": sid, **row}


def set_supplier_phone(supplier_id: str, phone: str, actor: str = "owner", as_of: date | None = None,
                       db_path: Path | None = None) -> dict:
    """Save a supplier's mobile number (cleaned to +91XXXXXXXXXX) so late orders can be chased."""
    number = clean_phone(phone)
    conn = connect(db_path or config.DB_PATH)
    try:
        with conn:
            row = conn.execute("SELECT supplier_name, phone FROM suppliers WHERE supplier_id = ?",
                               (supplier_id,)).fetchone()
            if row is None:
                raise ValueError(f"Unknown supplier: {supplier_id}")
            conn.execute("UPDATE suppliers SET phone = ? WHERE supplier_id = ?", (number, supplier_id))
            log_event(conn, "supplier_phone_set", None, None, actor,
                      {"supplier_id": supplier_id, "old": row["phone"], "new": number}, _today(as_of))
    finally:
        conn.close()
    return {"supplier_id": supplier_id, "supplier_name": row["supplier_name"], "phone": number}


# ------------------------------------------------------------ lists for the Products page

def list_products(db_path: Path | None = None) -> list[dict]:
    """Every product with its units, prices, supplier and reorder settings, by code."""
    conn = connect(db_path or config.DB_PATH)
    try:
        rows = conn.execute("SELECT p.*, s.supplier_name FROM products p JOIN suppliers s USING (supplier_id) "
                            "ORDER BY p.sku_id").fetchall()
    finally:
        conn.close()
    return [dict(r) for r in rows]


def list_suppliers(db_path: Path | None = None) -> list[dict]:
    """Every supplier with phone, GST number and how many of our products they bring."""
    conn = connect(db_path or config.DB_PATH)
    try:
        rows = conn.execute("""SELECT s.*, COUNT(p.sku_id) AS products FROM suppliers s
                               LEFT JOIN products p USING (supplier_id) GROUP BY s.supplier_id
                               ORDER BY s.supplier_id""").fetchall()
    finally:
        conn.close()
    return [dict(r) for r in rows]


# ------------------------------------------------------------ unit conversion

def to_sale_units(sku: str, qty: int, unit: str, db_path: Path | None = None) -> int:
    """How many sale units `qty` of `unit` is. 2 bags of 25 kg atta -> 50 (kg).

    `unit` must be the product's sale unit or its purchase unit; anything else is refused,
    because guessing a conversion would put wrong stock on the shelf.
    """
    if not isinstance(qty, int) or isinstance(qty, bool) or qty <= 0:
        raise ValueError(f"Quantity must be a whole number above 0, got {qty!r}")
    conn = connect(db_path or config.DB_PATH)
    try:
        p = conn.execute("SELECT sale_unit, purchase_unit, units_per_purchase FROM products WHERE sku_id = ?",
                         (sku,)).fetchone()
    finally:
        conn.close()
    if p is None:
        raise ValueError(f"Unknown product: {sku}")
    u = unit.strip().lower()
    if u == p["sale_unit"].lower():
        return qty
    if u == p["purchase_unit"].lower():
        return qty * p["units_per_purchase"]
    raise ValueError(f"{sku} is sold in {p['sale_unit']} and bought in {p['purchase_unit']}, not {unit!r}")
