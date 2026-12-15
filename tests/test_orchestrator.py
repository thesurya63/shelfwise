"""Tests for the orchestrator graph and the web server, with a fake AI (no cost).

Run with:   python -m pytest tests/test_orchestrator.py -v
"""

import json

import pytest
from fastapi.testclient import TestClient

from app.db.load_demo import load_demo
from app.engine import drafts
from app.orchestrator.graph import handle
from app.web import server


def fake_ai(intent="question", items=None, answer="8 in system."):
    """A pretend model that knows which job it is being asked to do."""
    def chat_fn(messages, tools=None, force_tool=None):
        usage = {"prompt_tokens": 10, "completion_tokens": 5, "cost_usd": 0.0001}
        if force_tool == "read_message":
            args = json.dumps({"intent": intent, "items": items or []})
            return {"content": None, "usage": usage, "tool_calls": [{"id": "r", "name": force_tool, "arguments": args}]}
        return {"content": answer, "tool_calls": [], "usage": usage}
    return chat_fn


@pytest.fixture()
def db(tmp_path):
    path = tmp_path / "shop.db"
    load_demo(path)
    return path


def test_question_goes_to_owner_assistant(db):
    result = handle({"type": "message", "text": "How much oil?"}, fake_ai(), db)
    assert result["intent"] == "question" and result["reply"] == "8 in system."
    assert result["history"][-1] == {"role": "assistant", "content": "8 in system."}
    assert result["usage"]["cost_usd"] == pytest.approx(0.0002)       # reader + assistant


def test_sale_becomes_a_draft_not_a_change(db):
    result = handle({"type": "message", "text": "chhe cheeni bike"}, fake_ai("sale", [{"product": "sugar", "qty": 6}]), db)
    assert result["intent"] == "sale" and result["drafts"][0]["kind"] == "sale"
    assert drafts.list_drafts(db_path=db)[0]["status"] == "Pending"


def test_greeting_gets_help_text(db):
    assert "Namaste" in handle({"type": "message", "text": "hi"}, fake_ai("other"), db)["reply"]


def test_approve_and_skip_go_through_the_gate(db):
    d1 = handle({"type": "message", "text": "x"}, fake_ai("sale", [{"product": "sugar", "qty": 1}]), db)["drafts"][0]
    d2 = handle({"type": "message", "text": "x"}, fake_ai("sale", [{"product": "sugar", "qty": 1}]), db)["drafts"][0]
    assert "approved: 1 line(s) done" in handle({"type": "approve", "draft_id": d1["draft_id"]}, fake_ai(), db)["reply"]
    assert "skipped" in handle({"type": "skip", "draft_id": d2["draft_id"]}, fake_ai(), db)["reply"]


def test_unknown_event_refused(db):
    with pytest.raises(ValueError):
        handle({"type": "dance"}, fake_ai(), db)


def test_nightly_writes_brief_and_drafts(db):
    result = handle({"type": "nightly"}, fake_ai(answer="Good morning!"), db)
    assert result["reply"] == "Good morning!" and len(result["drafts"]) == 5
    assert result["details"]["used_ai"]


# ------------------------------------------------------------ web server

@pytest.fixture()
def client(db, monkeypatch):
    monkeypatch.setattr(server, "DB_PATH", db)
    monkeypatch.setattr(server, "CHAT_FN", fake_ai("sale", [{"product": "sugar", "qty": 2}]))
    return TestClient(server.app)


def test_web_page_and_shop_info(client):
    assert "Shop assistant" in client.get("/").text
    assert client.get("/static/app.js").status_code == 200
    assert client.get("/api/shop").json()["today"] == "2026-11-30"
    assert len(client.get("/api/demo-bills").json()) == 6


def test_web_refuses_paths_outside_the_bill_folder(client):
    assert client.get("/api/demo-bills/..%2F..%2F.env").status_code == 404
    assert client.post("/api/bill", files={"photo": ("a.txt", b"hi", "text/plain")}).status_code == 400


def test_web_message_then_approve_with_change(client):
    reply = client.post("/api/message", json={"text": "do cheeni bike"}).json()
    draft_id = reply["drafts"][0]["draft_id"]
    assert [d["draft_id"] for d in client.get("/api/drafts").json()] == [draft_id]
    done = client.post(f"/api/drafts/{draft_id}/approve", json={"changes": {"0": 1}}).json()
    assert done["details"]["done"][0]["qty"] == 1
    assert client.get("/api/drafts").json() == []
    assert client.post(f"/api/drafts/{draft_id}/skip").status_code == 400      # already decided


def test_web_reset_reloads_the_shop(client):
    client.post("/api/message", json={"text": "do cheeni bike"})
    assert client.post("/api/reset").json()["rows"]["products"] == 142
    assert client.get("/api/drafts").json() == []


