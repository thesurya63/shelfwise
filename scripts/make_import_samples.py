"""Make sample billing-software exports for the importer tests (tests/samples/).

We have no real exports yet, and data/ is read-only, so these files are GENERATED: the same new
deliveries and bills for the demo shop on 30 Nov 2026, written the way four common Indian programs
lay out their registers (title rows, their column names, their date / number / quantity styles).
When a real export arrives from a shop, add it next to these as one more test file.

Run with:   python -m scripts.make_import_samples
"""

from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "tests" / "samples"
SHOP = "Sri Balaji Kirana Stores"
PRODUCTS = pd.read_csv(ROOT / "data" / "demo_kirana" / "products.csv").set_index("sku_id")


def name(sku: str) -> str:
    """How the shop's software names a product: brand + product name (as most shops type it)."""
    p = PRODUCTS.loc[sku]
    if str(p["product_name"]).lower().startswith(str(p["brand"]).lower()):
        return p["product_name"]                        # 'Thums Up', not 'Thums Up Thums Up'
    return f"{p['brand']} {p['product_name']}"


# ------------------------------------------------------------ the deliveries (one truth, four layouts)
# (supplier, gstin, invoice, item name, code, qty, unit, rate, mrp, expiry)
NEW_SUPPLIER = ("Sri Krishna Agencies", "36AAACS1234K1Z2")
PURCHASES = [
    ("Annapurna Wholesale Traders", "", "02/2611/0501", name("KS022"), "V-022", 10, "Pcs", 273.00, 300.0, "2027-05-31"),
    ("Annapurna Wholesale Traders", "", "02/2611/0501", name("KS050"), "V-050", 20, "Pcs", 27.90, 30.0, "2027-08-31"),
    ("Annapurna Wholesale Traders", "", "02/2611/0501", name("KS036"), "V-036", 6, "Pcs", 166.50, 185.0, "2027-04-30"),
    ("Sri Lakshmi Dairy Agency", "", "01/2611/0602", name("KS001"), "V-001", 54, "Pcs", 30.69, 33.0, "2026-12-02"),
    ("Sri Lakshmi Dairy Agency", "", "01/2611/0602", name("KS004"), "V-004", 12, "Pcs", 69.75, 75.0, "2026-12-06"),
    ("Coastal Beverages", "", "CB/2611/0331", name("KS105"), "V-105", 12, "Pcs", 136.00, 160.0, "2027-03-31"),
    (*NEW_SUPPLIER, "SKA/1123", "Sona Masoori Rice 25kg", "V-501", 2, "Bag", 1450.00, 1600.0, ""),
    (*NEW_SUPPLIER, "SKA/1123", "Gold Drop Groundnut Oil 1L", "V-502", 12, "Pcs", 165.00, 190.0, "2027-06-30"),
]

# Customer bills made on the shop's own computer: (bill no, item name, code, qty, rate, payment)
SALES = [
    ("S-1001", name("KS007"), "V-007", 2, 64.00, "UPI"),
    ("S-1001", name("KS050"), "V-050", 1, 30.00, "UPI"),
    ("S-1002", name("KS022"), "V-022", 1, 300.00, "Cash"),
    ("S-1003", "Paan Masala Sweet", "V-900", 1, 10.00, "Cash"),      # not in our product list
]

# Their closing stock at the end of 29 Nov: the same as ours (daily_stock.csv), except two planted
# gaps -- KS041 three fewer, KS105 two more -- and one item we don't stock.
OURS = pd.read_csv(ROOT / "data" / "demo_kirana" / "daily_stock.csv").query("date == '2026-11-29'") \
    .set_index("sku_id")["closing_qty"]
GAPS = {"KS041": -3, "KS105": 2}
STOCK = [(name(sku), int(OURS[sku]) + GAPS.get(sku, 0)) for sku in ("KS022", "KS007", "KS050", "KS041", "KS105")] \
    + [("Paan Masala Sweet", 25)]


