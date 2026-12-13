// common.js: shared by every page. Loaded first, after app.js's helpers ($, api, safe).
// One object per page of the web app. Each has:
//   init()     runs once, the first time the page is opened (wire up buttons)
//   refresh()  fetches fresh numbers from the server and draws them
//   every      seconds between automatic refreshes while the page is open (0 = only when opened)
// No shop maths happens here: totals, stock left and order quantities all come from the server.

const ICONS = { sale: "🛒", receipt: "📦", wastage: "🗑️" };
const seenMoves = new Set();          // feed lines already shown, so new ones can be highlighted
let stockCache = [];                  // the last stock list, used by the billing search
const previousStock = {};             // sku -> units last time the Stock page was drawn (for the flash)
const stockFilter = { status: "", category: "", text: "" };

function statusBadge(status, label) {
  return `<span class="status ${status}">${safe(label || status.replace("_", " "))}</span>`;
}

// Late supplier deliveries: a red box at the top of the Dashboard, hidden when nothing is late.
// The box is made here (not in index.html) so this step stays in one file; it reuses the panel style.
function drawChase(list) {
  let box = $("chase");
  if (!box) {
    box = document.createElement("div");
    box.id = "chase"; box.className = "panel";
    box.style.borderLeft = "5px solid var(--bad)";
    $("page-dashboard").prepend(box);
  }
  box.hidden = !list.length;
  box.innerHTML = `<h3 style="color:var(--bad)">Chase late deliveries <small>orders past their due date</small></h3>` +
    list.map(c => `<div>📞 ${c.phone ? `<a href="tel:${safe(c.phone)}"><b>${safe(c.phone)}</b></a> · `
                                     : `<small>(no phone saved: add it on the <a href="#products">Products</a> page)</small> `}${safe(c.message)}</div>`).join("");
}

function drawFeed(element, moves) {
  if (!moves.length) { element.innerHTML = `<div class="empty">No stock changes yet today. Make a bill on the Billing page and watch it appear here.</div>`; return; }
  element.innerHTML = moves.map(m => {
    const fresh = seenMoves.size && !seenMoves.has(m.event_id);
    const sign = m.change < 0 ? "minus" : "plus";
    return `<div class="move ${fresh ? "new" : ""}"><span class="icon">${ICONS[m.type] || "•"}</span>
      <span class="what"><b>${safe(m.product_name)}</b><br><small>${safe(m.type)} · ${safe(m.reference || "")} · ${safe(m.shop_date)} ${safe(m.time)}</small></span>
      <span class="chg ${sign}">${m.change > 0 ? "+" : ""}${m.change}</span>
      <span class="meta">${m.stock_now} left</span></div>`;
  }).join("");
  moves.forEach(m => seenMoves.add(m.event_id));
}

function filterButtons(element, options, current, onPick) {
  element.innerHTML = options.map(([value, label]) =>
    `<button data-v="${value}" class="${value === current ? "on" : ""}">${safe(label)}</button>`).join("");
  element.querySelectorAll("button").forEach(b => b.onclick = () => onPick(b.dataset.v));
}


const Pages = {};      // each file in this folder adds one page: Pages.dashboard, Pages.stock, ...
