"""Tests for the agent loop (app/agents/owner_assistant.py) using a FAKE model — no API key, no cost.

The fake model follows a script: first it asks for a tool, then it writes an answer. This proves
the loop runs tools, passes results back and stops correctly, without calling OpenRouter.
Run with:   python -m pytest tests/test_owner_assistant.py -v
"""

import json

import pytest

from app.agents.owner_assistant import MAX_STEPS, answer, system_prompt
from app.db.load_demo import load_demo


@pytest.fixture(scope="module")
def db(tmp_path_factory):
    path = tmp_path_factory.mktemp("db") / "test_shop.db"
    load_demo(path)
    return path


def reply(content=None, tool_calls=None):
    """Build one fake model reply in the same shape app.llm.chat returns."""
    return {"content": content, "tool_calls": tool_calls or [],
            "usage": {"prompt_tokens": 100, "completion_tokens": 10, "cost_usd": 0.0001}}


class ScriptedModel:
    """A pretend model: returns the scripted replies in order and remembers what it was sent."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.seen: list[list[dict]] = []

    def __call__(self, messages, tools):
        self.seen.append([dict(m) for m in messages])
        return self.replies.pop(0)


def test_prompt_has_today_and_shop():
    text = system_prompt()
    assert "2026-11-30" in text and "Sri Balaji" in text


def test_tool_is_run_and_its_result_sent_back(db):
    model = ScriptedModel(
        reply(tool_calls=[{"id": "call_1", "name": "product_status", "arguments": '{"sku": "KS041"}'}]),
        reply(content="8 pcs in system; the 29 Nov count found 5."),
    )
    result = answer("How much Sun Lite oil is left?", chat_fn=model, db_path=db)

    assert result["reply"] == "8 pcs in system; the 29 Nov count found 5."
    assert [c["name"] for c in result["tool_calls"]] == ["product_status"]
    tool_message = model.seen[1][-1]                       # 2nd model call got the tool's result
    assert tool_message["role"] == "tool" and tool_message["tool_call_id"] == "call_1"
    assert json.loads(tool_message["content"])["on_shelf_in_system"] == 8
    assert result["usage"]["model_calls"] == 2
    assert result["usage"]["cost_usd"] == pytest.approx(0.0002)


def test_history_carries_into_the_next_question(db):
    first = answer("Hi", chat_fn=ScriptedModel(reply(content="Hello!")), db_path=db)
    model = ScriptedModel(reply(content="Sure."))
    answer("And yesterday?", history=first["history"], chat_fn=model, db_path=db)
    roles = [m["role"] for m in model.seen[0]]
    assert roles == ["system", "user", "assistant", "user"]


def test_bad_tool_request_does_not_crash(db):
    model = ScriptedModel(
        reply(tool_calls=[{"id": "c1", "name": "product_status", "arguments": '{"sku": "KS9999"}'}]),
        reply(content="I couldn't find that product."),
    )
    result = answer("Stock of KS9999?", chat_fn=model, db_path=db)
    assert "error" in result["tool_calls"][0]["result"]
    assert result["reply"] == "I couldn't find that product."


def test_loop_stops_after_max_steps(db):
    endless = [reply(tool_calls=[{"id": f"c{i}", "name": "overdue_orders", "arguments": "{}"}])
               for i in range(MAX_STEPS)]
    result = answer("?", chat_fn=ScriptedModel(*endless), db_path=db)
    assert result["usage"]["model_calls"] == MAX_STEPS
    assert result["reply"].startswith("Sorry")