def money(x: float) -> str:
    """Indian grouping, as the programs print it: 1450 -> '1,450.00'."""
    whole, paise = f"{x:.2f}".split(".")
    head, tail = whole[:-3], whole[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    return ",".join(([head] if head else []) + groups + [tail]) + "." + paise


def write(rows: list[list], filename: str) -> None:
    path = OUT / filename
    frame = pd.DataFrame(rows)
    if path.suffix == ".xlsx":
        frame.to_excel(path, header=False, index=False)
    else:
        frame.to_csv(path, header=False, index=False, encoding="utf-8")
    print(f"wrote {path.relative_to(ROOT)}  ({len(rows)} rows)")


def tally_purchases() -> None:
    rows = [[SHOP], ["Purchase Register"], ["1-Nov-2026 to 30-Nov-2026"], [],
            ["Date", "Particulars", "Voucher No.", "Supplier Invoice No.", "GSTIN/UIN", "Stock Item",
             "Quantity", "Rate", "Value"]]
    for n, (party, gstin, inv, item, _, qty, unit, rate, _, _) in enumerate(PURCHASES, start=1):
        rows.append(["30-Nov-26", party, str(n), inv, gstin, item, f"{qty} {unit}", f"{rate:.2f}/{unit}",
                     money(qty * rate)])
    rows.append(["Grand Total", "", "", "", "", "", "", "", money(sum(p[5] * p[7] for p in PURCHASES))])
    write(rows, "tally_purchases.xlsx")


def marg_purchases() -> None:
    rows = [["MARG ERP 9+  PURCHASE REGISTER"], [f"{SHOP}  From 01/11/2026 To 30/11/2026"],
            ["Bill Date", "Bill No.", "Party Name", "Item Name", "Batch", "Expiry", "Qty", "Free", "Unit",
             "Rate", "MRP", "Amount"]]
    for party, _, inv, item, _, qty, unit, rate, mrp, exp in PURCHASES:
        expiry = f"{exp[5:7]}/{exp[2:4]}" if exp else ""                   # Marg prints MM/YY
        rows.append(["30/11/2026", inv, party, item, "B" + inv[-3:], expiry, qty, 0, unit, f"{rate:.2f}",
                     f"{mrp:.2f}", money(qty * rate)])
    write(rows, "marg_purchases.csv")


def busy_purchases() -> None:
    rows = [["Purchase Register (Item Wise)"], [],
            ["Date", "Vch/Bill No", "Party", "Item", "Qty.", "Unit", "Price", "Amount"]]
    for party, _, inv, item, _, qty, unit, rate, _, _ in PURCHASES:
        rows.append(["30-11-2026", inv, party, item, qty, unit, rate, round(qty * rate, 2)])
    write(rows, "busy_purchases.xlsx")


def vyapar_purchases() -> None:
    rows = [["Date", "Invoice No", "Party Name", "Item Name", "Item Code", "Quantity", "Unit", "Price/Unit",
             "Discount", "Tax %", "Amount", "Expiry Date"]]
    for party, _, inv, item, code, qty, unit, rate, _, exp in PURCHASES:
        expiry = f"{exp[8:10]}/{exp[5:7]}/{exp[0:4]}" if exp else ""
        rows.append(["30/11/2026", inv, party, item, code, qty, unit, f"{rate:.2f}", "0.00", "5",
                     f"{qty * rate * 1.05:.2f}", expiry])
    write(rows, "vyapar_purchases.csv")


def tally_sales() -> None:
    rows = [[SHOP], ["Sales Register"], ["30-Nov-2026"], [],
            ["Date", "Particulars", "Voucher No.", "Stock Item", "Quantity", "Rate", "Value"]]
    for bill, item, _, qty, rate, _ in SALES:
        rows.append(["30-Nov-26", "Cash", bill, item, f"{qty} Pcs", f"{rate:.2f}/Pcs", money(qty * rate)])
    write(rows, "tally_sales.xlsx")


def vyapar_sales() -> None:
    rows = [["Date", "Invoice No", "Party Name", "Item Name", "Item Code", "Quantity", "Unit", "Price/Unit",
             "Amount", "Payment Type"]]
    for bill, item, code, qty, rate, pay in SALES:
        rows.append(["30/11/2026", bill, "Walk-in Customer", item, code, qty, "Nos", f"{rate:.2f}",
                     f"{qty * rate:.2f}", pay])
    write(rows, "vyapar_sales.csv")


def tally_stock() -> None:
    rows = [[SHOP], ["Stock Summary"], ["As on 30-Nov-2026"], [],
            ["Particulars", "Closing Quantity", "Rate", "Value"]]
    for item, qty in STOCK:
        rows.append([item, f"{qty} Pcs", "", ""])
    write(rows, "tally_stock.xlsx")


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    for make in (tally_purchases, marg_purchases, busy_purchases, vyapar_purchases,
                 tally_sales, vyapar_sales, tally_stock):
        make()
