// Integrations: the other apps this project gives its jobs to, and what comes back from them.
import {$, $$, S, api, day, esc, facts, field, many, num, pill, read, sure, toast, when, work} from "/static/kit.js";
import * as programs from "/static/programs.js";

let box = null, d = null, open = new Set(), logs = new Map(), answers = new Map(), heads = new Map(), shown = "";
const at = id => `/api/links/${encodeURIComponent(id)}`;
const button = (act, words, cls = "quiet") => `<button type="button" class="btn sm ${cls}" data-act="${act}">${esc(words)}</button>`;
const kindOf = x => d.offered.find(k => k.id === x.kind);
const lower = w => w[0].toLowerCase() + w.slice(1);

function status(x) {
  const last = x.last || {}, by = x.paused ? "" : x.auto === "off" ? "" : x.good_at ? ` It syncs by itself ${lower(d.auto[x.auto])}.` : " It syncs by itself once your first sync has worked.";
  if (x.busy) return [pill("going", "Syncing"), "A sync is going on."];
  if (x.paused) return [pill("warn", "Waits for you"), x.paused];
  if (!last.at) return [pill("none", "New"), "Not synced yet." + by];
  return [last.ok ? pill("ok", "Connected") : pill("bad", "Failed"), `${when(last.at)}: ${esc(last.message)}${esc(by)}${!last.ok && x.wait && x.good_at && x.auto !== "off" ? ` Next try ${when(x.wait)}.` : ""}`, true];
}
function head(x) {
  const [tag, words, html] = status(x);
  heads.set(x.id, tag + words);
  return `<div><h2>${esc(x.name)} ${tag}</h2><p class="sm muted" style="margin-top:3px">${html ? words : esc(words)}</p></div><div class="acts">${button("sync", "Sync now", "")}<button type="button" class="btn quiet sm" data-act="open" aria-expanded="${open.has(x.id)}" aria-label="${open.has(x.id) ? "Close" : "Open"} ${esc(x.name)}">${open.has(x.id) ? "Close" : "Open"}</button></div>`;
}

// ---- what a button brought back ----
const WHAT = {new: ["ok", "New"], changed: ["warn", "Changed"], closed: ["bad", "Closed"], dropped: ["none", "Taken back"]};
function answer(id) {
  const a = answers.get(id);
  if (!a) return "";
  const rows = a.rows || [], most = a.all ? rows.length : 8;
  return `<div class="say ${a.ok ? "ok" : "bad"}" role="status"><b>${esc(a.title)}</b> ${esc(a.message)}</div>${a.facts && a.facts.length ? `<div style="margin-top:8px">${facts(a.facts.map(([k, v]) => [k, esc(v)]))}</div>` : ""}
    ${rows.length ? `<div class="scroll" style="margin-top:8px"><table><tbody>${rows.slice(0, most).map(r => `<tr><td class="w">${pill(...(WHAT[r.what] || ["none", r.what]))}</td><td><b>${esc(r.title)}</b><div class="muted sm">${esc([r.company, r.place].filter(Boolean).join(", "))}${r.why ? `<br>${esc(r.why)}` : ""}</div></td></tr>`).join("")}</tbody></table></div>${rows.length > most ? button("all-rows", `Show all ${rows.length}`) : ""}` : ""}`;
}
function there(x) {
  const s = x.states, by = Object.entries(s.by).sort((a, b) => b[1] - a[1]);
  if (!s.open && !s.closed && !s.dropped) return "";
  return `<h3 style="margin-top:14px">At the other side</h3><p class="sm muted">${many(s.open, "open job")}, ${num(s.closed)} reported closed, ${num(s.dropped)} taken back.</p>
    ${by.length ? `<div class="acts" style="margin-top:8px">${by.map(([w, k]) => `<button type="button" class="btn quiet sm" data-act="state" data-v="${esc(w)}">${esc(w)} <b>${num(k)}</b></button>`).join("")}</div>` : ""}<div data-state></div>`;
}
function log(id) {
  const rows = logs.get(id);
  return rows && rows.length ? `<ol class="past" style="margin-top:6px">${rows.map(r => `<li>${pill(r.ok ? "ok" : "bad", r.ok ? "Good" : "Failed")}<span>${esc(r.message)} <span class="muted sm">${when(r.at)}${r.how === "auto" ? ", by itself" : ""}</span></span></li>`).join("")}</ol>` : `<p class="muted sm" style="margin-top:6px">No syncs yet.</p>`;
}

