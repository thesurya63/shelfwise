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

**Owner's change (2026-12-11):** WhatsApp waits until a Meta developer account exists. The whole agent chain
was built next instead (phase 3 plus phase 4's bill and voice-note agents), shown in a local web app.

## Phase 3 — Morning brief, reorder and approval (week 3)

- [x] `engine/drafts.py` + `drafts` table: every agent action waits as a draft (Approve / change qty / Skip)
- [x] `agents/reorder.py`, `expiry_waste.py`, `data_checker.py`, `insights.py`: nightly run
- [x] `agents/morning_brief.py`: one short message from all four (plain version if the AI is unreachable)
- [x] `orchestrator/graph.py`: LangGraph routing + approval gate
- [x] Approving a draft creates the purchase order through `engine/orders.py`
- [x] `web/server.py` + `web/static/index.html`: chat, bill photos, brief and approvals in the browser
- [x] `evals/run_morning_brief.py`

**Gate:** the brief for 2026-11-30 mentions SC01, SC03, SC05, SC06, SC07, SC08; dead stock is never reordered.
**Passed 2026-12-11:** all 10 scenarios (SC01–SC10) in the brief, no invented numbers, ~$0.0015 per brief.
Dead stock KS103/KS104 is never drafted. 145 pytest tests green.

## Phase 4 — WhatsApp and less typing (weeks 4–5)

- [ ] WhatsApp Cloud API webhook (FastAPI) + message templates (waiting for the Meta developer account)
- [ ] Replies in Telugu, Tamil, Hindi, English (chat works; a Telugu question after a Tamil one got a Tamil reply)
- [x] `agents/stock_in.py`: read `bill_images/`, match to products, compare with the JSON answer keys
- [x] `agents/sales_sync.py`: parse text like `voice_note_samples.csv` into sale / wastage drafts
- [ ] Voice notes: turn the audio into text first (WhatsApp sends audio; the samples are already text)

**Gate:** bill reading ≥ 95% of lines correct on the 6 sample bills; all 8 voice samples parsed.
**Passed 2026-12-11 (the agent part):** bills 34/35 lines = 97% (the miss, an expiry year, is now flagged by a
date check); voice samples 8/8.

## Phase 5 — Dashboard (week 6)

- [x] Live dashboard: stock value, out / low, expiry, sales, approvals, orders; "what to order" list (2026-12-11)
- [x] Stock page refreshing every 3 s; counter Billing page (stock drops at once); Supplier bills page
- [ ] Fast / slow movers chart, wastage ₹ trend

## Owner's list (2026-12-12): reorder blind spot, units, less typing

- [x] 1. Open-order blind spot: alert even with an order on the way; chase overdue deliveries by supplier
- [x] 2. Units and prices: purchase unit, sale unit, conversion, cost / selling / MRP checked before saving
- [x] 2b. Read the shop's own billing software (2026-12-13): `app/importers/` + Import page. Purchase register ->
      new suppliers, new products and deliveries in one draft; sales register -> bills; closing stock -> report.
      Products page to add / edit products and supplier phones. `app/db/migrate.py` upgrades shop.db in place.
      **Check:** 251 pytest tests green; bills eval 35/35; morning brief 10/10 on three runs in a row.
- [ ] 3. Confirm before any stock change, with undo and a who-changed-what view
  - [x] `engine/history.py`: who-changed-what list + undo one change (same day, once, never erasing)
  - [x] History page in the app with an Undo button and a confirm box
- [ ] 4. Slow-mover status (no sales in 28 days, or more than 60 days of cover)
- [ ] 5. Less typing: WhatsApp / voice in Telugu, Tamil, Hindi, English; bill photos into purchase entries
- [ ] 6. Close the agent loop (2026-12-14): clock -> sense -> think -> draft -> tell -> owner -> act -> check -> learn
  - [x] `orchestrator/scheduler.py`: nightly run logged as 'loop_run'; replay of past mornings (time machine)
  - [x] `engine/outcomes.py`: score the replay against what really happened (stock-outs warned, days early)
        November result: 201 stock-outs, all warned ahead; 73% false alarms; about ₹84,442 of sales lost.
  - [x] `engine/risk.py`: ₹ at risk per warning; 30 Nov: 38 of 58 warnings are ₹0, top 10 hold 81% of the ₹
  - [x] Scheduler keeps both lists each morning: warned_skus (all, ~57) and told_skus (top 10 by ₹ at risk)
  - [x] Checker scores either list and adds '₹ caught'. November, A (all) vs B (top 10 by ₹):
        57 vs 10 warnings a morning; false alarms 73% vs 26%; lost ₹ warned 100% vs 76% (₹84,442 vs ₹64,430).
        B is mostly 'already empty' alarms (170 of 270); it misses ₹20,012, e.g. Sun Lite oil, atta.
  - [x] Warn before the shelf is empty: separate places for 5 'empty now' + 10 'running out soon'.
        November: ~14 warnings a morning; 84% of lost ₹ warned (₹70,701); false alarms 32%;
        175 warnings came true before the shelf emptied (was 74). 'Busy day' sales tried, did worse.
  - [x] Morning brief opens with 'Money at risk': total ₹, Empty now (5), Running out soon (10), each with
        its ₹ and next step (draft to approve / order due / supplier to call)
  - [ ] Dashboard: money-at-risk panel on top, 'watch' products listed below
  - [x] `orchestrator/clock.py`: runs the night once every real calendar day from 6:00, catches up, never
        twice a day; the button doesn't block it (owner's change, 2026-12-15)
  - [x] Clock switched on in the app (CLOCK=off turns it off); the button and the clock share one run path
        (scheduler.run_day, logged with who started it); dashboard shows 'Agents last ran ... next run'
  - [ ] After approval: supplier message drafted, sent on a second yes (console first, WhatsApp in phase 4)
    - [x] `engine/supplier_message.py`: one message per supplier, owner sends it and taps Sent (logged)
    - [x] "Send to suppliers" box on the Approvals page (Copy + Sent buttons)
- [ ] Then two weeks in one real shop. Ask it for one real export from its billing software first.

## First prompt for Claude Code

> Read CLAUDE.md, docs/ARCHITECTURE.md and docs/BUILD_PLAN.md. Then plan Phase 1 only: list the files you'll
> create and the tests you'll write. Wait for my OK before writing code.
