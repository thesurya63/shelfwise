"""Web addresses for fixing and following up changes: the History page and "Send to suppliers".

    GET  /api/history                who changed what, newest first (filters: day, sku, actor)
    POST /api/history/{id}/undo      undo ONE change of today (a whole bill, a delivery, wastage, an order)
    GET  /api/supplier-messages      one order message per supplier, for the owner to send themselves
    POST /api/supplier-messages/sent the owner says it went out: logged, leaves the list
These are the owner's own actions, so they go straight to the engine (engine/history.py and
engine/supplier_message.py), which logs them. The app never sends a message itself.
"""

from datetime import date

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app import config
from app.engine import history, supplier_message

router = APIRouter()


def _db():
    from app.web import server          # read at call time, so tests can swap the database
    return server.DB_PATH


def _do(action, *args):
    """Run an engine call; its refusal becomes a clear 400 message on the page."""
    try:
        return action(*args, db_path=_db())
    except ValueError as problem:
        raise HTTPException(status_code=400, detail=str(problem))


@router.get("/api/history")
def change_history(day: str | None = None, sku: str | None = None, actor: str | None = None,
                   limit: int = 100) -> list[dict]:
    """day: 'today' for the shop's current day, a date like 2026-11-30, or empty for every day."""
    shop_day = config.AS_OF if day == "today" else (date.fromisoformat(day) if day else None)
    return history.history(shop_day, sku or None, actor or None, min(limit, 500), db_path=_db())


@router.post("/api/history/{event_id}/undo")
def undo_change(event_id: int) -> dict:
    """The owner confirmed an undo on the History page."""
    return _do(history.undo, event_id, "owner")


@router.get("/api/supplier-messages")
def supplier_messages() -> list[dict]:
    """Approved orders not yet told to the supplier, as one ready message per supplier. Nothing is sent."""
    return supplier_message.messages_to_send(db_path=_db())


class SentBody(BaseModel):
    supplier_id: str
    po_ids: list[str]


@router.post("/api/supplier-messages/sent")
def supplier_message_sent(body: SentBody) -> dict:
    return _do(supplier_message.mark_sent, body.supplier_id, body.po_ids, "owner")
