"""Tests for the Import and Products web addresses (app/web/import_routes.py, product_routes.py).

Run with:   python -m pytest tests/test_web_import.py -v
"""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.db.load_demo import load_demo
from app.web import server

SAMPLES = Path(__file__).parent / "samples"


def fake_ai(answer: dict):
    def chat(messages, tools, force_tool):
        return {"tool_calls": [{"arguments": json.dumps(answer)}], "usage": {}}
    return chat


@pytest.fixture
def client(tmp_path, monkeypatch):
    db = tmp_path / "shop.db"
    load_demo(db)
    monkeypatch.setattr(server, "DB_PATH", db)
    monkeypatch.setattr(server, "CHAT_FN", fake_ai({}))
    return TestClient(server.app)


def test_preview_upload_finds_the_columns(client):
    with open(SAMPLES / "busy_purchases.xlsx", "rb") as f:
        r = client.post("/api/import/preview", data={"kind": "purchases"}, files={"file": ("busy.xlsx", f)})
    body = r.json()
    assert r.status_code == 200 and body["missing"] == [] and body["rows"] == 8
    assert body["mapping"]["doc_no"] == "Vch/Bill No" and body["source"] == "known names"


def test_import_sample_makes_a_draft_then_approval_adds_stock(client):
    preview = client.post("/api/import/preview", data={"kind": "purchases", "sample": "vyapar_purchases.csv"}).json()
    r = client.post("/api/import", data={"kind": "purchases", "sample": "vyapar_purchases.csv",
                                         "mapping": json.dumps(preview["mapping"])})
    draft = r.json()["draft"]
    assert draft["kind"] == "import"
    approved = client.post(f"/api/drafts/{draft['draft_id']}/approve", json={"changes": {}}).json()
    assert "11 line(s) done" in approved["reply"]
    # the layout was remembered: the next preview of this file uses the saved profile
    again = client.post("/api/import/preview", data={"kind": "purchases", "sample": "vyapar_purchases.csv"}).json()
    assert again["source"] == "saved profile"
    # and the new products / supplier show up on the Products page
    assert any(p["product_name"] == "Gold Drop Groundnut Oil 1L" for p in client.get("/api/products").json())
    assert any(s["supplier_name"] == "Sri Krishna Agencies" for s in client.get("/api/suppliers").json())


def test_stock_report_and_bad_requests(client):
    preview = client.post("/api/import/preview", data={"kind": "stock", "sample": "tally_stock.xlsx"}).json()
    report = client.post("/api/import", data={"kind": "stock", "sample": "tally_stock.xlsx",
                                              "mapping": json.dumps(preview["mapping"])}).json()["report"]
    assert [d["sku_id"] for d in report["differences"]] == ["KS041", "KS105"]
    assert client.post("/api/import/preview", data={"kind": "stock", "sample": "../../.env"}).status_code == 404
    assert client.post("/api/import/preview", data={"kind": "gold"}).status_code == 400
    r = client.post("/api/import", data={"kind": "sales", "sample": "vyapar_sales.csv", "mapping": "{}"})
    assert r.status_code == 400 and "Still missing" in r.json()["detail"]
    r = client.post("/api/import/preview", data={"kind": "sales"}, files={"file": ("bill.pdf", b"%PDF")})
    assert r.status_code == 400


def test_ask_ai_fills_missing_columns(client, tmp_path, monkeypatch):
    odd = tmp_path / "odd.csv"
    odd.write_text("Dt,Ref,Vendor A/c,Article,Pcs,Cost Each\n30/11/26,A1,Annapurna Wholesale Traders,Atta,10,273\n",
                   encoding="utf-8")
    monkeypatch.setattr(server, "CHAT_FN", fake_ai({"doc_no": "Ref", "party": "Vendor A/c", "item_name": "Article",
                                                    "qty": "Pcs", "rate": "Cost Each"}))
    with open(odd, "rb") as f:
        r = client.post("/api/import/suggest", data={"kind": "purchases", "mapping": json.dumps({"date": "Dt"})},
                        files={"file": ("odd.csv", f)})
    assert r.json()["missing"] == [] and r.json()["mapping"]["qty"] == "Pcs"


def test_products_page_edits_go_through_the_checks(client):
    bad = client.post("/api/products/KS022", json={"selling_price_inr": 999})
    assert bad.status_code == 400 and "MRP" in bad.json()["detail"]
    ok = client.post("/api/products/KS022", json={"selling_price_inr": 290})
    assert ok.status_code == 200
    phone = client.post("/api/suppliers/SUP06/phone", json={"phone": "98480 22338"})
    assert phone.status_code == 200
    chase = client.get("/api/overview").json()["overview"]["chase"]
    assert chase[0]["phone"] == "+919848022338"
    added = client.post("/api/suppliers", json={"supplier_name": "Fresh Farms"})
    assert added.json()["supplier_id"] == "SUP07"
