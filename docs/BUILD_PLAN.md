# Build plan

Each phase ends with a check that must pass before moving on. Week counts are estimates.

## Phase 1 — Engine and data (week 1, no LLM)

- [x] `app/db/schema.sql` + `connection.py` + `load_demo.py`: load all DS5 CSVs into `shop.db`
- [x] `app/engine/stock.py`: stock on a date, sales velocity, days of cover, reorder point, expiring batches
- [x] `app/engine/movements.py`: apply_sale / apply_receipt / apply_wastage, all logged
- [x] `app/engine/checks.py` and `orders.py` (count variance, price > MRP, duplicate lines, dead stock, overdue POs)
- [x] `app/engine/trends.py`: festival lift (SC09)
- [ ] `tests/test_engine.py`: stock balances for every SKU and day (not yet a test);
      [x] stock on 2026-11-29 matches `daily_stock.csv` for all 142 SKUs
- [x] `tests/test_scenarios.py`: the engine alone detects SC01–SC10

**Gate:** `pytest` green; all 10 planted problems found by code. **Passed 2026-12-08: 66 tests, SC01–SC10 all caught.**

## Phase 2 — Owner Assistant (week 2)

- [x] `engine/reports.py` + `engine/catalog.py`: sales total, top sellers, wastage, ₹ format, find by name
- [x] `llm.py`: one wrapper for the model (Claude Haiku 5.5 through OpenRouter)
- [x] `tools/registry.py`: expose engine functions as tools
- [x] `agents/owner_assistant.py`: Claude with tool use answers owner questions in plain words
- [x] `channels/console.py`: chat with the shop in the terminal, WhatsApp-style
- [x] `evals/run_owner_questions.py`: score against `owner_questions.csv`

**Gate:** 7/7 owner questions answered correctly; no number in an answer that didn't come from a tool.
**Passed 2026-12-10:** 7/7 on two runs in a row, no invented numbers, about $0.004 per full run. 94 pytest tests green.
Known gap for phase 4: a Telugu question after a Tamil one got a Tamil-style reply.

**Next (owner's choice):** WhatsApp comes straight after phase 2, before phase 3.

## Phase 3 — Morning brief, reorder and approval (week 3)

- [ ] `agents/reorder.py`, `expiry_waste.py`, `data_checker.py`: nightly run → one morning brief
- [ ] `orchestrator/graph.py`: LangGraph routing + approval gate (Approve / Edit / Skip)
- [ ] Approving a draft creates the purchase order through `engine/orders.py`

**Gate:** the brief for 2026-11-30 mentions SC01, SC03, SC05, SC06, SC07, SC08; dead stock is never reordered.

## Phase 4 — WhatsApp and less typing (weeks 4–5)

- [ ] WhatsApp Cloud API webhook (FastAPI) + message templates
- [ ] Replies in Telugu, Tamil, Hindi, English
- [ ] `agents/stock_in.py`: read `bill_images/`, match to products, compare with the JSON answer keys
- [ ] Voice notes: transcribe, then parse like `voice_note_samples.csv`

**Gate:** bill reading ≥ 95% of lines correct on the 6 sample bills; all 8 voice samples parsed.

## Phase 5 — Dashboard (week 6)

- [ ] Live dashboard: stock, expiry, reorder list, fast/slow movers, wastage ₹, orders

## First prompt for Claude Code

> Read CLAUDE.md, docs/ARCHITECTURE.md and docs/BUILD_PLAN.md. Then plan Phase 1 only: list the files you'll
> create and the tests you'll write. Wait for my OK before writing code.
