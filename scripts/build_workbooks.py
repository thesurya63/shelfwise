"""Build the four Excel workbooks from the cleaned CSVs. python build_workbooks.py <clean_dir> <out_dir>"""
import sys
from pathlib import Path

import pandas as pd
from openpyxl import Workbook
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.table import Table, TableStyleInfo

CLEAN, OUT = Path(sys.argv[1]), Path(sys.argv[2])
OUT.mkdir(parents=True, exist_ok=True)
LOG = pd.read_csv(CLEAN / "cleaning_log.csv")

F = "Arial"
HDR_FILL = PatternFill("solid", fgColor="1F4E78")
HDR_FONT = Font(name=F, bold=True, color="FFFFFF", size=10)
BODY = Font(name=F, size=10)
BOLD = Font(name=F, size=10, bold=True)
TITLE = Font(name=F, size=14, bold=True, color="1F4E78")
INPUT_FONT = Font(name=F, size=10, color="0000FF", bold=True)
INPUT_FILL = PatternFill("solid", fgColor="FFFF00")
THIN = Border(bottom=Side(style="thin", color="BFBFBF"))

FMT = {"pct": "0.0%", "money": "\"₹\"#,##0.00", "int": "#,##0", "dec": "#,##0.00", "date": "yyyy-mm-dd"}


def style_header(ws, row, ncols, start_col=1):
    for c in range(start_col, start_col + ncols):
        cell = ws.cell(row=row, column=c)
        cell.fill, cell.font = HDR_FILL, HDR_FONT
        cell.alignment = Alignment(vertical="center", wrap_text=True)


def write_df(ws, df, formats=None, table_name=None, widths=None):
    formats = formats or {}
    ws.append(list(df.columns))
    style_header(ws, 1, len(df.columns))
    for row in df.itertuples(index=False):
        ws.append([None if (isinstance(v, float) and pd.isna(v)) else (v.item() if hasattr(v, "item") else v) for v in row])
    n = len(df) + 1
    for j, col in enumerate(df.columns, 1):
        L = get_column_letter(j)
        fmt = formats.get(col)
        for r in range(2, n + 1):
            c = ws.cell(row=r, column=j)
            c.font = BODY
            if fmt:
                c.number_format = FMT[fmt]
        w = (widths or {}).get(col) or min(max(len(str(col)) + 2, int(df[col].astype(str).str.len().quantile(.9)) + 2 if len(df) else 10), 45)
        ws.column_dimensions[L].width = w
    ws.freeze_panes = "A2"
    ref = f"A1:{get_column_letter(len(df.columns))}{n}"
    if table_name:
        t = Table(displayName=table_name, ref=ref)
        t.tableStyleInfo = TableStyleInfo(name="TableStyleLight9", showRowStripes=True)
        ws.add_table(t)
    else:
        ws.auto_filter.ref = ref
    return n


def readme(ws, title, lines):
    ws.title = "README"
    ws["A1"] = title
    ws["A1"].font = TITLE
    r = 3
    for label, text in lines:
        ws.cell(row=r, column=1, value=label).font = BOLD
        c = ws.cell(row=r, column=2, value=text)
        c.font, c.alignment = BODY, Alignment(wrap_text=True, vertical="top")
        ws.cell(row=r, column=1).alignment = Alignment(vertical="top")
        r += 1
    ws.column_dimensions["A"].width = 22
    ws.column_dimensions["B"].width = 110


def dictionary(ws, rows):
    df = pd.DataFrame(rows, columns=["sheet", "column", "type", "description"])
    write_df(ws, df, widths={"sheet": 18, "column": 30, "type": 12, "description": 95})
    for r in range(2, len(df) + 2):
        ws.cell(row=r, column=4).alignment = Alignment(wrap_text=True, vertical="top")


def cleaning_log(ws, dataset):
    df = LOG[LOG["dataset"] == dataset].drop(columns=["dataset"])
    write_df(ws, df, formats={"rows_affected": "int"}, widths={"table": 20, "step": 30, "rows_affected": 14, "note": 100})


def summary_table(ws, start_row, headers, keys, formulas, formats):
    """formulas: list of templates using {k} (key cell ref) and {r} (row)."""
    for j, h in enumerate(headers, 1):
        ws.cell(row=start_row, column=j, value=h)
    style_header(ws, start_row, len(headers))
    for i, k in enumerate(keys):
        r = start_row + 1 + i
        ws.cell(row=r, column=1, value=k).font = BODY
        for j, (f, fmt) in enumerate(zip(formulas, formats), 2):
            c = ws.cell(row=r, column=j, value=f.format(k=f"$A{r}", r=r))
            c.font = BODY
            if fmt:
                c.number_format = FMT[fmt]
    tr = start_row + 1 + len(keys)
    return tr


def finish(wb, name):
    for ws in wb.worksheets:
        ws.sheet_view.showGridLines = ws.title not in ("README", "Summary")
    wb.save(OUT / name)
    print("saved", name)


