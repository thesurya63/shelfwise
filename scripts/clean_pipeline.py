"""Grocery / supermarket inventory data — cleaning pipeline.

Reads the four raw sources from raw/ and writes cleaned CSVs to clean/ plus a
cleaning log (clean/cleaning_log.csv). Re-run any time: python clean_pipeline.py <raw_dir> <out_dir>
"""
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

RAW = Path(sys.argv[1])
OUT = Path(sys.argv[2])
OUT.mkdir(parents=True, exist_ok=True)
LOG = []
USD_INR = 95.6  # mid-market rate, Wise, late Nov 2026


def log(dataset, table, step, rows_affected, note):
    LOG.append(dict(dataset=dataset, table=table, step=step,
                    rows_affected=int(rows_affected), note=note))


def snake(cols):
    out = []
    for c in cols:
        c = re.sub(r"[^0-9a-zA-Z]+", "_", c.strip()).strip("_").lower()
        out.append(c)
    return out


# ---------------------------------------------------------------- DS1
# Multi-store daily SKU panel (Kaggle "Retail Store Inventory Forecasting"), Groceries rows only.
ds, tb = "DS1_store_daily_inventory", "store_daily"
r = pd.read_csv(RAW / "retail_store_inventory.csv")
log(ds, tb, "load", len(r), "Raw rows, all 5 categories")
r.columns = snake(r.columns)
r = r.rename(columns={"holiday_promotion": "is_holiday_promo", "weather_condition": "weather",
                      "discount": "discount_pct"})
n = len(r)
r = r[r["category"] == "Groceries"].copy()
log(ds, tb, "filter niche", n - len(r), "Kept Category = Groceries only; other categories dropped")
r["date"] = pd.to_datetime(r["date"])
d = r.duplicated(["date", "store_id", "product_id"]).sum()
r = r.drop_duplicates(["date", "store_id", "product_id"])
log(ds, tb, "dedupe on date+store+product", d, "Grain check")
neg = (r["demand_forecast"] < 0).sum()
r["demand_forecast_was_negative"] = r["demand_forecast"] < 0
r["demand_forecast"] = r["demand_forecast"].clip(lower=0).round(2)
log(ds, tb, "clip negative forecast", neg, "Negative demand forecasts set to 0 and flagged")
r["discount_pct"] = r["discount_pct"] / 100
r["is_holiday_promo"] = r["is_holiday_promo"].astype(bool)
r["effective_price"] = (r["price"] * (1 - r["discount_pct"])).round(2)
r["price_gap_vs_competitor"] = (r["effective_price"] - r["competitor_pricing"]).round(2)
r["sell_through_rate"] = (r["units_sold"] / r["inventory_level"]).round(4)
r["forecast_error"] = (r["units_sold"] - r["demand_forecast"]).round(2)
r["days_of_cover"] = np.where(r["units_sold"] > 0, (r["inventory_level"] / r["units_sold"]).round(2), np.nan)
r["low_stock_flag"] = r["days_of_cover"] < 1.5
log(ds, tb, "derive KPIs", len(r), "effective_price, price_gap, sell_through, forecast_error, days_of_cover, low_stock_flag")
r = r.sort_values(["store_id", "product_id", "date"])
r["date"] = r["date"].dt.date
r = r.rename(columns={"price": "price_inr", "competitor_pricing": "competitor_price_inr", "effective_price": "effective_price_inr", "price_gap_vs_competitor": "price_gap_vs_competitor_inr"})
log(ds, tb, "currency", len(r), "Source states no currency; price columns labelled as INR (values 10-100 fit Indian grocery prices)")
r.to_csv(OUT / "ds1_store_daily_inventory.csv", index=False)
log(ds, tb, "final", len(r), "Clean rows written")

# ---------------------------------------------------------------- DS2
# Single-store SKU stock snapshot (Kaggle "Grocery Inventory and Sales Dataset").
ds, tb = "DS2_sku_stock_snapshot", "sku_snapshot"
g = pd.read_csv(RAW / "Grocery_Inventory.csv")
log(ds, tb, "load", len(g), "Raw rows")
g.columns = snake(g.columns)
g = g.rename(columns={"catagory": "category", "warehouse_location": "storage_address"})
miss = g["category"].isna()
lookup = g.dropna(subset=["category"]).groupby("product_name")["category"].agg(lambda s: s.mode().iat[0])
g.loc[miss, "category"] = g.loc[miss, "product_name"].map(lookup)
log(ds, tb, "fill missing category", miss.sum(), "Filled from the most common category of the same product name")
g["unit_price"] = g["unit_price"].str.replace(r"[$,]", "", regex=True).astype(float)
log(ds, tb, "parse price", len(g), "Stripped '$' and cast to number (currency USD in source)")
for c in ["date_received", "last_order_date", "expiration_date"]:
    g[c] = pd.to_datetime(g[c], format="%m/%d/%Y")
