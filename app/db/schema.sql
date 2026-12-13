-- schema.sql — the shape of every table in the shop database (app/db/shop.db).
--
-- Reading guide:
--   PRIMARY KEY  = the column(s) that must be unique for every row.
--   REFERENCES   = a foreign key: the value must exist in another table (stops typos like KS9999).
--   NOT NULL     = the column can never be left empty.
--   Dates are TEXT in 'YYYY-MM-DD' form: SQLite has no date type, and this form still sorts correctly.
--   Money columns end in _inr and are REAL (decimal numbers), always Indian rupees.
--
-- Running this file twice is safe: DROP TABLE IF EXISTS clears old tables first, so the
-- database always matches this file exactly. Tables are dropped child-first and created
-- parent-first, because a table can only point at a table that already exists.

DROP TABLE IF EXISTS imported_lines;
DROP TABLE IF EXISTS external_items;
DROP TABLE IF EXISTS import_profiles;
DROP TABLE IF EXISTS drafts;
DROP TABLE IF EXISTS event_log;
DROP TABLE IF EXISTS stock_counts;
DROP TABLE IF EXISTS wastage_log;
DROP TABLE IF EXISTS stock_batches;
DROP TABLE IF EXISTS goods_received;
DROP TABLE IF EXISTS purchase_orders;
DROP TABLE IF EXISTS daily_stock;
DROP TABLE IF EXISTS sales_lines;
DROP TABLE IF EXISTS products;
DROP TABLE IF EXISTS suppliers;

-- ------------------------------------------------------------ master data

-- The shop's 6 suppliers.
CREATE TABLE suppliers (
    supplier_id     TEXT PRIMARY KEY,         -- e.g. SUP01
    supplier_name   TEXT NOT NULL,
    supplies        TEXT,                     -- what they bring, in words
    lead_time_days  INTEGER NOT NULL,         -- days from order to delivery
    delivery_days   TEXT,                     -- e.g. 'Mon / Wed / Fri'
    payment_terms   TEXT,
    rating          REAL,                     -- out of 5
    phone           TEXT,                     -- for chasing late orders; empty until the owner adds it
    gstin           TEXT                      -- 15-character GST number; matches imported bills exactly
);

-- The shop's 142 products.
CREATE TABLE products (
    sku_id             TEXT PRIMARY KEY,      -- e.g. KS001
    product_name       TEXT NOT NULL,
    brand              TEXT,
    category           TEXT,
    sub_category       TEXT,
    -- Units: stock is ALWAYS counted in the sale unit. A delivery in purchase units is
    -- multiplied by units_per_purchase on arrival (1 bag of atta = 25 kg -> +25).
    sale_unit          TEXT NOT NULL,         -- what the customer buys: pcs, kg, pack
    purchase_unit      TEXT NOT NULL,         -- what the supplier sells us: bag, carton, crate, or the same as sale_unit
    units_per_purchase INTEGER NOT NULL DEFAULT 1 CHECK (units_per_purchase >= 1),
    -- Prices must be real numbers above 0, and never above the legal maximum (MRP).
    mrp_inr            REAL NOT NULL CHECK (mrp_inr > 0),
    selling_price_inr  REAL NOT NULL CHECK (selling_price_inr > 0 AND selling_price_inr <= mrp_inr),
    cost_price_inr     REAL NOT NULL CHECK (cost_price_inr > 0),
    supplier_id        TEXT NOT NULL REFERENCES suppliers(supplier_id),
    shelf_life_days    INTEGER,               -- empty for 30 non-perishables
    is_perishable      INTEGER NOT NULL,      -- 1 = yes, 0 = no (SQLite has no true/false)
    reorder_level      INTEGER NOT NULL,      -- order when stock falls to this or below
    reorder_qty        INTEGER NOT NULL,      -- smallest order we place
    source_bb_index    INTEGER                -- row in the BigBasket catalogue it came from
);