SRC_NOTE = ("Kaggle-origin dataset retrieved via a public GitHub mirror. Check the original Kaggle page's licence "
            "before any commercial reuse; fine for learning and prototyping.")

# ===================================================================== DS1
d1 = pd.read_csv(CLEAN / "ds1_store_daily_inventory.csv", parse_dates=["date"])
d1["date"] = d1["date"].dt.date
wb = Workbook()
readme(wb.active, "DS1 — Store × SKU Daily Inventory (Groceries)", [
    ("What it is", "Daily panel of inventory level, units sold, units ordered, demand forecast and pricing for 20 SKUs across "
                   "5 stores, 2022-01-01 to 2024-01-01. Filtered to rows labelled Category = Groceries (14,611 rows)."),
    ("Grain", "One row = one store × one product × one day."),
    ("Agent use cases", "Demand-forecasting agent (compare demand_forecast vs units_sold), low-stock alerting, "
                        "promo/price-gap analysis, reorder quantity suggestions."),
    ("Source", "\"Retail Store Inventory Forecasting Dataset\" (Kaggle), mirror: github.com/abdelwahab494/Retail-Store-Inventory-Forecasting. " + SRC_NOTE),
    ("Synthetic data — read this", "The source is randomly generated. In the raw file every product appears under all 5 categories and "
                                   "region changes day to day for the same store; inventory does not roll forward from one day to the next, "
                                   "and seasonality does not match the calendar date. Use it to build and test pipelines, tools and "
                                   "prompts — not to judge real forecast accuracy."),
    ("Currency", "Indian rupees (₹). The source states no currency; its prices (10–100) are labelled as ₹."),
    ("Sheets", "Data · Summary (live formulas) · Data Dictionary · Cleaning Log"),
])
ws = wb.create_sheet("Data")
n1 = write_df(ws, d1, {"date": "date", "inventory_level": "int", "units_sold": "int", "units_ordered": "int",
                       "demand_forecast": "dec", "price_inr": "money", "discount_pct": "pct", "competitor_price_inr": "money",
                       "effective_price_inr": "money", "price_gap_vs_competitor_inr": "money", "sell_through_rate": "pct",
                       "forecast_error": "dec", "days_of_cover": "dec"}, table_name="StoreDaily")
cols = {c: get_column_letter(i + 1) for i, c in enumerate(d1.columns)}
rng = lambda c: f"Data!${cols[c]}$2:${cols[c]}${n1}"
ws = wb.create_sheet("Summary")
ws["A1"], ws["A1"].font = "Summary by store", TITLE
ws["A2"] = "All figures are formulas over the Data sheet. Low-stock days = rows where days_of_cover < 1.5 (see Data Dictionary)."
ws["A2"].font = BODY
tr = summary_table(ws, 4, ["Store", "Rows (store-days)", "Units sold", "Units ordered", "Avg inventory level",
                           "Low-stock days", "Low-stock share", "Mean abs forecast error"],
                   sorted(d1.store_id.unique()),
                   [f"=COUNTIFS({rng('store_id')},{{k}})", f"=SUMIFS({rng('units_sold')},{rng('store_id')},{{k}})",
                    f"=SUMIFS({rng('units_ordered')},{rng('store_id')},{{k}})",
                    f"=AVERAGEIFS({rng('inventory_level')},{rng('store_id')},{{k}})",
                    f"=COUNTIFS({rng('store_id')},{{k}},{rng('low_stock_flag')},TRUE)", "=IFERROR(F{r}/B{r},0)",
                    f"=SUMPRODUCT(({rng('store_id')}={{k}})*ABS({rng('forecast_error')}))/B{{r}}"],
                   ["int", "int", "int", "dec", "int", "pct", "dec"])
ws.cell(row=tr, column=1, value="Total").font = BOLD
for j, L in enumerate("BCDEFGH", 2):
    f = {"E": f"=AVERAGE({rng('inventory_level')})", "G": f"=IFERROR(F{tr}/B{tr},0)",
         "H": f"=SUMPRODUCT(ABS({rng('forecast_error')}))/B{tr}"}.get(L, f"=SUM({L}5:{L}{tr-1})")
    c = ws.cell(row=tr, column=j, value=f)
    c.font = BOLD
    c.number_format = FMT[["int", "int", "int", "dec", "int", "pct", "dec"][j - 2]]
r0 = tr + 3
ws.cell(row=r0 - 1, column=1, value="Summary by product").font = TITLE
summary_table(ws, r0, ["Product", "Units sold", "Avg effective price (₹)", "Promo-day share", "Low-stock days"],
              sorted(d1.product_id.unique()),
              [f"=SUMIFS({rng('units_sold')},{rng('product_id')},{{k}})",
               f"=AVERAGEIFS({rng('effective_price_inr')},{rng('product_id')},{{k}})",
               f"=COUNTIFS({rng('product_id')},{{k}},{rng('is_holiday_promo')},TRUE)/COUNTIFS({rng('product_id')},{{k}})",
               f"=COUNTIFS({rng('product_id')},{{k}},{rng('low_stock_flag')},TRUE)"],
              ["int", "money", "pct", "int"])