log(ds, tb, "parse dates", len(g), "M/D/YYYY text to ISO dates")
g = g.drop(columns=["percentage"])
log(ds, tb, "drop column", len(g), "'percentage' dropped: undocumented, mixed signs/leading zeros, no derivable meaning")
g["flag_expiry_before_received"] = g["expiration_date"] < g["date_received"]
log(ds, tb, "flag", g["flag_expiry_before_received"].sum(), "Expiry date earlier than received date (logically impossible)")
g["flag_last_order_before_received"] = g["last_order_date"] < g["date_received"]
log(ds, tb, "flag", g["flag_last_order_before_received"].sum(), "Last order date earlier than received date (possible, but check)")
q1 = g.groupby("category")["unit_price"].transform(lambda s: s.quantile(.25))
q3 = g.groupby("category")["unit_price"].transform(lambda s: s.quantile(.75))
g["flag_price_outlier"] = g["unit_price"] > q3 + 1.5 * (q3 - q1)
log(ds, tb, "flag", g["flag_price_outlier"].sum(), "Unit price above Q3+1.5*IQR within its category")
g["unit_price_inr"] = (g["unit_price"] * USD_INR).round(2)
log(ds, tb, "currency", len(g), f"USD converted to INR at {USD_INR} per USD")
g["shelf_life_days"] = (g["expiration_date"] - g["date_received"]).dt.days
for c in ["date_received", "last_order_date", "expiration_date"]:
    g[c] = g[c].dt.date
cols = ["product_id", "product_name", "category", "status", "supplier_id", "supplier_name", "storage_address",
        "date_received", "last_order_date", "expiration_date", "shelf_life_days", "stock_quantity",
        "reorder_level", "reorder_quantity", "unit_price_inr", "sales_volume", "inventory_turnover_rate",
        "flag_expiry_before_received", "flag_last_order_before_received", "flag_price_outlier"]
g = g[cols].sort_values(["category", "product_name"])
g.to_csv(OUT / "ds2_sku_stock_snapshot.csv", index=False)
log(ds, tb, "final", len(g), "Clean rows written")

# ---------------------------------------------------------------- DS3
# Relational grocery ops (raw multi-delimiter export): products, suppliers, stock movements, sales.
ds = "DS3_grocery_ops_relational"


def dedupe_ids(df, key, table):
    n0 = len(df)
    df = df.drop_duplicates()
    log(ds, table, "drop exact duplicates", n0 - len(df), "Identical rows")
    n1 = len(df)
    df = df.drop_duplicates(subset=[key], keep="first")
    log(ds, table, "resolve conflicting IDs", n1 - len(df), f"Same {key} with different values; kept first occurrence")
    return df


p = pd.read_csv(RAW / "products.csv", sep=";", decimal=",")
log(ds, "products", "load", len(p), "';' delimiter, ',' decimals")
p.columns = snake(p.columns)
p = dedupe_ids(p, "product_id", "products")
p["status"] = p["status"].str.title()
p["brand"] = p["brand"].fillna("Unknown")
log(ds, "products", "fill missing brand", (p["brand"] == "Unknown").sum(), "Missing brand set to 'Unknown'")
ratio = (p["unit_cost"] / p["list_price"]).groupby(p["category"]).transform("median")
imp = p["unit_cost"].isna()
p["unit_cost_imputed"] = imp
p.loc[imp, "unit_cost"] = (p.loc[imp, "list_price"] * ratio[imp]).round(2)
log(ds, "products", "impute unit_cost", imp.sum(), "Missing cost = list_price x category median cost/price ratio; flagged")
p["gross_margin_pct"] = ((p["list_price"] - p["unit_cost"]) / p["list_price"]).round(4)
p99 = p["list_price"].quantile(.99)
p["flag_price_outlier"] = p["list_price"] > p99
log(ds, "products", "flag", p["flag_price_outlier"].sum(), f"List price above 99th percentile ({p99:.2f})")
p = p.sort_values("product_id")

s = pd.read_csv(RAW / "suppliers.csv", sep="|")
log(ds, "suppliers", "load", len(s), "'|' delimiter")
s.columns = snake(s.columns)
s = s.rename(columns={"contact_info": "phone"})
s = dedupe_ids(s, "supplier_id", "suppliers").sort_values("supplier_id")

i = pd.read_csv(RAW / "inventory.csv")
log(ds, "inventory_movements", "load", len(i), "',' delimiter")
i.columns = snake(i.columns)
i = i.rename(columns={"warehouse_location": "warehouse"})
i = dedupe_ids(i, "inventory_id", "inventory_movements")
i["warehouse"] = i["warehouse"].fillna("Unknown")
log(ds, "inventory_movements", "fill missing warehouse", (i["warehouse"] == "Unknown").sum(), "Missing warehouse set to 'Unknown'")
bad = (i["beginning_stock"] + i["received"] - i["sold"] != i["ending_stock"]).sum()
log(ds, "inventory_movements", "check stock balance", bad, "beginning + received - sold = ending; rows failing")
i["date"] = pd.to_datetime(i["date"]).dt.date
i = i.sort_values(["product_id", "date"])

