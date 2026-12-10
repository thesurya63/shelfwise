"""The menu of engine functions the AI may call ("tools"), and the code that runs them.

Each tool has:
  - a schema: name, one-line description and inputs, in the JSON format the model understands
  - a Python function that calls the engine and returns plain data (numbers already worked out,
    money already written as ₹ text), so the model only reads results out — it never does maths.

Phase 2 tools only READ. Nothing here sells, receives, wastes or orders anything.
"""

from datetime import date, timedelta
from pathlib import Path
import json

from app import config
from app.db.connection import connect
from app.engine import catalog, checks, orders, reports, stock


def _tool(name: str, description: str, properties: dict | None = None, required: list | None = None) -> dict:
    """Build one tool schema in the shape OpenRouter / OpenAI expect."""
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {"type": "object", "properties": properties or {}, "required": required or []},
        },
    }


SKU = {"sku": {"type": "string", "description": "Product code like KS041. Use find_product first if unsure."}}

TOOLS: list[dict] = [
    _tool("find_product", "Find product codes from the owner's words, e.g. 'Sun Lite oil'. Best matches first.",
          {"query": {"type": "string", "description": "Product name or brand words, or a code"}}, ["query"]),
    _tool("product_status", "Stock on the shelf now, latest shelf count, sales speed, days of cover, "
          "reorder point and any open order for one product.", SKU, ["sku"]),
    _tool("reorder_advice", "Should this product be ordered now? Says no for dead stock or if an order is "
          "already pending, else gives the suggested quantity.", SKU, ["sku"]),
    _tool("sales_summary", "Total sales money, number of bills and units for one day.",
          {"day": {"type": "string", "description": "'today', 'yesterday' or YYYY-MM-DD"}}, ["day"]),
    _tool("top_sellers", "Products that sold the most units in the last N days.",
          {"days": {"type": "integer", "description": "How many days back, default 7"},
           "count": {"type": "integer", "description": "How many products, default 3"}}),
    _tool("expiring_soon", "Batches that expire within N days (N=3 means today, tomorrow and the day after), "
          "with total batches and units already counted.",
          {"within_days": {"type": "integer", "description": "Default 3"}}),
    _tool("overdue_orders", "Supplier orders that should have arrived by now but haven't."),
    _tool("wastage_for_month", "Value of stock thrown away in one month, at cost price, split by reason.",
          {"month": {"type": "string", "description": "Month as YYYY-MM, e.g. 2026-11"}}, ["month"]),
    _tool("reorder_list", "All products that need ordering now (low stock, no pending order, not dead stock)."),
    _tool("data_problems", "Problems in the shop's records: shelf-count gaps, sales above MRP, duplicate bill "
          "lines, dead stock."),
    _tool("supplier_reliability", "How often each supplier delivers late, and which are unreliable."),
]


# ------------------------------------------------------------ the functions behind the tools

def _latest_count(sku: str, db_path: Path | None) -> dict | None:
    """The most recent shelf count for one product, on or before today."""
    conn = connect(db_path or config.DB_PATH)
    try:
        row = conn.execute(
            """SELECT count_date, system_qty, counted_qty, variance_qty FROM stock_counts
               WHERE sku_id = ? AND count_date <= ? ORDER BY count_date DESC LIMIT 1""",
            (sku, config.AS_OF.isoformat())).fetchone()
    finally:
        conn.close()
    return dict(row) if row else None


def _product_name(sku: str, db_path: Path | None) -> str:
    found = catalog.find_products(sku, 1, db_path)
    if not found or found[0]["sku_id"] != sku.upper():
        raise ValueError(f"Unknown product: {sku}")
    return found[0]["product_name"]


def find_product(query: str, db_path: Path | None = None) -> dict:
    matches = catalog.find_products(query, 5, db_path)
    return {"query": query, "matches": matches, "match_count": len(matches)}


def product_status(sku: str, db_path: Path | None = None) -> dict:
    sku = sku.upper()
    name = _product_name(sku, db_path)
    cover = stock.days_of_cover(sku, db_path=db_path)
    return {
        "sku_id": sku,
        "product_name": name,
        "today": config.AS_OF.isoformat(),
        "on_shelf_in_system": stock.stock_on(sku, db_path=db_path),
        "latest_shelf_count": _latest_count(sku, db_path),
        "sales_per_day_last_28_days": round(stock.sales_velocity(sku, db_path=db_path), 2),
        "days_of_cover": None if cover is None else round(cover, 1),
        "reorder_point": stock.reorder_point(sku, db_path),
        "open_orders": orders.open_orders(sku, db_path),
    }


