"""Web addresses for the Products page: the owner adds or edits products and suppliers.

    GET  /api/products                    every product with units, prices and supplier
    POST /api/products                    add a product (every check in products.py must pass)
    POST /api/products/{sku}              change some fields of a product
    GET  /api/suppliers                   every supplier with phone and GST number
    POST /api/suppliers                   add a supplier
    POST /api/suppliers/{id}/phone        save a supplier's phone (shown in "Chase late deliveries")
These are the owner's own edits, so they go straight to the engine (and are logged there with
actor "owner"), like a bill at the counter. Agents can't reach these addresses.
"""

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.engine import products

router = APIRouter()


def _db():
    from app.web import server          # read at call time, so tests can swap the database
    return server.DB_PATH


class Phone(BaseModel):
    phone: str


def _do(action, *args):
    """Run an engine call; its refusal becomes a clear 400 message on the page."""
    try:
        return action(*args, db_path=_db())
    except ValueError as problem:
        raise HTTPException(status_code=400, detail=str(problem))


@router.get("/api/products")
def all_products() -> list[dict]:
    return products.list_products(_db())


@router.post("/api/products")
def add_product(body: dict) -> dict:
    return _do(products.add_product, body, "owner")


@router.post("/api/products/{sku}")
def edit_product(sku: str, body: dict) -> dict:
    return _do(products.update_product, sku, body, "owner")


@router.get("/api/suppliers")
def all_suppliers() -> list[dict]:
    return products.list_suppliers(_db())


@router.post("/api/suppliers")
def add_supplier(body: dict) -> dict:
    return _do(products.add_supplier, body, "owner")


@router.post("/api/suppliers/{supplier_id}/phone")
def save_phone(supplier_id: str, body: Phone) -> dict:
    return _do(products.set_supplier_phone, supplier_id, body.phone, "owner")
