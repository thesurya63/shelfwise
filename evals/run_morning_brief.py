"""Score the morning brief against the 10 planted problems in test_scenarios.csv (REAL model, ~$0.002).

Run with:   python -m evals.run_morning_brief

Two checks:
  1. Complete:  for each scenario, the brief must mention the words that prove it was caught
                (e.g. SC01: "Sun Lite" plus the numbers 5 and 8).
  2. Grounded:  every number in the brief must appear in the agents' facts (the plain brief),
                so the AI didn't invent or calculate anything.
Uses a temporary copy of the shop, so the real shop.db is never touched.
"""

import sys
import tempfile
from pathlib import Path

from app import config
from app.agents import morning_brief
from app.db.load_demo import load_demo
from evals.run_owner_questions import numbers_in

# What the brief must say for each scenario: words (any spelling case) and numbers.
MUST_MENTION = {
    "SC01 count shortfall":     (["Sun Lite"], [5, 8]),
    "SC02 dead stock":          (["Mixed Fruit Jam", "Red Pepper"], []),
    "SC03 near-expiry bread":   (["White Sandwich Bread"], [6]),
    "SC04 biscuits near expiry": (["Nice Biscuits"], [10]),
    "SC05 atta order":          (["Annapurna"], []),
    "SC06 above MRP":           (["Aloo Bujia"], [3]),
    "SC07 duplicate bill":      (["BL005982"], []),
    "SC08 unreliable supplier": (["Coastal Beverages"], []),
    "SC09 Diwali spike":        (["Diwali"], []),
    "SC10 reorder list":        ([], [40]),
}


def score(brief: str, plain: str) -> list[str]:
    problems = []
    said = numbers_in(brief)
    for scenario, (words, numbers) in MUST_MENTION.items():
        missing = [w for w in words if w.lower() not in brief.lower()] + [n for n in numbers if n not in said]
        if missing:
            problems.append(f"{scenario}: missing {missing}")
    allowed = numbers_in(plain) | numbers_in(config.AS_OF.strftime("%Y-%m-%d %d %Y"))
    invented = said - allowed
    if invented:
        problems.append(f"numbers not in the agents' facts: {sorted(invented)}")
    return problems


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    with tempfile.TemporaryDirectory() as folder:
        db = Path(folder) / "shop.db"
        load_demo(db)
        results = morning_brief.run_night_agents(db_path=db)
        brief = morning_brief.write_brief(results, db_path=db)
    print(f"Model: {config.LLM_MODEL}   language: {config.OWNER_LANGUAGE}   used AI: {brief['used_ai']}\n")
    print(brief["text"])
    problems = score(brief["text"], brief["plain"]) if brief["used_ai"] else [f"AI not used: {brief.get('error')}"]
    print()
    for p in problems:
        print(f"✗ {p}")
    print(f"Score: {len(MUST_MENTION) - sum(p.startswith('SC') for p in problems)}/{len(MUST_MENTION)} scenarios, "
          f"{'no' if not any(p.startswith('numbers') for p in problems) else 'SOME'} invented numbers   "
          f"cost: ${brief['usage']['cost_usd']:.5f}")
    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main())
