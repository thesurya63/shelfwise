# Architecture

Full plan: "Grocery Retail Agents — Orchestration Plan v2" (https://claude.ai/artifact/9iazGZqikGU2GNfYxmmcWP)

## Flow

```
Events                      Orchestrator (LangGraph)          Agents                     Engine + DB
-------                     ------------------------          ------                     -----------
Sale (POS / voice note) ─┐                                 ┌─ Sales Sync              ┌─ app/engine/stock.py
Billing-software export ─┤  (Import page -> app/importers -> one import draft) ─────────►│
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
                       goods_received, stock_batches, wastage_log, stock_counts, event_log, drafts,
                       import_profiles, external_items, imported_lines
    connection.py      connect(): opens shop.db with foreign keys on; used by every file that touches the DB
    load_demo.py       loads data/demo_kirana/*.csv into a FRESH shop.db (throws the old one away)
    migrate.py         upgrade(): brings an existing shop.db up to schema.sql keeping all data (backup
                       shop.db.bak first, one transaction, logged); the web server runs it on start
  engine/
    stock.py           READ ONLY: stock_on(sku, date), sales_velocity(sku, days), days_of_cover,
                       reorder_point, at_or_below_reorder_point, batches_expiring(within_days)
    movements.py       the only code that changes stock: apply_sale, apply_bill (counter bill, all lines or
                       none), apply_receipt, apply_wastage (each change also written to event_log)
    orders.py          reads: open_orders, overdue_orders, supplier_lateness, suggested_order_qty,
                       reorder_candidates; writes (logged): draft_purchase_order,
                       approve_purchase_order, skip_purchase_order (Draft -> Open / Cancelled)
    checks.py          READ ONLY problem finders: count_variances, price_above_mrp,
                       duplicate_bill_lines, dead_stock, is_dead_stock (orders.py uses it)
    trends.py          READ ONLY: sales_per_day, sales_lift, festival_lift (festival dates in config)
    reports.py         READ ONLY owner summaries: daily_sales, top_sellers, wastage_for_month,
                       format_inr (₹1,23,456.00), parse_day ('yesterday' -> date)
    outcomes.py        READ ONLY checker: were the agents right? stock_outs (lost sales ₹), score_warnings
                       (catch rate, days early, false alarms, ₹ caught) on either list of a scheduler
                       replay (all flagged / top told), delivery_outcomes
    history.py         who changed what (history) and undo of ONE change, same shop day only: never erase,
                       always reverse (a whole bill, a delivery still on the shelf, wastage, an order)
    supplier_message.py after approval: ONE order message per supplier, in the supplier's units, for the
                       owner to send (the app never sends); mark_sent logs it so it leaves the list
    risk.py            READ ONLY ₹ at risk per warning: days_until_refill, money_at_risk,
                       ranked_warnings (5 'empty now' + 10 'running out soon' told, the rest 'watch')
    catalog.py         READ ONLY: find_products('Sun Lite oil') -> KS041 (word matching);
                       best_match() picks ONE product for agents (brand, bill price, stock, best seller)
    products.py        add / edit a product (units, conversion, prices checked first; logged with
                       old and new values), add_supplier (GSTIN checked), supplier phones,
                       to_sale_units (2 bags -> 50 kg), list_products / list_suppliers for the Products page
    overview.py        READ ONLY, fast, for the web pages: stock_list, restock_needs, shop_overview,
                       recent_movements (live feed), recent_deliveries, price_bill (bill total before charging)
    drafts.py          the approval gate: create_draft, list_drafts, approve_draft (runs the engine), skip_draft;
                       an 'import' draft is run by importers/apply.py
  importers/           reading the shop's OWN billing software (Tally, Marg, Busy, Vyapar, GoFrugal, ...)
    read_file.py       any .csv / .xlsx export -> header + rows; finds the header under title rows, stops at
                       Grand Total; to_number('1,23,456.00'), to_date (day-first), split_qty('10 Pcs'), units
    columns.py         which column is which: saved profile -> known names -> AI hint (owner confirms);
                       standard_lines() turns rows into clean lines (plain code, no AI)
    matching.py        their item -> our product: learned code/name, exact full name, sure best_match, else NEW;
                       dedupe keys so the same export never imports twice
    purchases.py       purchase register -> one import draft: new suppliers, new products (pre-filled), deliveries
    sales.py           sales register -> one import draft of bills (Cash / UPI / Card / Credit)
    stock_check.py     their closing stock vs ours: a differences report, never changes stock
    apply.py           runs an approved import draft in order, filling in new IDs (S1 -> SUP07, P1 -> KS143)
  llm.py               the only file that calls the AI model (OpenRouter); chat() returns a plain dict
  tools/
    registry.py        TOOLS (11 read-only tool schemas) + run_tool(); results carry ready totals and ₹ text
  agents/
    owner_assistant.py answer(question, history): the tool-use loop (phase 2)
    reorder.py         night: drafts one order per supplier, warns about late suppliers (no AI)
    expiry_waste.py    night: near-expiry alerts, removal draft for expired batches, month's wastage (no AI)
    data_checker.py    night: shelf-count gaps, above-MRP sales, duplicate bill lines (no AI)
    insights.py        night: yesterday's sales, dead stock, festival lesson (no AI)
    morning_brief.py   opens with 'money at risk' (risk.py: 5 empty + 10 running out, ₹ and next step each),
                       collects the four, AI writes one short message (plain version if AI is down)
    sales_sync.py      AI reads "bees doodh bike" -> code matches products -> sale / wastage draft
    stock_in.py        AI reads a bill photo -> code matches lines, checks sums & dates -> receipt draft
  orchestrator/
    graph.py           LangGraph: handle(event) -> router -> agent -> reply; approve/skip -> approval gate;
                       counter_bill -> movements.apply_bill (the owner's own sale, no draft needed)
    scheduler.py       the alarm clock: run_day() runs the night agents + brief and logs 'loop_run';
                       run_range() replays past mornings on rewound copies (never sees the future,
                       never touches shop.db) and saves them to logs/replay_<start>_<end>.json
    clock.py           the nightly clock: from 6:00 (config.NIGHTLY_RUN_AT) runs run_day once every real
                       calendar day for the shop day (AS_OF); catches up if the PC was off, never twice a
                       day; the button doesn't block it; start() checks every 10 minutes
                       (started by web/server.py; GET /api/last-run feeds the dashboard's 'agents last ran')
  channels/
    console.py         chat in the terminal (phase 2)
    whatsapp_cloud.py  real WhatsApp Cloud API (later: needs a Meta developer account)
  web/
    server.py          FastAPI: the browser page's doorway; turns every click into an orchestrator event;
                       upgrades shop.db on start; tells the browser never to keep a stale page
    import_routes.py   /api/import/... : preview a file, ask the AI about columns, make the import draft
    product_routes.py  /api/products, /api/suppliers : the owner's own edits, straight to engine/products.py
    history_routes.py  /api/history (+ undo), /api/supplier-messages (+ sent): History page and Send to suppliers
    static/index.html  page layout: Dashboard, Stock, Billing, Supplier bills, Import, Products, Approvals,
                       History; ✦ chat button; brief popup
    static/style.css   looks
    static/app.js      talking to the server, switching pages, live refresh, chat, brief popup
    static/pages/      one file per page: common.js (shared helpers, chase box), dashboard.js, stock.js,
                       billing.js, bills.js, import.js, products.js, approvals.js (draft cards + Send to suppliers),
                       history.js (who changed what + Undo with a confirm, via /api/history)
  prompts/             one .txt per AI job: owner_assistant, morning_brief, sales_sync, stock_in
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
  test_drafts.py       approval gate: nothing changes until approve; change qty; skip; blocked; logged
  test_night_agents.py every planted scenario reaches the brief through the right agent; brief opens
                       with money at risk (₹4,405 on 15 products on 30 Nov, next step per product)
  test_sales_sync.py   product matching and sale / wastage drafts
  test_stock_in.py     all 35 sample bill lines match; duplicate bills blocked; sums and dates checked
  test_orchestrator.py graph routing and the web server (fake model)
  test_clock.py        5:59 no / 6:00 yes; once per real day; catch-up at 9:30 runs once; the button never
                       blocks the clock; a broken night is reported, not crashed
  test_scheduler.py    replay can't see the future or change shop.db; 30 Nov replay = real night; run is logged;
                       each morning keeps both lists (all warned, top 10 told) with ₹ at risk
  test_outcomes.py     hand-checked cases: bread warned 16 Nov, out 17 Nov; false alarm; already out; deliveries;
                       list A vs list B on the same mornings; ₹ caught
  test_history.py      undo a bill/delivery/wastage/order; refused if already undone, partly sold or yesterday
  test_supplier_message.py one message per supplier, crates not units, sent once, drafts/cancelled left out
  test_risk.py         30 Nov: milk ₹891 at risk, biscuits ₹0 'watch'; 5 empty + 10 soon = ₹4,405 of ₹4,884
  test_overview.py     counter bill lowers stock at once (8 -> 6), all-or-nothing; stock list; what to order
  test_products.py     product / supplier checks: units, prices, MRP, GSTIN, phone, logging
  test_migrate.py      an old-layout shop.db is upgraded with every row kept; twice = no change
  test_import_read.py  numbers, dates, units; 4 software layouts read the same; columns, AI hint (fake), profiles
  test_import_drafts.py purchases / sales / stock check -> drafts; approval; dedupe; units; free goods
  test_web_import.py   Import and Products web addresses
  samples/             generated exports (Tally, Marg, Busy, Vyapar styles); remake with
                       python -m scripts.make_import_samples
evals/                     (these use the REAL model and cost a little; each uses a temporary shop copy)
  run_owner_questions.py   7 owner questions: correct + no invented numbers
  run_morning_brief.py     brief mentions all 10 planted scenarios + no invented numbers
  run_voice_notes.py       8 messages in 4 languages -> right kind, products and quantities
  run_bills.py             6 bill photos -> >= 95% of lines fully right
```

## Key decisions

- Approval gate (built): agents only call drafts.create_draft. The only code path that runs
  apply_sale / apply_receipt / apply_wastage / approve_purchase_order for an agent is drafts.approve_draft,
  reached only by an owner's "approve" event. A bill whose invoice was already entered is blocked.
- A counter bill is the owner's own action, so it changes stock at once (no draft). Agents can never make one.
- Shops that already bill on a computer don't type twice: their export becomes ONE import draft. Reading the
  file is plain code; the AI may only suggest which column is which, and the owner confirms it once per layout.
  An unsure product match is never used: it becomes a new product with a "maybe it is…" hint. Units are only
  converted with the product's own conversion; an unknown unit is left out, never guessed.
- Night agents use no AI at all; the AI only rewrites their sentences as one message, and the eval checks
  every number in it came from them.

- Deterministic engine + LLM on top: the LLM can't change a number, only explain it.
- Approval gate in the orchestrator: Reorder and Expiry produce drafts; only an owner "Approve" event releases them.
- One database and one set of agents serve both WhatsApp and the dashboard, so they always agree.
- Model choice: a smaller, cheaper Claude model for routing and simple answers; a larger one only for bill
  reading and multi-step reasoning. Decide after measuring cost on the evals.
