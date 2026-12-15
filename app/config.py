"""Settings shared by every part of the app: "today", file paths and the owner's rule numbers.

Keep every setting here so a number is changed in one place only.
Secrets and per-computer values come from the `.env` file (see `.env.example`).
"""

from datetime import date, time
from pathlib import Path
import os

from dotenv import load_dotenv

# ---------------------------------------------------------------- paths
# Build every path from this file's location, not the current folder,
# so the app works no matter which folder you run it from.
PROJECT_ROOT: Path = Path(__file__).resolve().parent.parent
DATA_DIR: Path = PROJECT_ROOT / "data" / "demo_kirana"   # read-only source CSVs
DB_PATH: Path = PROJECT_ROOT / "app" / "db" / "shop.db"   # generated, kept out of git
LOG_DIR: Path = PROJECT_ROOT / "logs"                     # generated, kept out of git

# Read .env (if it exists) into environment variables. Missing .env is fine:
# the defaults below are used instead.
load_dotenv(PROJECT_ROOT / ".env")

# ---------------------------------------------------------------- "today"
DEFAULT_AS_OF = "2026-11-30"  # the day after the demo data ends (29 Nov 2026)


def get_as_of() -> date:
    """Return the date the agents treat as "today".

    Read from AS_OF_DATE in .env, else 2026-11-30. We never use the computer's
    clock, because the demo shop's data stops on 29 Nov 2026.
    """
    text = os.getenv("AS_OF_DATE") or DEFAULT_AS_OF
    return date.fromisoformat(text)


AS_OF: date = get_as_of()

# ---------------------------------------------------------------- owner's rules
# Dead stock: still on the shelf, but fewer than 10 sold in the last 90 days.
DEAD_STOCK_MAX_SOLD: int = 10
DEAD_STOCK_WINDOW_DAYS: int = 90

# Extra days of stock a reorder adds on top of what sells before delivery.
# Perishables get less, because extra milk or bread just spoils.
COVER_DAYS_PERISHABLE: int = 3
COVER_DAYS_OTHER: int = 7

# Sales speed is averaged over the last 28 days (4 full weeks), which smooths out
# busy and quiet weekdays.
VELOCITY_WINDOW_DAYS: int = 28

# Count gaps: mark "recheck" when at least 3 units, or at least 25% of system stock, don't match.
COUNT_RECHECK_MIN_UNITS: int = 3
COUNT_RECHECK_MIN_SHARE: float = 0.25

# Selling above MRP: look at bill lines from the last 7 days.
MRP_CHECK_WINDOW_DAYS: int = 7

# A supplier is "unreliable" when at least 20% of its deliveries arrived after the expected date.
LATE_SUPPLIER_SHARE: float = 0.20

# Festivals the shop plans for. Add next year's dates here (e.g. Pongal, Ugadi, Diwali 2027).
FESTIVAL_DAYS: dict[str, date] = {
    "Diwali 2026": date(2026, 11, 8),
}
# How many days before a festival the rush is measured over.
FESTIVAL_DAYS_BEFORE: int = 9

# ---------------------------------------------------------------- AI model (phase 2)
# We reach Claude through OpenRouter. The key itself is read from .env (OPENROUTER_API_KEY)
# only when a message is sent, so tests and the engine never need it.
OPENROUTER_BASE_URL: str = "https://openrouter.ai/api/v1"
LLM_MODEL: str = os.getenv("OPENROUTER_MODEL") or "anthropic/claude-haiku-5.5"
SHOP_NAME: str = "Sri Balaji Kirana Stores"   # the shop: used in supplier messages and the brief
APP_NAME: str = "ShelfWise"                   # the app: shown big in the top bar; one app, many shops later

# ---------------------------------------------------------------- agents (phase 3)
# Expiry alerts: perishables (milk, bread) are warned 3 days ahead, because they normally live
# only a few days. Packaged goods are warned 7 days ahead: a packet that close to its date is
# unusual and sells slowly, so it needs moving to the front or a discount.
EXPIRY_ALERT_DAYS_PERISHABLE: int = 3
EXPIRY_ALERT_DAYS_OTHER: int = 7

# Festival planning: sales groups that sold at least this many times their normal pace before
# the last festival are named in the brief as "stock up before the next one".
FESTIVAL_LIFT_HIGHLIGHT: float = 2.0

# The nightly clock (app/orchestrator/clock.py): from this time of the morning, on the computer's clock,
# the night agents run once for the shop's day. The clock only decides WHEN to wake up; WHICH day the
# agents work on is still AS_OF above. Change it with NIGHTLY_RUN_AT=05:30 in .env.
NIGHTLY_RUN_AT: time = time.fromisoformat(os.getenv("NIGHTLY_RUN_AT") or "06:00")
# How often the clock checks whether the morning run is due.
CLOCK_CHECK_MINUTES: int = 10

# The language the morning brief is written in (the owner can also chat in any language).
OWNER_LANGUAGE: str = os.getenv("OWNER_LANGUAGE") or "English"

# Bill reading: a line's qty x rate may differ from its printed amount by rounding only.
BILL_AMOUNT_TOLERANCE_INR: float = 0.5

# ------------------------------------------------------------ importing from the shop's software
# A new supplier found in an import gets this delivery time until the owner changes it.
NEW_SUPPLIER_LEAD_DAYS: int = 2
# A new product whose export has no MRP: suggest selling price = cost x (1 + this margin). Shown as a
# warning, so the owner checks it before approving.
IMPORT_SUGGESTED_MARGIN: float = 0.15
# A new product is marked perishable if its expiry is this many days or fewer after delivery.
IMPORT_PERISHABLE_DAYS: int = 30
