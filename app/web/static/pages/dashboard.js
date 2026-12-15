// dashboard.js: Dashboard: headline numbers, what to order, late deliveries, live feed.

Pages.dashboard = {
  every: 6,
  restockShow: "",
  async refresh() {
    const d = await api("/api/overview");
    const o = d.overview;
    const card = (title, number, sub, tone = "", link = "") =>
      `<div class="card ${tone} ${link ? "link" : ""}" ${link ? `data-link="${link}"` : ""}>
         <div class="t">${safe(title)}</div><div class="n">${safe(String(number))}</div><div class="s">${safe(sub)}</div></div>`;
    $("kpis").innerHTML = [
      card("Stock value (at cost)", o.stock_value_text, `${o.units_on_shelf} units on the shelf`),
      card("Out of stock", o.out_of_stock, "products at 0", o.out_of_stock ? "bad" : "good", "stock:out"),
      card("Low stock", o.low_stock, "at or below reorder level", o.low_stock ? "warn" : "good", "stock:low"),
      card("Expiring in 3 days", `${o.expiring_3_days_units} units`, `${o.expiring_3_days_batches} batches`, o.expiring_3_days_units ? "warn" : ""),
      card("Sales today", o.sales_today.total_text, `${o.sales_today.bills} bills`, "good", "billing"),
      card("Sales yesterday", o.sales_yesterday.total_text, `${o.sales_yesterday.bills} bills`),
      card("Waiting for approval", o.pending_approvals, "drafts from the agents", o.pending_approvals ? "warn" : "", "approvals"),
      card("Supplier orders open", o.open_orders, `${o.overdue_orders} overdue`, o.overdue_orders ? "warn" : ""),
    ].join("");
    $("kpis").querySelectorAll("[data-link]").forEach(c => c.onclick = () => {
      const [page, status] = c.dataset.link.split(":");
      if (status) stockFilter.status = status;
      location.hash = page;
    });

    const show = this.restockShow;
    filterButtons($("restockfilters"), [["", `All (${d.restock.length})`], ["order", "To order"], ["on_order", "Already ordered"], ["dead", "Dead stock"]],
      show, v => { this.restockShow = v; this.refresh(); });
    const rows = d.restock.filter(r => !show || r.action === show);
    // Colour of the "What to do" badge: red if the order is late, orange if sales are lost while waiting.
    const noteTone = r => r.overdue ? "out" : (r.shortfall_units ? "low" : r.action);
    drawChase(o.chase || []);
    $("restock").innerHTML = `<tr><th>Product</th><th class="num">Left</th><th class="num">Reorder at</th>
        <th class="num">Days of cover</th><th>Shelf</th><th>What to do</th></tr>` +
      (rows.map(r => `<tr><td>${safe(r.product_name)} <small>${safe(r.sku_id)}</small></td><td class="big">${r.on_hand}</td>
        <td class="num">${r.reorder_level}</td><td class="num">${r.days_of_cover ?? "–"}</td><td>${statusBadge(r.status)}</td>
        <td>${statusBadge(noteTone(r), r.note)}</td></tr>`).join("") || `<tr><td colspan="6" class="empty">Nothing here.</td></tr>`);
    drawFeed($("dashfeed"), d.movements);
    drawAgentLine(await api("/api/last-run"));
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
