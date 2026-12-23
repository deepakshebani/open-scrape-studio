// Small helpers that every page uses. Whatever comes from outside goes through esc() before it is shown.
export const $ = (s, root = document) => root.querySelector(s);
export const $$ = (s, root = document) => [...root.querySelectorAll(s)];
export const esc = v => String(v ?? "").replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
export const num = v => Number(v || 0).toLocaleString("en-GB");
export const many = (k, one, more) => `${num(k)} ${k === 1 ? one : more || one + "s"}`;
export const away = (url, words) => /^https?:\/\//i.test(url || "") ? `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(words)}</a>` : "";
export const WORD = {true: "True", false: "False", again: "Scrape again"};
export const pill = (v, words) => `<span class="pill ${esc(v)}">${esc(words || WORD[v] || v)}</span>`;

// What the frame knows: all projects in numbers, and the one he is looking at.
export const S = {all: null, pid: "", card: null, seen: null, async load() {
  S.all = await api("/api/projects");
  S.card = S.all.projects.find(p => p.id === S.pid) || S.all.projects[0];
  S.pid = S.card.id;
  if (S.seen) S.seen();          // the menu shows the same numbers as the page
}};

export async function api(path, body, method) {
  const opt = {method: method || (body === undefined ? "GET" : "POST"), headers: {"X-Studio": "1"}};
  if (body !== undefined) { opt.headers["Content-Type"] = "application/json"; opt.body = JSON.stringify(body) }
  let r;
  try { r = await fetch(path, opt) } catch { throw new Error("Scrape Studio does not answer. Is it still open?") }
  const text = await r.text();
  let d;
  try { d = JSON.parse(text) } catch { d = text }
  if (!r.ok) throw new Error((d && d.error) || "That did not work.");
  return d;
}
export const query = o => new URLSearchParams(Object.entries(o).filter(([, v]) => v !== "" && v !== undefined && v !== null)).toString();

