"""The approval gate: agents make DRAFTS here; only the owner's Approve turns a draft into a real change.

Ground rule 3: nothing is ordered, sold, received or thrown away until the owner approves.
    agent  --create_draft-->  Pending  --approve_draft-->  Approved  (engine functions run now)
                                       --skip_draft----->  Skipped   (nothing happens)

A draft has one or more LINES, each one product:
    purchase_order: {sku_id, product_name, qty, po_id}           -> orders.approve_purchase_order
    sale:           {sku_id, product_name, qty}                  -> movements.apply_sale
    wastage:        {sku_id, product_name, qty, reason, batch_id} -> movements.apply_wastage
    receipt:        {sku_id, product_name, qty, unit_cost_inr,   -> movements.apply_receipt
                     expiry_date, po_id}
    import:         lines of several types from the shop's own  -> app/importers/apply.py
                     software (new supplier, new product, delivery, bill)
The owner may change a line's quantity before approving (0 = leave that line out).
A draft with a `blocked` reason (e.g. a bill that was already entered) can only be skipped.
"""

from datetime import date
from pathlib import Path
import json

from app import config
from app.db.connection import connect
from app.engine import movements, orders
from app.engine.movements import log_event, next_id

KINDS = ("purchase_order", "sale", "wastage", "receipt", "import")


def _today(as_of: date | None) -> date:
    return as_of or config.AS_OF


def _as_dict(row) -> dict:
    """A drafts row with its JSON columns turned back into Python data."""
    d = dict(row)
    d["details"] = json.loads(d["details"])
    d["result"] = json.loads(d["result"]) if d["result"] else None
    return d


# ------------------------------------------------------------ making and reading drafts

def create_draft(kind: str, agent: str, title: str, lines: list[dict], meta: dict | None = None,
                 warnings: list[str] | None = None, blocked: str | None = None,
                 as_of: date | None = None, db_path: Path | None = None) -> dict:
    """Save a new Pending draft and log it. Nothing in the shop changes yet."""
    if kind not in KINDS:
        raise ValueError(f"Unknown draft kind: {kind}")
    if not lines:
        raise ValueError("A draft needs at least one line")
    today = _today(as_of)
    details = {"lines": lines, "meta": meta or {}, "warnings": warnings or [], "blocked": blocked}
    conn = connect(db_path or config.DB_PATH)
    try:
        with conn:
            draft_id = next_id(conn, "drafts", "draft_id", "D", 4)
            conn.execute("INSERT INTO drafts (draft_id, shop_date, kind, agent, title, details, status) "
                         "VALUES (?, ?, ?, ?, ?, ?, 'Pending')",
                         (draft_id, today.isoformat(), kind, agent, title, json.dumps(details)))
            log_event(conn, "draft_created", None, None, agent,
                      {"draft_id": draft_id, "kind": kind, "title": title, "lines": len(lines)}, today)
    finally:
        conn.close()
    return get_draft(draft_id, db_path)


def get_draft(draft_id: str, db_path: Path | None = None) -> dict:
    """One draft by its ID, or a clear error if it doesn't exist."""
    conn = connect(db_path or config.DB_PATH)
    try:
        row = conn.execute("SELECT * FROM drafts WHERE draft_id = ?", (draft_id,)).fetchone()
    finally:
        conn.close()
    if row is None:
        raise ValueError(f"No draft called {draft_id}")
    return _as_dict(row)


def list_drafts(status: str | None = "Pending", db_path: Path | None = None) -> list[dict]:
    """Drafts with this status (None = all), oldest first."""
    sql, params = "SELECT * FROM drafts", ()
    if status:
        sql, params = sql + " WHERE status = ?", (status,)
    conn = connect(db_path or config.DB_PATH)
    try:
        rows = conn.execute(sql + " ORDER BY draft_id", params).fetchall()
    finally:
        conn.close()
    return [_as_dict(r) for r in rows]


# ------------------------------------------------------------ the owner decides

def _pending(draft_id: str, db_path: Path | None) -> dict:
    draft = get_draft(draft_id, db_path)
    if draft["status"] != "Pending":
        raise ValueError(f"{draft_id} was already {draft['status'].lower()}")
    return draft


