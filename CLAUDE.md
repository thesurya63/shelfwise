# CLAUDE.md — Inventory Agents (grocery / kirana)

We are building AI inventory agents for Indian grocery and kirana shops. Owners get alerts and answers on
WhatsApp in their own language; bigger shops also get a live dashboard. Read `docs/ARCHITECTURE.md` and
`docs/BUILD_PLAN.md` before starting any task.

## Ground rules (do not break)

1. **Maths lives in code, never in prompts.** Stock levels, sales velocity, reorder points, expiry days and
   money are computed by Python functions in `app/engine/`. The LLM only picks tools, reads their results and
   explains them.
2. **Agents never write to the database directly.** They call engine functions (`apply_sale`, `apply_receipt`,
   `apply_wastage`, `create_purchase_order`), and every change is logged.
3. **Nothing is ordered, sent or deleted without owner approval.** Draft only, then wait for an approval event.
4. **All money is INR (₹).** Column names end in `_inr`. Show ₹ with Indian digit grouping (₹1,23,456).
5. **"Today" is configurable.** Default `AS_OF = 2026-11-30` (the day after the demo data ends). Never use the
   system clock in agent logic.
6. **`data/` is read-only.** Load it into SQLite; never edit the CSVs or workbooks.
7. **Tests before done.** Run `pytest` and the eval script; a task is done only when they pass.
8. **Secrets** (API keys, WhatsApp tokens) go in `.env`, never in code or git.

## Data

- Main demo data: `data/demo_kirana/` (DS5, 142 products, 1 Sep – 29 Nov 2026). Start here.
- Test material in the same folder: `test_scenarios.csv` (10 planted problems + expected behaviour),
  `owner_questions.csv` (expected answers), `voice_note_samples.csv`, `bill_images/` (+ JSON answer keys).
- `sim_unmet_demand.csv` is simulation-only truth; agents must not read it.
- DS1–DS4 (`data/clean/`) are for extra testing only.

## Stack

Python 3.11+, SQLite (Postgres later), pandas, pytest, LangGraph for orchestration, Claude (Haiku 5.5) through
OpenRouter for the LLM (`openai` package; all calls go through `app/llm.py`), FastAPI for webhooks later. WhatsApp starts as a console simulator (`app/channels/console.py`)
and moves to the WhatsApp Cloud API in phase 4.

## Build one step at a time — the owner is learning

Never build everything at once. The owner wants to understand each piece before the next one is built.
Work in this loop, **one file per step**:

1. **Explain first (theory, before any code).** Say which file comes next and why it comes now. Explain the idea
   behind it in plain words — e.g. "a reorder point is the stock level at which you must order so you don't run
   out before the supplier delivers" — with a small example from the demo shop's data.
2. **Show the plan for that one file:** the functions it will have and what each does, in one line each.
3. **Wait for the owner's OK.** Do not write code until they say go.
4. **Write only that one file** (plus its test file if the step needs one). Keep it small.
5. **Explain what was written** (see the next section), then run its test and show the result.
6. **Stop and wait.** Ask if they have questions. Move to the next file only when they say "next".

Other rules for learning:

- Build in dependency order: a file only uses files that already exist and were already explained.
- If a step needs a new concept (SQL, a LangGraph node, tool calling, an API), teach that concept briefly first.
- Prefer clear, slightly longer code over short, clever code. Add short comments that explain *why*, not *what*.
- When the owner asks "why", answer the theory before changing anything.
- Never skip ahead, combine several files into one step, or "quickly also add" something not agreed.

## After every file you create or edit — explain it

The owner of this repo is learning, so every time you create or change a file, explain it in plain words.
For each file, give:

1. **Path** — where it lives, e.g. `app/engine/stock.py`
2. **What it is** — one sentence on its job in the system
3. **What code it holds** — the main functions or classes, one line each, in simple words
   (e.g. `stock_on(sku, date)` — returns how many units of a product were on the shelf on that date)
4. **How it connects** — which files call it and which files it uses
5. **How to check it** — the command or test that proves it works

End every task with a **short summary**:

- What was built or changed (2–4 bullets)
- Files created / edited / deleted (a list of paths)
- Test results (passed / failed, with numbers)
- What comes next

Use plain words, not jargon. If a term is unavoidable (e.g. "foreign key"), explain it in half a sentence.

## Keep the project folder clean

The folder must stay tidy and predictable. Follow this structure and nothing else:

```
inventory agent/
├── CLAUDE.md            rules for Claude Code (this file)
├── README.md            what the project is and how to run it
├── requirements.txt     Python packages
├── .env.example         names of secrets needed (no real values)
├── .gitignore           keeps .env, shop.db, caches and venv out of git
├── docs/                ARCHITECTURE.md, BUILD_PLAN.md, and notes written while building
├── data/                read-only source data — never edit
│   ├── raw/  clean/  demo_kirana/
├── spreadsheets/        read-only Excel workbooks — never edit
├── scripts/             data-preparation scripts only (already written)
├── app/                 all application code (layout in docs/ARCHITECTURE.md)
├── tests/               pytest tests, one file per area
└── evals/               scripts that score the agents against the test files
```

Rules:

1. **Every new file goes in its proper folder.** No code, notes or test files in the project root.
2. **No stray files.** No `test2.py`, `new_stock.py`, `old_*.py`, `backup/`, `temp/`, copies or scratch files.
   Edit the real file instead. If something must be thrown away, delete it and say so in the summary.
3. **Generated files stay out of sight:** the database goes in `app/db/shop.db`, logs in `logs/`, and all of these
   (plus `__pycache__/`, `.venv/`, `.env`) are listed in `.gitignore`.
4. **Clear names:** lowercase with underscores (`expiry_waste.py`), named after what they do.
5. **One job per file.** If a file grows past ~300 lines or does two jobs, propose splitting it first.
6. **Before creating a new folder,** say why it's needed and get the owner's OK.
7. **Keep `README.md` and `docs/ARCHITECTURE.md` up to date** whenever a folder or main file is added.

## Style

Small functions with type hints and docstrings. One agent per file in `app/agents/`. Keep prompts in
`app/prompts/` as text files. Prefer plain, readable code over clever code.