// ---- one connection, opened ----
function body(x) {
  const k = kindOf(x), id = x.id.replace(/\W/g, "-");
  return `<div class="two"><form data-form novalidate><h3>Settings</h3>
      ${Object.entries(k.settings.properties).map(([n, s]) => field(n, s, x.settings[n], `${id}-${n}`)).join("")}
      <div class="f"><label for="${id}-auto">Sync by itself</label><select id="${id}-auto" data-auto>${Object.entries(d.auto).sort((a, b) => order(a[0]) - order(b[0])).map(([v, w]) => `<option value="${v}" ${v === x.auto ? "selected" : ""}>${esc(w)}</option>`).join("")}</select></div>
      ${k.several ? `<div class="f"><label for="${id}-name">Name</label><input id="${id}-name" data-name autocomplete="off" maxlength="60" value="${esc(x.name)}"></div>` : ""}
      <div class="acts" style="margin-top:12px">${button("save", "Save", "")}</div>
      ${k.keys.map(y => `<div class="f" data-key="${esc(y.name)}"><label for="${id}-k-${esc(y.name)}">${esc(y.title)}</label><input id="${id}-k-${esc(y.name)}" type="password" autocomplete="new-password" spellcheck="false">
        <div class="under">${x.keys[y.name] ? pill("ok", "Saved") + " It stays on this PC and is never shown again." : "Not set."} ${button("key", "Save key")}${y.make ? button("make", "Make one") : ""}${x.keys[y.name] ? button("forget", "Forget") : ""}</div></div>`).join("")}
    </form>
    <div><h3>Try it</h3><div class="acts">${button("test", "Test the connection")}${button("preview", "Preview")}${k.take ? button("take", k.take) : ""}</div>
      <p class="sm muted" style="margin-top:6px">Test and Preview change nothing, here or there.</p>
      <div data-answer style="margin-top:10px">${answer(x.id)}</div><div data-there>${there(x)}</div>
      <details style="margin-top:12px" data-log><summary>Last syncs</summary><div data-logs>${log(x.id)}</div></details>
      <div class="acts" style="margin-top:12px"><button type="button" class="btn quiet sm red" data-act="drop">Disconnect</button></div></div></div>`;
}
const order = v => ({off: -2, run: -1}[v] ?? Number(v));

function draw_all() {
  const have = d.links.map(x => `<section class="link" data-id="${esc(x.id)}" aria-label="${esc(x.name)}"><header>${head(x)}</header>${open.has(x.id) ? `<div class="body">${body(x)}</div>` : ""}</section>`).join("");
  const free = d.offered.filter(k => k.several || !d.links.some(x => x.kind === k.id));
  const mine = $("[data-programs]", box) || Object.assign(document.createElement("div"), {id: "programs"});      // it draws itself, and keeps what is open in it
  mine.dataset.programs = "";
  box.innerHTML = `<div class="head"><div><h1>Integrations</h1><p>${esc(S.card.name)} gives its true jobs to these apps. What happens to them there comes back here.</p></div></div>${Object.entries(d.broken).map(([f, why]) => `<p class="say bad" style="margin-bottom:10px"><b>${esc(f)}</b> could not be loaded: ${esc(why)}</p>`).join("")}${have}
    ${free.length ? `<h2 style="margin:20px 0 0">${have ? "Connect more" : "Connect an app"}</h2>${free.map(k => `<section class="link" data-kind="${esc(k.id)}" aria-label="${esc(k.title)}"><header><div><h2>${esc(k.title)}</h2><p class="sm muted" style="margin-top:3px">${esc(k.about)}</p></div><div class="acts"><button type="button" class="btn sm quiet" data-act="connect" aria-label="Connect ${esc(k.title)}">Connect</button></div></header></section>`).join("")}` : ""}
`;
  box.append(mine);
}
const card = id => $$("section.link", box).find(s => s.dataset.id === id);
function redraw(x, keep) {    // one connection, after its own button: the others keep what is typed in them
  d.links = d.links.map(y => y.id === x.id ? x : y);
  const s = card(x.id);
  if (!s) return draw_all();
  const logOpen = $("[data-log]", s)?.open, boxes = () => $$("[data-form] input, [data-form] select, [data-form] textarea", s).filter(el => el.id && el.type !== "password" && !el.closest("[data-key]"));
  const were = new Map(keep ? boxes().map(el => [el.id, {value: el.value, checked: el.checked}]) : []);
  s.innerHTML = `<header>${head(x)}</header>${open.has(x.id) ? `<div class="body">${body(x)}</div>` : ""}`;
  if (logOpen) $("[data-log]", s).open = true;
  for (const el of boxes()) if (were.has(el.id)) Object.assign(el, were.get(el.id));
}
async function fresh(id, keep) {          // keep: what is typed in its form and not saved yet stays
  const got = await api(`/api/links?project=${S.pid}`);
  d = {...got};
  const x = d.links.find(y => y.id === id);
  if (open.has(id)) logs.set(id, await api(at(id) + "/log"));
  if (x) redraw(x, keep); else draw_all();
}

const typed = s => ({settings: read(kindOf(d.links.find(x => x.id === s.dataset.id)).settings.properties, $("[data-form]", s)), auto: $("[data-auto]", s).value, ...($("[data-name]", s) ? {name: $("[data-name]", s).value} : {})});
const changed = s => { if (!$("[data-form]", s)) return false; const x = d.links.find(y => y.id === s.dataset.id); try { const t = typed(s); return JSON.stringify({...x.settings, ...t.settings}) !== JSON.stringify(x.settings) || t.auto !== x.auto || (t.name ?? x.name) !== x.name } catch { return true } };

