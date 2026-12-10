"""DS5 workbook. python build_demo_workbook.py <ds5_dir> <out.xlsx>"""
import json
import sys
from datetime import timedelta
from pathlib import Path

import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.table import Table, TableStyleInfo

D, OUTF = Path(sys.argv[1]), Path(sys.argv[2])
F = "Arial"
HDR_FILL, HDR_FONT = PatternFill("solid", fgColor="1F4E78"), Font(name=F, bold=True, color="FFFFFF", size=10)
BODY, BOLD = Font(name=F, size=10), Font(name=F, size=10, bold=True)
TITLE = Font(name=F, size=14, bold=True, color="1F4E78")
INPUT_FONT, INPUT_FILL = Font(name=F, size=10, color="0000FF", bold=True), PatternFill("solid", fgColor="FFFF00")
FMT = {"inr": '"₹"#,##0.00', "inr0": '"₹"#,##0', "int": "#,##0", "dec": "#,##0.0", "date": "yyyy-mm-dd", "pct": "0.0%"}

prof = json.loads((D / "shop_profile.json").read_text())
DATECOLS = {"date", "date_received", "date_ordered", "expected_date", "expiry_date", "received_date", "count_date"}


def load(n):
    df = pd.read_csv(D / f"{n}.csv")
    for c in df.columns:
        if c in DATECOLS:
            df[c] = pd.to_datetime(df[c]).dt.date
    return df


def hdr(ws, row, n, c0=1):
    for c in range(c0, c0 + n):
        x = ws.cell(row=row, column=c)
        x.fill, x.font, x.alignment = HDR_FILL, HDR_FONT, Alignment(wrap_text=True, vertical="center")


def write_df(ws, df, tname, widths=None):
    ws.append(list(df.columns))
    hdr(ws, 1, len(df.columns))
    for row in df.itertuples(index=False):
        ws.append([None if (isinstance(v, float) and pd.isna(v)) or v is pd.NA else (v.item() if hasattr(v, "item") else v) for v in row])
    n = len(df) + 1
    for j, col in enumerate(df.columns, 1):
        L = get_column_letter(j)
        fmt = ("inr" if col.endswith("_inr") else "date" if col in DATECOLS else None)
        for r in range(2, n + 1):
            c = ws.cell(row=r, column=j)
            c.font = BODY
            if fmt:
                c.number_format = FMT[fmt]
        w = (widths or {}).get(col) or min(max(len(col) + 2, int(df[col].astype(str).str.len().quantile(.9)) + 2 if len(df) else 10), 48)
        ws.column_dimensions[L].width = w
    ws.freeze_panes = "A2"
    t = Table(displayName=tname, ref=f"A1:{get_column_letter(len(df.columns))}{n}")
    t.tableStyleInfo = TableStyleInfo(name="TableStyleLight9", showRowStripes=True)
    ws.add_table(t)
    return n, {c: get_column_letter(i + 1) for i, c in enumerate(df.columns)}


T = {n: load(n) for n in ["products", "suppliers", "sales_lines", "daily_stock", "purchase_orders", "goods_received",
                          "stock_batches", "wastage_log", "stock_counts", "test_scenarios", "owner_questions",
                          "voice_note_samples", "sim_unmet_demand"]}
last = pd.to_datetime(prof["period_end"]).date()

