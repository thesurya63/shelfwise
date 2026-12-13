"""Morning Brief writer: turns the night agents' facts into one short WhatsApp-style message.

The four night agents (reorder, expiry_waste, data_checker, insights) do all the work and the maths.
This file only:
  1. collects their sentences and the drafts waiting for approval (plain_brief — no AI, always works)
  2. asks the AI to rewrite that as a friendly message in the owner's language (write_brief)
If the AI can't be reached (no key, no internet), the plain version is sent instead.
"""

from datetime import date
from pathlib import Path
from typing import Callable

from app import config
from app.agents import data_checker, expiry_waste, insights, reorder
from app.engine import drafts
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


def plain_brief(results: list[dict], db_path: Path | None = None) -> str:
    """The brief without AI: every agent's sentences under a heading, then the approvals list."""
    parts = [f"Good morning! {config.SHOP_NAME}, {config.AS_OF.strftime('%d %b %Y')}."]
    for r in results:
        parts.append(f"\n[{r['agent'].replace('_', ' ').title()}]")
        parts += [f"- {line}" for line in r["lines"]]
    waiting = pending_summary(db_path)
    parts.append(f"\nWaiting for your approval ({len(waiting)}):" if waiting else "\nNothing waiting for approval.")
    parts += [f"- {w}" for w in waiting]
    return "\n".join(parts)


def write_brief(results: list[dict], chat_fn: Callable = chat, db_path: Path | None = None) -> dict:
    """Ask the AI to turn the facts into the owner's message. Returns {"text", "plain", "usage", "used_ai"}."""
    plain = plain_brief(results, db_path)
    prompt = PROMPT_PATH.read_text(encoding="utf-8").format(
        shop_name=config.SHOP_NAME, today=config.AS_OF.strftime("%A %d %B %Y"), language=config.OWNER_LANGUAGE)
    messages = [{"role": "system", "content": prompt},
                {"role": "user", "content": f"FACTS AND DRAFTS:\n{plain}"}]
    try:
        response = chat_fn(messages)
    except Exception as problem:            # no key, no internet, provider down: never lose the brief
        return {"text": plain, "plain": plain, "used_ai": False, "error": str(problem),
                "usage": {"prompt_tokens": 0, "completion_tokens": 0, "cost_usd": 0.0}}
    text = (response["content"] or "").strip() or plain
    return {"text": text, "plain": plain, "used_ai": True, "usage": response["usage"]}
