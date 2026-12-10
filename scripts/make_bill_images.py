"""Render sample supplier invoices (PNG) from DS5 goods_received, plus a JSON answer key per bill.
python make_bill_images.py <ds5_dir>"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from PIL import Image, ImageDraw, ImageFilter, ImageFont

D = Path(sys.argv[1])
OUT = D / "bill_images"
OUT.mkdir(exist_ok=True)
grn = pd.read_csv(D / "goods_received.csv")
prod = pd.read_csv(D / "products.csv").set_index("sku_id")
sup = pd.read_csv(D / "suppliers.csv").set_index("supplier_id")
rng = np.random.default_rng(7)
F = "/usr/share/fonts/truetype/dejavu/"
font = lambda n, s: ImageFont.truetype(F + n, s)
reg, bold, mono = font("DejaVuSans.ttf", 22), font("DejaVuSans-Bold.ttf", 30), font("DejaVuSansMono.ttf", 21)


def short(name, brand):
    words = [w for w in name.replace("/", " ").replace("-", " ").split() if w.isalpha() or w.isalnum()]
    s = (brand.split()[0] + " " + " ".join(words[:3])).upper()
    return s[:26]


# latest multi-line GRN per supplier
picks = []
for s in ["SUP02", "SUP03", "SUP04", "SUP06", "SUP01", "SUP05"]:
    g = grn[grn.supplier_id == s].groupby("grn_id").filter(lambda x: len(x) >= 3)
    if len(g):
        last = g.grn_id.iloc[-1]
        picks.append(last)

for k, gid in enumerate(picks, 1):
    lines = grn[grn.grn_id == gid]
    s = lines.supplier_id.iloc[0]
    W, H = 1240, 360 + 46 * len(lines) + 260
    img = Image.new("RGB", (W, H), (252, 251, 246))
    d = ImageDraw.Draw(img)
    d.text((60, 50), sup.at[s, "supplier_name"].upper(), font=bold, fill=(20, 20, 20))
    d.text((60, 95), "Wholesale distributor  |  GSTIN: DEMO-NOT-A-REAL-GSTIN", font=reg, fill=(60, 60, 60))
    d.text((60, 150), f"TAX INVOICE   No: {lines.supplier_invoice_no.iloc[0]}", font=reg, fill=(20, 20, 20))
    d.text((760, 150), f"Date: {pd.to_datetime(lines.date_received.iloc[0]):%d-%m-%Y}", font=reg, fill=(20, 20, 20))
    d.text((60, 190), "Bill to: SRI BALAJI KIRANA STORES (DEMO)", font=reg, fill=(20, 20, 20))
    y = 250
    d.line((50, y - 10, W - 50, y - 10), fill=(0, 0, 0), width=2)
    d.text((60, y), "S.No  ITEM                        QTY    RATE(Rs)   AMOUNT(Rs)", font=mono, fill=(0, 0, 0))
    y += 40
    d.line((50, y - 6, W - 50, y - 6), fill=(0, 0, 0), width=1)
    truth = []
    for i, r in enumerate(lines.itertuples(), 1):
        it = short(prod.at[r.sku_id, "product_name"], prod.at[r.sku_id, "brand"])
        exp = f"  exp {pd.to_datetime(r.expiry_date):%d/%m/%y}" if isinstance(r.expiry_date, str) else ""
        d.text((60, y), f"{i:<5} {it:<27} {r.qty:>4} {r.unit_cost_inr:>10.2f} {r.line_total_inr:>12.2f}", font=mono, fill=(10, 10, 10))
        if exp:
            d.text((1000, y + 2), exp.strip(), font=font("DejaVuSans.ttf", 16), fill=(90, 90, 90))
        truth.append(dict(line=i, printed_name=it, sku_id=r.sku_id, product_name=prod.at[r.sku_id, "product_name"],
                          qty=int(r.qty), rate_inr=float(r.unit_cost_inr), amount_inr=float(r.line_total_inr),
                          expiry_date=r.expiry_date if isinstance(r.expiry_date, str) else None, batch_id=r.batch_id))
        y += 46
    sub = round(lines.line_total_inr.sum(), 2)
    d.line((50, y + 4, W - 50, y + 4), fill=(0, 0, 0), width=1)
    d.text((620, y + 20), f"Sub total      Rs {sub:>12,.2f}", font=mono, fill=(0, 0, 0))
    d.text((620, y + 56), "GST            included", font=mono, fill=(0, 0, 0))
    d.text((620, y + 92), f"GRAND TOTAL    Rs {sub:>12,.2f}", font=font("DejaVuSansMono-Bold.ttf", 22), fill=(0, 0, 0))
    d.text((60, y + 150), sup.at[s, "payment_terms"] + ".  Goods once sold will not be taken back.", font=reg, fill=(60, 60, 60))
    if k in (2, 5):  # phone-photo look: slight rotation, blur, shadow
        img = img.rotate(float(rng.uniform(-3, 3)), expand=True, fillcolor=(205, 200, 190)).filter(ImageFilter.GaussianBlur(0.8))
        shade = Image.new("L", img.size, 0)
        ImageDraw.Draw(shade).rectangle((0, 0, img.size[0] // 3, img.size[1]), fill=40)
        img = Image.composite(Image.new("RGB", img.size, (0, 0, 0)), img, shade.filter(ImageFilter.GaussianBlur(60)))
    name = f"bill_{k:02d}_{s}_{gid}"
    img.save(OUT / f"{name}.png")
    (OUT / f"{name}.json").write_text(json.dumps(dict(grn_id=gid, supplier_id=s, supplier_name=sup.at[s, "supplier_name"],
                                                      invoice_no=lines.supplier_invoice_no.iloc[0], date=lines.date_received.iloc[0],
                                                      grand_total_inr=sub, photo_style=k in (2, 5), lines=truth), indent=2))
    print(name, len(lines), sub)