for L, w in zip("ABCDEFGH", [16, 16, 14, 14, 18, 14, 14, 22]):
    ws.column_dimensions[L].width = w
dictionary(wb.create_sheet("Data Dictionary"), [
    ("Data", "date", "date", "Calendar day of the observation."),
    ("Data", "store_id", "text", "Store code S001–S005."),
    ("Data", "product_id", "text", "SKU code P0001–P0020 (not category-stable in source, see README)."),
    ("Data", "category", "text", "Always 'Groceries' after filtering."),
    ("Data", "region", "text", "North/South/East/West as recorded on that row."),
    ("Data", "inventory_level", "integer", "Units on hand that day."),
    ("Data", "units_sold", "integer", "Units sold that day."),
    ("Data", "units_ordered", "integer", "Units ordered from supplier that day."),
    ("Data", "demand_forecast", "number", "Source's forecast of units demanded; negatives clipped to 0."),
    ("Data", "price_inr", "number", "Shelf price before discount, ₹."),
    ("Data", "discount_pct", "percent", "Discount as a fraction (0.20 = 20%). Source stored whole numbers."),
    ("Data", "weather", "text", "Sunny/Rainy/Cloudy/Snowy."),
    ("Data", "is_holiday_promo", "boolean", "TRUE if a holiday or promotion was running."),
    ("Data", "competitor_price_inr", "number", "Competitor's price for the same SKU, ₹."),
    ("Data", "seasonality", "text", "Season label from source (does not always match the date)."),
    ("Data", "demand_forecast_was_negative", "boolean", "TRUE where the raw forecast was below 0 and was clipped."),
    ("Data", "effective_price_inr", "number", "Derived: price_inr × (1 − discount_pct), ₹."),
    ("Data", "price_gap_vs_competitor_inr", "number", "Derived: effective_price_inr − competitor_price_inr, ₹ (negative = we are cheaper)."),
    ("Data", "sell_through_rate", "percent", "Derived: units_sold ÷ inventory_level."),
    ("Data", "forecast_error", "number", "Derived: units_sold − demand_forecast (positive = under-forecast)."),
    ("Data", "days_of_cover", "number", "Derived: inventory_level ÷ units_sold; blank when nothing sold."),
    ("Data", "low_stock_flag", "boolean", "Derived: TRUE when days_of_cover < 1.5 (assumption chosen for this sample; tune per shop)."),
])
cleaning_log(wb.create_sheet("Cleaning Log"), "DS1_store_daily_inventory")
finish(wb, "DS1_Store_Daily_Inventory.xlsx")

# ===================================================================== DS2
d2 = pd.read_csv(CLEAN / "ds2_sku_stock_snapshot.csv", parse_dates=["date_received", "last_order_date", "expiration_date"])
for c in ["date_received", "last_order_date", "expiration_date"]:
    d2[c] = d2[c].dt.date
wb = Workbook()
readme(wb.active, "DS2 — Grocery SKU Stock Snapshot", [
    ("What it is", "One snapshot of 990 grocery SKUs (121 distinct product names, 7 categories) with stock on hand, reorder level, "
                   "reorder quantity, supplier, receive/order/expiry dates, unit price and sales volume."),
    ("Grain", "One row = one SKU record (product_id is unique)."),
    ("Agent use cases", "Reorder agent (stock ≤ reorder level), expiry / waste alerts, supplier follow-ups, stock valuation."),
    ("Source", "\"Grocery Inventory and Sales Dataset\" (Kaggle), mirror: github.com/Thiru-git1/Grocery-Inventory-dataset. " + SRC_NOTE),
    ("Synthetic data — read this", "Randomly generated: about half the rows have an expiry date before the received date, and prices "
                                   "do not always fit the product (e.g. cabbage at $66.55 in the source). These are kept and flagged, not deleted, "
                                   "so you can test whether an agent catches bad data. (Cabbage shows as ₹6,362 after conversion.)"),
    ("How to use the live columns", "The Data sheet ends with formula columns (reorder_status, stock_value, days_to_expiry, expiry_status). "
                                    "Change the yellow 'As-of date' and 'Expiry warning days' cells on the Summary sheet and everything recalculates."),
    ("Currency", "Indian rupees (₹). Source was USD; converted at ₹95.6 per US$ (mid-market rate, late Nov 2026). Absolute ₹ values are therefore high for some items."),
])
ws = wb.create_sheet("Data")
n2 = write_df(ws, d2, {"date_received": "date", "last_order_date": "date", "expiration_date": "date", "unit_price_inr": "money",
                       "stock_quantity": "int", "reorder_level": "int", "reorder_quantity": "int", "sales_volume": "int",
                       "shelf_life_days": "int", "inventory_turnover_rate": "int"}, table_name=None)
