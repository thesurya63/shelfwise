// dashboard.js: Dashboard: headline numbers, what to order, late deliveries, live feed.

Pages.dashboard = {
  every: 6,
  restockShow: "",
  sort: { key: "", up: true },      // "What to order" column the owner clicked; kept across live refreshes
  async refresh() {
    const d = await api("/api/overview");
    const o = d.overview;
    this.data = d;
    // One card: icon, label (big and bold, not just the number), number, small note. `go` = where a click leads.
    const card = (icon, title, number, sub, tone, go, hint) =>
      `<div class="card ${tone}" data-go="${go}" title="${safe(hint)}">
         <div class="t"><span class="ico">${icon}</span>${safe(title)}<span class="arrow">→</span></div>
         <div class="n">${safe(String(number))}</div><div class="s">${safe(sub)}</div></div>`;
    $("kpis").innerHTML = [
      card("💰", "Stock value", o.stock_value_text, `${o.units_on_shelf} units on the shelf, at cost`, "info", "stock:", "See every product"),
      card("⛔", "Out of stock", o.out_of_stock, "products at 0", o.out_of_stock ? "bad" : "good", "stock:out", "See the empty products"),
      card("📉", "Low stock", o.low_stock, "at or below reorder level", o.low_stock ? "warn" : "good", "stock:low", "See the low products"),
      card("⏳", "Expiring in 3 days", `${o.expiring_3_days_units} units`, `${o.expiring_3_days_batches} batches`,
           o.expiring_3_days_units ? "warn" : "good", "stock:", "See expiry dates on the Stock page"),
      card("🧾", "Sales today", o.sales_today.total_text, `${o.sales_today.bills} bills`, "good", "billing", "Make a bill"),
      card("📅", "Sales yesterday", o.sales_yesterday.total_text, `${o.sales_yesterday.bills} bills`, "info", "history", "See who changed what"),
      card("✋", "Waiting for you", o.pending_approvals, "drafts to approve", o.pending_approvals ? "warn" : "good", "approvals", "Open Approvals"),
      card("🚚", "Supplier orders open", o.open_orders, `${o.overdue_orders} overdue`, o.overdue_orders ? "bad" : "info",
           "dashboard:on_order", "Show them in the table below"),
    ].join("");
    $("kpis").querySelectorAll("[data-go]").forEach(c => c.onclick = () => this.go(c.dataset.go));

    const show = this.restockShow;
    filterButtons($("restockfilters"), [["", `All (${d.restock.length})`], ["order", "To order"], ["on_order", "Already ordered"], ["dead", "Dead stock"]],
      show, v => { this.restockShow = v; this.drawTable(); });
    drawChase(o.chase || []);
    this.drawTable();
    drawFeed($("dashfeed"), d.movements);
    drawAgentLine(await api("/api/last-run"));
  },
  // A card click: open that page (and filter), or for "orders open" filter the table right here.
  go(target) {
    const [page, filter] = target.split(":");
    if (page === "dashboard") {
      this.restockShow = filter; this.refresh();
      $("restock").scrollIntoView({ behavior: "smooth", block: "center" });
      return;
    }
    if (page === "stock") { stockFilter.status = filter || ""; stockFilter.text = ""; $("stocksearch").value = ""; }
    location.hash = page;
  },
  drawTable() {
    const d = this.data, show = this.restockShow, { key, up } = this.sort;
    let rows = d.restock.filter(r => !show || r.action === show);
    if (key) rows = [...rows].sort((a, b) => {
      const x = a[key] ?? Infinity, y = b[key] ?? Infinity;           // "no sales" (no cover) sorts last
      return (typeof x === "string" ? x.localeCompare(y) : x - y) * (up ? 1 : -1);
    });
    // Colour of the "What to do" badge: red if the order is late, orange if sales are lost while waiting.
    const noteTone = r => r.overdue ? "out" : (r.shortfall_units ? "low" : r.action);
    const head = (k, label, cls = "") =>
      `<th class="sort ${cls} ${key === k ? "on" : ""}" data-k="${k}" title="Sort">${label}${key === k ? (up ? " ▲" : " ▼") : " ↕"}</th>`;
    $("restock").innerHTML = `<tr>${head("product_name", "Product")}${head("on_hand", "Left", "num")}${head("reorder_level", "Reorder at", "num")}
        ${head("days_of_cover", "Days of cover", "num")}${head("status", "Shelf")}<th>What to do</th></tr>` +
      (rows.map(r => `<tr class="pick" data-sku="${safe(r.sku_id)}" title="Open ${safe(r.product_name)} on the Stock page">
        <td><b>${safe(r.product_name)}</b> <small>${safe(r.sku_id)}</small></td><td class="big">${r.on_hand}</td>
        <td class="num">${r.reorder_level}</td><td class="num">${r.days_of_cover ?? "–"}</td><td>${statusBadge(r.status)}</td>
        <td>${statusBadge(noteTone(r), r.note)}</td></tr>`).join("") || `<tr><td colspan="6" class="empty">Nothing here.</td></tr>`);
    $("restock").querySelectorAll("th.sort").forEach(th => th.onclick = () => {
      this.sort = { key: th.dataset.k, up: this.sort.key === th.dataset.k ? !this.sort.up : true };
      this.drawTable();
    });
    $("restock").querySelectorAll("tr[data-sku]").forEach(tr => tr.onclick = () => {
      stockFilter.status = ""; stockFilter.text = tr.dataset.sku.toLowerCase();
      $("stocksearch").value = tr.dataset.sku;
      location.hash = "stock";
    });
  },
};

// "Agents last ran" line: shows the owner the agents are alive and working by themselves.
function drawAgentLine(r) {
  const day = iso => new Date(iso + "T00:00").toLocaleDateString("en-IN", { day: "numeric", month: "short" });
  const when = r.last ? new Date(r.last.recorded_at).toLocaleTimeString("en-IN", { hour: "numeric", minute: "2-digit" }) : "";
  const who = r.last && r.last.by === "button" ? "you pressed Morning brief" : "by itself";
  const last = r.last ? `🤖 Agents last ran for <b>${day(r.last.shop_date)}</b> at ${safe(when)} (${who}), ${r.last.drafts_made} new drafts`
                      : "🤖 The agents have not run yet for this shop";
  const waiting = r.pending_drafts ? ` · <a href="#approvals"><b>${r.pending_drafts} waiting for your approval</b></a>` : "";
  const next = !r.clock_on ? " · nightly clock is off: press ☀️ Morning brief"
             : r.ran_today ? ` · next run: tomorrow from ${safe(r.run_at)}`
             : r.due_now ? ` · today's run is due: starting within a few minutes`
             : ` · next run: today from ${safe(r.run_at)}`;
  $("agentline").innerHTML = last + waiting + `<small>${next}</small>`;
}
