// approvals.js: every draft waits here until the owner approves or skips it.

Pages.approvals = {
  every: 0,        // not automatic: it would wipe a quantity the owner is typing
  async refresh() {
    const list = await api("/api/drafts");
    const box = $("drafts");
    box.innerHTML = list.length ? "" : `<div class="empty">Nothing is waiting for you.</div>`;
    list.forEach(d => box.appendChild(draftCard(d)));
  },
};

// What to show next to a line, by kind. Import lines (from the shop's own software) come in 4 types.
function lineNote(l) {
  if (l.type === "new_supplier") return `➕ supplier${l.supplier.gstin ? " · GSTIN " + l.supplier.gstin : ""}`;
  if (l.type === "new_product") {
    const p = l.product;
    return `➕ sold in ${p.sale_unit} · cost ₹${p.cost_price_inr} · sell ₹${p.selling_price_inr} · MRP ₹${p.mrp_inr}` +
      ` · reorder at ${p.reorder_level}${p.is_perishable ? " · perishable" : ""}` +
      (l.notes || []).map(n => `\n⚠ ${n}`).join("") + (l.hint ? `\n💡 ${l.hint}` : "");
  }
  if (l.type === "bill") return l.items.map(i => `${i.qty} × ${i.product_name} @ ₹${i.unit_price_inr}`).join("\n");
  if (l.type === "receipt") return `invoice ${l.invoice_no || "–"} · printed ${l.printed} → ${l.qty} ${l.sale_unit || ""} @ ₹${l.unit_cost_inr}` +
    (l.expiry_date ? ` · exp ${l.expiry_date}` : "");
  if (l.printed_unit && l.printed_qty !== undefined && l.printed_qty !== l.qty)     // bill photo in purchase units
    return `${l.printed_qty} ${l.printed_unit} → ${l.qty} @ ₹${l.unit_cost_inr}${l.expiry_date ? " · exp " + l.expiry_date : ""}`;
  return l.on_hand !== undefined ? `${l.on_hand} left` :
         l.unit_cost_inr !== undefined ? `@ ₹${l.unit_cost_inr}${l.expiry_date ? " · exp " + l.expiry_date : ""}` :
         l.on_shelf !== undefined ? `${l.on_shelf} on shelf${l.sure ? "" : " · guessed"}` : "";
}

function draftCard(d) {
  const det = d.details;
  const card = document.createElement("div");
  card.className = "draft";
  const editable = !det.blocked;
  const rows = det.lines.map((l, i) => {
    const keepOnly = l.type && l.type !== "receipt";     // a new supplier / product / bill: keep it or not
    const qty = !editable ? l.qty : keepOnly
      ? `<input type="checkbox" checked data-line="${i}" data-was="1" title="Untick to leave it out">`
      : `<input type="number" min="0" step="1" value="${l.qty}" data-line="${i}" data-was="${l.qty}">`;
    return `<tr><td>${safe(l.product_name)} <small>${safe(l.sku_id || "")}</small></td><td>${qty}</td>
      <td><small class="note">${safe(lineNote(l))}</small></td></tr>`;
  }).join("");
  card.innerHTML = `
    <div class="title">${safe(d.draft_id)} · ${safe(d.title)}</div>
    <div class="who">by ${safe(d.agent.replace("_", " "))} agent · ${safe(d.kind.replace("_", " "))} · ${safe(d.shop_date)}</div>
    ${det.blocked ? `<div class="blocked">⛔ Blocked: ${safe(det.blocked)}</div>` : ""}
    ${(det.warnings || []).map(w => `<div class="warn">⚠ ${safe(w)}</div>`).join("")}
    <details ${det.lines.length <= 4 ? "open" : ""}><summary>${det.lines.length} line(s)${editable ? " · change a quantity, or 0 / untick to leave it out" : ""}</summary>
      <table><tr><th>Product</th><th>Qty</th><th></th></tr>${rows}</table></details>
    <div class="actions">${editable ? `<button class="btn approve">Approve</button>` : ""}<button class="btn-skip skip">Skip</button></div>`;
  const approveBtn = card.querySelector(".approve");
  if (approveBtn) approveBtn.onclick = () => decide(d.draft_id, "approve", card);
  card.querySelector(".skip").onclick = () => decide(d.draft_id, "skip", card);
  return card;
}

async function decide(id, action, card) {
  const changes = {};
  card.querySelectorAll("input[data-line]").forEach(input => {
    const value = input.type === "checkbox" ? (input.checked ? 1 : 0) : parseInt(input.value, 10);
    if (!Number.isNaN(value) && value !== parseInt(input.dataset.was, 10)) changes[input.dataset.line] = value;
  });
  card.querySelectorAll("button").forEach(b => b.disabled = true);
  try {
    const result = await api(`/api/drafts/${id}/${action}`, { method: "POST", headers: { "Content-Type": "application/json" },
                                                             body: JSON.stringify({ changes }) });
    const note = document.createElement("div");
    note.className = "receipt"; note.textContent = result.reply;
    card.replaceWith(note);
    updateBadge();
  } catch (e) { showError(e.message); card.querySelectorAll("button").forEach(b => b.disabled = false); }
}
