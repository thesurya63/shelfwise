# Architecture

Full plan: "Grocery Retail Agents — Orchestration Plan v2" (https://claude.ai/artifact/9iazGZqikGU2GNfYxmmcWP)

## Flow

```
Events                      Orchestrator (LangGraph)          Agents                     Engine + DB
-------                     ------------------------          ------                     -----------
Sale (POS / voice note) ─┐                                 ┌─ Sales Sync              ┌─ app/engine/stock.py
Supplier bill photo ─────┼──► route event ──► agent ──────►├─ Stock-In                 │  (all maths, all writes,
Owner message / approval ┤    wait for approval            ├─ Catalog Matcher          │   every change logged)
Schedule (daily, weekly) ┘                                 ├─ Owner Assistant          └─ SQLite: shop.db
                                                           ├─ Reorder
                                                           ├─ Expiry & Waste                 │
                                                           ├─ Data Checker                   ▼
                                                           └─ Insights           WhatsApp (local language)
                                                                                 Live dashboard
```

## Folder layout

```
app/
  config.py            AS_OF date (from .env), paths, owner's rule numbers (dead stock, cover days,
                       sales-speed window)
  db/
    schema.sql         tables: products, suppliers, sales_lines, daily_stock, purchase_orders,
                       goods_received, stock_batches, wastage_log, stock_counts, event_log
    connection.py      connect(): opens shop.db with foreign keys on; used by every file that touches the DB
    load_demo.py       loads data/demo_kirana/*.csv into shop.db
  engine/
    stock.py           READ ONLY: stock_on(sku, date), sales_velocity(sku, days), days_of_cover,
                       reorder_point, at_or_below_reorder_point, batches_expiring(within_days)
    movements.py       the only code that changes stock: apply_sale, apply_receipt, apply_wastage
                       (each change also written to event_log)
    orders.py          reads: open_orders, overdue_orders, supplier_lateness, suggested_order_qty,
                       reorder_candidates; writes (logged): draft_purchase_order,
                       approve_purchase_order, skip_purchase_order (Draft -> Open / Cancelled)
    checks.py          READ ONLY problem finders: count_variances, price_above_mrp,
                       duplicate_bill_lines, dead_stock, is_dead_stock (orders.py uses it)
    trends.py          READ ONLY: sales_per_day, sales_lift, festival_lift (festival dates in config)
    reports.py         READ ONLY owner summaries: daily_sales, top_sellers, wastage_for_month,
                       format_inr (₹1,23,456.00), parse_day ('yesterday' -> date)
    catalog.py         READ ONLY: find_products('Sun Lite oil') -> KS041 (word matching)
  llm.py               the only file that calls the AI model (OpenRouter); chat() returns a plain dict
  tools/
    registry.py        TOOLS (11 read-only tool schemas) + run_tool(); results carry ready totals and ₹ text
  agents/
    owner_assistant.py answer(question, history): the tool-use loop (built in phase 2)
    later: reorder.py expiry_waste.py data_checker.py insights.py stock_in.py catalog_matcher.py sales_sync.py
  orchestrator/
    graph.py           LangGraph: event -> router -> agent -> approval gate -> output
  channels/
    console.py         WhatsApp simulator in the terminal (phase 1–3)
    whatsapp_cloud.py  real WhatsApp Cloud API (phase 4)
  prompts/             one .txt per agent (owner_assistant.txt: rules — numbers only from tools, short replies)
tests/
  test_db.py           demo data loads fully: row counts, links, nothing forbidden loaded
  test_engine.py       stock balance, velocity, reorder maths
  test_movements.py    sales, receipts, wastage: stock changes, batches, logging, refusals
  test_checks.py       each check finds exactly its planted problem (SC01, SC02, SC06, SC07)
  test_orders.py       overdue, late suppliers, order quantity, SC10's 40, Draft -> approve / skip
  test_trends.py       festival lift: SC09's staples ~2x before Diwali
  test_scenarios.py    every row in test_scenarios.csv must be caught
  test_reports.py      Q02, Q03, Q06 numbers; ₹ grouping; product search
  test_tools.py        every owner question's numbers are in a tool result; tools never write
  test_owner_assistant.py  agent loop with a FAKE model (no API cost)
evals/
  run_owner_questions.py   asks owner_questions.csv to the REAL model; checks correct + no invented numbers
```

## Key decisions

- Deterministic engine + LLM on top: the LLM can't change a number, only explain it.
- Approval gate in the orchestrator: Reorder and Expiry produce drafts; only an owner "Approve" event releases them.
- One database and one set of agents serve both WhatsApp and the dashboard, so they always agree.
- Model choice: a smaller, cheaper Claude model for routing and simple answers; a larger one only for bill
  reading and multi-step reasoning. Decide after measuring cost on the evals.
