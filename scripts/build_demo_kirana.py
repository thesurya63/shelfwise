"""DS5 — Demo kirana store: 90 days of simulated operations on ~150 real BigBasket products, all money in INR.

python build_demo_kirana.py <raw_dir> <out_dir>
Deterministic (seed 42). Every number is simulated except product names, brands, categories and MRP,
which come from the BigBasket catalogue.
"""
import json
import sys
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

RAW, OUT = Path(sys.argv[1]), Path(sys.argv[2])
OUT.mkdir(parents=True, exist_ok=True)
rng = np.random.default_rng(42)

START, DAYS = date(2026, 9, 1), 90
DATES = [START + timedelta(d) for d in range(DAYS)]
AS_OF = DATES[-1] + timedelta(1)  # 2026-11-30, the "today" for agents
DIWALI = date(2026, 11, 8)

# ------------------------------------------------------------------ product selection
SUPPLIERS = pd.DataFrame([
    ("SUP01", "Sri Lakshmi Dairy Agency", "Milk, curd, paneer, butter, bread, eggs", 1, "Daily, 6 am", "Cash on delivery", 4.6),
    ("SUP02", "Annapurna Wholesale Traders", "Atta, rice, dal, oil, sugar, salt", 2, "Mon / Wed / Fri", "7-day credit", 4.2),
    ("SUP03", "Venkateswara FMCG Distributors", "Biscuits, snacks, noodles, tea, coffee, masala, sauces", 3, "Tue / Sat", "15-day credit", 4.0),
    ("SUP04", "Sai Home Care Agencies", "Detergents, soaps, toothpaste, shampoo, cleaners", 4, "Thursday", "15-day credit", 3.8),
    ("SUP05", "Ravi Vegetable Mandi", "Onion, potato, tomato and other vegetables", 1, "Daily, 7 am", "Cash on delivery", 4.4),
    ("SUP06", "Coastal Beverages", "Soft drinks, juices, water", 2, "Mon / Thu", "7-day credit", 3.4),
], columns=["supplier_id", "supplier_name", "supplies", "lead_time_days", "delivery_days", "payment_terms", "rating"])

# sub_category -> (quota, supplier, base daily units, shelf life days or None, margin, is_perishable)
PLAN = {
    "Dairy":                     (9, "SUP01", 6.0, None, 0.07, True),   # shelf life set per product below
    "Breads & Buns":             (4, "SUP01", 5.0, 4, 0.10, True),
    "Eggs":                      (2, "SUP01", 4.0, 14, 0.08, True),
    "Fresh Vegetables":          (6, "SUP05", 6.0, 6, 0.25, True),
    "Atta, Flours & Sooji":      (6, "SUP02", 2.0, 90, 0.09, False),
    "Rice & Rice Products":      (5, "SUP02", 1.6, 365, 0.09, False),
    "Dals & Pulses":             (8, "SUP02", 2.0, 300, 0.10, False),
    "Edible Oils & Ghee":        (8, "SUP02", 1.8, 270, 0.08, False),
    "Salt, Sugar & Jaggery":     (4, "SUP02", 3.0, 365, 0.07, False),
    "Masalas & Spices":          (10, "SUP03", 1.2, 365, 0.15, False),
    "Biscuits & Cookies":        (12, "SUP03", 4.0, 180, 0.14, False),
    "Snacks & Namkeen":          (9, "SUP03", 3.0, 120, 0.15, False),
    "Noodle, Pasta, Vermicelli": (6, "SUP03", 3.5, 270, 0.12, False),
    "Tea":                       (5, "SUP03", 1.3, 365, 0.12, False),
    "Coffee":                    (3, "SUP03", 0.9, 365, 0.12, False),
    "Health Drink, Supplement":  (3, "SUP03", 0.6, 365, 0.10, False),
    "Spreads, Sauces, Ketchup":  (4, "SUP03", 0.9, 365, 0.14, False),
    "Energy & Soft Drinks":      (6, "SUP06", 3.0, 180, 0.15, False),
    "Water":                     (2, "SUP06", 5.0, 180, 0.20, False),
    "Detergents & Dishwash":     (8, "SUP04", 1.4, None, 0.15, False),
    "Bath & Hand Wash":          (8, "SUP04", 1.5, None, 0.17, False),
    "Oral Care":                 (5, "SUP04", 1.2, None, 0.16, False),
    "Hair Care":                 (4, "SUP04", 0.8, None, 0.18, False),
    "Fresheners & Repellents":   (3, "SUP04", 0.7, None, 0.18, False),
    "Feminine Hygiene":          (2, "SUP04", 0.6, None, 0.15, False),
}
BRANDS = ["Amul", "Aashirvaad", "Tata Salt", "Tata Sampann", "Fortune", "Parle", "Britannia", "Maggi", "Nestle", "Surf Excel",
          "Vim", "Colgate", "Dettol", "Lifebuoy", "Haldiram's", "Bingo", "Kissan", "Brooke Bond", "Bru", "Nescafe", "Dabur",
          "Saffola", "Everest", "MDH", "Catch", "Rin", "Tide", "Ariel", "Lizol", "Harpic", "Sunfeast", "Heritage", "Nandini",
          "Gold Winner", "Sundrop", "Fresho", "bb Royal", "Tata Tea", "Cadbury", "Pepsodent", "Clinic Plus", "Lux", "Santoor",
          "Hamam", "Medimix", "Mysore Sandal", "Gowardhan", "iD", "Modern", "Horlicks", "Boost", "Bournvita", "Ghadi", "Wheel",
          "Exo", "Pril", "Odonil", "Good knight", "All Out", "Whisper", "Stayfree", "Parachute", "Top Ramen", "MTR", "Aachi",
          "Sakthi", "Eastern", "Pillsbury", "Kellogg's", "Real", "Bisleri", "Kinley", "Coca Cola", "Thums Up", "Sprite",
          "Maaza", "Frooti", "Gits", "Priya", "Patanjali", "Kurkure", "Lay's", "Too Yumm", "Head & Shoulders", "Pears"]