cols = {c: get_column_letter(i + 1) for i, c in enumerate(d2.columns)}
base = len(d2.columns)
extra = ["reorder_status", "stock_value", "days_to_expiry", "expiry_status"]
for k, h in enumerate(extra, base + 1):
    ws.cell(row=1, column=k, value=h)
style_header(ws, 1, len(extra), base + 1)
S, R, P, E = cols["stock_quantity"], cols["reorder_level"], cols["unit_price_inr"], cols["expiration_date"]
X = {h: get_column_letter(base + 1 + i) for i, h in enumerate(extra)}
for r in range(2, n2 + 1):
    vals = [f'=IF({S}{r}<={R}{r},"REORDER","OK")', f"={S}{r}*{P}{r}", f"={E}{r}-Summary!$B$4",
            f'=IF({X["days_to_expiry"]}{r}<0,"EXPIRED",IF({X["days_to_expiry"]}{r}<=Summary!$B$5,"EXPIRING SOON","OK"))']
    for k, (v, fmt) in enumerate(zip(vals, [None, "money", "int", None]), base + 1):
        c = ws.cell(row=r, column=k, value=v)
        c.font = BODY
        if fmt:
            c.number_format = FMT[fmt]
for h in extra:
    ws.column_dimensions[X[h]].width = 16
ws.auto_filter.ref = f"A1:{X['expiry_status']}{n2}"
rng = lambda L: f"Data!${L}$2:${L}${n2}"
ws = wb.create_sheet("Summary")
ws["A1"], ws["A1"].font = "Stock health by category", TITLE
ws["A2"] = "Yellow cells are inputs you can change. Everything else is a formula over the Data sheet."
ws["A2"].font = BODY
for r, (lab, val, fmt, note) in enumerate([
        ("As-of date", pd.Timestamp("2025-01-01").date(), "date", "Assumption: snapshot date for expiry maths. Source dates run Jan 2024–Feb 2025; set to your own 'today'."),
        ("Expiry warning days", 30, "int", "Assumption: SKUs expiring within this many days are 'EXPIRING SOON'.")], 4):
    ws.cell(row=r, column=1, value=lab).font = BOLD
    c = ws.cell(row=r, column=2, value=val)
    c.font, c.fill, c.number_format = INPUT_FONT, INPUT_FILL, FMT[fmt]
    ws.cell(row=r, column=3, value=note).font = BODY
cat = rng(cols["category"])
tr = summary_table(ws, 7, ["Category", "SKUs", "Units on hand", "Stock value (₹)", "SKUs to reorder", "Reorder share",
                           "Expired SKUs", "Expiring soon", "Data-quality flags"],
                   sorted(d2.category.unique()),
                   [f"=COUNTIFS({cat},{{k}})", f"=SUMIFS({rng(S)},{cat},{{k}})", f"=SUMIFS({rng(X['stock_value'])},{cat},{{k}})",
                    f'=COUNTIFS({cat},{{k}},{rng(X["reorder_status"])},"REORDER")', "=IFERROR(E{r}/B{r},0)",
                    f'=COUNTIFS({cat},{{k}},{rng(X["expiry_status"])},"EXPIRED")',
                    f'=COUNTIFS({cat},{{k}},{rng(X["expiry_status"])},"EXPIRING SOON")',
                    f"=COUNTIFS({cat},{{k}},{rng(cols['flag_expiry_before_received'])},TRUE)+COUNTIFS({cat},{{k}},{rng(cols['flag_price_outlier'])},TRUE)"],
                   ["int", "int", "money", "int", "pct", "int", "int", "int"])
ws.cell(row=tr, column=1, value="Total").font = BOLD
for j, L in enumerate("BCDEFGHI", 2):
    c = ws.cell(row=tr, column=j, value=f"=IFERROR(E{tr}/B{tr},0)" if L == "F" else f"=SUM({L}8:{L}{tr-1})")
    c.font, c.number_format = BOLD, FMT[["int", "int", "money", "int", "pct", "int", "int", "int"][j - 2]]
ws.column_dimensions["A"].width = 22
for L in "BCDEFGHI":
    ws.column_dimensions[L].width = 15
