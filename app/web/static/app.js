// The app's frame: talking to the server, moving between pages, live refresh,
// the chat assistant (round ✦ button) and the morning-brief popup. Pages live in pages/*.js.

const $ = (id) => document.getElementById(id);
let current = null;          // the page on screen
let ticks = 0;               // seconds since the page was opened (for live refresh)
let totalCost = 0;           // AI cost of this visit
let history = [];            // the chat so far, so follow-up questions make sense

// Make text safe to show (an AI reply must never be able to inject HTML), then turn *bold* into bold.
function safe(text) {
  const div = document.createElement("div");
  div.textContent = text ?? "";
  return div.innerHTML.replace(/\*\*?([^*\n]+)\*\*?/g, "<b>$1</b>");
}

function showError(message) {
  $("error").textContent = message || "";
  $("error").style.display = message ? "block" : "none";
}

async function api(path, options = {}) {
  const response = await fetch(path, options);
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.detail || `Error ${response.status}`);
  return data;
}

function addCost(result) {
  totalCost += (result.usage && result.usage.cost_usd) || 0;
  $("cost").textContent = "$" + totalCost.toFixed(4);
}

async function updateBadge() {
  try { $("badge").textContent = (await api("/api/drafts")).length || ""; } catch (e) { /* shown on next action */ }
}

// ------------------------------------------------ pages and live refresh

async function openPage() {
  const name = Pages[location.hash.slice(1)] ? location.hash.slice(1) : "dashboard";
  current = name; ticks = 0;
  document.querySelectorAll(".page").forEach(p => p.classList.toggle("on", p.id === "page-" + name));
  document.querySelectorAll("nav a").forEach(a => a.classList.toggle("on", a.dataset.page === name));
  const page = Pages[name];
  try {
    if (!page.ready) { page.ready = true; if (page.init) await page.init(); }
    await page.refresh();
    showError("");
  } catch (e) { showError(e.message); }
}

setInterval(async () => {
  ticks += 1;
  if (document.hidden || !current) return;           // don't refresh a tab nobody is looking at
  const page = Pages[current];
  if (page.every && ticks % page.every === 0) {
    try { await page.refresh(); } catch (e) { showError(e.message); }
  }
  if (ticks % 6 === 0) updateBadge();
}, 1000);

window.addEventListener("hashchange", openPage);

// ------------------------------------------------ chat assistant

const EXAMPLES = [
  "What were yesterday's total sales?",
  "How much Sun Lite oil is left?",
  "What expires in the next 3 days?",
  "Teen Surf Excel aur do Vim bar gaye.",
  "Two bread packets got spoiled, remove them.",
  "Should I order Mixed Fruit Jam?",
];

function bubble(html, who, note) {
  const div = document.createElement("div");
  div.className = "bubble " + who;
  div.innerHTML = html + (note ? `<small>${safe(note)}</small>` : "");
  $("chat").appendChild(div);
  $("chat").scrollTop = $("chat").scrollHeight;
}

function typing(on) {
  let t = document.querySelector(".typing");
  if (on && !t) { t = document.createElement("div"); t.className = "typing"; t.textContent = "typing…"; $("chat").appendChild(t); }
  if (!on && t) t.remove();
  $("chat").scrollTop = $("chat").scrollHeight;
}

function replyNote(result) {
  const bits = [];
  if (result.intent) bits.push(result.intent);
  const tools = (result.details && result.details.tool_calls) || [];
  if (tools.length) bits.push("tools: " + tools.map(t => t.name).join(", "));
  if (result.usage && result.usage.cost_usd) bits.push("$" + result.usage.cost_usd.toFixed(5));
  return bits.join(" · ");
}

async function send(text) {
  bubble(safe(text), "me");
  typing(true);
  try {
    const result = await api("/api/message", { method: "POST", headers: { "Content-Type": "application/json" },
                                              body: JSON.stringify({ text, history }) });
    if (result.history) history = result.history;
    addCost(result);
    bubble(safe(result.reply) + (result.drafts.length ? `\n<a href="#approvals">Open Approvals →</a>` : ""), "shop", replyNote(result));
    if (result.drafts.length) updateBadge();
  } catch (e) { bubble(safe("⚠ " + e.message), "shop"); }
  typing(false);
}

function greet() {
  $("chat").innerHTML = "";
  bubble(safe("Namaste! 🙏 Ask about stock, sales, expiry or orders, in any language. Tell me what sold or got spoiled and I'll draft it. Nothing changes until you approve."), "shop");
}

$("chatfab").onclick = () => { $("chatbox").classList.toggle("open"); $("text").focus(); };
$("chatclose").onclick = () => $("chatbox").classList.remove("open");
$("composer").onsubmit = (e) => {
  e.preventDefault();
  const text = $("text").value.trim();
  if (text) { $("text").value = ""; send(text); }
};
EXAMPLES.forEach(example => {
  const b = document.createElement("button");
  b.type = "button"; b.textContent = example; b.onclick = () => send(example);
  $("examples").appendChild(b);
});

// ------------------------------------------------ morning brief popup

$("briefbtn").onclick = async () => {
  $("briefmodal").classList.add("open");
  try {
    const last = await api("/api/brief");
    if (last.reply) $("brief").innerHTML = safe(last.reply);
  } catch (e) { showError(e.message); }
};
$("briefclose").onclick = () => $("briefmodal").classList.remove("open");
$("briefmodal").onclick = (e) => { if (e.target === $("briefmodal")) $("briefmodal").classList.remove("open"); };
$("runbrief").onclick = async () => {
  $("runbrief").disabled = true;
  $("brief").textContent = "Running the reorder, expiry & waste, data checker and insights agents… (about half a minute)";
  try {
    const result = await api("/api/brief", { method: "POST" });
    addCost(result);
    $("brief").innerHTML = safe(result.reply);
    updateBadge();
  } catch (e) { $("brief").textContent = "⚠ " + e.message; }
  $("runbrief").disabled = false;
};

// ------------------------------------------------ reset and start

$("reset").onclick = async () => {
  if (!confirm("Reload the demo shop? Every bill, approval and draft made in the app will be undone.")) return;
  try {
    await api("/api/reset", { method: "POST" });
    history = []; greet();
    $("brief").textContent = "Demo reset. Run the night agents again.";
    await openPage(); updateBadge();
  } catch (e) { showError(e.message); }
};

(async function start() {
  try {
    const shop = await api("/api/shop");
    $("appname").textContent = shop.app_name;
    $("shopname").textContent = shop.shop_name;
    document.title = `${shop.app_name} · ${shop.shop_name}`;
    // The DATE is the shop day (all numbers are for it, see AS_OF); the TIME is the real clock.
    $("today").textContent = new Date(shop.today + "T00:00").toLocaleDateString("en-IN",
      { weekday: "short", day: "numeric", month: "short", year: "numeric" });
    const tick = () => $("clock").textContent =
      new Date().toLocaleTimeString("en-IN", { hour: "numeric", minute: "2-digit", second: "2-digit" });
    tick(); setInterval(tick, 1000);
  } catch (e) { showError(e.message); }
  greet();
  await openPage();
  updateBadge();
})();
