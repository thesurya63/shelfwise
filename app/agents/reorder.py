"""Reorder agent (night run): finds what must be ordered and DRAFTS one order per supplier.

No AI here: every number comes from app/engine/orders.py. The agent's job is to gather,
group and word the facts; the owner approves or skips each draft in the morning (ground rule 3).

run() returns the shape every morning-brief agent returns:
    {"agent": "reorder", "lines": ["sentence for the brief", ...], "facts": {...}, "drafts": [draft, ...]}
"""

from collections import defaultdict
from datetime import date
from pathlib import Path

from app import config
from app.db.connection import connect
from app.engine import drafts, orders
from app.engine.reports import format_inr

AGENT = "reorder"
NAMES_PER_DRAFT = 3   # how many of the lowest-stock products to name for each supplier in the brief
URGENT_NAMES = 3      # how many out/low products with an order waiting to name in the brief


def _when(item: dict) -> str:
    """Words for when an order is due: 'due today', 'due 2026-12-03' or '3 days late'."""
    days = item["days_until_due"]
    if days < 0:
        return f"{-days} days late"
    return "due today" if days == 0 else f"due {item['expected_date']}"


def _on_order_lines(as_of: date | None, db_path: Path | None) -> tuple[list[str], dict]:
    """Brief lines for the two things an open order used to hide:
    products still out or low while their order is on the way, and late orders to chase.

    Only placed orders (Open/Overdue) count here: a Draft is not an order yet, and the
    brief already asks the owner to approve it.
    """
    short = [s for s in orders.short_while_on_order(as_of, db_path) if s["po_status"] != "Draft"]
    chases = orders.chase_list(as_of, db_path)
    lines = []
    if short:
        urgent = "; ".join(
            f"{s['product_name']} ({s['on_hand']} left, {s['po_id']} {_when(s)}"
            + (f", about {s['shortfall_units']} sales missed until then" if s["shortfall_units"] else "") + ")"
            for s in short[:URGENT_NAMES])
        lines.append(f"{len(short)} products are out or low but already have an order on the way. "
                     f"Most urgent: {urgent}.")
    for c in chases:
        lines.append(f"Chase late delivery: {c['message']}.")
    facts = {"short_while_on_order": len(short),
             "suppliers_to_chase": [c["supplier_name"] for c in chases]}
    return lines, facts


def _product_costs(db_path: Path | None) -> dict[str, float]:
    conn = connect(db_path or config.DB_PATH)
    try:
        return {r["sku_id"]: r["cost_price_inr"] for r in conn.execute("SELECT sku_id, cost_price_inr FROM products")}
    finally:
        conn.close()


def _supplier_names(db_path: Path | None) -> dict[str, str]:
    conn = connect(db_path or config.DB_PATH)
    try:
        return {r["supplier_id"]: r["supplier_name"] for r in conn.execute("SELECT * FROM suppliers")}
    finally:
        conn.close()


def _draft_for_supplier(supplier_id: str, items: list[dict], names: dict, costs: dict, unreliable: set,
                        as_of: date | None, db_path: Path | None) -> dict | None:
    """Draft every product of one supplier as Draft purchase orders, wrapped in one owner draft."""
    lines, skipped = [], []
    for item in sorted(items, key=lambda i: i["on_hand"]):           # emptiest shelf first
        try:
            po = orders.draft_purchase_order(item["sku_id"], AGENT, as_of, db_path)
        except ValueError as problem:                                  # e.g. nothing sells, so qty is 0
            skipped.append(str(problem))
            continue
        lines.append({"sku_id": po["sku_id"], "product_name": po["product_name"], "qty": po["suggested_qty"],
                      "po_id": po["po_id"], "on_hand": po["on_hand"], "sales_per_day": po["sales_per_day"],
                      "expected_date": po["expected_date"]})
    if not lines:
        return None
    total = round(sum(line["qty"] * costs[line["sku_id"]] for line in lines), 2)
    warnings = []
    if supplier_id in unreliable:
        warnings.append(f"{names[supplier_id]} often delivers late: consider ordering a little extra.")
    meta = {"supplier_id": supplier_id, "supplier_name": names[supplier_id], "total_cost_inr": total,
            "total_text": format_inr(total), "expected_date": lines[0]["expected_date"], "not_drafted": skipped}
    title = f"Order {len(lines)} products from {names[supplier_id]} ({format_inr(total)})"
    return drafts.create_draft("purchase_order", AGENT, title, lines, meta, warnings, as_of=as_of, db_path=db_path)


def run(as_of: date | None = None, db_path: Path | None = None) -> dict:
    """Draft today's orders and describe late suppliers. Running it twice drafts nothing new,
    because products with a pending (Draft/Open) order are left out by the engine.

    A pending order no longer silences the alarm: out/low products with an order on the way,
    and overdue orders to chase, get their own lines (worked out before tonight's drafts are made).
    """
    on_order_lines, on_order_facts = _on_order_lines(as_of, db_path)
    candidates = orders.reorder_candidates(as_of, db_path)
    names, costs = _supplier_names(db_path), _product_costs(db_path)
    lateness = orders.supplier_lateness(as_of, db_path)
    unreliable = {s["supplier_id"] for s in lateness if s["unreliable"]}

    by_supplier: dict[str, list[dict]] = defaultdict(list)
    for item in candidates:
        by_supplier[item["supplier_id"]].append(item)
    made = [d for d in (_draft_for_supplier(s, by_supplier[s], names, costs, unreliable, as_of, db_path)
                        for s in sorted(by_supplier)) if d]

    lines = []
    if made:
        total = round(sum(d["details"]["meta"]["total_cost_inr"] for d in made), 2)
        product_count = sum(len(d["details"]["lines"]) for d in made)
        lines.append(f"{product_count} products are at or below their reorder level with no order placed. "
                     f"I drafted {len(made)} orders, one per supplier, {format_inr(total)} at cost in all.")
        for d in made:
            lowest = ", ".join(f"{x['product_name']} ({x['on_hand']} left)"
                               for x in d["details"]["lines"][:NAMES_PER_DRAFT])
            lines.append(f"{d['draft_id']}: {d['title']}. Lowest: {lowest}.")
    else:
        lines.append("No new orders needed today.")
    lines.extend(on_order_lines)

    for s in lateness:
        if s["unreliable"]:
            lines.append(f"{s['supplier_name']} ({s['supplier_id']}) delivered late on {s['late']} of "
                         f"{s['delivered']} orders ({round(s['late_share'] * 100)}%) and has {s['overdue_now']} "
                         f"order(s) overdue now. Keep some extra stock of its products as a buffer.")

    facts = {"products_to_order": sum(len(d["details"]["lines"]) for d in made),
             "unreliable_suppliers": sorted(unreliable),
             "overdue_orders": len(orders.overdue_orders(as_of, db_path)),
             **on_order_facts}
    return {"agent": AGENT, "lines": lines, "facts": facts, "drafts": made}
