// import.js: Import page. Read an export from the shop's own billing software (Tally, Marg, Busy,
// Vyapar, ...), confirm which column is which, then make ONE import draft for Approvals
// (or, for a closing-stock report, a list of differences). The server does all the reading.

const LABELS = {
  date: "Date", doc_no: "Invoice / bill no.", party: "Supplier", party_gstin: "Supplier GSTIN",
  item_name: "Item name", item_code: "Item code", qty: "Quantity", free_qty: "Free quantity", unit: "Unit",
  rate: "Rate (per unit)", amount: "Amount", mrp: "MRP", gst_rate: "GST %", batch: "Batch", expiry: "Expiry",
  payment: "Payment mode",
};
const importState = { file: null, sample: "", preview: null };

function importForm(extra = {}) {
  const form = new FormData();
  form.append("kind", $("importkind").value);
  if (importState.sample) form.append("sample", importState.sample);
  else if (importState.file) form.append("file", importState.file);
  Object.entries(extra).forEach(([k, v]) => form.append(k, v));
  return form;
}

function chosenMapping() {
  const mapping = {};
  document.querySelectorAll("#importmap select").forEach(s => { if (s.value) mapping[s.dataset.field] = s.value; });
  return mapping;
}

function drawMapping(p) {
  const options = col => `<option value="">— none —</option>` +
    p.headers.map(h => `<option ${h === col ? "selected" : ""}>${safe(h)}</option>`).join("");
  $("importmap").innerHTML = `
    <div class="meta">${safe(p.file)} · ${p.rows} rows · columns found from <b>${safe(p.source)}</b>
      ${p.title.length ? "· " + safe(p.title.join(" / ")) : ""}</div>
    <table><tr><th>We need</th><th>Their column</th></tr>${p.fields.map(f => `<tr>
      <td>${safe(LABELS[f] || f)}${p.required.includes(f) ? " *" : ""}</td>
      <td><select data-field="${f}" class="${p.missing.includes(f) ? "missing" : ""}">${options(p.mapping[f])}</select></td></tr>`).join("")}
    </table>
    ${p.missing.length ? `<div class="warn">⚠ Not found: ${p.missing.map(f => safe(LABELS[f] || f)).join(", ")}.
       Pick them above, or <button class="btn-light" id="importai">✦ Ask AI</button></div>` : ""}
    <details><summary>First ${p.sample_rows.length} rows of the file</summary><div class="scroll"><table>
      <tr>${p.headers.map(h => `<th>${safe(h)}</th>`).join("")}</tr>
      ${p.sample_rows.map(r => `<tr>${p.headers.map(h => `<td>${safe(r[h])}</td>`).join("")}</tr>`).join("")}
    </table></div></details>
    <div class="actions"><label class="meta"><input type="checkbox" id="importremember" checked>
      Remember these columns for next time</label>
      <button class="btn" id="importgo">${$("importkind").value === "stock" ? "Compare with our stock" : "Make the draft"}</button></div>`;
  if ($("importai")) $("importai").onclick = askAI;
  $("importgo").onclick = runImport;
}

async function askAI() {
  $("importresult").textContent = "Asking the AI which columns fit…";
  try {
    const r = await api("/api/import/suggest", { method: "POST", body: importForm({ mapping: JSON.stringify(chosenMapping()) }) });
    importState.preview = { ...importState.preview, mapping: r.mapping, missing: r.missing, source: "AI suggestion — check it" };
    drawMapping(importState.preview);
    $("importresult").textContent = Object.keys(r.suggested).length ? "The AI filled the highlighted fields. Check them, then continue."
                                                                     : "The AI couldn't match any more columns. Pick them yourself.";
  } catch (e) { $("importresult").textContent = "⚠ " + e.message; }
}

async function runImport() {
  $("importresult").textContent = "Working…";
  try {
    const r = await api("/api/import", { method: "POST", body: importForm({ mapping: JSON.stringify(chosenMapping()),
                                                                          remember: $("importremember").checked }) });
    if (r.kind === "stock") { drawStockReport(r.report); return; }
    const warn = r.warnings.map(w => `<div class="warn">⚠ ${safe(w)}</div>`).join("");
    $("importresult").innerHTML = r.draft
      ? `<div class="receipt">✅ ${safe(r.draft.draft_id)}: ${safe(r.draft.title)}.\nNothing has changed yet. <a href="#approvals">Open Approvals →</a></div>${warn}`
      : `<div class="receipt">Nothing new to import.</div>${warn}`;
    updateBadge();
  } catch (e) { $("importresult").textContent = "⚠ " + e.message; }
}

function drawStockReport(rep) {
  $("importresult").innerHTML = `<div class="receipt">${rep.same} products match. ${rep.differences.length} differ. Nothing was changed.</div>
    ${rep.differences.length ? `<table><tr><th>Product</th><th class="num">Their stock</th><th class="num">Ours</th><th class="num">Gap</th></tr>
      ${rep.differences.map(d => `<tr><td>${safe(d.product_name)} <small>${safe(d.sku_id)}</small></td><td class="num">${d.theirs}</td>
        <td class="num">${d.ours}</td><td class="num"><span class="status ${d.gap < 0 ? "out" : "low"}">${d.gap > 0 ? "+" : ""}${d.gap}</span></td></tr>`).join("")}</table>` : ""}
    ${rep.unknown.length ? `<div class="warn">⚠ Not in our products: ${rep.unknown.map(safe).join(", ")}</div>` : ""}`;
}

Pages.import = {
  every: 0,
  async init() {
    const samples = await api("/api/import/samples");
    $("importsample").innerHTML = `<option value="">— or try a sample export —</option>` +
      samples.map(s => `<option>${safe(s)}</option>`).join("");
    $("importsample").onchange = () => {
      const s = $("importsample").value;
      if (s) $("importkind").value = s.includes("sales") ? "sales" : s.includes("stock") ? "stock" : "purchases";
    };
    $("importread").onclick = async () => {
      importState.sample = $("importsample").value;
      importState.file = $("importfile").files[0] || null;
      $("importresult").textContent = "";
      try {
        importState.preview = await api("/api/import/preview", { method: "POST", body: importForm() });
        drawMapping(importState.preview);
      } catch (e) { $("importmap").innerHTML = ""; $("importresult").textContent = "⚠ " + e.message; }
    };
  },
  async refresh() {},
};