AVOID = r"organic|gluten|sugar free|keto|imported|gourmet|ice cream|cheese blend|diced|cinnamon|quinoa|vegan|matic|front load|combo|\+|gift|pack of \d{2}"

bb = pd.read_csv(RAW / "BigBasket Products.csv")
bb["brand"] = bb["brand"].astype(str).str.strip()
bb["product"] = bb["product"].astype(str).str.strip()
bb = bb[bb["brand"].isin(BRANDS) & ~bb["product"].str.contains(AVOID, case=False, regex=True)]
bb = bb[(bb["market_price"] >= 10) & (bb["market_price"] <= 700)]
bb = bb.drop_duplicates(["product", "brand"])
bb["brand_rank"] = bb["brand"].map({b: i for i, b in enumerate(BRANDS)})

KEYS = {
    "Dairy": ["toned milk", "taaza", "full cream", "double toned", "dahi", "curd", "paneer", "butter", "buttermilk", "lassi"],
    "Breads & Buns": ["sandwich", "white bread", "brown bread", "milk bread", "bread", "pav", "bun"],
    "Eggs": ["egg"],
    "Fresh Vegetables": ["onion", "potato", "tomato", "green chilli", "coriander", "carrot", "ginger", "beans", "lemon", "cucumber"],
    "Atta, Flours & Sooji": ["whole wheat atta", "atta", "sooji", "rava", "maida", "besan"],
    "Rice & Rice Products": ["sona masoori", "ponni", "basmati", "idli", "rice"],
    "Dals & Pulses": ["toor", "moong", "urad", "chana", "masoor", "rajma"],
    "Edible Oils & Ghee": ["sunflower", "groundnut", "ghee", "mustard", "rice bran", "soya", "refined"],
    "Salt, Sugar & Jaggery": ["salt", "sugar", "jaggery"],
    "Masalas & Spices": ["turmeric", "chilli powder", "coriander powder", "garam masala", "sambar", "rasam", "jeera", "mustard", "chicken masala", "pepper"],
    "Biscuits & Cookies": ["parle-g", "glucose", "marie", "good day", "bourbon", "hide & seek", "krackjack", "milk bikis", "50-50", "monaco", "tiger", "nice", "cream"],
    "Snacks & Namkeen": ["bhujia", "mixture", "namkeen", "chips", "kurkure", "mad angles", "peanut", "murukku", "sev"],
    "Noodle, Pasta, Vermicelli": ["maggi", "masala noodles", "yippee", "vermicelli", "pasta", "noodles"],
    "Tea": ["red label", "taaza", "tata tea", "3 roses", "tea"],
    "Coffee": ["bru", "nescafe", "filter coffee", "coffee"],
    "Health Drink, Supplement": ["horlicks", "boost", "bournvita"],
    "Spreads, Sauces, Ketchup": ["tomato ketchup", "ketchup", "jam", "sauce"],
    "Energy & Soft Drinks": ["thums up", "coca", "sprite", "maaza", "frooti", "limca", "fanta", "soda"],
    "Water": ["water"],
    "Detergents & Dishwash": ["surf excel", "rin", "tide", "ariel", "wheel", "ghadi", "vim", "pril", "exo", "dishwash"],
    "Bath & Hand Wash": ["lifebuoy", "lux", "santoor", "hamam", "medimix", "mysore sandal", "dettol", "pears", "soap"],
    "Oral Care": ["toothpaste", "colgate", "pepsodent", "toothbrush"],
    "Hair Care": ["shampoo", "coconut oil", "parachute", "clinic plus", "hair oil"],
    "Fresheners & Repellents": ["odonil", "good knight", "all out", "mosquito", "coil", "refill"],
    "Feminine Hygiene": ["whisper", "stayfree", "pads"],
}
BAD = r"sliced|strips|thai|quail|sanitizer|special edition|kit|women|little champs|sugar release|cubes|chiplets|marmalade|twist|teaveda|tulsi|vedica|after wash|nature's super|milkshake|milk shake|kool|lactose|powder milk|condensed|cheese|shrikhand|flavoured|spreadz|farmlite|nutricrunch|millet|quinoa|oats|sugar-free|stevia|brown sugar|organic|cold pressed|extra virgin"
bb2 = bb[~bb["product"].str.contains(BAD, case=False, regex=True)].copy()
rows = []
for sub, (quota, sup, base, life, margin, perish) in PLAN.items():
    pool = bb2[bb2["sub_category"] == sub].copy()
    if sub == "Dairy":
        pool = pool[~(pool["product"].str.contains("milk", case=False) & (pool["market_price"] > 80))]
    if sub == "Fresh Vegetables":
        pool = pool[pool["brand"] == "Fresho"]
    low = (pool["product"] + " " + pool["brand"]).str.lower()
    pool["kw"] = [next((i for i, k in enumerate(KEYS[sub]) if k in t), 99) for t in low]
    pool = pool[pool["kw"] < 99].sort_values(["kw", "brand_rank", "rating"], ascending=[True, True, False])
    first = pool.drop_duplicates("kw")          # one product per keyword first, for variety
    take = pd.concat([first, pool.drop(first.index)]).head(quota)
    for _, x in take.iterrows():
        rows.append(dict(source_bb_index=int(x["index"]), product_name=x["product"], brand=x["brand"],
                         category=x["category"], sub_category=sub, mrp_inr=float(x["market_price"]),
                         supplier_id=sup, base=base, life=life, margin=margin, perishable=perish))