def _run_line(kind: str, line: dict, meta: dict, actor: str, as_of: date | None, db_path: Path | None) -> dict:
    """Do one approved line through the engine (the only code allowed to change stock or orders)."""
    sku, qty = line["sku_id"], line["qty"]
    if kind == "purchase_order":
        return orders.approve_purchase_order(line["po_id"], actor, qty, as_of, db_path)
    if kind == "sale":
        return movements.apply_sale(sku, qty, actor, as_of=as_of, db_path=db_path)
    if kind == "wastage":
        return movements.apply_wastage(sku, qty, line.get("reason") or "damaged", actor, line.get("batch_id"),
                                       as_of, db_path)
    expiry = date.fromisoformat(line["expiry_date"]) if line.get("expiry_date") else None
    return movements.apply_receipt(sku, qty, line["unit_cost_inr"], meta["supplier_id"], actor, expiry,
                                   line.get("po_id"), meta.get("invoice_no"), as_of, db_path)


def _finish(draft_id: str, status: str, actor: str, result: dict, as_of: date | None, db_path: Path | None) -> None:
    """Mark the draft Approved / Skipped, store what happened, and log the decision."""
    conn = connect(db_path or config.DB_PATH)
    try:
        with conn:
            conn.execute("UPDATE drafts SET status = ?, decided_by = ?, result = ? WHERE draft_id = ?",
                         (status, actor, json.dumps(result), draft_id))
            log_event(conn, f"draft_{status.lower()}", None, None, actor, {"draft_id": draft_id, **result},
                      _today(as_of))
    finally:
        conn.close()


def approve_draft(draft_id: str, actor: str = "owner", changes: dict[int, int] | None = None,
                  as_of: date | None = None, db_path: Path | None = None) -> dict:
    """The owner says yes. Each line runs through the engine; a line the engine refuses
    (e.g. selling more than the shelf holds) is reported and the other lines still go ahead.

    changes: {line_number: new_qty}, line numbers counted from 0. A qty of 0 leaves the line out.
    Returns {"draft_id", "status", "done": [...], "left_out": [...], "refused": [...]}.
    """
    draft = _pending(draft_id, db_path)
    if draft["details"]["blocked"]:
        raise ValueError(f"{draft_id} can't be approved: {draft['details']['blocked']}")
    changes = {int(k): v for k, v in (changes or {}).items()}
    for number, qty in changes.items():
        if not isinstance(qty, int) or qty < 0:
            raise ValueError(f"Quantity must be a whole number, 0 or more, got {qty!r}")
        if not 0 <= number < len(draft["details"]["lines"]):
            raise ValueError(f"{draft_id} has no line {number}")

    if draft["kind"] == "import":
        from app.importers.apply import run_import      # imported here: importers build on drafts
        done, left_out, refused = run_import(draft["details"]["lines"], changes, actor, as_of, db_path)
        result = {"done": done, "left_out": left_out, "refused": refused}
        _finish(draft_id, "Approved", actor, result, as_of, db_path)
        return {"draft_id": draft_id, "status": "Approved", **result}

    done, left_out, refused = [], [], []
    for number, line in enumerate(draft["details"]["lines"]):
        line = {**line, "qty": changes.get(number, line["qty"])}
        if line["qty"] == 0:
            left_out.append(line["sku_id"])
            if draft["kind"] == "purchase_order":        # a removed order line is cancelled, not left as Draft
                orders.skip_purchase_order(line["po_id"], actor, as_of, db_path)
            continue
        try:
            done.append(_run_line(draft["kind"], line, draft["details"]["meta"], actor, as_of, db_path))
        except ValueError as problem:
            refused.append({"sku_id": line["sku_id"], "product_name": line.get("product_name"),
                            "reason": str(problem)})

    result = {"done": done, "left_out": left_out, "refused": refused}
    _finish(draft_id, "Approved", actor, result, as_of, db_path)
    return {"draft_id": draft_id, "status": "Approved", **result}


def skip_draft(draft_id: str, actor: str = "owner", as_of: date | None = None,
               db_path: Path | None = None) -> dict:
    """The owner says no. Nothing changes in the shop; draft orders are cancelled."""
    draft = _pending(draft_id, db_path)
    if draft["kind"] == "purchase_order":
        for line in draft["details"]["lines"]:
            orders.skip_purchase_order(line["po_id"], actor, as_of, db_path)
    _finish(draft_id, "Skipped", actor, {}, as_of, db_path)
    return {"draft_id": draft_id, "status": "Skipped"}
