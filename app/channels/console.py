"""Chat with the shop in the terminal, WhatsApp-style (stands in for WhatsApp until it's connected).

Run with:   python -m app.channels.console
Type a question and press Enter. Type 'exit' to stop. Add --debug to see which tools were used.
"""

import sys

from app import config
from app.agents.owner_assistant import answer

HISTORY_LIMIT = 10   # keep the last 10 messages so follow-ups work, without the conversation growing forever


def main() -> None:
    """Read questions from the keyboard, print the shop's replies, until 'exit'."""
    sys.stdout.reconfigure(encoding="utf-8")     # so ₹ and Indian-language text print on Windows
    debug = "--debug" in sys.argv
    print(f"{config.SHOP_NAME} — shop assistant (today is {config.AS_OF}). Type 'exit' to stop.\n")

    history: list[dict] = []
    total_cost = 0.0
    while True:
        try:
            question = input("You: ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if question.lower() in ("exit", "quit"):
            break
        if not question:
            continue
        try:
            result = answer(question, history)
        except RuntimeError as problem:               # e.g. the API key is missing
            print(f"Shop: ⚠ {problem}\n")
            continue
        history = result["history"][-HISTORY_LIMIT:]
        total_cost += result["usage"]["cost_usd"]
        print(f"Shop: {result['reply']}\n")
        if debug:
            for call in result["tool_calls"]:
                print(f"   [tool] {call['name']}({call['arguments']})")
            print(f"   [cost] ${result['usage']['cost_usd']:.5f} this answer, ${total_cost:.5f} so far\n")
    print(f"Bye. Total AI cost this chat: ${total_cost:.5f}")


if __name__ == "__main__":
    main()