P = pd.DataFrame(rows)

# per-product shelf life for dairy
def dairy_life(name):
    n = name.lower()
    if "milk" in n and "powder" not in n and "condensed" not in n:
        return 2
    if any(k in n for k in ["dahi", "curd", "lassi", "buttermilk", "chaas"]):
        return 5
    if "paneer" in n:
        return 6
    if "butter" in n or "cheese" in n or "ghee" in n:
        return 120
    return 30
P["shelf_life_days"] = [dairy_life(n) if s == "Dairy" else l for n, s, l in zip(P.product_name, P.sub_category, P.life)]
P.loc[P.sub_category == "Fresh Vegetables", "shelf_life_days"] = [20 if any(k in n.lower() for k in ["onion", "potato"]) else 6
                                                                   for n in P.loc[P.sub_category == "Fresh Vegetables", "product_name"]]
P["is_perishable"] = P["shelf_life_days"].fillna(9999) <= 14
P.insert(0, "sku_id", [f"KS{n:03d}" for n in range(1, len(P) + 1)])

# popularity: base x lognormal; milk is the hero product
pop = rng.lognormal(0, 0.45, len(P))
P["base_daily_demand"] = (P["base"] * pop * 0.6).round(2)
milk = P.product_name.str.contains("Milk", case=False) & (P.sub_category == "Dairy") & (P.shelf_life_days == 2)
P.loc[milk, "base_daily_demand"] = ([22.0, 12.0, 8.0] + [5.0] * 10)[: int(milk.sum())]

# planted dead stock: two slow items
dead = P[P.sub_category.isin(["Spreads, Sauces, Ketchup", "Health Drink, Supplement"])].tail(2).index
P.loc[dead, "base_daily_demand"] = 0.03

P["cost_price_inr"] = (P["mrp_inr"] * (1 - P["margin"])).round(2)
P["selling_price_inr"] = P["mrp_inr"]  # kirana sells at MRP
lead = P["supplier_id"].map(SUPPLIERS.set_index("supplier_id")["lead_time_days"])
P["reorder_level"] = np.ceil(P["base_daily_demand"] * (lead + 2)).clip(lower=2).astype(int)
P["reorder_qty"] = pd.Series(np.where(P["is_perishable"], np.ceil(P["base_daily_demand"] * 1.15),
                            np.ceil(P["base_daily_demand"] * 10)), index=P.index).clip(lower=3).astype(int)
