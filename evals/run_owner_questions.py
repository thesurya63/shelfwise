"""Score the Owner Assistant on the 7 questions in data/demo_kirana/owner_questions.csv.

This calls the REAL model through OpenRouter, so it needs OPENROUTER_API_KEY in .env and costs a little.
Run with:   python -m evals.run_owner_questions

Two checks per question (Phase 2 gate):
  1. Correct:   every number in the expected answer (dates left out) appears in the reply, and any
                supplier code in it appears as the code or the supplier's name.
  2. Grounded:  every number in the reply came from a tool result, the question or today's date —
                so the model didn't invent or calculate a number itself.
"""

import csv
import re
import sys

from app import config
from app.agents.owner_assistant import answer
from app.tools.registry import as_json, run_tool

QUESTIONS_CSV = config.DATA_DIR / "owner_questions.csv"
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
CODE = re.compile(r"\b(?:KS|SUP|PO|BL|GRN|B)\d+\b")   # product/supplier/order codes are names, not amounts
NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")


NUMBER_WORDS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve".split())}


def numbers_in(text: str) -> set[float]:
    """Every number in a piece of text, with Indian commas removed: '₹1,438.64' -> 1438.64.

    Small number words count too ("Five batches" -> 5), so a correct answer isn't failed for style.
    """
    found = {float(NUMBER_WORDS[w]) for w in re.findall(r"[a-z]+", text.lower()) if w in NUMBER_WORDS}
    for token in NUMBER.findall(text):
        cleaned = token.replace(",", "").rstrip(".")
        if cleaned:
            found.add(float(cleaned))
    return found


def expected_numbers(expected: str) -> set[float]:
    """Numbers the reply must contain: those in the expected answer, ignoring dates and codes."""
    return numbers_in(CODE.sub(" ", DATE.sub(" ", expected)))


def supplier_names() -> dict[str, str]:
    """{supplier_id: name}, so 'SUP06' in the expected answer also accepts 'Coastal Beverages'."""
    result = run_tool("supplier_reliability", {})
    return {s["supplier_id"]: s["supplier_name"] for s in result["suppliers"]}


def score(question: dict, result: dict, suppliers: dict[str, str]) -> list[str]:
    """Return the list of problems with one answer (empty list = pass)."""
    problems = []
    reply = result["reply"]
    reply_numbers = numbers_in(reply)

    missing = expected_numbers(question["expected_answer"]) - reply_numbers
    if missing:
        problems.append(f"missing expected numbers {sorted(missing)}")
    for code in re.findall(r"SUP\d{2}", question["expected_answer"]):
        if code not in reply and suppliers.get(code, "~").lower() not in reply.lower():
            problems.append(f"supplier {code} ({suppliers.get(code)}) not mentioned")

    allowed = numbers_in(question["owner_question"]) | numbers_in(config.AS_OF.strftime("%Y-%m-%d %d"))
    for call in result["tool_calls"]:
        allowed |= numbers_in(as_json(call["result"]))
    invented = reply_numbers - allowed
    if invented:
        problems.append(f"numbers not from any tool {sorted(invented)}")
    if not result["tool_calls"]:
        problems.append("answered without using any tool")
    return problems


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    with open(QUESTIONS_CSV, encoding="utf-8") as f:
        questions = list(csv.DictReader(f))
    suppliers = supplier_names()

    passed, total_cost, total_tokens = 0, 0.0, 0
    print(f"Model: {config.LLM_MODEL}   Today: {config.AS_OF}\n")
    for q in questions:
        result = answer(q["owner_question"])
        problems = score(q, result, suppliers)
        passed += not problems
        total_cost += result["usage"]["cost_usd"]
        total_tokens += result["usage"]["prompt_tokens"] + result["usage"]["completion_tokens"]

        print(f"{q['question_id']} {'PASS' if not problems else 'FAIL'}  {q['owner_question']}")
        print(f"   expected: {q['expected_answer']}")
        print(f"   reply:    {result['reply']}")
        print(f"   tools:    {', '.join(c['name'] for c in result['tool_calls']) or '-'}"
              f"   cost: ${result['usage']['cost_usd']:.5f}")
        for p in problems:
            print(f"   ✗ {p}")
        print()

    print(f"Score: {passed}/{len(questions)}   tokens: {total_tokens:,}   cost: ${total_cost:.5f}")
    return 0 if passed == len(questions) else 1


if __name__ == "__main__":
    sys.exit(main())
