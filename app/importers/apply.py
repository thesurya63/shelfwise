"""Run an APPROVED import draft through the engine, line by line, in order.

An import draft can hold four kinds of line (see purchases.py and sales.py):
    new_supplier -> products.add_supplier      new_product -> products.add_product
    receipt      -> movements.apply_receipt    bill        -> movements.apply_bill
New suppliers and products don't have IDs until they are added, so later lines point at them
by a REF ("S1", "P2"). As each one is added, its real ID is remembered and the refs are filled in.
If the owner leaves a new product out (qty 0), its deliveries are refused with a clear reason,
not saved against the wrong product. Each line is its own transaction, like every other draft.
"""

from datetime import date
from pathlib import Path

from app import config
from app.db.connection import connect
from app.engine import movements, products
from app.importers import matching


def _learn(keys: list[str], sku: str, day: date, db_path: Path | None) -> None:
    """Remember 'their item = our product' so the next import matches it exactly."""
    conn = connect(db_path or config.DB_PATH)
    try:
        with conn:
            matching.remember(conn, keys, sku, day)
    finally:
        conn.close()


def _run(line: dict, refs: dict, actor: str, day: date, db_path: Path | None) -> dict:
    """Do one line. Raises ValueError (with a reason for the owner) if it can't be done."""
    kind = line["type"]
    if kind == "new_supplier":
        saved = products.add_supplier(line["supplier"], actor, day, db_path)
        refs[line["ref"]] = saved["supplier_id"]
        return {"type": kind, "supplier_id": saved["supplier_id"], "supplier_name": saved["supplier_name"]}

    if kind == "new_product":
        fields = dict(line["product"])
        if not fields.get("supplier_id"):
            fields["supplier_id"] = refs.get(line.get("supplier_ref"))
            if not fields["supplier_id"]:
                raise ValueError("its new supplier wasn't added")
        saved = products.add_product(fields, actor, day, db_path)
        refs[line["ref"]] = saved["sku_id"]
        return {"type": kind, "sku_id": saved["sku_id"], "product_name": fields["product_name"]}

    if kind == "receipt":
        sku = line.get("sku_id") or refs.get(line.get("product_ref"))
        supplier = line.get("supplier_id") or refs.get(line.get("supplier_ref"))
        if not sku:
            raise ValueError("its new product wasn't added")
        if not supplier:
            raise ValueError("its new supplier wasn't added")
        expiry = date.fromisoformat(line["expiry_date"]) if line.get("expiry_date") else None
        done = movements.apply_receipt(sku, line["qty"], line["unit_cost_inr"], supplier, actor, expiry,
                                       None, line.get("invoice_no"), day, db_path)
        _learn(line.get("item_keys", []), sku, day, db_path)
        return {"type": kind, **done}

    if kind == "bill":
        done = movements.apply_bill(line["items"], actor, line["payment_mode"], day, db_path)
        for item in line["items"]:
            _learn(item.get("item_keys", []), item["sku_id"], day, db_path)
        return {"type": kind, "their_bill_no": line["bill_no"], "bill_id": done["bill_id"],
                "total_inr": done["total_inr"]}

    raise ValueError(f"unknown import line type {kind!r}")


def run_import(lines: list[dict], changes: dict[int, int], actor: str, as_of: date | None,
               db_path: Path | None) -> tuple[list, list, list]:
    """Run every line of an approved import draft. Returns (done, left_out, refused).

    changes: {line number: qty}. 0 leaves a line out. For a delivery, another number is the
    quantity the owner counted; for a new supplier, new product or bill, any number above 0 keeps it.
    """
    day = as_of or config.AS_OF
    refs: dict[str, str] = {}
    done, left_out, refused = [], [], []
    for number, line in enumerate(lines):
        qty = changes.get(number, line["qty"])
        if qty == 0:
            left_out.append(line["product_name"])
            continue
        if line["type"] == "receipt":
            line = {**line, "qty": qty}
        try:
            done.append(_run(line, refs, actor, day, db_path))
        except ValueError as problem:
            refused.append({"sku_id": line.get("sku_id"), "product_name": line["product_name"],
                            "reason": str(problem)})
    return done, left_out, refused
