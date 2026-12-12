/*
 * Browser render test for web/index.html — no browser engine needed.
 *
 * It loads the real <script> from the page, gives it a minimal DOM (elements with
 * innerHTML/textContent/value and addEventListener) and a fetch() shim backed by
 * fixtures generated from the real Python handler (tests/fixtures/api.json), then:
 *   1. loads the menu (renders 9 product cards),
 *   2. loads order history (GET /orders) and checks both orders render,
 *   3. clicks "View" on an order (GET /orders/{id}) and checks the detail renders.
 * Exit 0 only if every assertion holds.
 */
"use strict";
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const ROOT = path.join(__dirname, "..");
const html = fs.readFileSync(path.join(ROOT, "web", "index.html"), "utf8");
const fx = JSON.parse(fs.readFileSync(path.join(__dirname, "fixtures", "api.json"), "utf8"));

const failures = [];
const check = (cond, msg) => {
  console.log(`  [${cond ? "PASS" : "FAIL"}] ${msg}`);
  if (!cond) failures.push(msg);
};

// --- minimal DOM ---
class El {
  constructor(id) {
    this.id = id; this._html = ""; this._text = ""; this.value = "";
    this.style = {}; this.dataset = {}; this._listeners = {};
    this.children = [];
  }
  set innerHTML(v) { this._html = String(v); this._reparseButtons(); }
  get innerHTML() { return this._html; }
  set textContent(v) { this._text = String(v); this._html = ""; }
  get textContent() { return this._text || stripTags(this._html); }
  addEventListener(ev, fn) { (this._listeners[ev] ||= []).push(fn); }
  click() { (this._listeners.click || []).forEach(fn => fn()); }
  // parse <button ... data-id="x" class="... view ..."> out of innerHTML so
  // querySelectorAll('.view') can return clickable buttons like the browser.
  _reparseButtons() {
    this._buttons = [];
    const re = /<button[^>]*class="([^"]*)"[^>]*data-id="([^"]*)"[^>]*>/g;
    let m;
    while ((m = re.exec(this._html))) {
      const b = new El("btn");
      b.className = m[1]; b.dataset.id = m[2];
      this._buttons.push(b);
    }
  }
}
function stripTags(s) { return s.replace(/<[^>]*>/g, "").replace(/&middot;/g, "·"); }

const elements = {};
const getEl = (id) => (elements[id] ||= new El(id));

// collect all .view buttons across the history element
function queryAll(sel) {
  const out = [];
  for (const id in elements) {
    const el = elements[id];
    if (el._buttons) for (const b of el._buttons)
      if (sel === "." + (b.className.split(/\s+/).find(c => sel.slice(1) === c) || "__no__")
          || (sel.startsWith(".") && (" " + b.className + " ").includes(" " + sel.slice(1) + " ")))
        out.push(b);
  }
  return out;
}

const document = {
  getElementById: getEl,
  querySelectorAll: (sel) => queryAll(sel),
};

// --- fetch shim backed by fixtures ---
function fetchShim(url, opts) {
  const u = new URL(url, "http://local");
  const p = u.pathname.replace(/\/+$/, "");
  let status = 200, body;
  if (p.endsWith("/products")) body = fx.products;
  else if (p.endsWith("/orders") && (!opts || (opts.method || "GET") === "GET")) body = fx.history;
  else if (p.endsWith("/orders") && opts && opts.method === "POST") { status = 201; body = { orderId: "newXXXX", amount: 10, items: [] }; }
  else if (p.includes("/orders/")) {
    const id = p.split("/orders/")[1];
    body = fx.orderDetail[id] || fx.orderDetail[fx.firstOrderId];
    if (!body) status = 404;
  } else { status = 404; body = { error: "no route" }; }
  return Promise.resolve({ status, json: () => Promise.resolve(body) });
}

// --- run the page script ---
const scriptMatch = html.match(/<script>([\s\S]*?)<\/script>/);
if (!scriptMatch) { console.error("no <script> found"); process.exit(2); }

const sandbox = {
  document, fetch: fetchShim, URL, URLSearchParams, Date, Array, JSON, Number, console,
  setTimeout, window: {}, location: { search: "" },
};
vm.createContext(sandbox);

(async () => {
  // set the API url and run the script (which attaches listeners)
  getEl("api").value = "https://example.execute-api.us-east-2.amazonaws.com";
  vm.runInContext(scriptMatch[1], sandbox);

  // 1. load menu
  console.log("loadMenu()");
  getEl("load").click();
  await new Promise(r => setTimeout(r, 20));
  const menuHtml = getEl("menu").innerHTML;
  check((menuHtml.match(/class="card"/g) || []).length === 9, "menu renders 9 product cards");
  check(menuHtml.includes("Croissant") && menuHtml.includes("Latte"), "menu shows named products (Croissant … Latte)");
  console.log();

  // 2. history (auto-loaded after menu, but call refresh to be explicit)
  console.log("loadHistory()  (GET /orders)");
  getEl("refresh").click();
  await new Promise(r => setTimeout(r, 20));
  const histHtml = getEl("history").innerHTML;
  const firstId = fx.firstOrderId;
  check(histHtml.includes(firstId), `history lists first order id ${firstId}`);
  check((histHtml.match(/class="secondary view"/g) || []).length === fx.history.length,
        `history shows a View button per order (${fx.history.length})`);
  check(histHtml.includes("$10.00") || histHtml.includes("$6.00"), "history shows order totals");
  console.log();

  // 3. view one order
  console.log("viewOrder()  (GET /orders/{id})");
  const viewButtons = queryAll(".view");
  check(viewButtons.length >= 1, "View buttons are clickable");
  const target = viewButtons.find(b => b.dataset.id === firstId) || viewButtons[0];
  target.click();
  await new Promise(r => setTimeout(r, 20));
  const detail = getEl("orderDetail").textContent;
  check(detail.includes("HTTP 200"), "order detail fetched (HTTP 200)");
  check(detail.includes(firstId), "order detail shows the order id");
  check(detail.includes("Latte") || detail.includes("Coffee"), "order detail shows line items");
  console.log();

  console.log("=".repeat(56));
  if (failures.length) {
    console.log(`RESULT: FAIL — ${failures.length} check(s) failed`);
    process.exit(1);
  }
  console.log("RESULT: PASS — history view renders");
})();