ws.column_dimensions["C"].width = 15
dictionary(wb.create_sheet("Data Dictionary"), [
    ("Data", "product_id", "text", "SKU code (unique)."),
    ("Data", "product_name", "text", "Product name (121 distinct names repeat across SKUs/suppliers)."),
    ("Data", "category", "text", "Fruits & Vegetables, Dairy, Grains & Pulses, Seafood, Oils & Fats, Beverages, Bakery. Source column was misspelt 'Catagory'."),
    ("Data", "status", "text", "Active / Backordered / Discontinued."),
    ("Data", "supplier_id / supplier_name", "text", "Supplier code and name."),
    ("Data", "storage_address", "text", "Source 'Warehouse_Location' — a street address, unique per row."),
    ("Data", "date_received", "date", "Date stock was received."),
    ("Data", "last_order_date", "date", "Date of last purchase order."),
    ("Data", "expiration_date", "date", "Best-before / expiry date."),
    ("Data", "shelf_life_days", "integer", "Derived: expiration_date − date_received (negative = impossible, see flag)."),
    ("Data", "stock_quantity", "integer", "Units on hand."),
    ("Data", "reorder_level", "integer", "Reorder point: reorder when stock is at or below this."),
    ("Data", "reorder_quantity", "integer", "Standard order quantity."),
    ("Data", "unit_price_inr", "number", "Price per unit, ₹ (converted from USD at 95.6)."),
    ("Data", "sales_volume", "integer", "Units sold (period not stated in source)."),
    ("Data", "inventory_turnover_rate", "integer", "Turnover rate as given by source (scale not documented)."),
    ("Data", "flag_expiry_before_received", "boolean", "TRUE when expiry precedes receipt — bad data."),
    ("Data", "flag_last_order_before_received", "boolean", "TRUE when last order precedes receipt — check."),
    ("Data", "flag_price_outlier", "boolean", "TRUE when unit_price_inr > Q3 + 1.5×IQR within its category."),
    ("Data", "reorder_status", "formula", "REORDER if stock_quantity ≤ reorder_level, else OK."),
    ("Data", "stock_value", "formula", "stock_quantity × unit_price_inr, ₹."),
    ("Data", "days_to_expiry", "formula", "expiration_date − Summary!As-of date."),
    ("Data", "expiry_status", "formula", "EXPIRED (<0), EXPIRING SOON (≤ warning days) or OK."),
])
cleaning_log(wb.create_sheet("Cleaning Log"), "DS2_sku_stock_snapshot")
finish(wb, "DS2_SKU_Stock_Snapshot.xlsx")

# ===================================================================== DS3
p = pd.read_csv(CLEAN / "ds3_products.csv")
s = pd.read_csv(CLEAN / "ds3_suppliers.csv")
i = pd.read_csv(CLEAN / "ds3_inventory_movements.csv", parse_dates=["date"])
t = pd.read_csv(CLEAN / "ds3_sales_transactions.csv", parse_dates=["date"])
i["date"], t["date"] = i["date"].dt.date, t["date"].dt.date
# planner base: one row per product with stock movements
last = i.sort_values(["product_id", "date", "inventory_id"]).groupby("product_id").tail(1)
agg = i.groupby("product_id").agg(movement_records=("inventory_id", "count"), avg_units_sold_per_record=("sold", "mean"))
plan = (last[["product_id", "date", "ending_stock"]].rename(columns={"date": "last_count_date", "ending_stock": "current_stock"})
        .merge(agg, on="product_id").merge(p[["product_id", "product_name", "category", "status", "supplier_id"]], on="product_id"))
plan["avg_units_sold_per_record"] = plan["avg_units_sold_per_record"].round(2)
plan = plan[["product_id", "product_name", "category", "status", "supplier_id", "last_count_date", "current_stock",
             "movement_records", "avg_units_sold_per_record"]].sort_values("product_id")

wb = Workbook()
readme(wb.active, "DS3 — Grocery Operations (relational: products, suppliers, stock movements, sales)", [
    ("What it is", "A small grocery-chain database: 10,000 products, 2,000 suppliers, 20,000 stock-movement records "
                   "(May–Jul 2025) and 20,000 sales transactions (Jul 2023–Jul 2025), across 4 warehouses."),
    ("Why it matters", "Closest of the four to what a real shop's POS / ERP export looks like: separate tables joined by keys. "
                       "The raw export used a different delimiter per file (; | , tab) and comma decimals — all normalised here."),
    ("Keys", "products.product_id → inventory_movements.product_id, sales_transactions.product_id · products.supplier_id → suppliers.supplier_id. "
             "All foreign keys checked: 0 orphans."),
    ("Agent use cases", "Text-to-SQL / tool-calling agent over 4 tables, reorder planning with supplier lead times, "
                        "margin analysis, supplier scorecards (rating × lead time)."),
    ("Reorder Planner sheet", "One row per product that has stock movements. Reorder point = avg daily sales × (supplier lead time + safety days). "
                              "Change the yellow 'Safety stock days' cell and the REORDER flags update."),
    ("Source", "\"Retail Grocery\" raw export, mirror: github.com/LuisPastranaLemus/P-20250706_From_Stock_to_Sales-Insights_from_Grocery_Inventory_Data "
               "(file data/raw/retail_grocery_dataset.zip). Cleaned here from the raw files, not the author's cleaned copy. " + SRC_NOTE),
    ("Synthetic data — read this", "Product names are generated (e.g. 'Thank Frozen Foods' sits in Dairy), so names and categories don't always match. "
                                   "Customer and salesforce tables in the source were left out — not inventory data."),
    ("Currency", "Indian rupees (₹). The source states no currency; its prices are labelled as ₹."),
])
ws = wb.create_sheet("Reorder Planner")
ws["A1"], ws["A1"].font = "Safety stock days", BOLD
ws["B1"] = 3
ws["B1"].font, ws["B1"].fill = INPUT_FONT, INPUT_FILL
ws["C1"] = "Assumption: extra days of demand held as buffer. Avg daily sales assumes each movement record ≈ one day of sales."
ws["C1"].font = BODY
pdf_cols = list(plan.columns) + ["lead_time_days", "reorder_point", "days_of_cover", "reorder_flag"]
for j, h in enumerate(pdf_cols, 1):
    ws.cell(row=3, column=j, value=h)