wb = Workbook()
ws = wb.active
ws.title = "README"
ws["A1"], ws["A1"].font = "DS5 — Demo Kirana Store (90 days, all amounts in ₹)", TITLE
info = [
    ("What it is", f"A realistic demo shop to build and show the inventory agents: {prof['skus']} real products, {prof['suppliers']} suppliers, "
                   f"90 days of bills, stock, purchases, expiry batches, wastage and weekly counts ({prof['period_start']} to {prof['period_end']})."),
    ("Today for the agents", f"{prof['as_of_date']} morning. 'Yesterday' = {prof['period_end']}."),
    ("What is real", "Product names, brands, categories and MRP come from the BigBasket catalogue (DS4). Pack sizes are not in the source, so names have none."),
    ("What is simulated", "Shop, suppliers, sales, stock, deliveries, expiry dates, wastage and counts (seed 42, fully reproducible). "
                          "Sales follow weekends, salary week and the Diwali build-up (Diwali: 8 Nov 2026). The shop sells at MRP."),
    ("Planted problems", "10 test scenarios the agents must catch (sheet Test Scenarios): stock count shortfall, dead stock, near-expiry bread "
                         "and biscuits, atta about to run out, price above MRP, duplicate bill line, late supplier, Diwali spike, reorder list."),
    ("Evaluation", "Owner Questions has expected answers computed from the data. Voice Samples has owner voice notes in English, Hindi, Tamil and "
                   "Telugu (Latin script) with the expected parse. bill_images/ has 6 supplier invoices + JSON answer keys for the Stock-In agent."),
    ("Live sheets", "Summary and Current Stock are formulas over the data sheets. Change the yellow 'Stock as of' date on Summary to look back in time."),
    ("Fictional", "Shop name, supplier names and invoice numbers are made up; no real GSTINs or phone numbers."),
]
for i, (a, b) in enumerate(info, 3):
    ws.cell(row=i, column=1, value=a).font = BOLD
    c = ws.cell(row=i, column=2, value=b)
    c.font, c.alignment = BODY, Alignment(wrap_text=True, vertical="top")
    ws.cell(row=i, column=1).alignment = Alignment(vertical="top")
ws.column_dimensions["A"].width, ws.column_dimensions["B"].width = 22, 115

summary = wb.create_sheet("Summary")
cur = wb.create_sheet("Current Stock")
sheets = {}
for name, key, tn in [("Products", "products", "Products"), ("Suppliers", "suppliers", "Suppliers"),
                      ("Sales Lines", "sales_lines", "SalesLines"), ("Daily Stock", "daily_stock", "DailyStock"),
                      ("Purchase Orders", "purchase_orders", "PurchaseOrders"), ("Goods Received", "goods_received", "GoodsReceived"),
                      ("Stock Batches", "stock_batches", "StockBatches"), ("Wastage Log", "wastage_log", "WastageLog"),
                      ("Stock Counts", "stock_counts", "StockCounts"), ("Test Scenarios", "test_scenarios", "TestScenarios"),
                      ("Owner Questions", "owner_questions", "OwnerQuestions"), ("Voice Samples", "voice_note_samples", "VoiceSamples"),
                      ("Sim Lost Sales", "sim_unmet_demand", "SimLostSales")]:
    w = {"expected_agent_behaviour": 90, "expected_answer": 60, "owner_question": 45, "transcript": 60, "expected_parse": 45, "product_name": 42}
    n, cols = write_df(wb.create_sheet(name), T[key], tn, w)
    sheets[name] = (n, cols)
    if name in ("Test Scenarios", "Owner Questions", "Voice Samples"):
        for row in wb[name].iter_rows(min_row=2):
            for c in row:
                c.alignment = Alignment(wrap_text=True, vertical="top")


def R(sheet, col):
    n, cols = sheets[sheet]
    q = f"'{sheet}'" if " " in sheet else sheet
    return f"{q}!${cols[col]}$2:${cols[col]}${n}"


# ---------------------------------------------------------------- Current Stock (one row per SKU, formulas)
P = T["products"]
hdrs = ["sku_id", "product_name", "brand", "sub_category", "supplier_id", "mrp_inr", "cost_price_inr", "reorder_level",
        "current_stock", "sold_last_7_days", "avg_daily_sales", "days_of_cover", "open_order_qty", "reorder_flag",
        "nearest_expiry", "stock_value_at_cost_inr"]
for j, h in enumerate(hdrs, 1):
    cur.cell(row=1, column=j, value=h)