-- ------------------------------------------------------------ what happened each day

-- One row per item on a customer's bill.
CREATE TABLE sales_lines (
    line_id          TEXT PRIMARY KEY,        -- e.g. L0000001
    bill_id          TEXT NOT NULL,           -- one bill can have many lines
    date             TEXT NOT NULL,
    time             TEXT,                    -- 'HH:MM'
    sku_id           TEXT NOT NULL REFERENCES products(sku_id),
    qty              INTEGER NOT NULL,
    unit_price_inr   REAL NOT NULL,
    line_amount_inr  REAL NOT NULL,
    payment_mode     TEXT                     -- Cash, UPI, Card or Credit
);

-- The stock record: one row per product per day.
-- opening + received - sold - wasted + adjustment = closing
CREATE TABLE daily_stock (
    date            TEXT NOT NULL,
    sku_id          TEXT NOT NULL REFERENCES products(sku_id),
    opening_qty     INTEGER NOT NULL,
    received_qty    INTEGER NOT NULL,
    sold_qty        INTEGER NOT NULL,
    wasted_qty      INTEGER NOT NULL,
    adjustment_qty  INTEGER NOT NULL,
    closing_qty     INTEGER NOT NULL,
    PRIMARY KEY (date, sku_id)                -- exactly one row per product per day
);

-- Orders the shop placed with suppliers (one row per product ordered).
CREATE TABLE purchase_orders (
    po_id          TEXT PRIMARY KEY,          -- e.g. PO00001
    date_ordered   TEXT NOT NULL,
    supplier_id    TEXT NOT NULL REFERENCES suppliers(supplier_id),
    sku_id         TEXT NOT NULL REFERENCES products(sku_id),
    qty            INTEGER NOT NULL,
    expected_date  TEXT NOT NULL,
    status         TEXT NOT NULL CHECK (status IN ('Draft', 'Open', 'Overdue', 'Delivered', 'Cancelled')),
    grn_id         TEXT,                      -- filled in once delivered
    date_received  TEXT
);

-- Deliveries that arrived (GRN = goods received note), one row per product line on the bill.
CREATE TABLE goods_received (
    grn_id               TEXT NOT NULL,
    date_received        TEXT NOT NULL,
    supplier_id          TEXT NOT NULL REFERENCES suppliers(supplier_id),
    supplier_invoice_no  TEXT,
    po_id                TEXT REFERENCES purchase_orders(po_id),  -- empty if it came without an order
    sku_id               TEXT NOT NULL REFERENCES products(sku_id),
    qty                  INTEGER NOT NULL,
    unit_cost_inr        REAL NOT NULL,
    line_total_inr       REAL NOT NULL,
    batch_id             TEXT NOT NULL,
    expiry_date          TEXT,                -- empty for items that don't expire
    PRIMARY KEY (grn_id, sku_id, batch_id)
);

-- Batches still on the shelf, with their expiry dates.
-- No days_to_expiry column: the engine works it out from "today" (AS_OF) every time.
CREATE TABLE stock_batches (
    batch_id       TEXT PRIMARY KEY,
    sku_id         TEXT NOT NULL REFERENCES products(sku_id),
    qty_on_hand    INTEGER NOT NULL,
    received_date  TEXT NOT NULL,
    expiry_date    TEXT                       -- empty for items that don't expire
);

-- Stock thrown away (expired, damaged).
CREATE TABLE wastage_log (
    wastage_id         INTEGER PRIMARY KEY AUTOINCREMENT,  -- numbered automatically
    date               TEXT NOT NULL,
    sku_id             TEXT NOT NULL REFERENCES products(sku_id),
    batch_id           TEXT,
    qty                INTEGER NOT NULL,
    reason             TEXT NOT NULL,
    value_at_cost_inr  REAL NOT NULL
);