style_header(ws, 3, len(pdf_cols))
ns = len(s) + 1
for k, row in enumerate(plan.itertuples(index=False), 4):
    for j, v in enumerate(row, 1):
        c = ws.cell(row=k, column=j, value=v.item() if hasattr(v, "item") else v)
        c.font = BODY
    ws.cell(row=k, column=6).number_format = FMT["date"]
    fs = [f"=IFERROR(INDEX(Suppliers!$C$2:$C${ns},MATCH(E{k},Suppliers!$A$2:$A${ns},0)),\"\")",
          f"=ROUND(I{k}*(J{k}+$B$1),1)", f"=IF(I{k}>0,ROUND(G{k}/I{k},1),\"\")",
          f'=IF(D{k}="Discontinued","DISCONTINUED",IF(G{k}<=K{k},"REORDER","OK"))']
    for j, (f, fmt) in enumerate(zip(fs, ["int", "dec", "dec", None]), 10):
        c = ws.cell(row=k, column=j, value=f)
        c.font = BODY
        if fmt:
            c.number_format = FMT[fmt]
np_ = len(plan) + 3
ws.freeze_panes = "A4"
ws.auto_filter.ref = f"A3:M{np_}"
for L, w in zip("ABCDEFGHIJKLM", [11, 22, 13, 13, 11, 14, 13, 16, 22, 14, 13, 13, 15]):
    ws.column_dimensions[L].width = w
for name, df, fmts, tn in [
        ("Products", p, {"unit_cost_inr": "money", "list_price_inr": "money", "gross_margin_pct": "pct"}, "Products"),
        ("Suppliers", s, {"rating": "dec"}, "Suppliers"),
        ("Inventory Movements", i, {"date": "date"}, "InventoryMovements"),
        ("Sales Transactions", t, {"date": "date", "sales_amount_inr": "money", "list_price_inr": "money"}, "SalesTransactions")]:
    write_df(wb.create_sheet(name), df, fmts, table_name=tn)
ws = wb.create_sheet("Summary", 1)
ws["A1"], ws["A1"].font = "Operations summary by category", TITLE
ws["A2"] = "Formulas over the Products, Sales Transactions and Reorder Planner sheets."
ws["A2"].font = BODY
npr, nt = len(p) + 1, len(t) + 1
# category of each sale needs a lookup -> use SUMPRODUCT over products x sales is heavy; use units via planner+products instead
pc = lambda L: f"Products!${L}$2:${L}${npr}"
rp = lambda L: f"'Reorder Planner'!${L}$4:${L}${np_}"
tr = summary_table(ws, 4, ["Category", "Products", "Active", "Backordered", "Avg gross margin", "Imputed costs",
                           "Tracked in planner", "Flagged REORDER", "Units on hand (planner)"],
                   sorted(p.category.unique()),
                   [f"=COUNTIFS({pc('C')},{{k}})", f'=COUNTIFS({pc("C")},{{k}},{pc("F")},"Active")',
                    f'=COUNTIFS({pc("C")},{{k}},{pc("F")},"Backordered")', f"=AVERAGEIFS({pc('J')},{pc('C')},{{k}})",
                    f"=COUNTIFS({pc('C')},{{k}},{pc('I')},TRUE)", f"=COUNTIFS({rp('C')},{{k}})",
                    f'=COUNTIFS({rp("C")},{{k}},{rp("M")},"REORDER")', f"=SUMIFS({rp('G')},{rp('C')},{{k}})"],
                   ["int", "int", "int", "pct", "int", "int", "int", "int"])
ws.cell(row=tr, column=1, value="Total").font = BOLD
for j, L in enumerate("BCDEFGHI", 2):
    c = ws.cell(row=tr, column=j, value=f"=AVERAGE({pc('J')})" if L == "E" else f"=SUM({L}5:{L}{tr-1})")
    c.font, c.number_format = BOLD, FMT[["int", "int", "int", "pct", "int", "int", "int", "int"][j - 2]]
