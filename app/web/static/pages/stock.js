// stock.js: Stock: every product, refreshing live, with filters.

Pages.stock = {
  every: 3,
  init() {
    $("stocksearch").oninput = (e) => { stockFilter.text = e.target.value.toLowerCase(); this.draw(); };
    $("stockcategory").onchange = (e) => { stockFilter.category = e.target.value; this.draw(); };
  },
  async refresh() {
    const [items, moves] = await Promise.all([api("/api/stock"), api("/api/movements?limit=15")]);
    stockCache = items;
    const cats = [...new Set(items.map(i => i.category))].sort();
    if ($("stockcategory").options.length === 1)
      $("stockcategory").innerHTML += cats.map(c => `<option>${safe(c)}</option>`).join("");
    this.draw();
    drawFeed($("stockfeed"), moves);
  },
  draw() {
    const f = stockFilter;
    const count = (s) => stockCache.filter(i => i.status === s).length;
    filterButtons($("stockfilters"), [["", "All"], ["out", `Out (${count("out")})`], ["low", `Low (${count("low")})`], ["ok", `OK (${count("ok")})`]],
      f.status, v => { f.status = v; this.draw(); });
    const rows = stockCache.filter(i => (!f.status || i.status === f.status) && (!f.category || i.category === f.category) &&
      (!f.text || `${i.product_name} ${i.brand} ${i.sku_id}`.toLowerCase().includes(f.text)));
    $("stockcount").textContent = `${rows.length} of ${stockCache.length} products`;
    $("stocktable").innerHTML = `<tr><th>Product</th><th>Category</th><th class="num">Left</th><th class="num">Reorder at</th>
        <th class="num">Sold today</th><th class="num">Per day</th><th class="num">Days of cover</th><th class="num">On order</th>
        <th>Next expiry</th><th>Status</th></tr>` + rows.map(i => {
      const before = previousStock[i.sku_id];
      const flash = before === undefined || before === i.on_hand ? "" : i.on_hand < before ? "flash-down" : "flash-up";
      return `<tr class="${flash}"><td>${safe(i.product_name)}<br><small>${safe(i.brand || "")} · ${safe(i.sku_id)}</small></td>
        <td><small>${safe(i.category)}</small></td><td class="big">${i.on_hand}</td><td class="num">${i.reorder_level}</td>
        <td class="num">${i.sold_today}</td><td class="num">${i.sales_per_day}</td><td class="num">${i.days_of_cover ?? "–"}</td>
        <td class="num">${i.on_order || ""}</td><td><small>${safe(i.next_expiry || "")}</small></td><td>${statusBadge(i.status)}</td></tr>`;
    }).join("");
    stockCache.forEach(i => previousStock[i.sku_id] = i.on_hand);
  },
};
