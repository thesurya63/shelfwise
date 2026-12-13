"""Sales Sync agent: turns the owner's text or voice-note message into a sale or wastage DRAFT.

    "Aaj bees doodh ke packet bike"
        -> AI reads it:        sale, [{"product": "milk", "qty": 20}]          (understand)
        -> code finds product: KS001 Fresh Toned Milk (a guess: several milks)  (catalog.best_match)
        -> code drafts it:     D0007 "Record sale: Fresh Toned Milk x20"        (make_draft)
        -> owner approves:     movements.apply_sale runs                        (engine.drafts)

The AI only understands words; finding the product, checking stock and drafting are plain code.
Questions are not handled here: the orchestrator sends them to the Owner Assistant.
"""

import json
from pathlib import Path
from typing import Callable

from app import config
from app.engine import catalog, drafts, stock
from app.llm import chat

AGENT = "sales_sync"
PROMPT_PATH: Path = config.PROJECT_ROOT / "app" / "prompts" / "sales_sync.txt"

READ_MESSAGE_TOOL = {
    "type": "function",
    "function": {
        "name": "read_message",
        "description": "Record what the owner's message is and the items in it.",
        "parameters": {
            "type": "object",
            "properties": {
                "intent": {"type": "string", "enum": ["sale", "wastage", "question", "other"]},
                "items": {"type": "array", "items": {
                    "type": "object",
                    "properties": {"product": {"type": "string"}, "qty": {"type": "integer"},
                                   "reason": {"type": "string"}},
                    "required": ["product", "qty"]}},
            },
            "required": ["intent"],
        },
    },
}


def understand(text: str, chat_fn: Callable = chat) -> dict:
    """Ask the AI what the message is. Returns {"intent", "items": [{"product", "qty", "reason"}], "usage"}."""
    messages = [{"role": "system", "content": PROMPT_PATH.read_text(encoding="utf-8")},
                {"role": "user", "content": text}]
    response = chat_fn(messages, [READ_MESSAGE_TOOL], "read_message")
    if not response["tool_calls"]:
        return {"intent": "other", "items": [], "usage": response["usage"]}
    parsed = json.loads(response["tool_calls"][0]["arguments"] or "{}")
    items = [i for i in parsed.get("items") or [] if isinstance(i.get("qty"), int) and i["qty"] > 0]
    return {"intent": parsed.get("intent", "other"), "items": items, "usage": response["usage"]}


def make_draft(intent: str, items: list[dict], db_path: Path | None = None) -> dict:
    """Match each item to a product, check the shelf, and save one draft for the owner.

    Returns {"draft": draft or None, "unmatched": [words we couldn't place], "reply": text for the owner}.
    """
    lines, unmatched, warnings = [], [], []
    for item in items:
        match = catalog.best_match(item["product"], item["qty"], db_path=db_path)
        if match["sku_id"] is None:
            unmatched.append(item["product"])
            continue
        on_shelf = stock.stock_on(match["sku_id"], db_path=db_path)
        line = {"sku_id": match["sku_id"], "product_name": match["product_name"], "qty": item["qty"],
                "said": item["product"], "on_shelf": on_shelf, "sure": match["sure"],
                "alternatives": match["alternatives"]}
        if intent == "wastage":
            line["reason"] = item.get("reason") or "damaged"
        if not match["sure"]:
            others = ", ".join(a["product_name"] for a in match["alternatives"])
            warnings.append(f"'{item['product']}' could also be: {others}. Change it if I picked wrong.")
        if item["qty"] > on_shelf:
            warnings.append(f"Only {on_shelf} {match['product_name']} on the shelf, so {item['qty']} will be "
                            f"refused. Record the missing delivery first.")
        lines.append(line)

    if unmatched:
        warnings.append(f"Not in your product list: {', '.join(unmatched)}.")
    if not lines:
        return {"draft": None, "unmatched": unmatched,
                "reply": f"I couldn't find these in your products: {', '.join(unmatched)}. Please use the name "
                         f"on the packet."}

    kind = "sale" if intent == "sale" else "wastage"
    summary = ", ".join(f"{line['product_name']} x{line['qty']}" for line in lines)
    title = f"Record {'sale' if kind == 'sale' else 'wastage'}: {summary}"
    draft = drafts.create_draft(kind, AGENT, title, lines, warnings=warnings, db_path=db_path)
    reply = f"I understood: {summary}. Saved as {draft['draft_id']}: approve it to update stock."
    if warnings:
        reply += "\n" + "\n".join(f"⚠ {w}" for w in warnings)
    return {"draft": draft, "unmatched": unmatched, "reply": reply}