r0 = tr + 3
ws.cell(row=r0 - 1, column=1, value="Sales and supplier totals").font = TITLE
for k, (lab, f, fmt) in enumerate([
        ("Transactions", f"=COUNTA('Sales Transactions'!A2:A{nt})", "int"),
        ("Units sold", f"=SUM('Sales Transactions'!D2:D{nt})", "int"),
        ("Revenue (₹)", f"=SUM('Sales Transactions'!F2:F{nt})", "money"),
        ("Avg basket line value (₹)", f"=B{r0+2}/B{r0}", "money"),
        ("Avg supplier lead time (days)", f"=AVERAGE(Suppliers!C2:C{ns})", "dec"),
        ("Avg supplier rating", f"=AVERAGE(Suppliers!E2:E{ns})", "dec")]):
    ws.cell(row=r0 + k, column=1, value=lab).font = BODY
    c = ws.cell(row=r0 + k, column=2, value=f)
    c.font, c.number_format = BODY, FMT[fmt]
ws.column_dimensions["A"].width = 30
for L in "BCDEFGHI":
    ws.column_dimensions[L].width = 15
dictionary(wb.create_sheet("Data Dictionary"), [
    ("Products", "product_id", "integer", "Primary key."), ("Products", "product_name", "text", "Generated product name."),
    ("Products", "category", "text", "Bakery, Beverages, Dairy, Frozen Foods, Produce, Snacks."),
    ("Products", "supplier_id", "integer", "FK → Suppliers."), ("Products", "unit_cost_inr", "number", "Purchase cost per unit, ₹."),
    ("Products", "status", "text", "Active / Backordered / Discontinued."), ("Products", "brand", "text", "Brand; 'Unknown' where missing."),
    ("Products", "list_price_inr", "number", "Selling price per unit, ₹."),
    ("Products", "unit_cost_imputed", "boolean", "TRUE where unit_cost was missing and estimated."),
    ("Products", "gross_margin_pct", "percent", "Derived: (list_price_inr − unit_cost_inr) ÷ list_price_inr."),
    ("Products", "flag_price_outlier", "boolean", "TRUE when list_price_inr is above the 99th percentile."),
    ("Suppliers", "supplier_id", "integer", "Primary key."), ("Suppliers", "supplier_name", "text", "Supplier name."),
    ("Suppliers", "lead_time_days", "integer", "Days from order to delivery (2–14)."), ("Suppliers", "phone", "text", "Contact number (synthetic)."),
    ("Suppliers", "rating", "number", "Supplier rating 3.0–5.0."),
    ("Inventory Movements", "inventory_id", "integer", "Primary key."), ("Inventory Movements", "date", "date", "Count date."),
    ("Inventory Movements", "product_id", "integer", "FK → Products."),
    ("Inventory Movements", "beginning_stock / received / sold / ending_stock", "integer", "Stock balance; ending = beginning + received − sold (verified on every row)."),
    ("Inventory Movements", "warehouse", "text", "East / West / North / South / Unknown."),
    ("Sales Transactions", "transaction_id", "integer", "Primary key."), ("Sales Transactions", "date", "date", "Sale date."),
    ("Sales Transactions", "product_id", "integer", "FK → Products."), ("Sales Transactions", "units_sold", "integer", "Units on the line."),
    ("Sales Transactions", "customer_id", "integer", "Customer key (customer table not included)."),
    ("Sales Transactions", "sales_amount_inr", "number", "Line revenue = units_sold × list_price_inr, ₹."),
    ("Sales Transactions", "list_price_inr", "number", "Unit price at time of sale, ₹."),
    ("Reorder Planner", "current_stock", "integer", "Ending stock on the product's latest count date."),
    ("Reorder Planner", "avg_units_sold_per_record", "number", "Mean 'sold' across the product's movement records (used as daily demand)."),
    ("Reorder Planner", "lead_time_days", "formula", "Looked up from Suppliers via supplier_id."),
    ("Reorder Planner", "reorder_point", "formula", "avg daily sales × (lead time + safety stock days)."),
    ("Reorder Planner", "days_of_cover", "formula", "current_stock ÷ avg daily sales."),
    ("Reorder Planner", "reorder_flag", "formula", "DISCONTINUED, REORDER (stock ≤ reorder point) or OK."),
])
cleaning_log(wb.create_sheet("Cleaning Log"), "DS3_grocery_ops_relational")
finish(wb, "DS3_Grocery_Ops_Relational.xlsx")

