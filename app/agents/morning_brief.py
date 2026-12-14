"""Morning Brief writer: turns the night agents' facts into one short WhatsApp-style message.

The four night agents (reorder, expiry_waste, data_checker, insights) do all the work and the maths.
This file only:
  0. opens with "money at risk": the few products whose empty shelf costs the most today, with ₹ figures
     worked out by app/engine/risk.py and the next step for each (money_at_risk_lines)
  1. collects their sentences and the drafts waiting for approval (plain_brief — no AI, always works)
  2. asks the AI to rewrite that as a friendly message in the owner's language (write_brief)
If the AI can't be reached (no key, no internet), the plain version is sent instead.
"""

from datetime import date
from pathlib import Path
from typing import Callable

from app import config
from app.agents import data_checker, expiry_waste, insights, reorder
from app.engine import drafts, orders, risk
from app.engine.reports import format_inr
from app.llm import chat

PROMPT_PATH: Path = config.PROJECT_ROOT / "app" / "prompts" / "morning_brief.txt"
NIGHT_AGENTS = (reorder, expiry_waste, data_checker, insights)   # run in this order


def run_night_agents(as_of: date | None = None, db_path: Path | None = None) -> list[dict]:
    """Run every night agent once. Reorder and expiry may create drafts; the others only report."""
    return [agent.run(as_of, db_path) for agent in NIGHT_AGENTS]


def pending_summary(db_path: Path | None = None) -> list[str]:
    """One line per draft still waiting for the owner, including ones from earlier days."""
    result = []
    for d in drafts.list_drafts("Pending", db_path):
        line = f"{d['draft_id']} ({d['kind'].replace('_', ' ')}): {d['title']}"
        if d["details"]["blocked"]:
            line += f" - BLOCKED, can only be skipped: {d['details']['blocked']}"
        result.append(line)
    return result


def _short_date(iso: str) -> str:
    """'2026-12-01' -> '1 Dec' (how the owner says dates)."""
    return date.fromisoformat(iso).strftime("%d %b").lstrip("0")


def _next_step(row: dict, draft_for: dict[str, str], late: dict[str, dict], day: date) -> str:
    """What the owner can do about one product: approve its draft, wait for the order, or chase it."""
    if row["po_id"] in late:
        o = late[row["po_id"]]
        return f"order {row['po_id']} is {o['days_late']} days late: call {o['supplier_name']}"
    if row["po_id"]:
        due = "today" if row["expected_date"] == day.isoformat() else _short_date(row["expected_date"])
        return f"order {row['po_id']} due {due}"
    if row["sku_id"] in draft_for:
        return f"in draft {draft_for[row['sku_id']]}: approve it"
    return "nothing ordered yet"


def money_at_risk_lines(as_of: date | None = None, db_path: Path | None = None) -> list[str]:
    """The brief's first section: the products whose empty shelf costs the most, split into
    "empty now" and "running out soon" (engine/risk.py picks them and works out every ₹)."""
    day = as_of or config.AS_OF
    rows = risk.ranked_warnings(day, db_path=db_path)
    told = [r for r in rows if r["action"].startswith("tell owner")]
    if not told:
        return ["- No sales at risk from empty shelves today."]
    draft_for = {line["sku_id"]: d["draft_id"]
                 for d in drafts.list_drafts("Pending", db_path) if d["kind"] == "purchase_order"
                 for line in d["details"]["lines"]}
    late = {o["po_id"]: o for o in orders.overdue_orders(day, db_path)}
    watch = len(rows) - len(told)
    total = sum(r["inr_at_risk"] for r in told)
    lines = [f"- Money at risk today: about {format_inr(total)} of sales on {len(told)} products"
             + (f" ({watch} more low products are on the dashboard)." if watch else ".")]
    for title, action in (("Empty now", "tell owner: empty"), ("Running out soon", "tell owner: soon")):
        group = [r for r in told if r["action"] == action]
        if group:
            lines.append(f"{title}:")
            lines += [f"- {r['product_name']}: {r['on_hand']} left, about {format_inr(r['inr_at_risk'])} of sales "
                      f"at risk; {_next_step(r, draft_for, late, day)}" for r in group]
    return lines


def plain_brief(results: list[dict], db_path: Path | None = None, as_of: date | None = None) -> str:
    """The brief without AI: every agent's sentences under a heading, then the approvals list.
    as_of: the shop day in the heading (the scheduler's replay passes past days; default is today)."""
    day = as_of or config.AS_OF
    parts = [f"Good morning! {config.SHOP_NAME}, {day.strftime('%d %b %Y')}.", "\n[Money At Risk]"]
    parts += money_at_risk_lines(day, db_path)          # already formatted: headings and "- " lines
    for r in results:
        parts.append(f"\n[{r['agent'].replace('_', ' ').title()}]")
        parts += [f"- {line}" for line in r["lines"]]
    waiting = pending_summary(db_path)
    parts.append(f"\nWaiting for your approval ({len(waiting)}):" if waiting else "\nNothing waiting for approval.")
    parts += [f"- {w}" for w in waiting]
    return "\n".join(parts)


def write_brief(results: list[dict], chat_fn: Callable = chat, db_path: Path | None = None,
                as_of: date | None = None) -> dict:
    """Ask the AI to turn the facts into the owner's message. Returns {"text", "plain", "usage", "used_ai"}."""
    day = as_of or config.AS_OF
    plain = plain_brief(results, db_path, as_of)
    prompt = PROMPT_PATH.read_text(encoding="utf-8").format(
        shop_name=config.SHOP_NAME, today=day.strftime("%A %d %B %Y"), language=config.OWNER_LANGUAGE)
    messages = [{"role": "system", "content": prompt},
                {"role": "user", "content": f"FACTS AND DRAFTS:\n{plain}"}]
    try:
        response = chat_fn(messages)
    except Exception as problem:            # no key, no internet, provider down: never lose the brief
        return {"text": plain, "plain": plain, "used_ai": False, "error": str(problem),
                "usage": {"prompt_tokens": 0, "completion_tokens": 0, "cost_usd": 0.0}}
    text = (response["content"] or "").strip() or plain
    return {"text": text, "plain": plain, "used_ai": True, "usage": response["usage"]}
