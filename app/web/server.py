"""The web app's server: a small FastAPI program the browser page talks to.

It is only a doorway. Every action becomes an EVENT for the orchestrator (app/orchestrator/graph.py),
exactly like WhatsApp messages will later, so the web page and WhatsApp always behave the same.

Run:   python -m app.web.server       then open http://127.0.0.1:8000
It listens on 127.0.0.1 only (this computer), because there is no login yet.

Addresses ("endpoints") the page uses:
    GET  /                          the page itself (app/web/static/index.html, style.css, app.js)
    GET  /api/overview              dashboard: headline numbers, what to order, latest stock changes
    GET  /api/stock                 every product's stock now (the Stock page refreshes this every few seconds)
    GET  /api/movements             latest sales / deliveries / wastage (the live feed)
    POST /api/counter-bill/preview  price a bill before charging (nothing is sold)
    POST /api/counter-bill          owner bills a customer at the counter -> stock goes down at once
    GET  /api/deliveries            past supplier deliveries (the Supplier bills page)
    GET  /api/brief                 the last morning brief (POST /api/brief makes a new one)
    POST /api/message               owner's chat message      -> question / sale / wastage
    POST /api/bill                  uploaded bill photo       -> Stock-In draft
    GET  /api/demo-bills            the 6 sample bills;  GET /api/demo-bills/{name} shows one
    POST /api/demo-bills/{name}     read a sample bill        -> Stock-In draft
    POST /api/brief                 run the night agents now  -> morning brief + drafts
    GET  /api/drafts                drafts waiting for approval
    POST /api/drafts/{id}/approve   owner approves (optionally with changed quantities)
    POST /api/drafts/{id}/skip      owner skips
    POST /api/reset                 reload the demo shop (undo everything done in the app)
    /api/import...                  importing the shop's own software exports   (import_routes.py)
    /api/products, /api/suppliers   the Products page                           (product_routes.py)

On start it first brings shop.db up to date with schema.sql, keeping all data (app/db/migrate.py).
"""

from pathlib import Path

import uvicorn
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app import config
from app.agents import stock_in
from app.db import migrate
from app.db.load_demo import load_demo
from app.engine import drafts, overview
from app.llm import chat
from app.orchestrator.graph import handle
from app.web import import_routes, product_routes

STATIC_DIR: Path = Path(__file__).parent / "static"
DEMO_BILLS_DIR: Path = config.DATA_DIR / "bill_images"
MAX_PHOTO_BYTES = 5 * 1024 * 1024        # 5 MB is plenty for a phone photo of a bill

# Tests replace these two with a fake AI and a temporary database.
CHAT_FN = chat
DB_PATH: Path | None = None

app = FastAPI(title=f"{config.SHOP_NAME} - inventory agent")
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
app.include_router(import_routes.router)
app.include_router(product_routes.router)


@app.middleware("http")
async def always_fresh_page(request, call_next):
    """Make the browser check for a newer page / script / style each time (a cheap 304 if unchanged),
    so after an update the owner never runs old JavaScript against the new server."""
    response = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-cache"
    return response
LAST_BRIEF: dict = {}       # the latest morning brief, kept while the server runs so the popup can show it again


class Message(BaseModel):
    text: str
    history: list[dict] = []


class BillLine(BaseModel):
    sku_id: str
    qty: int = Field(gt=0)


class CounterBill(BaseModel):
    lines: list[BillLine]
    payment_mode: str = "Cash"


class Approval(BaseModel):
    changes: dict[int, int] = {}     # {line number: new quantity}; 0 leaves a line out


def _run(event: dict) -> dict:
    """Send one event to the orchestrator; turn engine refusals into a clear 400 error for the page."""
    try:
        return handle(event, CHAT_FN, DB_PATH)
    except ValueError as problem:
        raise HTTPException(status_code=400, detail=str(problem))
    except RuntimeError as problem:                   # e.g. OPENROUTER_API_KEY missing
        raise HTTPException(status_code=503, detail=str(problem))


@app.get("/")
def page() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/shop")
def shop() -> dict:
    return {"shop_name": config.SHOP_NAME, "today": config.AS_OF.isoformat(), "model": config.LLM_MODEL}