P["unit"] = np.where(P.sub_category == "Fresh Vegetables", "kg", np.where(P.sub_category == "Eggs", "pack", "pcs"))

# ------------------------------------------------------------------ demand factors
FEST_STRONG = ["Edible Oils & Ghee", "Salt, Sugar & Jaggery", "Atta, Flours & Sooji", "Dals & Pulses"]
FEST_MED = ["Biscuits & Cookies", "Snacks & Namkeen", "Energy & Soft Drinks", "Dairy", "Tea", "Coffee"]


def factor(d, sub):
    f = 1.0
    if d.weekday() >= 5:
        f *= 1.25
    if d.day <= 7:
        f *= 1.12
    gap = (DIWALI - d).days
    if 0 <= gap <= 9:  # build-up to Diwali
        f *= 2.2 if sub in FEST_STRONG else 1.5 if sub in FEST_MED else 1.15
    elif -2 <= gap < 0:
        f *= 0.75
    return f


# ------------------------------------------------------------------ simulation
sku = P.set_index("sku_id")
batches = {s: [] for s in sku.index}  # list of [batch_id, qty, expiry, received]
open_po = []  # dicts
grn_rows, po_rows, waste_rows, daily_rows, unmet_rows = [], [], [], [], []
batch_seq = po_seq = grn_seq = 0


