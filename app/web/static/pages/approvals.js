// approvals.js: every draft waits here until the owner approves or skips it.

Pages.approvals = {
  every: 0,        // not automatic: it would wipe a quantity the owner is typing
  async refresh() {
    const list = await api("/api/drafts");
    const box = $("drafts");
    box.innerHTML = list.length ? "" : `<div class="empty">Nothing is waiting for you.</div>`;
    list.forEach(d => box.appendChild(draftCard(d)));
    await drawSendBox();
  },
};

// ------------------------------------------------ Send to suppliers
// After the owner approves orders, one ready message per supplier. The app never sends it: the owner
// copies it into WhatsApp / SMS (or reads it out on a call), then taps Sent so the app records it.

async function drawSendBox() {
  const list = await api("/api/supplier-messages");
  $("sendbox").hidden = list.length === 0;
  $("sendlist").innerHTML = "";
  list.forEach(m => $("sendlist").appendChild(sendCard(m)));
}

function sendCard(m) {
  const card = document.createElement("div");
  card.className = "draft sendcard";
  const phone = m.phone ? `📞 <a href="tel:${safe(m.phone)}"><b>${safe(m.phone)}</b></a>`
                        : `<small>no phone saved: add it on the <a href="#products">Products</a> page</small>`;
  card.innerHTML = `
    <div class="title">${safe(m.supplier_name)} · ${m.po_ids.length} order(s) · deliver by ${safe(m.deliver_by)}</div>
    <div class="who">${phone}</div>
    ${m.notes.map(n => `<div class="warn">⚠ ${safe(n)}</div>`).join("")}
    <pre class="message">${safe(m.text)}</pre>
    <div class="actions"><button class="btn-light copy">Copy message</button>
      <button class="btn sent">Sent ✓</button></div>`;
  card.querySelector(".copy").onclick = async e => {
    try { await navigator.clipboard.writeText(m.text); e.target.textContent = "Copied ✓"; }
    catch {                                // clipboard can be blocked: select the text so Ctrl+C works
      const range = document.createRange();
      range.selectNodeContents(card.querySelector("pre.message"));
      getSelection().removeAllRanges(); getSelection().addRange(range);
      e.target.textContent = "Selected: press Ctrl+C";
    }
  };
  card.querySelector(".sent").onclick = async () => {
    card.querySelectorAll("button").forEach(b => b.disabled = true);
    try {
      const done = await api("/api/supplier-messages/sent", { method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ supplier_id: m.supplier_id, po_ids: m.po_ids }) });
      const note = document.createElement("div");
      note.className = "receipt"; note.textContent = done.reply;
      card.replaceWith(note);
    } catch (e) { showError(e.message); card.querySelectorAll("button").forEach(b => b.disabled = false); }
  };
  return card;
}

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
    if (action === "approve") await drawSendBox();     // an approved order now needs telling to the supplier
  } catch (e) { showError(e.message); card.querySelectorAll("button").forEach(b => b.disabled = false); }
}