hdr(cur, 1, len(hdrs))
AS = "Summary!$B$4"
for i, r in enumerate(P.itertuples(index=False), 2):
    vals = [r.sku_id, r.product_name, r.brand, r.sub_category, r.supplier_id, r.mrp_inr, r.cost_price_inr, r.reorder_level,
            f"=SUMIFS({R('Daily Stock','closing_qty')},{R('Daily Stock','sku_id')},A{i},{R('Daily Stock','date')},{AS})",
            f'=SUMIFS({R("Sales Lines","qty")},{R("Sales Lines","sku_id")},A{i},{R("Sales Lines","date")},">"&({AS}-7),{R("Sales Lines","date")},"<="&{AS})',
            f"=J{i}/7",
            f'=IF(K{i}>0,I{i}/K{i},"")',
            f'=SUMIFS({R("Purchase Orders","qty")},{R("Purchase Orders","sku_id")},A{i},{R("Purchase Orders","status")},"Open")+SUMIFS({R("Purchase Orders","qty")},{R("Purchase Orders","sku_id")},A{i},{R("Purchase Orders","status")},"Overdue")',
            f'=IF(I{i}+M{i}<=H{i},"REORDER","OK")',
            f'=IF(COUNTIFS({R("Stock Batches","sku_id")},A{i},{R("Stock Batches","expiry_date")},"<>")=0,"",_xlfn.MINIFS({R("Stock Batches","expiry_date")},{R("Stock Batches","sku_id")},A{i}))',
            f"=I{i}*G{i}"]
    fm = [None, None, None, None, None, "inr", "inr", "int", "int", "int", "dec", "dec", "int", None, "date", "inr"]
    for j, (v, f) in enumerate(zip(vals, fm), 1):
        c = cur.cell(row=i, column=j, value=v)
        c.font = BODY
        if f:
            c.number_format = FMT[f]
NC = len(P) + 1
cur.freeze_panes = "C2"
cur.auto_filter.ref = f"A1:P{NC}"
for L, w in zip("ABCDEFGHIJKLMNOP", [9, 42, 14, 24, 11, 11, 13, 12, 13, 15, 14, 13, 15, 13, 14, 20]):
    cur.column_dimensions[L].width = w

# ---------------------------------------------------------------- Summary
s = summary
s["A1"], s["A1"].font = "Shop summary — Sri Balaji Kirana Stores (demo)", TITLE
s["A2"] = "Yellow cells are inputs. Everything else is a formula over the data sheets."
s["A2"].font = BODY
for r, (lab, val, fmt, note) in enumerate([
        ("Stock as of", last, "date", "Assumption: last day of data. Change to any date from 2026-09-01 to look back."),
        ("Expiry warning days", 3, "int", "Assumption: batches expiring within this many days count as 'expiring soon'.")], 4):
    s.cell(row=r, column=1, value=lab).font = BOLD
    c = s.cell(row=r, column=2, value=val)
    c.font, c.fill, c.number_format = INPUT_FONT, INPUT_FILL, FMT[fmt]
    s.cell(row=r, column=3, value=note).font = BODY
CS = lambda L: f"'Current Stock'!${L}$2:${L}${NC}"
kpis = [
    ("Sales on the as-of day", f'=SUMIFS({R("Sales Lines","line_amount_inr")},{R("Sales Lines","date")},B4)', "inr"),
    ("Bills on the as-of day", f'=SUMPRODUCT(({R("Sales Lines","date")}=B4)/COUNTIFS({R("Sales Lines","bill_id")},{R("Sales Lines","bill_id")}))', "int"),
    ("Sales, last 7 days", f'=SUMIFS({R("Sales Lines","line_amount_inr")},{R("Sales Lines","date")},">"&(B4-7),{R("Sales Lines","date")},"<="&B4)', "inr"),
    ("Stock value at cost", f"=SUM({CS('P')})", "inr"),
    ("SKUs flagged REORDER", f'=COUNTIF({CS("N")},"REORDER")', "int"),
    ("Batches expiring in the next N days (N = warning days, from the day after as-of)", f'=COUNTIFS({R("Stock Batches","expiry_date")},">="&(B4+1),{R("Stock Batches","expiry_date")},"<="&(B4+B5))', "int"),
    ("Overdue purchase-order lines", f'=COUNTIF({R("Purchase Orders","status")},"Overdue")', "int"),
    ("Wastage at cost, last 30 days", f'=SUMIFS({R("Wastage Log","value_at_cost_inr")},{R("Wastage Log","date")},">"&(B4-30),{R("Wastage Log","date")},"<="&B4)', "inr"),
    ("Latest count shortfall (units)", f'=-SUMIFS({R("Stock Counts","variance_qty")},{R("Stock Counts","count_date")},_xlfn.MAXIFS({R("Stock Counts","count_date")},{R("Stock Counts","count_date")},"<="&B4))', "int"),
]
s["A7"], s["B7"] = "Measure", "Value"
hdr(s, 7, 2)
for k, (lab, f, fmt) in enumerate(kpis, 8):
    s.cell(row=k, column=1, value=lab).font = BODY
    c = s.cell(row=k, column=2, value=f)
    c.font, c.number_format = BOLD, FMT[fmt]
