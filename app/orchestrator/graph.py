"""The orchestrator: one front door for every event, built as a LangGraph graph.

Every event goes in through handle(event) and is routed to the right agent:

    message  --> understand (AI) --+--> question --------> owner_assistant --> reply
                                   +--> sale / wastage --> sales_sync ------> draft + reply
                                   +--> other ----------> small_talk ------> reply
    bill     ------------------------------------------> stock_in --------> draft + reply
    counter_bill (owner bills a customer) -------------> counter_sale ----> stock changes at once
    nightly  --> night_agents (reorder, expiry, checks, insights) --> brief_writer --> brief
    approve / skip --------------------------------------> approval_gate ---> engine runs (or nothing)

THE APPROVAL GATE: agents can only create drafts. The only paths that change stock or place an
order are the owner's own actions: an "approve" event (through app/engine/drafts.py, ground rule 3)
or a "counter_bill" the owner makes at the till (movements.apply_bill). No agent can reach either.

A LangGraph graph is a flow chart in code: NODES are steps (plain functions that take the state
and return the parts they change); EDGES say which step comes next; a CONDITIONAL edge picks the
next step from the state, like the router above.
"""

from pathlib import Path
from typing import Any, Callable, TypedDict

from langgraph.graph import END, START, StateGraph

from app.agents import morning_brief, owner_assistant, sales_sync, stock_in
from app.engine import drafts, movements
from app.llm import chat


class ShopState(TypedDict, total=False):
    """Everything one event carries through the graph."""
    event: dict            # what came in: {"type": "message" | "bill" | "counter_bill" | "nightly" | "approve" | "skip"}
    chat_fn: Callable      # the AI caller (tests pass a fake one)
    db_path: Path | None   # which database (tests use a temporary one)
    intent: str            # for messages: question / sale / wastage / other
    items: list            # for sale / wastage messages: what the AI read
    reply: str             # text for the owner
    drafts: list           # drafts created by this event
    details: dict          # extra results (tool calls, the approval result, the agents' facts)
    history: list          # chat history after this message
    usage: dict            # AI tokens and cost for this event


def _add_usage(state: ShopState, usage: dict) -> dict:
    """Running total of AI cost for this event."""
    total = dict(state.get("usage") or {"prompt_tokens": 0, "completion_tokens": 0, "cost_usd": 0.0})
    for key in ("prompt_tokens", "completion_tokens", "cost_usd"):
        total[key] = total.get(key, 0) + (usage or {}).get(key, 0)
    return total


# ------------------------------------------------------------ nodes (one step each)

def understand(state: ShopState) -> dict:
    """Message: ask Sales Sync's reader whether it is a question, a sale, wastage or other."""
    read = sales_sync.understand(state["event"]["text"], state["chat_fn"])
    return {"intent": read["intent"], "items": read["items"], "usage": _add_usage(state, read["usage"])}


def answer_question(state: ShopState) -> dict:
    """Question: the Owner Assistant answers with its read-only tools."""
    event = state["event"]
    result = owner_assistant.answer(event["text"], event.get("history"), state["chat_fn"], state.get("db_path"))
    return {"reply": result["reply"], "history": result["history"],
            "details": {"tool_calls": result["tool_calls"]}, "usage": _add_usage(state, result["usage"])}


def record_movement(state: ShopState) -> dict:
    """Sale or wastage: Sales Sync matches the products and saves a draft."""
    result = sales_sync.make_draft(state["intent"], state.get("items") or [], state.get("db_path"))
    return {"reply": result["reply"], "drafts": [result["draft"]] if result["draft"] else [],
            "details": {"unmatched": result["unmatched"]}}


def small_talk(state: ShopState) -> dict:
    """Greetings and anything else: say what the assistant can do."""
    return {"reply": "Namaste! Ask me about stock, sales, expiry or orders, tell me what sold or got spoiled, "
                     "or send a supplier bill photo."}


def read_bill(state: ShopState) -> dict:
    """Bill photo: Stock-In reads it and drafts the delivery."""
    event = state["event"]
    bill = stock_in.read_bill(event["image"], event.get("mime", "image/png"), state["chat_fn"])
    result = stock_in.make_draft(bill, state.get("db_path"))
    return {"reply": result["reply"], "drafts": [result["draft"]] if result["draft"] else [],
            "details": {"bill": {k: v for k, v in bill.items() if k != "usage"}},
            "usage": _add_usage(state, bill["usage"])}


