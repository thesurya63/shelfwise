// products.js: Products page. The owner adds or edits a product (units, prices, reorder settings)
// and keeps suppliers' phone numbers. Every check happens on the server (app/engine/products.py);
// a refused save shows the server's reason in red.

const PRODUCT_FIELDS = [
  ["product_name", "Name", "text"], ["brand", "Brand", "text"], ["category", "Category", "text"],
  ["sale_unit", "Sold in", "text"], ["purchase_unit", "Bought in", "text"], ["units_per_purchase", "Sale units per purchase unit", "number"],
  ["cost_price_inr", "Cost ₹ (per sale unit)", "number"], ["selling_price_inr", "Selling ₹", "number"], ["mrp_inr", "MRP ₹", "number"],
  ["reorder_level", "Order when stock is at", "number"], ["reorder_qty", "Order quantity", "number"],
  ["shelf_life_days", "Shelf life (days)", "number"],
];
let productCache = [], supplierCache = [];

function productForm(p) {
  const value = f => p && p[f] !== null && p[f] !== undefined ? p[f] : "";
  $("productform").innerHTML = `<h3>${p ? `Edit ${safe(p.sku_id)}` : "Add a product"}</h3>
    <div class="formgrid">${PRODUCT_FIELDS.map(([f, label, type]) => `<label>${safe(label)}
      <input data-f="${f}" type="${type}" ${type === "number" ? 'step="any" min="0"' : ""} value="${safe(String(value(f)))}"></label>`).join("")}
      <label>Supplier <select data-f="supplier_id">${supplierCache.map(s =>
        `<option value="${s.supplier_id}" ${p && p.supplier_id === s.supplier_id ? "selected" : ""}>${safe(s.supplier_name)}</option>`).join("")}</select></label>
      <label><span><input data-f="is_perishable" type="checkbox" ${p && p.is_perishable ? "checked" : ""}> Perishable</span></label>
    </div>
    <div class="actions"><button class="btn" id="productsave">Save</button><button class="btn-skip" id="productcancel">Cancel</button></div>
    <div id="productmsg"></div>`;
  $("productform").hidden = false;
  $("productcancel").onclick = () => { $("productform").hidden = true; };
  $("productsave").onclick = () => saveProduct(p);
}

function formValues(original) {
  const data = {};
  $("productform").querySelectorAll("[data-f]").forEach(input => {
    const f = input.dataset.f;
    let v = input.type === "checkbox" ? (input.checked ? 1 : 0) : input.value.trim();
    if (input.type === "number") v = v === "" ? null : Number(v);
    if (v === "" ) v = null;
    if (!original || String(original[f] ?? "") !== String(v ?? "")) data[f] = v;   // edit: send only what changed
  });
  return data;
}

async function saveProduct(original) {
  const data = formValues(original);
  try {
    const r = original
      ? await api(`/api/products/${original.sku_id}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(data) })
      : await api("/api/products", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(data) });
    $("productmsg").innerHTML = `<div class="receipt">✅ Saved ${safe(r.sku_id || original.sku_id)}.</div>` +
      (r.warnings || []).map(w => `<div class="warn">⚠ ${safe(w)}</div>`).join("");
    await Pages.products.refresh();
  } catch (e) { $("productmsg").innerHTML = `<div class="short">⚠ ${safe(e.message)}</div>`; }
}

function drawProducts() {
  const text = $("productsearch").value.trim().toLowerCase();
  const shown = productCache.filter(p => !text || `${p.sku_id} ${p.product_name} ${p.brand || ""}`.toLowerCase().includes(text));
  $("producttable").innerHTML = `<tr><th>Code</th><th>Product</th><th>Units</th><th class="num">Cost</th><th class="num">Selling</th>
      <th class="num">MRP</th><th>Supplier</th></tr>` + shown.map(p => `<tr class="pick" data-sku="${p.sku_id}">
      <td><small>${safe(p.sku_id)}</small></td><td>${safe(p.product_name)} <small>${safe(p.brand || "")}</small></td>
      <td><small>${p.purchase_unit === p.sale_unit ? safe(p.sale_unit) : `${safe(p.purchase_unit)} = ${p.units_per_purchase} ${safe(p.sale_unit)}`}</small></td>
      <td class="num">₹${p.cost_price_inr}</td><td class="num">₹${p.selling_price_inr}</td><td class="num">₹${p.mrp_inr}</td>
      <td><small>${safe(p.supplier_name)}</small></td></tr>`).join("");
  $("producttable").querySelectorAll("tr.pick").forEach(tr =>
    tr.onclick = () => productForm(productCache.find(p => p.sku_id === tr.dataset.sku)));
}

function drawSuppliers() {
  $("suppliertable").innerHTML = `<tr><th>Supplier</th><th>Phone</th><th></th></tr>` + supplierCache.map(s => `<tr>
    <td>${safe(s.supplier_name)}<br><small>${safe(s.supplier_id)} · ${s.products} products${s.gstin ? " · " + safe(s.gstin) : ""}</small></td>
    <td><input data-sup="${s.supplier_id}" value="${safe(s.phone || "")}" placeholder="mobile number" class="phone"></td>
    <td><button class="btn-light" data-save="${s.supplier_id}">Save</button></td></tr>`).join("");
  $("suppliertable").querySelectorAll("button[data-save]").forEach(b => b.onclick = async () => {
    const id = b.dataset.save;
    try {
      await api(`/api/suppliers/${id}/phone`, { method: "POST", headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ phone: document.querySelector(`input[data-sup="${id}"]`).value }) });
      await Pages.products.refresh(); showError("");
    } catch (e) { showError(e.message); }
  });
}

Pages.products = {
  every: 0,          // not automatic: it would wipe what the owner is typing
  init() {
    $("productsearch").oninput = drawProducts;
    $("productadd").onclick = () => productForm(null);
    $("supplieradd").onclick = async () => {
      const name = prompt("New supplier's name:");
      if (!name) return;
      try {
        await api("/api/suppliers", { method: "POST", headers: { "Content-Type": "application/json" },
                  body: JSON.stringify({ supplier_name: name }) });
        await Pages.products.refresh(); showError("");
      } catch (e) { showError(e.message); }
    };
  },
  async refresh() {
    [productCache, supplierCache] = await Promise.all([api("/api/products"), api("/api/suppliers")]);
    $("productcount").textContent = `${productCache.length} products`;
    drawProducts();
    drawSuppliers();
  },
};
