"""The Owner Assistant agent: answers the owner's questions using engine tools.

The agent loop:
    1. send the conversation + the tool menu to the model
    2. if the model asks for tools, run them and send the results back
    3. repeat until the model writes a final answer (or we hit MAX_STEPS, as a safety stop)
The model only chooses tools and explains their results; every number comes from the engine.
"""

from pathlib import Path
from typing import Callable

from app import config
from app.llm import chat
from app.tools.registry import TOOLS, as_json, run_tool

PROMPT_PATH: Path = config.PROJECT_ROOT / "app" / "prompts" / "owner_assistant.txt"
MAX_STEPS: int = 6   # model turns per question; stops a confused model from looping (and spending) forever


def system_prompt() -> str:
    """The standing instructions, with today's date and the shop name filled in."""
    template = PROMPT_PATH.read_text(encoding="utf-8")
    return template.format(shop_name=config.SHOP_NAME, today=config.AS_OF.strftime("%A %d %B %Y (%Y-%m-%d)"))


def answer(question: str, history: list[dict] | None = None, chat_fn: Callable = chat,
           db_path: Path | None = None) -> dict:
    """Answer one owner question. Returns the reply plus everything that happened on the way.

    history:  earlier user/assistant messages, so follow-ups like "and yesterday?" make sense.
    chat_fn:  the function that calls the model; tests pass a fake one so no money is spent.
    Result:   {"reply", "tool_calls": [{"name", "arguments", "result"}], "usage", "history"}
    """
    messages = [{"role": "system", "content": system_prompt()}]
    messages += history or []
    messages.append({"role": "user", "content": question})

    tool_log: list[dict] = []
    usage = {"prompt_tokens": 0, "completion_tokens": 0, "cost_usd": 0.0, "model_calls": 0}

    for _ in range(MAX_STEPS):
        response = chat_fn(messages, TOOLS)
        usage["model_calls"] += 1
        for key in ("prompt_tokens", "completion_tokens", "cost_usd"):
            usage[key] += response["usage"].get(key, 0)

        if not response["tool_calls"]:                      # no tools wanted: this is the answer
            reply = (response["content"] or "").strip()
            new_history = (history or []) + [{"role": "user", "content": question},
                                             {"role": "assistant", "content": reply}]
            return {"reply": reply, "tool_calls": tool_log, "usage": usage, "history": new_history}

        # The model asked for tools. Record its request, run each tool, send each result back.
        messages.append({
            "role": "assistant",
            "content": response["content"],
            "tool_calls": [{"id": c["id"], "type": "function",
                            "function": {"name": c["name"], "arguments": c["arguments"]}}
                           for c in response["tool_calls"]],
        })
        for call in response["tool_calls"]:
            result = run_tool(call["name"], call["arguments"], db_path)
            tool_log.append({"name": call["name"], "arguments": call["arguments"], "result": result})
            messages.append({"role": "tool", "tool_call_id": call["id"], "content": as_json(result)})

    reply = "Sorry, I couldn't finish working that out. Please ask in a simpler way."
    return {"reply": reply, "tool_calls": tool_log, "usage": usage, "history": history or []}
