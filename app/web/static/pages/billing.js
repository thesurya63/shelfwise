// billing.js: Billing: the shop counter. A charged bill lowers stock at once.

Pages.billing = {
  every: 3,
  lines: [],          // [{sku_id, qty}] in the bill being made
  preview: null,      // the server's pricing of that bill
  init() {
    $("billsearch").oninput = () => this.search();
    $("billsearch").onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); const first = $("billresults").querySelector("button"); if (first) first.click(); } };
    $("billadd").onclick = () => { const first = $("billresults").querySelector("button"); if (first) first.click(); };
    $("billclear").onclick = () => { this.lines = []; this.price(); };
    $("paycash").onclick = () => this.charge("Cash");
    $("payupi").onclick = () => this.charge("UPI");
    this.price();
  },
  async refresh() {
    const [items, moves] = await Promise.all([api("/api/stock"), api("/api/movements?limit=15")]);
    stockCache = items;
    drawFeed($("billfeed"), moves);
  },
  search() {
    const text = $("billsearch").value.trim().toLowerCase();
    const found = text ? stockCache.filter(i => `${i.product_name} ${i.brand} ${i.sku_id}`.toLowerCase().includes(text)).slice(0, 8) : [];
    $("billresults").innerHTML = found.map(i => `<button data-sku="${safe(i.sku_id)}"><span>${safe(i.product_name)} <small>${safe(i.brand || "")} · ${safe(i.sku_id)}</small></span>
      <small>${i.on_hand} left · ₹${i.selling_price_inr}</small></button>`).join("");
    $("billresults").querySelectorAll("button").forEach(b => b.onclick = () => this.add(b.dataset.sku));
  },
  add(sku) {
    const qty = Math.max(1, parseInt($("billqty").value, 10) || 1);
    const line = this.lines.find(l => l.sku_id === sku);
    if (line) line.qty += qty; else this.lines.push({ sku_id: sku, qty });
    $("billsearch").value = ""; $("billqty").value = 1; $("billresults").innerHTML = "";
    $("billsearch").focus();
    this.price();
  },
  change(sku, by) {
    const line = this.lines.find(l => l.sku_id === sku);
    line.qty += by;
    this.lines = this.lines.filter(l => l.qty > 0);
    this.price();
  },
  async price() {
    if (!this.lines.length) {
      this.preview = null;
      $("billtable").innerHTML = `<tr><td class="empty">Search a product above and press Enter to add it.</td></tr>`;
      $("billtotal").textContent = ""; $("paycash").disabled = $("payupi").disabled = true;
      return;
    }
    try {
      this.preview = await api("/api/counter-bill/preview", { method: "POST", headers: { "Content-Type": "application/json" },
                                                             body: JSON.stringify({ lines: this.lines }) });
    } catch (e) { return showError(e.message); }
    $("billtable").innerHTML = `<tr><th>Product</th><th class="num">Qty</th><th class="num">Price</th><th class="num">Amount</th><th class="num">Shelf after</th></tr>` +
      this.preview.lines.map(l => `<tr><td>${safe(l.product_name)}</td>
        <td class="num"><button class="btn-skip" data-sku="${safe(l.sku_id)}" data-by="-1">−</button> ${l.qty}
            <button class="btn-skip" data-sku="${safe(l.sku_id)}" data-by="1">+</button></td>
        <td class="num">₹${l.unit_price_inr}</td><td class="num">${safe(l.amount_text)}</td>
        <td class="num ${l.enough ? "" : "short"}">${l.enough ? `${l.on_hand} → ${l.left_after}` : `only ${l.on_hand} on shelf`}</td></tr>`).join("");
    $("billtable").querySelectorAll("button[data-by]").forEach(b => b.onclick = () => this.change(b.dataset.sku, parseInt(b.dataset.by, 10)));
    $("billtotal").textContent = `Total ${this.preview.total_text}`;
    $("paycash").disabled = $("payupi").disabled = !this.preview.can_charge;
  },
  async charge(mode) {
    $("paycash").disabled = $("payupi").disabled = true;
    try {
      const result = await api("/api/counter-bill", { method: "POST", headers: { "Content-Type": "application/json" },
                                                     body: JSON.stringify({ lines: this.lines, payment_mode: mode }) });
      const before = Object.fromEntries(this.preview.lines.map(l => [l.sku_id, l.on_hand]));
      const changes = result.details.lines.map(l => `${l.product_name}: ${before[l.sku_id]} → ${l.closing_qty} on the shelf`).join("\n");
      $("receipt").innerHTML = `<div class="receipt">✅ ${safe(result.reply.split(". Stock now")[0])}.\n\nStock changed at once:\n${safe(changes)}</div>`;
      this.lines = [];
      this.price();
      this.refresh();
    } catch (e) { showError(e.message); this.price(); }
  },
};