def test_web_counter_bill_and_live_stock(client):
    preview = client.post("/api/counter-bill/preview", json={"lines": [{"sku_id": "KS007", "qty": 2}]}).json()
    assert preview["lines"][0]["left_after"] == 6
    reply = client.post("/api/counter-bill", json={"lines": [{"sku_id": "KS007", "qty": 2}], "payment_mode": "Cash"}).json()
    assert reply["details"]["bill_id"] == "BL006170" and "6 left" in reply["reply"]
    milk = next(s for s in client.get("/api/stock").json() if s["sku_id"] == "KS007")
    assert milk["on_hand"] == 6
    assert client.get("/api/movements").json()[0]["stock_now"] == 6
    too_many = client.post("/api/counter-bill", json={"lines": [{"sku_id": "KS007", "qty": 99}]})
    assert too_many.status_code == 400 and "only 6" in too_many.json()["detail"]
    assert client.post("/api/counter-bill", json={"lines": [{"sku_id": "KS007", "qty": 0}]}).status_code == 422


def test_web_dashboard_deliveries_and_brief(client):
    dash = client.get("/api/overview").json()
    assert dash["overview"]["products"] == 142 and len(dash["restock"]) == 58
    assert len(client.get("/api/deliveries?limit=3").json()) == 3
    made = client.post("/api/brief").json()
    assert client.get("/api/brief").json()["reply"] == made["reply"]


# ------------------------------------------------------------ the nightly clock in the app

def test_web_last_run_before_and_after_the_button(client):
    before = client.get("/api/last-run").json()
    assert before["last"] is None and not before["ran_today"] and before["run_at"] == "06:00"
    assert isinstance(before["due_now"], bool)
    assert client.get("/api/brief").json() == {"reply": None}

    made = client.post("/api/brief").json()
    assert made["made_for"] == "2026-11-30" and made["drafts"]          # the night ran and drafted orders
    after = client.get("/api/last-run").json()
    assert after["last"]["by"] == "button" and not after["ran_today"]     # the button doesn't stop the clock
    assert after["last"]["drafts_made"] == len(made["drafts"]) and after["pending_drafts"] >= len(made["drafts"])
    assert client.get("/api/brief").json()["reply"] == made["reply"]    # kept in the log, survives a restart


def test_tests_never_start_the_clock(client):
    assert client.get("/api/last-run").json()["clock_on"] is False


# ------------------------------------------------------------ history and undo in the app

def test_web_history_and_undo_a_counter_bill(client):
    client.post("/api/counter-bill", json={"lines": [{"sku_id": "KS007", "qty": 2}], "payment_mode": "Cash"})
    rows = client.get("/api/history?day=today").json()
    sale = next(r for r in rows if r["type"] == "sale")
    assert sale["can_undo"] and sale["shelf_change"] == -2 and sale["product_name"] == "Homogenised Toned Milk"

    done = client.post(f"/api/history/{sale['event_id']}/undo").json()
    assert done["undone"][0]["stock_now"] == 8 and done["reply"].startswith("Undone:")
    milk = next(s for s in client.get("/api/stock").json() if s["sku_id"] == "KS007")
    assert milk["on_hand"] == 8

    again = client.post(f"/api/history/{sale['event_id']}/undo")
    assert again.status_code == 400 and "Already undone" in again.json()["detail"]
    assert client.get("/api/history?actor=owner").json()[0]["type"] == "undo"      # who fixed it, on record


def test_web_history_filters_by_day(client):
    assert client.get("/api/history?day=2026-11-01").json() == []                # nothing was changed that day
    assert client.post("/api/history/999999/undo").status_code == 400


# ------------------------------------------------------------ send to suppliers in the app

def test_web_supplier_message_after_approval(client):
    from app.engine import orders
    from app.web import server
    assert client.get("/api/supplier-messages").json() == []               # fresh shop: nothing to tell
    po = orders.draft_purchase_order("KS018", "reorder", db_path=server.DB_PATH)["po_id"]
    orders.approve_purchase_order(po, "owner", db_path=server.DB_PATH)

    [msg] = client.get("/api/supplier-messages").json()
    assert msg["supplier_name"] == "Ravi Vegetable Mandi" and "Tomato - Hybrid: 9 kg" in msg["text"]

    sent = client.post("/api/supplier-messages/sent", json={"supplier_id": "SUP05", "po_ids": [po]})
    assert sent.json()["reply"].startswith("Marked as sent to Ravi Vegetable Mandi")
    assert client.get("/api/supplier-messages").json() == []
    again = client.post("/api/supplier-messages/sent", json={"supplier_id": "SUP05", "po_ids": [po]})
    assert again.status_code == 400 and "Nothing waiting" in again.json()["detail"]
