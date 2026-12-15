// import.js: Import page. The owner picks what the file is, drops the file, presses Import. That's all.
// Behind the button (the server does all the reading):
//   1. read the file and match its columns by known names (Tally, Marg, Busy, Vyapar... and ones seen before)
//   2. if a needed column wasn't recognised, ask the AI once to match it (a tiny paid call)
//   3. make ONE import draft for Approvals, or for a closing-stock file, list the differences
// The owner never sees a column screen; the columns found are remembered for next time.

const LABELS = {
  date: "Date", doc_no: "Invoice / bill no.", party: "Supplier", party_gstin: "Supplier GSTIN",
  item_name: "Item name", item_code: "Item code", qty: "Quantity", free_qty: "Free quantity", unit: "Unit",
  rate: "Rate (per unit)", amount: "Amount", mrp: "MRP", gst_rate: "GST %", batch: "Batch", expiry: "Expiry",
  payment: "Payment mode",
};
const importState = { file: null, sample: "" };

// The one message line under the Import button (hidden when empty).
function setResult(text, html = false) {
  $("importresult").hidden = !text;
  if (html) $("importresult").innerHTML = text; else $("importresult").textContent = text;
}

function importForm(extra = {}) {
  const form = new FormData();
  form.append("kind", $("importkind").value);
  if (importState.sample) form.append("sample", importState.sample);
  else if (importState.file) form.append("file", importState.file);
  Object.entries(extra).forEach(([k, v]) => form.append(k, v));
  return form;
}

async function importAll() {
  importState.sample = $("importsample").value;
  importState.file = $("importfile").files[0] || null;
  if (!importState.sample && !importState.file) { setResult("⚠ Choose a file first (or try a sample export)."); return; }
  $("importread").disabled = true;
  try {
    setResult("📖 Reading the file…");
    const p = await api("/api/import/preview", { method: "POST", body: importForm() });
    let mapping = p.mapping, missing = p.missing;
    if (missing.some(f => p.required.includes(f))) {
      setResult("🤖 Some columns have unusual names. Asking the AI to match them…");
      const r = await api("/api/import/suggest", { method: "POST", body: importForm({ mapping: JSON.stringify(mapping) }) });
      mapping = r.mapping; missing = r.missing;
    }
    const stillMissing = missing.filter(f => p.required.includes(f));
    if (stillMissing.length) {
      setResult(`⚠ Couldn't find ${stillMissing.map(f => LABELS[f] || f).join(", ")} in this file. ` +
                "Check it is the right kind of report (picked above), or export it again from your software.");
      return;
    }
    setResult("⏳ Importing…");
    const r = await api("/api/import", { method: "POST", body: importForm({ mapping: JSON.stringify(mapping), remember: true }) });
    if (r.kind === "stock") { drawStockReport(r.report); return; }
    const warn = r.warnings.map(w => `<div class="warn">⚠ ${safe(w)}</div>`).join("");
    setResult(r.draft
      ? `✅ <b>Done.</b> ${safe(String(p.rows))} rows read into draft ${safe(r.draft.draft_id)}: ${safe(r.draft.title)}. ` +
        `Nothing changes until you approve it. <a href="#approvals"><b>Open Approvals →</b></a>${warn}`
      : `✅ Nothing new to import: everything in this file is already in ShelfWise.${warn}`, true);
    updateBadge();
  } catch (e) {
    setResult("⚠ " + e.message);
  } finally {
    $("importread").disabled = false;
  }
}

function drawStockReport(rep) {
  setResult(`✅ <b>${rep.same} products match, ${rep.differences.length} differ.</b> Nothing was changed.
    ${rep.differences.length ? `<table><tr><th>Product</th><th class="num">Their stock</th><th class="num">Ours</th><th class="num">Gap</th></tr>
      ${rep.differences.map(d => `<tr><td>${safe(d.product_name)} <small>${safe(d.sku_id)}</small></td><td class="num">${d.theirs}</td>
        <td class="num">${d.ours}</td><td class="num"><span class="status ${d.gap < 0 ? "out" : "low"}">${d.gap > 0 ? "+" : ""}${d.gap}</span></td></tr>`).join("")}</table>` : ""}
    ${rep.unknown.length ? `<div class="warn">⚠ Not in our products: ${rep.unknown.map(safe).join(", ")}</div>` : ""}`, true);
}

Pages.import = {
  every: 0,
  async init() {
    const samples = await api("/api/import/samples");
    $("importsample").innerHTML = `<option value="">— or try a sample export —</option>` +
      samples.map(s => `<option>${safe(s)}</option>`).join("");
    const pickKind = kind => {                       // the three big buttons set the (hidden) kind menu
      $("importkind").value = kind;
      document.querySelectorAll("#importkinds .kind").forEach(b => b.classList.toggle("on", b.dataset.kind === kind));
      setResult("");
    };
    document.querySelectorAll("#importkinds .kind").forEach(b => b.onclick = () => pickKind(b.dataset.kind));
    const showFile = () => {
      const f = $("importfile").files[0];
      $("importfilename").textContent = f ? `📄 ${f.name}` : "Drop the file here, or click to choose it";
      $("importdrop").classList.toggle("has", !!f);
      if (f) $("importsample").value = "";
      setResult("");
    };
    $("importfile").onchange = showFile;
    const drop = $("importdrop");
    drop.ondragover = e => { e.preventDefault(); drop.classList.add("over"); };
    drop.ondragleave = () => drop.classList.remove("over");
    drop.ondrop = e => {
      e.preventDefault(); drop.classList.remove("over");
      if (e.dataTransfer.files.length) { $("importfile").files = e.dataTransfer.files; showFile(); }
    };
    $("importsample").onchange = () => {
      const s = $("importsample").value;
      if (s) {
        pickKind(s.includes("sales") ? "sales" : s.includes("stock") ? "stock" : "purchases");
        $("importfile").value = ""; showFile();
        $("importfilename").textContent = `🧪 Sample: ${s}`;
      }
    };
    $("importread").onclick = importAll;
  },
  async refresh() {},
};