export function ago(t) {
  const d = new Date(t), s = (Date.now() - d) / 1000, a = Math.abs(s);
  if (!t || isNaN(d)) return "";
  if (a < 60) return s >= 0 ? "just now" : "in a moment";
  if (a >= 14 * 86400) return d.toLocaleDateString("en-GB", {day: "numeric", month: "short", year: "numeric"});
  const [size, word] = a < 3570 ? [60, "minute"] : a < 86400 ? [3600, "hour"] : [86400, "day"], k = Math.round(a / size);
  return s >= 0 ? `${k} ${word}${k === 1 ? "" : "s"} ago` : `in ${k} ${word}${k === 1 ? "" : "s"}`;
}
export const full = t => { const d = new Date(t); return !t || isNaN(d) ? "" : d.toLocaleString("en-GB", {day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit"}) };
export const day = t => { const d = new Date(t); return !t || isNaN(d) ? "" : d.toLocaleDateString("en-GB", {day: "numeric", month: "short", year: "numeric"}) };
export const when = t => t ? `<time datetime="${esc(t)}" title="${esc(full(t))}">${esc(ago(t))}</time>` : "";
export const facts = rows => `<dl class="facts">${rows.filter(r => r && r[1]).map(([k, v]) => `<dt>${esc(k)}</dt><dd>${v}</dd>`).join("")}</dl>`;

// Fills a box, but leaves it alone when nothing changed: a button that is being pressed there must not be swapped under the mouse.
const had = new WeakMap();
export function put(box, html) {
  if (had.get(box) === html) return false;
  had.set(box, html);
  box.innerHTML = html;
  return true;
}

export function toast(words, bad) {
  const d = document.createElement("div");
  d.textContent = words;
  if (bad) d.className = "bad";
  $("#toast").append(d);
  while ($("#toast").children.length > 3) $("#toast").firstChild.remove();
  setTimeout(() => d.remove(), bad ? 9000 : 5000);
}

// A button that waits for its answer: it cannot be pressed twice, and what went wrong is said.
export async function work(button, f) {
  if (button.disabled) return;
  button.disabled = true;
  button.setAttribute("aria-busy", "true");
  try { return await f() } catch (e) { toast(e.message, true) } finally { button.disabled = false; button.removeAttribute("aria-busy") }
}

// A question in a window of its own. inside: more HTML for it (a small form); the answer is then the form's values.
export function sure(title, words, yes, {red = false, inside = ""} = {}) {
  const d = $("#sure");
  d.innerHTML = `<form method="dialog"><h2>${esc(title)}</h2>${words ? `<p>${esc(words)}</p>` : ""}${inside}<div class="acts"><button class="btn quiet" value="" formnovalidate>Cancel</button><button class="btn ${red ? "quiet red" : ""}" value="yes">${esc(yes)}</button></div></form>`;
  d.returnValue = "";
  d.showModal();
  const first = $("input,select", d);
  if (first) first.focus();
  return new Promise(done => d.addEventListener("close", () => done(d.returnValue === "yes" && Object.fromEntries(new FormData($("form", d)))), {once: true}));
}

// ---- forms drawn from a schema ----
export function field(k, s, v, id) {
  const label = `<label for="${id}">${esc(s.title || k)}</label>`, now = v === undefined ? s.default : v;
  if (s.type === "boolean") return `<div class="f"><label class="tick"><input type="checkbox" id="${id}" data-f="${esc(k)}" ${now ? "checked" : ""}><span>${esc(s.title || k)}</span></label></div>`;
  if (s.type === "array" && s.items && s.items.enum) return `<fieldset class="f" data-f="${esc(k)}"><legend>${esc(s.title || k)}</legend>${s.items.enum.map(o => `<label class="tick"><input type="checkbox" value="${esc(o)}" ${(now || []).includes(o) ? "checked" : ""}><span>${esc(o[0].toUpperCase() + o.slice(1))}</span></label>`).join("")}</fieldset>`;
  if (s.type === "array") return `<div class="f">${label}<textarea id="${id}" data-f="${esc(k)}" spellcheck="false" rows="${Math.min(12, Math.max(2, (now || []).length + 1))}">${esc((now || []).join("\n"))}</textarea><div class="under" data-under="${esc(k)}"><span data-count>${count(s, now)}</span></div></div>`;
  if (s.type === "object") return `<div class="f">${label}<textarea id="${id}" data-f="${esc(k)}" spellcheck="false">${esc(JSON.stringify(now || {}, null, 1))}</textarea></div>`;
  if (s.enum) return `<div class="f">${label}<select id="${id}" data-f="${esc(k)}">${s.enum.map(o => `<option ${o === now ? "selected" : ""}>${esc(o)}</option>`).join("")}</select></div>`;
  const number = s.type === "integer" || s.type === "number";
  return `<div class="f">${label}<input id="${id}" data-f="${esc(k)}" type="${number ? "number" : "text"}" autocomplete="off" ${s.type === "number" ? 'step="any"' : ""} ${s.minimum !== undefined ? `min="${s.minimum}"` : ""} ${s.maximum !== undefined ? `max="${s.maximum}"` : ""} value="${esc(now ?? "")}"></div>`;
}
export const lines = text => text.split("\n").map(x => x.trim()).filter(Boolean);
export const count = (s, rows) => `One per line. ${(rows || []).length ? many(rows.length, s.unit || "line") : "None yet"}`;

// The values of such a form. What is empty is left out, so its default counts.
export function read(props, root) {
  const got = {};
  for (const [k, s] of Object.entries(props)) {
    const el = $(`[data-f="${k}"]`, root);
    if (!el) continue;
    if (s.type === "boolean") got[k] = el.checked;
    else if (el.tagName === "FIELDSET") got[k] = $$("input:checked", el).map(x => x.value);
    else if (s.type === "array") got[k] = lines(el.value);
    else if (s.type === "object") { try { got[k] = JSON.parse(el.value || "{}") } catch { throw new Error(`${s.title || k}: this is not valid JSON`) } }
    else if (s.type === "integer" || s.type === "number") {
      if (el.validity.badInput) throw new Error(`${s.title || k}: write a number`);
      if (el.value.trim() !== "") got[k] = Number(el.value);
    } else got[k] = el.value.trim();
  }
  return got;
}

// ---- a row of cards that scrolls sideways, with a button on each side that has more ----
export function rail(box) {
  const row = $(".rail", box);
  const [back, on] = ["back", "on"].map(side => {
    const b = document.createElement("button");
    b.type = "button";
    b.className = `go ${side}`;
    b.textContent = side === "back" ? "‹" : "›";
    b.setAttribute("aria-label", side === "back" ? "Scroll back" : "Scroll on");
    b.onclick = () => row.scrollBy({left: (side === "back" ? -1 : 1) * row.clientWidth * .8, behavior: "smooth"});
    box.append(b);
    return b;
  });
  const edges = () => { back.hidden = row.scrollLeft < 8; on.hidden = row.scrollLeft + row.clientWidth > row.scrollWidth - 8 };
  row.onscroll = edges;
  new ResizeObserver(edges).observe(row);
  edges();
  const now = $("[aria-pressed=true],[aria-current]", row);
  if (now) row.scrollLeft = Math.max(0, now.offsetLeft - 40);
}

// ---- a list with tiles, a search, "Show more", rows that open, and rows to pick ----
export class List {
  // cfg: url, one (singular), tiles(counts) -> [[verdict, words, number]], cols, cells(row), detail(row) -> html, id(row), name(row), params(), picks: [[act, words]], act(name, keys, button), tools: html
  constructor(root, cfg) {
    Object.assign(this, {root, cfg, verdict: "", q: "", most: 12, rows: [], total: 0, counts: {}, open: new Set(), picked: new Set(), inside: new Map(), turn: 0});
    root.innerHTML = `<div class="tiles" data-tiles></div>
      <div class="bar"><div class="grow search"><label for="${cfg.name_id}-q">Search</label><input type="search" id="${cfg.name_id}-q" data-q></div>${cfg.tools || ""}</div>
      <div class="list" data-list><p class="empty">Loading</p></div><div class="bulk" data-bulk role="group" aria-label="Picked rows" hidden></div><div class="acts" style="margin-top:10px" data-foot></div>`;
    root.onclick = e => this.click(e);
    let wait;
    $("[data-q]", root).oninput = e => { clearTimeout(wait); wait = setTimeout(() => { this.q = e.target.value.trim(); this.again() }, 250) };
  }
  again() { this.most = 12; this.picked.clear(); return this.load() }
  async load() {
    const turn = ++this.turn;
    let d;
    try { d = await api(`${this.cfg.url}?${query({project: S.pid, verdict: this.verdict, q: this.q, limit: this.most, ...(this.cfg.params ? this.cfg.params() : {})})}`) }
    catch (e) { if (turn === this.turn) put($("[data-list]", this.root), `<p class="empty">${esc(e.message)}</p>`); return }
    if (turn !== this.turn || !this.root.isConnected) return;       // a newer question was asked meanwhile
    Object.assign(this, {rows: d.rows, total: d.total, counts: d.counts, last: d});
    for (const k of this.open) if (this.rows.some(r => this.cfg.id(r) === k)) await this.fill(k);
    if (turn === this.turn) this.paint();
  }
  async fill(k) {
    const row = this.rows.find(r => this.cfg.id(r) === k);
    try { this.inside.set(k, await this.cfg.detail(row)) } catch (e) { this.inside.set(k, `<p class="say bad">${esc(e.message)}</p>`) }
  }
  paint() {
    const {cfg, root} = this, held = document.activeElement, at = root.contains(held) && held.dataset.act && [held.dataset.act, held.closest("tr.line")?.dataset.k, held.dataset.v];
    const folds = $$("tr.more details[open]", root).map(x => `${x.closest("tr").dataset.k}|${$("summary", x).textContent}`);
    put($("[data-tiles]", root), cfg.tiles(this.counts).map(([v, words, k]) => `<button type="button" class="tile ${v}" data-act="tile" data-v="${v}" aria-pressed="${this.verdict === v}"><b>${num(k)}</b><span>${esc(words)}</span></button>`).join(""));
    const wide = cfg.cols.length + (cfg.picks ? 1 : 0);
    const fresh = put($("[data-list]", root), this.rows.length ? `<table><thead><tr>${cfg.picks ? `<th class="c"><input type="checkbox" data-act="all" aria-label="Pick all shown" ${this.rows.every(r => this.picked.has(cfg.id(r))) ? "checked" : ""}></th>` : ""}${cfg.cols.map(([w, c]) => `<th class="${c || ""}">${esc(w)}</th>`).join("")}</tr></thead><tbody>${this.rows.map(r => {
      const k = cfg.id(r), open = this.open.has(k);
      return `<tr class="line ${open ? "open" : ""}" data-k="${esc(k)}">${cfg.picks ? `<td class="c"><input type="checkbox" data-act="pick" aria-label="Pick ${esc(cfg.name(r))}" ${this.picked.has(k) ? "checked" : ""}></td>` : ""}${cfg.cells(r, open).map((h, i) => `<td class="${cfg.cols[i][1] || ""}">${h}</td>`).join("")}</tr>${open ? `<tr class="more" data-k="${esc(k)}"><td colspan="${wide}">${this.inside.get(k) || ""}</td></tr>` : ""}`;
    }).join("")}</tbody></table>` : `<p class="empty">${esc(cfg.none(this))}</p>`);
    const left = this.total - this.rows.length, step = Math.min(50, left);
    put($("[data-foot]", root), (left > 0 ? `<button type="button" class="btn quiet sm" data-act="more">Show ${num(step)} more</button><span class="sm muted">${num(this.rows.length)} of ${num(this.total)}</span>` : "") + (this.rows.length > 12 ? `<button type="button" class="btn quiet sm" data-act="fewer">Show fewer</button>` : ""));
    this.bulk();
    if (fresh) for (const x of $$("tr.more details", root)) x.open = folds.includes(`${x.closest("tr").dataset.k}|${$("summary", x).textContent}`);
    if (at && !root.contains(document.activeElement)) $$(`[data-act="${at[0]}"]`, root).find(b => b.closest("tr.line")?.dataset.k === at[1] && b.dataset.v === at[2])?.focus({preventScroll: true});
  }
  bulk() {
    const bar = $("[data-bulk]", this.root), k = this.picked.size;
    bar.hidden = !k;
    put(bar, k ? `<b>${num(k)} picked</b>${this.cfg.picks.map(([a, w]) => `<button type="button" class="btn quiet sm" data-act="bulk" data-v="${a}">${esc(w)}</button>`).join("")}<button type="button" class="btn quiet sm" data-act="none">Clear</button>` : "");
  }
  async click(e) {
    const b = e.target.closest("[data-act]");
    if (!b || !this.root.contains(b)) return;
    const act = b.dataset.act, k = b.closest("tr[data-k]")?.dataset.k;
    if (act === "tile") { this.verdict = this.verdict === b.dataset.v ? "" : b.dataset.v; return this.again() }
    if (act === "more") { this.most = this.rows.length + 50; return this.load() }
    if (act === "fewer") { this.most = 12; await this.load(); return this.root.scrollIntoView({block: "nearest"}) }
    if (act === "none") { this.picked.clear(); return this.paint() }
    if (act === "all") { for (const r of this.rows) this.picked[b.checked ? "add" : "delete"](this.cfg.id(r)); return this.paint() }
    if (act === "pick") { this.picked[b.checked ? "add" : "delete"](k); return this.bulk() }
    if (act === "open") {
      if (this.open.delete(k)) return this.paint();
      this.open.add(k);
      await this.fill(k);
      return this.paint();
    }
    if (act === "bulk") return work(b, async () => { await this.cfg.act(b.dataset.v, [...this.picked], b); this.picked.clear(); await this.load() });
    return this.cfg.act(act, k ? [k] : [], b);
  }
}
export const opener = (words, open) => `<button type="button" class="rowb" data-act="open" aria-expanded="${open}">${esc(words)}</button>`;