# ===================================================================== DS4
d4 = pd.read_csv(CLEAN / "ds4_india_product_master.csv")
wb = Workbook()
readme(wb.active, "DS4 — India Grocery Product Master (BigBasket food catalogue)", [
    ("What it is", "12,207 food and grocery SKUs listed on BigBasket (India) with brand, category, sub-category, type, MRP, sale price, "
                   "rating and description. Prices in INR."),
    ("Why it matters", "The only real-world catalogue of the four, and Indian — the names, brands, MRP vs selling price and categories "
                       "match what a kirana or supermarket in India actually stocks. Use it as the item master / catalogue an agent "
                       "looks products up in. It has no stock quantities."),
    ("Grain", "One row = one SKU (product + brand + price). sku_id is a surrogate key added here."),
    ("Agent use cases", "Product lookup / RAG over descriptions, catalogue normalisation (mapping messy shop item names to clean SKUs), "
                        "MRP vs selling-price checks, category mapping for a new shop's stock list."),
    ("Source", "\"BigBasket Entire Product List (~28K datasets)\" (Kaggle), mirror: github.com/AmrBoghdady74/BigBasket-Products-Analysis. "
               "Scraped listing data; snapshot date not stated (circa 2021) — prices are out of date. " + SRC_NOTE),
    ("Not included", "Beauty & Hygiene, Cleaning & Household, Kitchen/Garden/Pets and Baby Care categories (non-food)."),
])
ws = wb.create_sheet("Data")
n4 = write_df(ws, d4, {"mrp_inr": "money", "sale_price_inr": "money", "discount_pct": "pct", "rating": "dec"},
              table_name="ProductMaster", widths={"description": 60, "product_name": 40, "listed_in_sub_categories": 30})
cols = {c: get_column_letter(i + 1) for i, c in enumerate(d4.columns)}
rng = lambda c: f"Data!${cols[c]}$2:${cols[c]}${n4}"
ws = wb.create_sheet("Summary")
ws["A1"], ws["A1"].font = "Catalogue by category", TITLE
ws["A2"] = "Formulas over the Data sheet. Prices in INR. Blank average rating = no SKU in that category was rated in the source."
ws["A2"].font = BODY
fm = ["int", "int", "money", "money", "pct", "pct", "dec"]
tr = summary_table(ws, 4, ["Category", "SKUs", "Rated SKUs", "Avg MRP (₹)", "Avg sale price (₹)",
                           "Avg discount", "Share discounted", "Avg rating (rated SKUs)"],
                   sorted(d4.category.unique()),
                   [f"=COUNTIFS({rng('category')},{{k}})", f"=COUNTIFS({rng('category')},{{k}},{rng('rating_missing')},FALSE)",
                    f"=AVERAGEIFS({rng('mrp_inr')},{rng('category')},{{k}})", f"=AVERAGEIFS({rng('sale_price_inr')},{rng('category')},{{k}})",
                    f"=AVERAGEIFS({rng('discount_pct')},{rng('category')},{{k}})",
                    f'=COUNTIFS({rng("category")},{{k}},{rng("discount_pct")},">0")/B{{r}}',
                    f"=IFERROR(AVERAGEIFS({rng('rating')},{rng('category')},{{k}},{rng('rating_missing')},FALSE),\"\")"], fm)
ws.cell(row=tr, column=1, value="Total").font = BOLD
for j, L in enumerate("BCDEFGH", 2):
    f = {"B": f"=SUM(B5:B{tr-1})", "C": f"=SUM(C5:C{tr-1})", "D": f"=AVERAGE({rng('mrp_inr')})",
         "E": f"=AVERAGE({rng('sale_price_inr')})", "F": f"=AVERAGE({rng('discount_pct')})",
         "G": f'=COUNTIFS({rng("discount_pct")},">0")/B{tr}', "H": f"=AVERAGE({rng('rating')})"}[L]
    c = ws.cell(row=tr, column=j, value=f)
    c.font, c.number_format = BOLD, FMT[fm[j - 2]]
ws.column_dimensions["A"].width = 28
for L in "BCDEFGH":
    ws.column_dimensions[L].width = 17
dictionary(wb.create_sheet("Data Dictionary"), [
    ("Data", "sku_id", "text", "Surrogate key BB00001… added in cleaning."),
    ("Data", "product_name", "text", "Product title as listed (whitespace normalised)."),
    ("Data", "brand", "text", "Brand; 'Unknown' where missing. 'Fresho' and 'bb Royal' are BigBasket private labels."),
    ("Data", "category", "text", "Top-level BigBasket category (7 food categories kept)."),
    ("Data", "sub_category", "text", "Primary sub-category (first listing kept)."),
    ("Data", "listed_in_sub_categories", "text", "All sub-categories the same SKU appeared under, '|'-separated."),
    ("Data", "product_type", "text", "Finest product type level."),
    ("Data", "mrp_inr", "number", "Maximum retail price, ₹."),
    ("Data", "sale_price_inr", "number", "Selling price on BigBasket, ₹."),
    ("Data", "discount_pct", "percent", "Derived: (mrp − sale price) ÷ mrp."),
    ("Data", "rating", "number", "Customer rating 1–5; blank when not rated (not imputed)."),
    ("Data", "rating_missing", "boolean", "TRUE when rating is blank."),
    ("Data", "description", "text", "Marketing description (blog-link boilerplate removed). Good text for RAG/embedding tests."),
])
cleaning_log(wb.create_sheet("Cleaning Log"), "DS4_india_product_master")
finish(wb, "DS4_India_Product_Master.xlsx")