t = pd.read_csv(RAW / "transactions.csv", sep="\t", decimal=",")
log(ds, "sales_transactions", "load", len(t), "Tab delimiter, ',' decimals")
t.columns = snake(t.columns)
t = dedupe_ids(t, "transaction_id", "sales_transactions")
t["date"] = pd.to_datetime(t["date"]).dt.date
t["list_price"] = t["list_price"].round(2)
bad = ((t["units_sold"] * t["list_price"] - t["sales_amount"]).abs() > 0.05).sum()
log(ds, "sales_transactions", "check amount", bad, "units_sold x list_price = sales_amount; rows failing")
t = t.drop(columns=["employee_id"])
log(ds, "sales_transactions", "drop column", len(t), "employee_id dropped (salesforce table out of inventory scope)")
t = t.sort_values(["date", "transaction_id"])

for name, frame, key, ref, refkey in [("inventory_movements", i, "product_id", p, "product_id"),
                                       ("sales_transactions", t, "product_id", p, "product_id"),
                                       ("products", p, "supplier_id", s, "supplier_id")]:
    log(ds, name, f"FK check {key}", (~frame[key].isin(ref[refkey])).sum(), "Orphan keys (should be 0)")

p = p.rename(columns={"unit_cost": "unit_cost_inr", "list_price": "list_price_inr"})
t = t.rename(columns={"sales_amount": "sales_amount_inr", "list_price": "list_price_inr"})
log(ds, "products+sales", "currency", len(p) + len(t), "Source states no currency; price columns labelled as INR")
p.to_csv(OUT / "ds3_products.csv", index=False)
s.to_csv(OUT / "ds3_suppliers.csv", index=False)
i.to_csv(OUT / "ds3_inventory_movements.csv", index=False)
t.to_csv(OUT / "ds3_sales_transactions.csv", index=False)
for name, frame in [("products", p), ("suppliers", s), ("inventory_movements", i), ("sales_transactions", t)]:
    log(ds, name, "final", len(frame), "Clean rows written")

# ---------------------------------------------------------------- DS4
# BigBasket (India) product catalogue, food categories only — item master with INR prices.
ds, tb = "DS4_india_product_master", "bigbasket_food"
b = pd.read_csv(RAW / "BigBasket Products.csv")
log(ds, tb, "load", len(b), "Raw rows, all categories")
b = b.drop(columns=["index"])
food = ["Fruits & Vegetables", "Foodgrains, Oil & Masala", "Bakery, Cakes & Dairy", "Beverages",
        "Snacks & Branded Foods", "Eggs, Meat & Fish", "Gourmet & World Food"]
n = len(b)
b = b[b["category"].isin(food)].copy()
log(ds, tb, "filter niche", n - len(b), "Kept food & grocery categories; beauty, household, kitchen, baby dropped")
for c in ["product", "brand", "category", "sub_category", "type", "description"]:
    b[c] = b[c].astype("string").str.strip().str.replace(r"\s+", " ", regex=True)
nb = b["product"].isna().sum() + b["brand"].isna().sum()
b = b.dropna(subset=["product"])
b["brand"] = b["brand"].fillna("Unknown")
log(ds, tb, "nulls in name/brand", nb, "Rows without product name dropped; missing brand set to 'Unknown'")
b["description"] = b["description"].str.replace(r"For Beauty tips.*$|For more.*bigbasket\.blog/?", "", regex=True).str.strip()
grp = b.groupby(["product", "brand", "sale_price", "market_price"])["sub_category"].agg(lambda s: " | ".join(sorted(set(s))))
n = len(b)
b = b.drop_duplicates(["product", "brand", "sale_price", "market_price"]).copy()
b["listed_in_sub_categories"] = [grp[(a, bb, c, d)] for a, bb, c, d in zip(b["product"], b["brand"], b["sale_price"], b["market_price"])]
log(ds, tb, "dedupe SKU", n - len(b), "Same product+brand+price listed under several sub-categories; merged, all listings kept in listed_in_sub_categories")
b = b.rename(columns={"product": "product_name", "sale_price": "sale_price_inr", "market_price": "mrp_inr", "type": "product_type"})
b["discount_pct"] = ((b["mrp_inr"] - b["sale_price_inr"]) / b["mrp_inr"]).round(4)
b["rating_missing"] = b["rating"].isna()
log(ds, tb, "flag missing rating", b["rating_missing"].sum(), "Rating left blank (not imputed) and flagged")
b.insert(0, "sku_id", [f"BB{n:05d}" for n in range(1, len(b) + 1)])
log(ds, tb, "add key", len(b), "Surrogate sku_id added (source has no product code)")
cols = ["sku_id", "product_name", "brand", "category", "sub_category", "listed_in_sub_categories", "product_type",
        "mrp_inr", "sale_price_inr", "discount_pct", "rating", "rating_missing", "description"]
b = b[cols].sort_values(["category", "sub_category", "product_name"])
b.to_csv(OUT / "ds4_india_product_master.csv", index=False)
log(ds, tb, "final", len(b), "Clean rows written")

pd.DataFrame(LOG).to_csv(OUT / "cleaning_log.csv", index=False)
print(pd.DataFrame(LOG).to_string())
