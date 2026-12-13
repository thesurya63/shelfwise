"""Web addresses for importing the shop's own billing-software exports (the Import page).

    GET  /api/import/samples      the sample exports in tests/samples (for trying it out)
    POST /api/import/preview      read a file: its columns, our guess for each, first rows
    POST /api/import/suggest      ask the AI to fill the columns we couldn't find (costs a little)
    POST /api/import              with the owner's confirmed columns: make the import draft
                                  (purchases / sales) or the closing-stock comparison (stock)
A file comes either as an upload (`file`) or as a sample's name (`sample`). Nothing is saved
from the file itself: it is read, turned into a draft, and thrown away.
"""

import json
from pathlib import Path
import tempfile

from fastapi import APIRouter, File, Form, HTTPException, UploadFile

from app import config
from app.importers import columns, purchases, sales, stock_check
from app.importers.read_file import read_table

router = APIRouter()
SAMPLES_DIR: Path = config.PROJECT_ROOT / "tests" / "samples"
ALLOWED = (".csv", ".xlsx")
MAX_FILE_BYTES = 5 * 1024 * 1024
PREVIEW_ROWS = 5


def _server():
    """The server module, read at call time, so tests can swap its database and AI."""
    from app.web import server
    return server


def _fail(problem: Exception) -> HTTPException:
    return HTTPException(status_code=400, detail=str(problem))


async def _table(file: UploadFile | None, sample: str | None) -> dict:
    """Read an uploaded export, or a named sample, into a table."""
    if sample:
        allowed = {p.name: p for p in SAMPLES_DIR.iterdir() if p.suffix in ALLOWED}
        if sample not in allowed:                       # only names from the folder: no ../../ paths
            raise HTTPException(status_code=404, detail="No such sample file")
        return read_table(allowed[sample])
    if file is None:
        raise HTTPException(status_code=400, detail="Choose a file first")
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in ALLOWED:
        raise HTTPException(status_code=400, detail="Please export the report as .csv or .xlsx")
    data = await file.read(MAX_FILE_BYTES + 1)
    if len(data) > MAX_FILE_BYTES:
        raise HTTPException(status_code=400, detail="File is larger than 5 MB")
    temp = tempfile.NamedTemporaryFile(suffix=suffix, delete=False)
    try:
        temp.write(data)
        temp.close()
        table = read_table(temp.name)
    finally:
        Path(temp.name).unlink(missing_ok=True)
    table["file"] = file.filename
    return table


def _kind(kind: str) -> str:
    if kind not in columns.FIELDS:
        raise HTTPException(status_code=400, detail="Kind must be purchases, sales or stock")
    return kind


@router.get("/api/import/samples")
def samples() -> list[str]:
    return sorted(p.name for p in SAMPLES_DIR.iterdir() if p.suffix in ALLOWED)


@router.post("/api/import/preview")
async def preview(kind: str = Form(...), file: UploadFile | None = File(None), sample: str | None = Form(None)) -> dict:
    kind = _kind(kind)
    try:
        table = await _table(file, sample)
        found = columns.find_mapping(kind, table["headers"], _server().DB_PATH)
    except ValueError as problem:
        raise _fail(problem)
    return {"file": table["file"], "title": table["title"], "headers": table["headers"], "rows": len(table["rows"]),
            "sample_rows": table["rows"][:PREVIEW_ROWS], "fields": columns.FIELDS[kind],
            "required": columns.REQUIRED[kind], **found}


@router.post("/api/import/suggest")
async def suggest(kind: str = Form(...), mapping: str = Form("{}"), file: UploadFile | None = File(None),
                  sample: str | None = Form(None)) -> dict:
    kind = _kind(kind)
    try:
        table = await _table(file, sample)
        current = columns.check_mapping(kind, table["headers"], json.loads(mapping))["mapping"]
        added = columns.suggest_with_ai(kind, table["headers"], table["rows"], current, _server().CHAT_FN)
    except ValueError as problem:
        raise _fail(problem)
    except RuntimeError as problem:                      # e.g. no API key
        raise HTTPException(status_code=503, detail=str(problem))
    return {"suggested": added, **columns.check_mapping(kind, table["headers"], {**current, **added})}


@router.post("/api/import")
async def run_import(kind: str = Form(...), mapping: str = Form(...), remember: bool = Form(True),
                     file: UploadFile | None = File(None), sample: str | None = Form(None)) -> dict:
    kind = _kind(kind)
    db = _server().DB_PATH
    try:
        table = await _table(file, sample)
        checked = columns.check_mapping(kind, table["headers"], json.loads(mapping))
        if checked["missing"]:
            raise ValueError("Still missing: " + ", ".join(checked["missing"]))
        if remember:
            columns.save_profile(kind, table["headers"], checked["mapping"], db_path=db)
        if kind == "stock":
            return {"kind": kind, "report": stock_check.compare(table, checked["mapping"], db_path=db)}
        builder = purchases if kind == "purchases" else sales
        result = builder.build_draft(table, checked["mapping"], db_path=db)
    except ValueError as problem:
        raise _fail(problem)
    return {"kind": kind, **result}
