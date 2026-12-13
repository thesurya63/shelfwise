"""Read any billing-software export (CSV or Excel) into a header and clean rows.

Every program writes its reports a little differently, but only in three ways:
  1. where the table starts   -> title rows ("Purchase Register", the date range) sit above the header
  2. what the columns are called -> columns.py deals with that
  3. how values are written    -> "1,23,456.00", "30-Nov-26", "10 Pcs", "273.00/Pcs", "05/27"
This file handles 1 and 3. No AI: plain rules, so the same file always reads the same way.
"""

from datetime import date
from calendar import monthrange
from pathlib import Path
import csv
import re

import pandas as pd

# A header row must hold at least this many of these words (lower case) to count as the header.
HEADER_HINTS = ("date", "qty", "quantity", "item", "particulars", "rate", "price", "amount", "value",
                "invoice", "bill", "party", "supplier", "unit", "mrp", "vch", "voucher", "stock", "batch", "closing")
HEADER_MIN_HITS = 3
TOTAL_WORDS = ("grand total", "total", "sub total", "subtotal")
SCAN_ROWS = 30        # look for the header in the first 30 rows only

# Unit spellings used by Indian billing software -> one spelling each.
UNIT_NAMES = {
    "pcs": "pcs", "pc": "pcs", "piece": "pcs", "pieces": "pcs", "nos": "pcs", "no": "pcs", "no.": "pcs",
    "nos.": "pcs", "each": "pcs", "unit": "pcs", "units": "pcs",
    "kg": "kg", "kgs": "kg", "kilo": "kg", "kilogram": "kg",
    "g": "g", "gm": "g", "gms": "g", "gram": "g", "grams": "g",
    "l": "l", "ltr": "l", "ltrs": "l", "litre": "l", "liter": "l", "lt": "l",
    "ml": "ml", "pack": "pack", "pkt": "pack", "pkts": "pack", "packet": "pack", "packets": "pack",
    "bag": "bag", "bags": "bag", "box": "box", "boxes": "box", "ctn": "carton", "carton": "carton",
    "cartons": "carton", "case": "case", "cases": "case", "crate": "crate", "crates": "crate",
    "tray": "tray", "trays": "tray", "dozen": "dozen", "doz": "dozen", "bottle": "bottle", "btl": "bottle",
}


# ------------------------------------------------------------ reading the table

def _raw_grid(path: Path) -> pd.DataFrame:
    """The whole sheet as text cells, no header guessed yet."""
    suffix = path.suffix.lower()
    if suffix == ".csv":
        # The csv module, not pandas: title rows are often 1 cell wide and pandas would then drop
        # the wider rows below them. Excel on Windows saves CSV in cp1252, so fall back to it.
        for encoding in ("utf-8-sig", "cp1252"):
            try:
                with open(path, newline="", encoding=encoding) as f:
                    rows = list(csv.reader(f))
                break
            except UnicodeDecodeError:
                continue
        width = max((len(r) for r in rows), default=0)
        return pd.DataFrame([r + [""] * (width - len(r)) for r in rows], dtype=str)
    if suffix == ".xlsx":
        return pd.read_excel(path, header=None, dtype=str, keep_default_na=False, engine="openpyxl")
    if suffix == ".xls":
        raise ValueError("Old .xls files aren't supported yet: please export as .xlsx or .csv")
    raise ValueError(f"Please send a .csv or .xlsx export, not {suffix or 'this file'}")


def _is_header(cells: list[str]) -> bool:
    text = [c.strip().lower() for c in cells if c and c.strip()]
    hits = sum(any(h in c for h in HEADER_HINTS) for c in text)
    return hits >= HEADER_MIN_HITS


def _looks_like_names(cells: list[str]) -> bool:
    """Fallback header test for odd column names ('Dt', 'Ref', 'Article'): 3+ cells, none of them numbers."""
    text = [c.strip() for c in cells if c and c.strip()]
    return len(text) >= HEADER_MIN_HITS and all(to_number(c) is None and to_date(c) is None for c in text)


def _is_total(cells: list[str]) -> bool:
    first = next((c.strip().lower() for c in cells if c and c.strip()), "")
    return first in TOTAL_WORDS or first.startswith("grand total")


