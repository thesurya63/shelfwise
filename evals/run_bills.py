"""Score Stock-In on the 6 supplier bill photos in data/demo_kirana/bill_images/ (REAL model, ~$0.006).

Run with:   python -m evals.run_bills

Each photo is read by the AI, then matched and checked by code, and compared with its answer key (.json).
A line is right only if product, quantity, rate and expiry date are ALL right.
Gate: at least 95% of lines right. The bill's supplier and invoice number are also checked.
Uses a temporary copy of the shop, so the real shop.db is never touched.
"""

import json
import sys
import tempfile
from pathlib import Path

from app import config
from app.agents import stock_in
from app.db.load_demo import load_demo

BILLS_DIR = config.DATA_DIR / "bill_images"
GATE = 0.95


def compare(key: dict, result: dict, bill: dict) -> tuple[int, list[str]]:
    """(number of fully right lines, problems)."""
    problems = []
    meta = result["draft"]["details"]["meta"] if result["draft"] else {}
    if meta.get("supplier_id") != key["supplier_id"]:
        problems.append(f"supplier {meta.get('supplier_id')}, expected {key['supplier_id']}")
    if bill.get("invoice_no") != key["invoice_no"]:
        problems.append(f"invoice {bill.get('invoice_no')!r}, expected {key['invoice_no']!r}")
    got = {l["sku_id"]: l for l in result["lines"]}
    right = 0
    for want in key["lines"]:
        line = got.get(want["sku_id"])
        if line is None:
            problems.append(f"line {want['line']} {want['printed_name']}: product not found")
            continue
        wrong = [f"{name} {line[mine]!r} (expected {want[theirs]!r})"
                 for name, mine, theirs in (("qty", "qty", "qty"), ("rate", "unit_cost_inr", "rate_inr"),
                                            ("expiry", "expiry_date", "expiry_date"))
                 if line[mine] != want[theirs]]
        if wrong:
            problems.append(f"line {want['line']} {want['printed_name']}: " + ", ".join(wrong))
        else:
            right += 1
    return right, problems


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    right = total = 0
    cost = 0.0
    with tempfile.TemporaryDirectory() as folder:
        db = Path(folder) / "shop.db"
        load_demo(db)
        print(f"Model: {config.LLM_MODEL}\n")
        for photo in sorted(BILLS_DIR.glob("*.png")):
            key = json.loads(photo.with_suffix(".json").read_text(encoding="utf-8"))
            bill = stock_in.read_bill(photo.read_bytes(), "image/png")
            cost += bill["usage"]["cost_usd"]
            result = stock_in.make_draft(bill, db)
            ok, problems = compare(key, result, bill)
            right += ok
            total += len(key["lines"])
            style = "photo" if key["photo_style"] else "scan"
            print(f"{photo.stem} ({style}): {ok}/{len(key['lines'])} lines right   ${bill['usage']['cost_usd']:.5f}")
            warnings = result["draft"]["details"]["warnings"] if result["draft"] else []
            for w in warnings:
                print(f"   ⚠ {w}")
            for p in problems:
                print(f"   ✗ {p}")
    share = right / total if total else 0
    print(f"\nScore: {right}/{total} lines = {share:.0%}  (gate {GATE:.0%})   cost: ${cost:.5f}")
    return 0 if share >= GATE else 1


if __name__ == "__main__":
    sys.exit(main())
