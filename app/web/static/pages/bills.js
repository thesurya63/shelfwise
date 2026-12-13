// bills.js: Supplier bills: read a bill photo into a draft; past deliveries.

Pages.bills = {
  every: 0,
  async init() {
    const names = await api("/api/demo-bills");
    $("demobills").innerHTML = names.map(n => `<option>${safe(n)}</option>`).join("");
    $("demobills").onchange = () => { $("billpreview").src = `/api/demo-bills/${encodeURIComponent($("demobills").value)}`; };
    $("demobills").onchange();
    $("readdemo").onclick = () => this.read(`/api/demo-bills/${encodeURIComponent($("demobills").value)}`, { method: "POST" });
    $("photo").onchange = () => { const f = $("photo").files[0]; if (f) $("billpreview").src = URL.createObjectURL(f); };
    $("readphoto").onclick = () => {
      const file = $("photo").files[0];
      if (!file) return showError("Choose a photo first");
      const form = new FormData(); form.append("photo", file);
      this.read("/api/bill", { method: "POST", body: form });
    };
  },
  async read(path, options) {
    $("billresult").textContent = "Reading the bill… (about 10 seconds)";
    try {
      const result = await api(path, options);
      addCost(result);
      $("billresult").innerHTML = safe(result.reply) + (result.drafts.length ? `\n\n<a href="#approvals">Open Approvals →</a>` : "");
      updateBadge();
    } catch (e) { $("billresult").textContent = "⚠ " + e.message; }
  },
  async refresh() {
    const list = await api("/api/deliveries?limit=25");
    $("deliveries").innerHTML = list.map(d => `<details class="delivery"><summary><span><b>${safe(d.supplier_name)}</b>
        <small>invoice ${safe(d.supplier_invoice_no || "–")} · ${safe(d.grn_id)}</small></span>
        <span>${safe(d.date_received)}</span><span>${d.line_count} lines</span><b>${safe(d.total_text)}</b></summary>
      <table><tr><th>Product</th><th class="num">Qty</th><th class="num">Cost</th><th>Expiry</th><th>Order</th></tr>
      ${d.lines.map(l => `<tr><td>${safe(l.product_name)}</td><td class="num">${l.qty}</td><td class="num">₹${l.unit_cost_inr}</td>
        <td>${safe(l.expiry_date || "")}</td><td><small>${safe(l.po_id || "")}</small></td></tr>`).join("")}</table></details>`).join("");
  },
};