def read_table(path: Path | str) -> dict:
    """Open an export and return {"headers": [...], "rows": [{header: text}], "title": [...] }.

    Title rows above the header are kept in "title" (they often say the report name and dates).
    Blank rows are skipped and reading stops at a total row ("Grand Total"), which is not data.
    """
    path = Path(path)
    grid = _raw_grid(path).fillna("")
    cells = [[str(c).strip() for c in row] for row in grid.values.tolist()]

    start = next((i for i, row in enumerate(cells[:SCAN_ROWS]) if _is_header(row)), None)
    if start is None:                     # no familiar names: the first row that looks like names
        start = next((i for i, row in enumerate(cells[:SCAN_ROWS]) if _looks_like_names(row)), None)
    if start is None:
        raise ValueError("Couldn't find the column names in this file. Is it a register or stock report?")
    raw_headers = cells[start]
    keep = [i for i, h in enumerate(raw_headers) if h]           # drop unnamed empty columns
    headers = _unique([raw_headers[i] for i in keep])

    rows = []
    for row in cells[start + 1:]:
        if not any(row):
            continue
        if _is_total(row):
            break
        rows.append({h: (row[i] if i < len(row) else "") for h, i in zip(headers, keep)})
    title = [" ".join(c for c in row if c) for row in cells[:start] if any(row)]
    return {"headers": headers, "rows": rows, "title": title, "file": path.name}


def _unique(names: list[str]) -> list[str]:
    """Make repeated column names unique: Qty, Qty -> Qty, Qty (2)."""
    seen: dict[str, int] = {}
    result = []
    for n in names:
        seen[n] = seen.get(n, 0) + 1
        result.append(n if seen[n] == 1 else f"{n} ({seen[n]})")
    return result


# ------------------------------------------------------------ cleaning values

def to_number(text) -> float | None:
    """'₹1,23,456.00' -> 123456.0, '273.00/Pcs' -> 273.0, '(-)500' -> -500.0. Blank -> None."""
    if text is None:
        return None
    s = str(text).strip()
    if not s or s in ("-", "--"):
        return None
    negative = s.startswith("(-)") or (s.startswith("(") and s.endswith(")")) or s.startswith("-")
    s = s.split("/")[0]                                   # '273.00/Pcs' -> '273.00'
    s = re.sub(r"(?i)rs\.?|inr|₹|\s(cr|dr)$", "", s)
    s = re.sub(r"[^\d.]", "", s)                          # drop commas, spaces, brackets, signs
    if not s or s.count(".") > 1:
        return None
    value = float(s)
    return -value if negative else value


MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct",
                                      "nov", "dec"), start=1)}


def to_date(text) -> date | None:
    """Day-first dates as Indian software writes them -> date. Blank or unreadable -> None.

    '30-11-2026', '30/11/26', '30-Nov-2026', '30-Nov-26', '2026-11-30' and Excel dates all work.
    """
    if text is None or str(text).strip() == "":
        return None
    s = str(text).strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}( 00:00:00)?", s):           # ISO, or Excel's date cell
        return date.fromisoformat(s[:10])
    m = re.fullmatch(r"(\d{1,2})[-/. ]([A-Za-z]{3})[A-Za-z]*[-/. ,]+(\d{2,4})", s)
    if m:
        day, month, year = int(m[1]), MONTHS.get(m[2].lower()), int(m[3])
    else:
        m = re.fullmatch(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{2,4})", s)
        if not m:
            return None
        day, month, year = int(m[1]), int(m[2]), int(m[3])
    if year < 100:
        year += 2000
    try:
        return date(year, month, day) if month else None
    except ValueError:
        return None


def to_expiry(text) -> date | None:
    """Expiry as medicine and grocery bills print it: a full date, or 'MM/YY' (= the last day of that month)."""
    full = to_date(text)
    if full:
        return full
    m = re.fullmatch(r"(\d{1,2})[-/.](\d{2,4})", str(text or "").strip())
    if not m:
        return None
    month, year = int(m[1]), int(m[2])
    year += 2000 if year < 100 else 0
    if not 1 <= month <= 12:
        return None
    return date(year, month, monthrange(year, month)[1])


def to_unit(text) -> str | None:
    """'Nos' -> 'pcs', 'KGS' -> 'kg', 'Ctn' -> 'carton'. An unknown unit is kept, in lower case."""
    s = str(text or "").strip().lower().rstrip(".")
    if not s:
        return None
    return UNIT_NAMES.get(s, UNIT_NAMES.get(s + ".", s))


def split_qty(text) -> tuple[float | None, str | None]:
    """'10 Pcs' -> (10.0, 'pcs'), '2 Bag' -> (2.0, 'bag'), '12' -> (12.0, None), '1,200 Nos' -> (1200.0, 'pcs')."""
    s = str(text or "").strip()
    m = re.fullmatch(r"\(?(-?[\d,]*\.?\d+)\)?\s*([A-Za-z.]*)", s)
    if not m:
        return None, None
    return to_number(m[1]), to_unit(m[2]) if m[2] else None