def counter_sale(state: ShopState) -> dict:
    """Counter bill: the owner bills a customer; stock goes down straight away (all lines or none)."""
    event = state["event"]
    bill = movements.apply_bill(event["lines"], event.get("actor", "counter"), event.get("payment_mode", "Cash"),
                                db_path=state.get("db_path"))
    left = ", ".join(f"{l['product_name']} {l['closing_qty']} left" for l in bill["lines"])
    return {"reply": f"Bill {bill['bill_id']}: {bill['total_text']} ({bill['payment_mode']}). Stock now: {left}.",
            "details": bill}


def night_agents(state: ShopState) -> dict:
    """Nightly: run reorder, expiry & waste, data checker and insights."""
    results = morning_brief.run_night_agents(db_path=state.get("db_path"))
    made = [d for r in results for d in r["drafts"]]
    return {"drafts": made, "details": {"agents": results}}


def brief_writer(state: ShopState) -> dict:
    """Nightly: turn the agents' facts into the morning message."""
    brief = morning_brief.write_brief(state["details"]["agents"], state["chat_fn"], state.get("db_path"))
    return {"reply": brief["text"], "details": {**state["details"], "plain_brief": brief["plain"],
                                                "used_ai": brief["used_ai"]},
            "usage": _add_usage(state, brief["usage"])}


def approval_gate(state: ShopState) -> dict:
    """Approve / skip: the one place where a draft becomes a real change (or is dropped)."""
    event = state["event"]
    actor = event.get("actor", "owner")
    if event["type"] == "skip":
        result = drafts.skip_draft(event["draft_id"], actor, db_path=state.get("db_path"))
        return {"reply": f"{event['draft_id']} skipped. Nothing was changed.", "details": result}
    result = drafts.approve_draft(event["draft_id"], actor, event.get("changes"), db_path=state.get("db_path"))
    reply = f"{event['draft_id']} approved: {len(result['done'])} line(s) done."
    if result["left_out"]:
        reply += f" Left out: {', '.join(result['left_out'])}."
    for r in result["refused"]:
        reply += f"\n⚠ {r['product_name']}: {r['reason']}"
    return {"reply": reply, "details": result}


# ------------------------------------------------------------ routing (the conditional edges)

def route_event(state: ShopState) -> str:
    kind = state["event"].get("type")
    if kind not in ("message", "bill", "counter_bill", "nightly", "approve", "skip"):
        raise ValueError(f"Unknown event type: {kind!r}")
    return {"approve": "approval_gate", "skip": "approval_gate", "bill": "read_bill",
            "nightly": "night_agents", "message": "understand", "counter_bill": "counter_sale"}[kind]


def route_message(state: ShopState) -> str:
    return {"question": "answer_question", "sale": "record_movement",
            "wastage": "record_movement"}.get(state.get("intent"), "small_talk")


def build_graph():
    """Wire the nodes and edges together and compile the graph."""
    g = StateGraph(ShopState)
    for name, step in [("understand", understand), ("answer_question", answer_question),
                       ("record_movement", record_movement), ("small_talk", small_talk), ("read_bill", read_bill),
                       ("counter_sale", counter_sale),
                       ("night_agents", night_agents), ("brief_writer", brief_writer),
                       ("approval_gate", approval_gate)]:
        g.add_node(name, step)
    g.add_conditional_edges(START, route_event)
    g.add_conditional_edges("understand", route_message)
    g.add_edge("night_agents", "brief_writer")
    for last in ("answer_question", "record_movement", "small_talk", "read_bill", "counter_sale", "brief_writer",
                 "approval_gate"):
        g.add_edge(last, END)
    return g.compile()


GRAPH = build_graph()


def handle(event: dict, chat_fn: Callable = chat, db_path: Path | None = None) -> dict[str, Any]:
    """Send one event through the graph. Returns {"reply", "drafts", "details", "intent", "history", "usage"}."""
    state = GRAPH.invoke({"event": event, "chat_fn": chat_fn, "db_path": db_path})
    return {"reply": state.get("reply", ""), "drafts": state.get("drafts", []), "details": state.get("details", {}),
            "intent": state.get("intent"), "history": state.get("history"),
            "usage": state.get("usage") or {"prompt_tokens": 0, "completion_tokens": 0, "cost_usd": 0.0}}
