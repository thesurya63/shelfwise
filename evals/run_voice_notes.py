"""Score Sales Sync on the 8 owner messages in data/demo_kirana/voice_note_samples.csv (REAL model, ~$0.002).

Run with:   python -m evals.run_voice_notes

For each message:
  - the kind must be right: sale, wastage or question
  - every expected item ("milk x20") must be in the draft with that quantity, as a product whose name
    contains the expected word; or, for products the shop doesn't stock (Maggi), be reported as unmatched
Uses a temporary copy of the shop, so the real shop.db is never touched.
"""

import csv
import re
import sys
import tempfile
from pathlib import Path

from app import config
from app.agents import sales_sync
from app.db.load_demo import load_demo

SAMPLES_CSV = config.DATA_DIR / "voice_note_samples.csv"


def expected(parse: str) -> tuple[str, list[tuple[str, int]]]:
    """'Wastage: bread ×2 (reason: spoiled)' -> ('wastage', [('bread', 2)])."""
    if parse.startswith("Question"):
        return "question", []
    kind = "wastage" if parse.startswith("Wastage") else "sale"
    items = [(name.strip().split()[0].lower(), int(qty)) for name, qty in re.findall(r"([A-Za-z][\w ]*?)\s*×(\d+)", parse)]
    return kind, items


def score(sample: dict, read: dict, result: dict | None) -> list[str]:
    """Problems with one message (empty = pass)."""
    kind, items = expected(sample["expected_parse"])
    problems = [] if read["intent"] == kind else [f"intent {read['intent']!r}, expected {kind!r}"]
    if kind == "question":
        return problems
    lines = result["draft"]["details"]["lines"] if result and result["draft"] else []
    unmatched = " ".join(result["unmatched"]).lower() if result else ""
    for word, qty in items:
        found = [l for l in lines if word in l["product_name"].lower() or word in l["said"].lower()]
        if found:
            if found[0]["qty"] != qty:
                problems.append(f"{word}: qty {found[0]['qty']}, expected {qty}")
        elif word not in unmatched:
            problems.append(f"{word} x{qty} missing")
    return problems


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    with open(SAMPLES_CSV, encoding="utf-8") as f:
        samples = list(csv.DictReader(f))
    passed, cost = 0, 0.0
    with tempfile.TemporaryDirectory() as folder:
        db = Path(folder) / "shop.db"
        load_demo(db)
        print(f"Model: {config.LLM_MODEL}\n")
        for s in samples:
            read = sales_sync.understand(s["transcript"])
            cost += read["usage"]["cost_usd"]
            result = sales_sync.make_draft(read["intent"], read["items"], db) if read["intent"] in ("sale", "wastage") else None
            problems = score(s, read, result)
            passed += not problems
            print(f"{s['voice_id']} {'PASS' if not problems else 'FAIL'}  [{s['language']}] {s['transcript']}")
            print(f"   expected: {s['expected_parse']}")
            print(f"   read:     {read['intent']} {[(i['product'], i['qty']) for i in read['items']]}")
            if result:
                print(f"   draft:    {[(l['product_name'], l['qty']) for l in (result['draft'] or {}).get('details', {}).get('lines', [])]}"
                      f"  unmatched: {result['unmatched']}")
            for p in problems:
                print(f"   ✗ {p}")
            print()
    print(f"Score: {passed}/{len(samples)}   cost: ${cost:.5f}")
    return 0 if passed == len(samples) else 1


if __name__ == "__main__":
    sys.exit(main())
