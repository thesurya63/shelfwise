"""The one place that talks to the AI model (through OpenRouter).

Everything else calls chat(). To switch provider or model later, only this file
(and LLM_MODEL in config / .env) changes; agents and tools stay the same.

chat() returns a plain dict so the rest of the app never depends on the provider's own types:
    {"content": "text or None",
     "tool_calls": [{"id": "...", "name": "product_status", "arguments": "{\"sku\": \"KS041\"}"}],
     "usage": {"prompt_tokens": 812, "completion_tokens": 64, "cost_usd": 0.00011}}
"""

import os

from openai import OpenAI

from app import config

_client: OpenAI | None = None


def _get_client() -> OpenAI:
    """Create the OpenRouter client the first time it's needed (needs OPENROUTER_API_KEY in .env)."""
    global _client
    if _client is None:
        key = os.getenv("OPENROUTER_API_KEY")
        if not key:
            raise RuntimeError("OPENROUTER_API_KEY is missing. Copy .env.example to .env and paste your key.")
        _client = OpenAI(base_url=config.OPENROUTER_BASE_URL, api_key=key)
    return _client


def chat(messages: list[dict], tools: list[dict] | None = None, force_tool: str | None = None) -> dict:
    """Send the conversation and the tool menu to the model; return its reply as a plain dict.

    tools:       the tool menu; None = plain text answer (e.g. writing the morning brief).
    force_tool:  make the model answer by calling this one tool. Used to get tidy, structured
                 answers (e.g. the items in a voice note) instead of free text we'd have to pick apart.
    """
    options: dict = {}
    if tools:
        options["tools"] = tools
    if force_tool:
        options["tool_choice"] = {"type": "function", "function": {"name": force_tool}}
    response = _get_client().chat.completions.create(
        model=config.LLM_MODEL,
        messages=messages,
        temperature=0,                          # same question -> same answer, as far as possible
        extra_body={"usage": {"include": True}},  # ask OpenRouter to report the cost of this call
        **options,
    )
    message = response.choices[0].message
    usage = response.usage
    extra = getattr(usage, "model_extra", None) or {}
    return {
        "content": message.content,
        "tool_calls": [
            {"id": c.id, "name": c.function.name, "arguments": c.function.arguments or "{}"}
            for c in (message.tool_calls or [])
        ],
        "usage": {
            "prompt_tokens": getattr(usage, "prompt_tokens", 0) or 0,
            "completion_tokens": getattr(usage, "completion_tokens", 0) or 0,
            "cost_usd": float(extra.get("cost") or 0.0),
        },
    }