async function click(e) {
  const b = e.target.closest("[data-act]");
  if (!b) return;
  const s = b.closest("section.link"), id = s && s.dataset.id, act = b.dataset.act;
  if (act === "connect") return work(b, async () => { const x = await api("/api/links", {project: S.pid, kind: s.dataset.kind}); open.add(x.id); d = await api(`/api/links?project=${S.pid}`); draw_all(); card(x.id).scrollIntoView({block: "nearest"}); toast("Connected. Set it up, press Preview, then Sync now.") });
  if (act === "open") { open.has(id) ? open.delete(id) : open.add(id); return fresh(id).catch(x => toast(x.message, true)) }
  if (act === "all-rows") { answers.get(id).all = true; $("[data-answer]", s).innerHTML = answer(id); return }
  if (act === "state") return work(b, async () => { const got = await api(`${at(id)}/jobs?state=${encodeURIComponent(b.dataset.v)}`); $("[data-state]", s).innerHTML = `<div class="scroll" style="margin-top:8px"><table><tbody>${got.rows.slice(0, 40).map(r => `<tr><td><b>${esc(r.title)}</b><div class="muted sm">${esc(r.company)}</div></td><td class="w">${esc(r.state)}</td><td class="w">${esc(day(r.state_at))}</td><td class="w">${pill(r.verdict)}</td></tr>`).join("")}</tbody></table></div>${got.total > 40 ? `<p class="sm muted">The newest 40 of ${num(got.total)}.</p>` : ""}` });
  if (act === "make") { const raw = crypto.getRandomValues(new Uint8Array(24)), field = $(`[data-key="${b.closest("[data-key]").dataset.key}"] input`, s); field.type = "text"; field.value = btoa(String.fromCharCode(...raw)).replace(/[+/=]/g, "x"); field.select(); return toast("Copy it into the other app now, then press Save key. It is not shown again.") }
  if (act === "key" || act === "forget") return work(b, async () => {
    const at_ = b.closest("[data-key]"), value = act === "key" ? $("input", at_).value.trim() : "";
    if (act === "key" && !value) throw new Error("Type or paste the key first.");
    await api(at(id) + "/key", {name: at_.dataset.key, value});
    toast(value ? "The key is saved." : "The key is forgotten.");
    await fresh(id, true);
  });
  if (act === "drop") return work(b, async () => {
    const x = d.links.find(y => y.id === id);
    if (!await sure(`Disconnect ${x.name}?`, "What was sent stays in the other app. Its settings, its key and its log here are deleted.", "Disconnect", {red: true})) return;
    await api(at(id), undefined, "DELETE");
    open.delete(id); answers.delete(id);
    d = await api(`/api/links?project=${S.pid}`);
    draw_all();
    toast("Disconnected.");
  });
  if (["save", "test", "preview", "sync", "take"].includes(act)) return work(b, async () => {
    if (act === "save" || changed(s)) await api(at(id), typed(s));       // what he typed counts, also when he forgot to press Save
    if (act === "save") { toast("Saved."); return fresh(id) }
    answers.delete(id);
    const said = $("[data-answer]", s);
    if (said) said.innerHTML = `<p class="sm muted" role="status">${{test: "Asking the other side", preview: "Looking what a sync would do", sync: "Syncing", take: "Taking over"}[act]}</p>`;
    if (act === "sync") { const h = $("header", s); $(".pill", h).outerHTML = pill("going", "Syncing") }
    const got = await api(`${at(id)}/${act}`, {});
    answers.set(id, {...got, title: {test: "Test:", preview: "Preview:", sync: "Sync:", take: "Taken over:"}[act]});
    if (act === "sync" && !open.has(id)) toast(got.message, !got.ok);
    await fresh(id);
  });
}

export async function draw(root) {
  box = root;
  if (shown !== S.pid) { shown = S.pid; open = new Set(); answers = new Map(); logs = new Map() }
  d = await api(`/api/links?project=${S.pid}`);
  for (const id of open) logs.set(id, await api(at(id) + "/log").catch(() => []));
  draw_all();
  root.onclick = click;
  await programs.draw($("[data-programs]", root));
}

// The heads stay true by themselves; an open form is never touched while he may be typing in it.
export async function tick() {
  await programs.tick();
  const got = await api(`/api/links?project=${S.pid}`);
  if (got.links.map(x => x.id).join() !== d.links.map(x => x.id).join()) { d = got; return draw_all() }
  d = got;
  for (const x of d.links) { const h = card(x.id) && $("header", card(x.id)); if (h && heads.get(x.id) !== status(x).slice(0, 2).join("") && !$("[aria-busy]", card(x.id)) && !h.contains(document.activeElement)) h.innerHTML = head(x) }
}
