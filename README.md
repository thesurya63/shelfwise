# Grocery Inventory Data Pack

Sample and learning data for building inventory agents for supermarkets, kirana stores and food shops.
**All money is in Indian rupees (₹).**
Full guide: https://claude.ai/artifact/2hcEqCJDcJDMc3GerpBWDb

## Set up and run (Windows PowerShell)

```powershell
python -m venv .venv                  # make the project's private Python folder (once)
.venv\Scripts\Activate.ps1            # switch it on (every new terminal)
pip install -r requirements.txt       # install the packages
copy .env.example .env                # then put your real values in .env
python -m app.db.load_demo            # build app/db/shop.db from data/demo_kirana/
python -m pytest                      # run the tests (plain "pytest" can't find the app/ folder)
python -m app.channels.console        # chat with the shop (needs OPENROUTER_API_KEY); add --debug to see tools + cost
python -m evals.run_owner_questions   # score the AI on the 7 owner questions (costs about $0.004)
python -m app.web.server              # the web app: open http://127.0.0.1:8000 (chat, bills, brief, approvals)
                                       # while it is open, the night agents run by themselves from 06:00
python -m evals.run_morning_brief     # brief catches all 10 planted problems (~$0.002)
python -m evals.run_voice_notes       # 8 owner messages in 4 languages (~$0.002)
python -m evals.run_bills             # 6 supplier bill photos, gate 95% of lines (~$0.004)
python -m app.db.migrate              # upgrade an existing shop.db to the latest tables, keeping its data
python -m app.orchestrator.scheduler  # tonight's run: agents + brief + drafts, logged (schedule it nightly)
python -m app.orchestrator.scheduler --replay 2026-11-01 2026-11-29   # replay past mornings, free, to logs/
python -m app.engine.outcomes logs/replay_2026-11-01_2026-11-29.json   # score it: caught, false alarms, lost ₹
python -m scripts.make_import_samples # remake the sample billing-software exports in tests/samples/
```

**Shops that already bill on a computer:** open the web app's **Import** page, export the purchase or sales
register from Tally / Marg / Busy / Vyapar / GoFrugal / myBillBook as .xlsx or .csv, and read it in. The app
shows which column it thinks is which (confirm once; it remembers), then makes ONE draft on the Approvals page:
new suppliers, new products and deliveries, or the day's bills. Nothing changes until you approve.

**Fixing a mistake:** the **History** page lists who changed what. A bill, delivery, wastage entry or order
made today can be undone there (one click, then confirm). Nothing is erased: the undo is added as its own
entry, so the history always shows the mistake and who fixed it. Older mistakes need a stock count.

**Telling suppliers:** after you approve orders, the Approvals page shows one ready message per supplier
(in the supplier's units, with the delivery date and payment terms). The app never sends it: copy it into
WhatsApp or SMS yourself, then tap **Sent ✓** so the app records that the supplier was told.

Rules for building are in `CLAUDE.md`; design in `docs/ARCHITECTURE.md`; phases in `docs/BUILD_PLAN.md`.

## Datasets

| # | Workbook | Shape | Clean rows | Real? |
|---|---|---|---|---|
| DS1 | spreadsheets/DS1_Store_Daily_Inventory.xlsx | Daily store x SKU time series | 14,611 | Synthetic |
| DS2 | spreadsheets/DS2_SKU_Stock_Snapshot.xlsx | One-table stock snapshot with reorder + expiry | 990 | Synthetic |
| DS3 | spreadsheets/DS3_Grocery_Ops_Relational.xlsx | Products, suppliers, stock movements, sales + Reorder Planner | 10k / 2k / 20k / 20k | Synthetic |
| DS4 | spreadsheets/DS4_India_Product_Master.xlsx | BigBasket food catalogue | 12,207 | Real (scraped, ~2021) |
| **DS5** | **spreadsheets/DS5_Demo_Kirana_Store.xlsx** | **Demo kirana: 142 real products, 90 days of bills, stock, deliveries, expiry, counts** | **18k bill lines** | **Real products, simulated shop** |

**Use DS5 to build and demo the agents.** DS1–DS4 are for extra testing.

## DS5 — Demo Kirana Store (`data/demo_kirana/`)

- Sri Balaji Kirana Stores (fictional): 142 BigBasket products, 6 suppliers, 1 Sep – 29 Nov 2026, Diwali spike (8 Nov).
- "Today" for the agents is **30 Nov 2026**.
- Tables: products, suppliers, sales_lines, daily_stock, purchase_orders, goods_received, stock_batches, wastage_log, stock_counts.
- Test material: `test_scenarios.csv` (10 planted problems), `owner_questions.csv` (expected answers), `voice_note_samples.csv` (EN/HI/TA/TE), `bill_images/` (6 supplier invoices + JSON answer keys).
- `sim_unmet_demand.csv` is simulation-only (lost sales a real shop can't see).

## Currency

- DS2 was in US$; converted at ₹95.6 per US$ (mid-market rate, late Nov 2026).
- DS1 and DS3 stated no currency; their price columns are labelled ₹.
- DS4 and DS5 are natively ₹.

## Folders

- `data/raw/` - untouched source files
- `data/clean/` - cleaned CSVs for DS1–DS4 + `cleaning_log.csv`
- `data/demo_kirana/` - DS5 CSVs, shop profile, bill images
- `app/` - the agents' code (layout in `docs/ARCHITECTURE.md`); `app/config.py` holds "today" and the rule numbers
- `scripts/clean_pipeline.py` - raw -> clean: `python scripts/clean_pipeline.py data/raw data/clean`
- `scripts/build_workbooks.py` - clean -> DS1–DS4 Excel
- `scripts/build_demo_kirana.py` - builds DS5: `python scripts/build_demo_kirana.py data/raw data/demo_kirana`
- `scripts/make_bill_images.py`, `scripts/build_demo_workbook.py` - DS5 bill images and workbook
- `scripts/make_import_samples.py` - sample billing-software exports for the importer tests (`tests/samples/`)

## Warnings

- DS1–DS3 and the DS5 shop activity are generated: good for structure, logic and agent testing, not real-world numbers.
- Bad rows are flagged in columns (DS2, DS3) or planted on purpose (DS5), not deleted.
- DS1–DS4 come from Kaggle datasets via public GitHub mirrors; check the Kaggle licence before commercial reuse.