@app.get("/api/overview")
def dashboard() -> dict:
    return {"overview": overview.shop_overview(db_path=DB_PATH), "restock": overview.restock_needs(db_path=DB_PATH),
            "movements": overview.recent_movements(10, db_path=DB_PATH)}


@app.get("/api/stock")
def stock_left() -> list[dict]:
    return overview.stock_list(db_path=DB_PATH)


@app.get("/api/movements")
def movements_feed(after_id: int = 0, limit: int = 20) -> list[dict]:
    return overview.recent_movements(min(limit, 100), after_id, DB_PATH)


@app.post("/api/counter-bill/preview")
def counter_bill_preview(body: CounterBill) -> dict:
    try:
        return overview.price_bill([line.model_dump() for line in body.lines], db_path=DB_PATH)
    except ValueError as problem:
        raise HTTPException(status_code=400, detail=str(problem))


@app.post("/api/counter-bill")
def counter_bill(body: CounterBill) -> dict:
    return _run({"type": "counter_bill", "lines": [line.model_dump() for line in body.lines],
                 "payment_mode": body.payment_mode})


@app.get("/api/deliveries")
def deliveries(limit: int = 20) -> list[dict]:
    return overview.recent_deliveries(min(limit, 100), DB_PATH)


@app.post("/api/message")
def message(body: Message) -> dict:
    if not body.text.strip():
        raise HTTPException(status_code=400, detail="Empty message")
    return _run({"type": "message", "text": body.text.strip(), "history": body.history[-10:]})


@app.post("/api/bill")
async def upload_bill(photo: UploadFile = File(...)) -> dict:
    try:
        mime = stock_in.image_type(photo.filename or "")
    except ValueError as problem:
        raise HTTPException(status_code=400, detail=str(problem))
    image = await photo.read(MAX_PHOTO_BYTES + 1)
    if len(image) > MAX_PHOTO_BYTES:
        raise HTTPException(status_code=400, detail="Photo is larger than 5 MB")
    return _run({"type": "bill", "image": image, "mime": mime})


def _demo_bill(name: str) -> Path:
    """Only names from the sample-bill folder are allowed (stops paths like ../../.env)."""
    allowed = {p.name: p for p in DEMO_BILLS_DIR.glob("*.png")}
    if name not in allowed:
        raise HTTPException(status_code=404, detail="No such sample bill")
    return allowed[name]


@app.get("/api/demo-bills")
def demo_bills() -> list[str]:
    return sorted(p.name for p in DEMO_BILLS_DIR.glob("*.png"))


@app.get("/api/demo-bills/{name}")
def demo_bill_image(name: str) -> FileResponse:
    return FileResponse(_demo_bill(name))


@app.post("/api/demo-bills/{name}")
def read_demo_bill(name: str) -> dict:
    return _run({"type": "bill", "image": _demo_bill(name).read_bytes(), "mime": "image/png"})


@app.get("/api/brief")
def last_brief() -> dict:
    return LAST_BRIEF or {"reply": None}


@app.post("/api/brief")
def brief() -> dict:
    result = _run({"type": "nightly"})
    LAST_BRIEF.clear()
    LAST_BRIEF.update({"reply": result["reply"], "usage": result["usage"], "made_for": config.AS_OF.isoformat()})
    return result


@app.get("/api/drafts")
def pending_drafts(status: str = "Pending") -> list[dict]:
    return drafts.list_drafts(status or None, DB_PATH)


@app.post("/api/drafts/{draft_id}/approve")
def approve(draft_id: str, body: Approval) -> dict:
    return _run({"type": "approve", "draft_id": draft_id, "changes": body.changes})


@app.post("/api/drafts/{draft_id}/skip")
def skip(draft_id: str) -> dict:
    return _run({"type": "skip", "draft_id": draft_id})


@app.post("/api/reset")
def reset() -> dict:
    counts = load_demo(DB_PATH or config.DB_PATH)
    LAST_BRIEF.clear()
    return {"reply": "Demo shop reloaded: every change made in the app is undone.", "rows": counts}


if __name__ == "__main__":
    for change in migrate.upgrade(actor="server start"):
        print("Database upgraded:", change)
    uvicorn.run(app, host="127.0.0.1", port=8000)
