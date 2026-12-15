// history.js: History: who changed what, newest first, and undo of ONE change of today.
// Nothing is erased: an undo adds an entry that cancels the mistake (engine/history.py does the work).

Pages.history = {
  every: 0,              // not automatic: it would close a "Sure?" box the owner is about to click
  day: "today",          // "today" or "" (every day)
  actor: "",
  text: "",
  rows: [],
  init() {
    $("historysearch").oninput = e => { this.text = e.target.value.toLowerCase(); this.draw(); };
    $("historyactor").onchange = e => { this.actor = e.target.value; this.refresh(); };
  },
  async refresh() {
    filterButtons($("historyday"), [["today", "Today"], ["", "All days"]], this.day,
      v => { this.day = v; this.refresh(); });
    const q = new URLSearchParams({ day: this.day, actor: this.actor, limit: 200 });
    this.rows = await api("/api/history?" + q);
    // People who appear in the list, for the "Everyone" menu (keeps the one already picked).
    const people = [...new Set(this.rows.map(r => r.actor).concat(this.actor ? [this.actor] : []))].sort();
    $("historyactor").innerHTML = `<option value="">Everyone</option>` +
      people.map(a => `<option ${a === this.actor ? "selected" : ""}>${safe(a)}</option>`).join("");
    this.draw();
  },
  draw() {
    const rows = this.rows.filter(r => !this.text || (r.product_name || "").toLowerCase().includes(this.text)
                                                    || (r.sku_id || "").toLowerCase().includes(this.text));
    $("historycount").textContent = `${rows.length} entries`;
    const change = c => c === null || c === undefined ? "" :
      `<span class="chg ${c < 0 ? "minus" : "plus"}">${c > 0 ? "+" : ""}${c}</span>`;
    const when = r => `${safe(r.shop_date)} <small>${safe((r.recorded_at || "").slice(11, 16))}</small>`;
    $("historytable").innerHTML = `<tr><th>#</th><th>When</th><th>Who</th><th>Product</th><th>What happened</th>
        <th class="num">Shelf</th><th></th></tr>` +
      (rows.map(r => `<tr class="${r.type === "undo" ? "undone" : ""}">
        <td><small>${r.event_id}</small></td><td>${when(r)}</td><td>${safe(r.actor)}</td>
        <td>${safe(r.product_name || "")} <small>${safe(r.sku_id || "")}</small></td>
        <td>${safe(r.what)}</td><td class="num">${change(r.shelf_change)}</td>
        <td>${r.can_undo ? `<button class="btn-light" data-undo="${r.event_id}">Undo</button>`
                         : r.why_not && r.type !== "undo" && UNDO_KINDS.includes(r.type)
                           ? `<small title="${safe(r.why_not)}">can't undo ⓘ</small>` : ""}</td></tr>`).join("")
       || `<tr><td colspan="7" class="empty">No changes here yet. Make a bill on the Billing page and it appears here.</td></tr>`);
    $("historytable").querySelectorAll("[data-undo]").forEach(b => b.onclick = () => this.ask(b));
  },
  // The confirm box sits in the row itself: first click asks "Sure?", the second does it.
  ask(button) {
    const r = this.rows.find(x => String(x.event_id) === button.dataset.undo);
    const whole = r.type === "sale" ? " This cancels the whole bill." : "";
    button.parentElement.innerHTML = `<small>Undo “${safe(r.what)}”?${whole}</small><br>
      <button class="btn" data-yes>Yes, undo</button> <button class="btn-skip" data-no>No</button>`;
    const cell = $("historytable").querySelector("[data-yes]").parentElement;
    cell.querySelector("[data-no]").onclick = () => this.draw();
    cell.querySelector("[data-yes]").onclick = () => this.undo(r.event_id);
  },
  async undo(id) {
    const box = $("historymsg");
    try {
      const done = await api(`/api/history/${id}/undo`, { method: "POST" });
      const stock = done.undone.filter(u => u.stock_now !== null).map(u => `${u.sku_id}: ${u.stock_now} on the shelf now`);
      box.innerHTML = `✅ ${safe(done.reply)}${stock.length ? `<br><small>${safe(stock.join(" · "))}</small>` : ""}`;
    } catch (e) {
      box.innerHTML = `⛔ ${safe(e.message)}`;
    }
    box.hidden = false;
    await this.refresh();
  },
};

const UNDO_KINDS = ["sale", "receipt", "wastage", "po_approved"];   // the kinds engine/history.py can undo