-- Weekly shelf counts. Used only to flag gaps; they never change stock (owner's rule).
CREATE TABLE stock_counts (
    count_date    TEXT NOT NULL,
    sku_id        TEXT NOT NULL REFERENCES products(sku_id),
    system_qty    INTEGER NOT NULL,
    counted_qty   INTEGER NOT NULL,
    variance_qty  INTEGER NOT NULL,           -- counted - system (negative = missing)
    counted_by    TEXT,
    PRIMARY KEY (count_date, sku_id)
);

-- ------------------------------------------------------------ audit trail

-- Every change the engine makes gets one row here (ground rule 2). Starts empty.
CREATE TABLE event_log (
    event_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    shop_date    TEXT NOT NULL,               -- the AS_OF date the change belongs to
    recorded_at  TEXT NOT NULL,               -- real clock time, only for the audit trail
    event_type   TEXT NOT NULL,               -- e.g. sale, receipt, wastage, po_drafted, po_approved
    sku_id       TEXT REFERENCES products(sku_id),
    qty          INTEGER,
    actor        TEXT NOT NULL,               -- who caused it: owner, an agent's name, or loader
    details      TEXT                         -- extra facts as JSON text
);

-- ------------------------------------------------------------ waiting for the owner (phase 3)

-- Everything an agent wants to DO waits here until the owner says Approve or Skip (ground rule 3).
-- One draft can hold several lines, e.g. one order per supplier with 8 products in it.
CREATE TABLE drafts (
    draft_id    TEXT PRIMARY KEY,             -- e.g. D0001
    shop_date   TEXT NOT NULL,                -- the AS_OF date it was made
    kind        TEXT NOT NULL CHECK (kind IN ('purchase_order', 'sale', 'wastage', 'receipt', 'import')),
    agent       TEXT NOT NULL,                -- which agent made it, e.g. reorder, stock_in
    title       TEXT NOT NULL,                -- one line for the owner, e.g. 'Order 8 items from SUP01'
    details     TEXT NOT NULL,                -- JSON: lines, warnings, and why it is blocked (if it is)
    status      TEXT NOT NULL CHECK (status IN ('Pending', 'Approved', 'Skipped')),
    decided_by  TEXT,                         -- who approved or skipped it
    result      TEXT                          -- JSON: what the engine did for each line
);

-- ------------------------------------------------------------ importing from the shop's own software

-- Which column of a shop's export means what. Saved once per file layout, then reused automatically.
CREATE TABLE import_profiles (
    fingerprint TEXT PRIMARY KEY,             -- the export's column names, so the same layout is recognised
    kind        TEXT NOT NULL CHECK (kind IN ('purchases', 'sales', 'stock')),
    mapping     TEXT NOT NULL,                -- JSON: {our field: their column name}
    saved_by    TEXT NOT NULL,
    shop_date   TEXT NOT NULL
);

-- "Their item = our product": learned on the first approved import, exact from then on.
CREATE TABLE external_items (
    ext_key     TEXT PRIMARY KEY,             -- 'code:V-022' (their item code) or 'name:select atta godihittu'
    sku_id      TEXT NOT NULL REFERENCES products(sku_id),
    learned_on  TEXT NOT NULL
);

-- Every line ever put into an import draft, so the same export imported twice adds nothing.
CREATE TABLE imported_lines (
    line_key    TEXT PRIMARY KEY,             -- e.g. 'purchase|annapurna wholesale traders|02/2611/0501|3'
    draft_id    TEXT NOT NULL REFERENCES drafts(draft_id),
    shop_date   TEXT NOT NULL
);

-- Indexes = a book's index for a table: they make common lookups fast.
CREATE INDEX idx_sales_date_sku ON sales_lines (date, sku_id);
CREATE INDEX idx_sales_bill ON sales_lines (bill_id);
CREATE INDEX idx_batches_sku ON stock_batches (sku_id);
CREATE INDEX idx_po_status ON purchase_orders (status);