r0 = 8 + len(kpis) + 2
s.cell(row=r0 - 1, column=1, value="By sub-category").font = TITLE
heads = ["Sub-category", "SKUs", "Units on hand", "Stock value at cost (₹)", "SKUs to reorder", "Units sold, last 7 days"]
for j, h in enumerate(heads, 1):
    s.cell(row=r0, column=j, value=h)
hdr(s, r0, len(heads))
subs = sorted(P.sub_category.unique())
for i, sub in enumerate(subs, r0 + 1):
    s.cell(row=i, column=1, value=sub).font = BODY
    fs = [f"=COUNTIF({CS('D')},A{i})", f"=SUMIFS({CS('I')},{CS('D')},A{i})", f"=SUMIFS({CS('P')},{CS('D')},A{i})",
          f'=COUNTIFS({CS("D")},A{i},{CS("N")},"REORDER")', f"=SUMIFS({CS('J')},{CS('D')},A{i})"]
    for j, (f, fm) in enumerate(zip(fs, ["int", "int", "inr", "int", "int"]), 2):
        c = s.cell(row=i, column=j, value=f)
        c.font, c.number_format = BODY, FMT[fm]
tr = r0 + 1 + len(subs)
s.cell(row=tr, column=1, value="Total").font = BOLD
for j, L in enumerate("BCDEF", 2):
    c = s.cell(row=tr, column=j, value=f"=SUM({L}{r0+1}:{L}{tr-1})")
    c.font, c.number_format = BOLD, FMT[["int", "int", "inr", "int", "int"][j - 2]]
s.column_dimensions["A"].width = 38
for L, w in zip("BCDEF", [16, 15, 22, 16, 22]):
    s.column_dimensions[L].width = w
s.column_dimensions["C"].width = 15

# ---------------------------------------------------------------- dictionary
dd = [
    ("Products", "sku_id", "Shop item code KS001…"), ("Products", "mrp_inr / selling_price_inr / cost_price_inr", "MRP, shop's selling price (= MRP), purchase cost, ₹"),
    ("Products", "shelf_life_days", "Typical days from delivery to expiry; blank = non-perishable household item"),
    ("Products", "reorder_level / reorder_qty", "Owner's current rule: reorder when stock + open orders ≤ level; order this many"),
    ("Products", "source_bb_index", "Row index in the original BigBasket file (links to DS4)"),
    ("Suppliers", "lead_time_days", "Days from order to delivery (SUP06 is often 2 days late)"),
    ("Sales Lines", "bill_id / line", "One row per item on a customer bill; payment_mode UPI or Cash"),
    ("Daily Stock", "opening/received/sold/wasted/adjustment/closing", "Per SKU per day; opening + received − sold − wasted + adjustment = closing"),
    ("Purchase Orders", "status", "Delivered / Open / Overdue / Cancelled"),
    ("Goods Received", "batch_id / expiry_date", "Each delivery line creates a batch with its own expiry"),
    ("Stock Batches", "qty_on_hand / days_to_expiry", f"Batches still on the shelf at close of {last}; days counted from {prof['as_of_date']}"),
    ("Wastage Log", "reason", "Expired, or Damaged / spilled"),
    ("Stock Counts", "variance_qty", "counted − system, weekly on Sundays for the 25 highest-value items"),
    ("Sim Lost Sales", "unmet", "Simulation only: customer demand the shop could not serve (a real shop never sees this)"),
    ("Current Stock", "all columns", "Formulas: stock on the as-of date, last-7-day sales, cover, open orders, reorder flag, nearest expiry, value"),
]
ws = wb.create_sheet("Data Dictionary")
write_df(ws, pd.DataFrame(dd, columns=["sheet", "column", "meaning"]), "Dictionary", {"sheet": 18, "column": 44, "meaning": 100})
for ws in wb.worksheets:
    ws.sheet_view.showGridLines = ws.title not in ("README", "Summary")
wb.save(OUTF)
print("saved", OUTF)
