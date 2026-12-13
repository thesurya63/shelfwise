"""Importers: read the exports of the shop's own billing software (Tally, Marg, Busy, Vyapar, ...).

    read_file.py    any CSV / Excel export -> header + clean rows (numbers, dates, "10 Pcs")
    columns.py      which column is which (known names, then the shop's saved profile, then an AI hint)
    matching.py     which of our products / suppliers a row means, and "was this imported before?"
    purchases.py    purchase register -> one import draft (new suppliers, new products, deliveries)
    sales.py        sales register    -> one import draft (the shop's bills)
    stock_check.py  closing stock     -> differences report (never changes stock by itself)
    apply.py        runs an approved import draft through the engine
"""