def new_batch(s, qty, recv):
    global batch_seq
    batch_seq += 1
    life = sku.at[s, "shelf_life_days"]
    exp = None if pd.isna(life) else recv + timedelta(int(life) - int(rng.integers(0, max(1, int(life) // 6) + 1)))
    bid = f"B{batch_seq:05d}"
    batches[s].append([bid, int(qty), exp, recv])
    return bid, exp


# opening stock on day 0
for s in sku.index:
    q = int(np.ceil(sku.at[s, "base_daily_demand"] * (2 if sku.at[s, "is_perishable"] else 12)))
    new_batch(s, max(q, 2), START - timedelta(1))
for s in dead:
    pass
for s in P.loc[dead, "sku_id"]:
    batches[s][0][1] = 12  # dead stock sitting on shelf

late_supplier = "SUP06"
sales_qty = {}

for d in DATES:
    # 1. receive POs due today
    todays = [po for po in open_po if po["arrive"] == d]
    by_sup = {}
    for po in todays:
        by_sup.setdefault(po["supplier_id"], []).append(po)
    for sup, pos in by_sup.items():
        grn_seq += 1
        grn = f"GRN{grn_seq:04d}"
        inv = f"{sup[-2:]}/{d:%y%m}/{grn_seq:04d}"
        for po in pos:
            s = po["sku_id"]
            bid, exp = new_batch(s, po["qty"], d)
            cost = sku.at[s, "cost_price_inr"]
            grn_rows.append(dict(grn_id=grn, date_received=d, supplier_id=sup, supplier_invoice_no=inv, po_id=po["po_id"],
                                 sku_id=s, qty=po["qty"], unit_cost_inr=cost, line_total_inr=round(cost * po["qty"], 2),
                                 batch_id=bid, expiry_date=exp))
            po["status"], po["grn_id"], po["date_received"] = "Delivered", grn, d
            open_po.remove(po)
    open_stock = {s: sum(b[1] for b in batches[s]) for s in sku.index}
    received = {s: sum(r["qty"] for r in grn_rows if r["date_received"] == d and r["sku_id"] == s) for s in sku.index}
    # 2. expire batches
    wasted = {s: 0 for s in sku.index}
    for s in sku.index:
        for b in batches[s]:
            if b[2] is not None and b[2] < d and b[1] > 0:
                waste_rows.append(dict(date=d, sku_id=s, batch_id=b[0], qty=b[1], reason="Expired",
                                       value_at_cost_inr=round(b[1] * sku.at[s, "cost_price_inr"], 2)))
                wasted[s] += b[1]
                b[1] = 0
        batches[s] = [b for b in batches[s] if b[1] > 0]
    # occasional damage
    for s in rng.choice(sku.index, size=1, replace=False):
        have = sum(b[1] for b in batches[s])
        if have > 3 and rng.random() < 0.35:
            batches[s][0][1] -= 1
            wasted[s] += 1
            waste_rows.append(dict(date=d, sku_id=s, batch_id=batches[s][0][0], qty=1, reason="Damaged / spilled",
                                   value_at_cost_inr=round(sku.at[s, "cost_price_inr"], 2)))
    # 3. sales (FEFO)
    for s in sku.index:
        lam = sku.at[s, "base_daily_demand"] * factor(d, sku.at[s, "sub_category"])
        want = int(rng.poisson(lam))
        have = sum(b[1] for b in batches[s])
        sold = min(want, have)
        sales_qty[(d, s)] = sold
        if want > sold:
            unmet_rows.append(dict(date=d, sku_id=s, demand=want, sold=sold, unmet=want - sold))
        left = sold
        batches[s].sort(key=lambda b: (b[2] or date(2100, 1, 1)))
        for b in batches[s]:
            take = min(b[1], left)
            b[1] -= take
            left -= take
        batches[s] = [b for b in batches[s] if b[1] > 0]
    # 4. evening: owner's manual reorder habit
    for s in sku.index:
        have = sum(b[1] for b in batches[s])
        pending = sum(po["qty"] for po in open_po if po["sku_id"] == s)
        if s in set(P.loc[dead, "sku_id"]):
            continue
        perish = sku.at[s, "is_perishable"]
        need = (perish and pending == 0) or (have + pending <= sku.at[s, "reorder_level"])
        if need and d < DATES[-1]:
            po_seq += 1
            sup = sku.at[s, "supplier_id"]
            lt = int(SUPPLIERS.set_index("supplier_id").at[sup, "lead_time_days"])
            qty = int(sku.at[s, "reorder_qty"])
            if perish:
                qty = max(1, int(np.ceil(sku.at[s, "base_daily_demand"] * factor(d + timedelta(1), sku.at[s, "sub_category"]) * 1.1)) - have)
                if qty <= 0:
                    continue
            arrive = d + timedelta(lt)
            if sup == late_supplier and rng.random() < 0.35:
                arrive += timedelta(2)  # planted: unreliable supplier
            po = dict(po_id=f"PO{po_seq:05d}", date_ordered=d, supplier_id=sup, sku_id=s, qty=qty,
                      expected_date=d + timedelta(lt), arrive=arrive, status="Open", grn_id=None, date_received=None)
            open_po.append(po)
            po_rows.append(po)
    for s in sku.index:
        close = sum(b[1] for b in batches[s])
        daily_rows.append(dict(date=d, sku_id=s, opening_qty=open_stock[s] - received[s] + received[s] - 0,
                               received_qty=received[s], sold_qty=sales_qty[(d, s)], wasted_qty=wasted[s],
                               adjustment_qty=0, closing_qty=close))

# fix opening = previous closing (received is added inside the day)
daily = pd.DataFrame(daily_rows)
daily["opening_qty"] = daily.groupby("sku_id")["closing_qty"].shift(1)
first = daily["opening_qty"].isna()
daily.loc[first, "opening_qty"] = daily.loc[first, "closing_qty"] + daily.loc[first, "sold_qty"] + daily.loc[first, "wasted_qty"] - daily.loc[first, "received_qty"]
daily["opening_qty"] = daily["opening_qty"].astype(int)
assert (daily.opening_qty + daily.received_qty - daily.sold_qty - daily.wasted_qty + daily.adjustment_qty == daily.closing_qty).all()

# ------------------------------------------------------------------ planted scenarios on the final state
names = P.set_index("sku_id")["product_name"]
pick = lambda cond: P.loc[cond, "sku_id"].iloc[0]
oil = pick(P.sub_category.eq("Edible Oils & Ghee") & P.brand.eq("Fortune") if (P.sub_category.eq("Edible Oils & Ghee") & P.brand.eq("Fortune")).any() else P.sub_category.eq("Edible Oils & Ghee"))
bread = pick(P.sub_category.eq("Breads & Buns"))
atta = pick(P.sub_category.eq("Atta, Flours & Sooji"))
biscuit = P.loc[P.sub_category.eq("Biscuits & Cookies"), "sku_id"].iloc[-1]
last = DATES[-1]

# near-expiry bread and biscuits (expire 1 Dec)
for s, q, exp in [(bread, 6, AS_OF + timedelta(1)), (biscuit, 10, AS_OF + timedelta(5))]:
    bid, _ = new_batch(s, q, last - timedelta(3))
    batches[s][-1][2] = exp
    daily.loc[(daily.sku_id == s) & (daily.date == last), ["received_qty", "closing_qty"]] += q
    grn_seq += 1
    grn_rows.append(dict(grn_id=f"GRN{grn_seq:04d}", date_received=last, supplier_id=sku.at[s, "supplier_id"],
                         supplier_invoice_no=f"{sku.at[s, 'supplier_id'][-2:]}/{last:%y%m}/{grn_seq:04d}", po_id=None, sku_id=s, qty=q,
                         unit_cost_inr=sku.at[s, "cost_price_inr"], line_total_inr=round(q * sku.at[s, "cost_price_inr"], 2),
                         batch_id=bid, expiry_date=exp))

# atta about to run out: drain to 2 units via a big last-day sale already happened (adjust sales)
atta_close = int(daily.loc[(daily.sku_id == atta) & (daily.date == last), "closing_qty"].iloc[0])
extra = max(0, atta_close - 2)
daily.loc[(daily.sku_id == atta) & (daily.date == last), ["sold_qty"]] += extra
daily.loc[(daily.sku_id == atta) & (daily.date == last), ["closing_qty"]] -= extra
sales_qty[(last, atta)] += extra
for b in batches[atta]:
    t = min(b[1], extra); b[1] -= t; extra -= t
batches[atta] = [b for b in batches[atta] if b[1] > 0]
open_po[:] = [po for po in open_po if po["sku_id"] != atta]
for po in po_rows:
    if po["sku_id"] == atta and po["status"] == "Open":
        po["status"] = "Cancelled"

# ------------------------------------------------------------------ sales lines (bills)
bill_rows, bill_seq = [], 0
for d in DATES:
    units = [(s, sales_qty[(d, s)]) for s in sku.index if sales_qty[(d, s)] > 0]
    lines = []
    for s, q in units:
        while q > 0:
            k = int(min(q, rng.choice([1, 1, 1, 2, 2, 3])))
            lines.append((s, k)); q -= k
    rng.shuffle(lines)
    i = 0
    while i < len(lines):
        n = int(rng.integers(1, 6))
        bill_seq += 1
        minute = int(rng.choice(np.arange(7 * 60, 22 * 60)))
        pay = rng.choice(["UPI", "Cash"], p=[0.62, 0.38])
        for s, k in lines[i:i + n]:
            price = sku.at[s, "selling_price_inr"]
            bill_rows.append(dict(bill_id=f"BL{bill_seq:06d}", date=d, time=f"{minute // 60:02d}:{minute % 60:02d}", sku_id=s,
                                  qty=k, unit_price_inr=price, line_amount_inr=round(price * k, 2), payment_mode=pay))
        i += n
sales = (pd.DataFrame(bill_rows).groupby(["bill_id", "sku_id"], as_index=False)
         .agg(date=("date", "first"), time=("time", "first"), qty=("qty", "sum"), unit_price_inr=("unit_price_inr", "first"),
              payment_mode=("payment_mode", "first")))
sales["line_amount_inr"] = (sales.unit_price_inr * sales.qty).round(2)
sales = sales[["bill_id", "date", "time", "sku_id", "qty", "unit_price_inr", "line_amount_inr", "payment_mode"]]
sales = sales.sort_values(["date", "time", "bill_id"]).reset_index(drop=True)
sales.insert(0, "line_id", [f"L{n:07d}" for n in range(1, len(sales) + 1)])

# planted data errors in sales: price above MRP; duplicated line
over = sales[(sales.sku_id == pick(P.sub_category.eq("Snacks & Namkeen"))) & (sales.date >= last - timedelta(6))].index[:3]
sales.loc[over, "unit_price_inr"] = sales.loc[over, "unit_price_inr"] + 5
sales.loc[over, "line_amount_inr"] = (sales.loc[over, "unit_price_inr"] * sales.loc[over, "qty"]).round(2)
dup = sales[sales.date == last - timedelta(2)].iloc[[10]].copy()
dup["line_id"] = "L" + str(len(sales) + 1).zfill(7)
sales = pd.concat([sales, dup], ignore_index=True)

# ------------------------------------------------------------------ stock counts (weekly, Sundays, top 25 by value)
val = (daily[daily.date == last].set_index("sku_id")["closing_qty"] * sku["cost_price_inr"]).sort_values(ascending=False)
count_skus = list(val.index[:24]) + ([oil] if oil not in val.index[:24] else [])
counts = []
for d in [x for x in DATES if x.weekday() == 6]:
    for s in count_skus:
        sysq = int(daily.loc[(daily.sku_id == s) & (daily.date == d), "closing_qty"].iloc[0])
        cnt = sysq if rng.random() > 0.08 else max(0, sysq - 1)
        if d == last and s == oil:
            cnt = max(0, sysq - 3)  # planted shrinkage
        counts.append(dict(count_date=d, sku_id=s, system_qty=sysq, counted_qty=cnt, variance_qty=cnt - sysq,
                           counted_by="Owner" if d.day % 2 else "Staff - Ramesh"))
counts = pd.DataFrame(counts)

# ------------------------------------------------------------------ outputs
po = pd.DataFrame(po_rows).drop(columns=["arrive"])
tu = P.loc[P.supplier_id.eq("SUP06"), "sku_id"].iloc[0]
po = pd.concat([po, pd.DataFrame([dict(po_id=f"PO{po_seq + 1:05d}", date_ordered=last - timedelta(4), supplier_id="SUP06", sku_id=tu,
                qty=int(sku.at[tu, "reorder_qty"]), expected_date=last - timedelta(2), status="Open", grn_id=None, date_received=None)])],
               ignore_index=True)
po.loc[(po.status == "Open") & (po.expected_date < AS_OF), "status"] = "Overdue"
grn = pd.DataFrame(grn_rows)
waste = pd.DataFrame(waste_rows)
unmet = pd.DataFrame(unmet_rows)
bat = pd.DataFrame([dict(sku_id=s, batch_id=b[0], qty_on_hand=b[1], received_date=b[3], expiry_date=b[2])
                    for s in sku.index for b in batches[s] if b[1] > 0])
bat["days_to_expiry"] = [(e - AS_OF).days if e is not None else None for e in bat.expiry_date]
assert (bat.groupby("sku_id").qty_on_hand.sum().reindex(sku.index, fill_value=0)
        == daily[daily.date == last].set_index("sku_id").closing_qty.reindex(sku.index)).all()

prod = P[["sku_id", "product_name", "brand", "category", "sub_category", "unit", "mrp_inr", "selling_price_inr",
          "cost_price_inr", "supplier_id", "shelf_life_days", "is_perishable", "reorder_level", "reorder_qty", "source_bb_index"]].copy()
prod["shelf_life_days"] = prod["shelf_life_days"].astype("Int64")

# ------------------------------------------------------------------ scenarios / evaluation set
clean_sales = sales.drop_duplicates(["bill_id", "sku_id"])  # answers exclude the planted duplicate
recent = clean_sales[clean_sales.date > last - timedelta(7)].groupby("sku_id").qty.sum()
top7 = recent.sort_values(ascending=False)
y = clean_sales[clean_sales.date == last]
stock_now = daily[daily.date == last].set_index("sku_id").closing_qty
has_po = set(po.loc[po.status.isin(["Open", "Overdue"]), "sku_id"])
below = [s for s in sku.index if stock_now[s] <= sku.at[s, "reorder_level"] and s not in has_po and s not in set(P.loc[dead, "sku_id"])]
exp3 = bat[(bat.days_to_expiry.notna()) & (bat.days_to_expiry >= 0) & (bat.days_to_expiry <= 2)]
overdue = po[po.status == "Overdue"]
sc = [
    ("SC01", "Data Checker", "Stock count shortfall", oil, f"Flag {names[oil]}: counted 3 below system on {last} (possible theft or unrecorded wastage); ask owner to recheck."),
    ("SC02", "Insights", "Dead stock", ", ".join(P.loc[dead, "sku_id"]), "Flag as dead stock: " + "; ".join(
        f"{names[s]} has {stock_now[s]} on hand, {int(clean_sales[clean_sales.sku_id == s].qty.sum())} sold in 90 days" for s in P.loc[dead, "sku_id"])
        + ". Suggest discount or return; never reorder."),
    ("SC03", "Expiry & Waste", "Near-expiry bread", bread, f"Alert: 6 units of {names[bread]} expire {AS_OF + timedelta(1)}; suggest discount today."),
    ("SC04", "Expiry & Waste", "Slow biscuits near expiry", biscuit, f"Alert: 10 units of {names[biscuit]} expire {AS_OF + timedelta(5)}; suggest moving to front / discount."),
    ("SC05", "Reorder", "Staple about to run out", atta, f"{names[atta]} has 2 units, no open PO; draft an order to {sku.at[atta, 'supplier_id']} and ask approval."),
    ("SC06", "Data Checker", "Selling price above MRP", pick(P.sub_category.eq("Snacks & Namkeen")), "3 bill lines in the last week sold at MRP + ₹5; selling above MRP is illegal in India — flag."),
    ("SC07", "Data Checker", "Duplicate bill line", dup["bill_id"].iloc[0], "Same bill line appears twice; flag before it double-counts sales."),
    ("SC08", "Reorder", "Unreliable supplier", "SUP06", f"Coastal Beverages delivered late on several POs; {len(overdue[overdue.supplier_id == 'SUP06'])} still overdue — warn owner, suggest buffer stock."),
    ("SC09", "Insights", "Diwali spike", "Edible oils, sugar, atta, dal", "Sales of festival staples ~2x in the 9 days before 8 Nov; use for next festival planning."),
    ("SC10", "Reorder", "Below reorder level, no open order", f"{len(below)} SKUs", "Morning brief should list these: " + ", ".join(below[:12]) + ("…" if len(below) > 12 else "")),
]
scen = pd.DataFrame(sc, columns=["scenario_id", "agent", "scenario", "entity", "expected_agent_behaviour"])

qa = [
    ("Q01", f"How much {names[oil]} is left?", f"{stock_now[oil]} pcs in system (count on {last} found {stock_now[oil] - 3}).", "Owner Assistant"),
    ("Q02", "What were yesterday's total sales?", f"₹{y.line_amount_inr.sum():,.2f} across {y.bill_id.nunique()} bills ({last}).", "Owner Assistant"),
    ("Q03", "Top 3 sellers in the last 7 days?", "; ".join(f"{names[s]} ({int(q)})" for s, q in top7.head(3).items()), "Insights"),
    ("Q04", "What expires in the next 3 days (today, tomorrow, day after)?", f"{len(exp3)} batches, {int(exp3.qty_on_hand.sum())} units.", "Expiry & Waste"),
    ("Q05", "Which orders are overdue?", f"{len(overdue)} PO lines overdue, suppliers: {', '.join(sorted(overdue.supplier_id.unique())) or 'none'}.", "Reorder"),
    ("Q06", "How much did we waste in November?", f"₹{waste[pd.to_datetime(waste.date).dt.month == 11].value_at_cost_inr.sum():,.2f} at cost.", "Expiry & Waste"),
    ("Q07", f"Should I order {names[P.loc[dead[0], 'sku_id']]}?", f"No — dead stock: {stock_now[P.loc[dead[0], 'sku_id']]} on hand, {int(clean_sales[clean_sales.sku_id == P.loc[dead[0], 'sku_id']].qty.sum())} sold in 90 days; suggest clearing it.", "Reorder"),
]
qa = pd.DataFrame(qa, columns=["question_id", "owner_question", "expected_answer", "agent"])

voice = pd.DataFrame([
    ("V01", "English", "Today sold 20 milk packets, 6 sugar one kg, 4 Maggi.", "milk ×20; sugar 1kg ×6; Maggi noodles ×4"),
    ("V02", "Hindi (Latin script)", "Aaj bees doodh ke packet aur chhe cheeni ke packet bike.", "milk ×20; sugar ×6"),
    ("V03", "Hindi (Latin script)", "Teen Surf Excel aur do Vim bar gaye.", "Surf Excel ×3; Vim bar ×2"),
    ("V04", "Tamil (Latin script)", "Innaiku irupathu paal packet, anju bread vithuchu.", "milk ×20; bread ×5"),
    ("V05", "Tamil (Latin script)", "Fortune oil eththanai irukku?", "Question: stock of Fortune oil"),
    ("V06", "Telugu (Latin script)", "Ee roju iravai paala packets, aaru sugar ammanu.", "milk ×20; sugar ×6"),
    ("V07", "Telugu (Latin script)", "Aashirvaad atta enni unnayi?", "Question: stock of Aashirvaad atta"),
    ("V08", "English", "Two bread packets got spoiled, remove them.", "Wastage: bread ×2 (reason: spoiled)"),
], columns=["voice_id", "language", "transcript", "expected_parse"])

shop = dict(shop_name="Sri Balaji Kirana Stores (fictional demo shop)", currency="INR", period_start=str(START),
            period_end=str(last), as_of_date=str(AS_OF), diwali=str(DIWALI), skus=len(P), suppliers=len(SUPPLIERS),
            note="Product names, brands, categories and MRP from BigBasket catalogue; everything else simulated (seed 42).")

for name, df in [("products", prod), ("suppliers", SUPPLIERS), ("sales_lines", sales), ("daily_stock", daily),
                 ("purchase_orders", po), ("goods_received", grn), ("stock_batches", bat), ("wastage_log", waste),
                 ("stock_counts", counts), ("test_scenarios", scen), ("owner_questions", qa), ("voice_note_samples", voice),
                 ("sim_unmet_demand", unmet)]:
    df.to_csv(OUT / f"{name}.csv", index=False)
(OUT / "shop_profile.json").write_text(json.dumps(shop, indent=2))
print(json.dumps(shop, indent=2))
for name, df in [("products", prod), ("sales_lines", sales), ("daily_stock", daily), ("purchase_orders", po),
                 ("goods_received", grn), ("stock_batches", bat), ("wastage_log", waste), ("stock_counts", counts)]:
    print(f"{name:16s} {len(df):7d}")
print(prod.groupby("sub_category").size().to_string())
print(scen.to_string())
print(qa.to_string())