def reorder_advice(sku: str, db_path: Path | None = None) -> dict:
    sku = sku.upper()
    name = _product_name(sku, db_path)
    dead = [d for d in checks.dead_stock(db_path=db_path) if d["sku_id"] == sku]
    if dead:
        d = dead[0]
        return {"sku_id": sku, "product_name": name, "should_order": False, "reason": "dead stock",
                "on_hand": d["on_hand"], "sold_in_window": d["sold"], "window_days": d["window_days"],
                "advice": "Do not reorder. Suggest a discount or return to supplier to clear it."}
    pending = orders.open_orders(sku, db_path)
    if pending:
        return {"sku_id": sku, "product_name": name, "should_order": False,
                "reason": "an order is already pending", "pending_orders": pending}
    suggestion = orders.suggested_order_qty(sku, db_path=db_path)
    low = suggestion["on_hand"] <= stock.reorder_point(sku, db_path)
    return {"product_name": name, "should_order": low and suggestion["suggested_qty"] > 0,
            "reason": "at or below reorder point" if low else "enough stock for now", **suggestion}


def sales_summary(day: str, db_path: Path | None = None) -> dict:
    return reports.daily_sales(reports.parse_day(day), db_path)


def top_sellers(days: int = 7, count: int = 3, db_path: Path | None = None) -> dict:
    end = config.AS_OF - timedelta(days=1)
    start = config.AS_OF - timedelta(days=days)
    return {"from": start.isoformat(), "to": end.isoformat(),
            "products": reports.top_sellers(days, count, db_path=db_path)}


def expiring_soon(within_days: int = 3, db_path: Path | None = None) -> dict:
    batches = stock.batches_expiring(within_days, db_path=db_path)
    return {
        "today": config.AS_OF.isoformat(),
        "within_days": within_days,
        "batch_count": len(batches),
        "total_units": sum(b["qty_on_hand"] for b in batches),
        "batches": batches,
    }


def overdue_orders(db_path: Path | None = None) -> dict:
    late = orders.overdue_orders(db_path=db_path)
    return {"overdue_count": len(late),
            "suppliers": sorted({f"{o['supplier_id']} ({o['supplier_name']})" for o in late}),
            "orders": late}


def wastage_for_month(month: str, db_path: Path | None = None) -> dict:
    return reports.wastage_for_month(month, db_path)


def reorder_list(db_path: Path | None = None) -> dict:
    items = orders.reorder_candidates(db_path=db_path)
    return {"product_count": len(items),
            "products": [{k: i[k] for k in ("sku_id", "product_name", "on_hand", "suggested_qty", "supplier_id")}
                         for i in items]}


def data_problems(db_path: Path | None = None) -> dict:
    dups = checks.duplicate_bill_lines(db_path)
    above = checks.price_above_mrp(db_path=db_path)
    return {
        "shelf_count_gaps": checks.count_variances(db_path=db_path),
        "sales_above_mrp": {"line_count": len(above), "lines": above},
        "duplicate_bill_lines": {"count": len(dups), "extra_sales_text":
                                 reports.format_inr(sum(d["extra_value_inr"] for d in dups)), "lines": dups},
        "dead_stock": checks.dead_stock(db_path=db_path),
    }


def supplier_reliability(db_path: Path | None = None) -> dict:
    report = orders.supplier_lateness(db_path=db_path)
    for s in report:
        s["late_percent"] = round(s.pop("late_share") * 100)   # 0.36 -> 36, so the model needn't convert
    return {"suppliers": report}


FUNCTIONS = {
    "find_product": find_product, "product_status": product_status, "reorder_advice": reorder_advice,
    "sales_summary": sales_summary, "top_sellers": top_sellers, "expiring_soon": expiring_soon,
    "overdue_orders": overdue_orders, "wastage_for_month": wastage_for_month, "reorder_list": reorder_list,
    "data_problems": data_problems, "supplier_reliability": supplier_reliability,
}


def run_tool(name: str, arguments: str | dict, db_path: Path | None = None) -> dict:
    """Run one tool the model asked for and return its result.

    Never crashes the chat: a bad tool name, bad inputs or an engine refusal come back
    as {"error": "..."} so the model can tell the owner what went wrong.
    """
    if name not in FUNCTIONS:
        return {"error": f"There is no tool called {name!r}"}
    try:
        args = json.loads(arguments) if isinstance(arguments, str) else dict(arguments or {})
        return FUNCTIONS[name](**args, db_path=db_path)
    except (ValueError, TypeError, json.JSONDecodeError) as problem:
        return {"error": str(problem)}


def as_json(result: dict) -> str:
    """Turn a tool result into the text sent back to the model (dates and ₹ kept readable)."""
    return json.dumps(result, ensure_ascii=False, default=lambda v: v.isoformat() if isinstance(v, date) else str(v))
