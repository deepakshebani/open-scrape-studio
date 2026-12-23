// Tools: every scraper by itself, for the project at the left. Pick one, fill in its form, run it, or give it a schedule.
import {$, $$, S, api, esc, field, many, num, rail, read, sure, toast, when, work} from "/static/kit.js";
import {runPanel} from "/static/run.js";

const LATER = ["min_interval", "max_requests", "cache_hours", "min_items"];
const mine = x => !(x.only || []).length || x.only.includes(S.pid);
const HOURS = {1: "Every hour", 3: "Every 3 hours", 6: "Every 6 hours", 12: "Every 12 hours", 24: "Once a day", 72: "Every 3 days", 168: "Once a week"};
let box = null, tools = [], cur = null, run = null, scheds = [];

function form() {
  const props = cur.input_schema.properties, need = cur.input_schema.required || [], all = Object.entries(props).filter(([, s]) => mine(s)).map(([k, s]) => [k, need.includes(k) ? {...s, title: `${s.title || k} (needed)`} : s]);
  const main = all.filter(([k]) => !LATER.includes(k)), more = all.filter(([k]) => LATER.includes(k));
  $("[data-form]", box).innerHTML = `<div class="panel"><h2>${esc(cur.title)}</h2><p class="sm muted">${esc(cur.description)}</p><form novalidate><div class="grid2">${main.map(([k, s]) => field(k, s, undefined, `t-${k}`)).join("")}</div>${more.length ? `<details style="margin-top:12px"><summary>Speed and limits</summary><div class="grid2">${more.map(([k, s]) => field(k, s, undefined, `t-${k}`)).join("")}</div></details>` : ""}</form>
    <div class="acts" style="margin-top:16px"><button type="button" class="btn" data-act="run">Run</button><label for="often" class="vh">Repeat</label><select id="often" style="width:auto"><option value="">Repeat it by itself</option>${Object.entries(HOURS).map(([h, w]) => `<option value="${h}">${w}</option>`).join("")}</select></div></div>`;
  $("#often").onchange = async e => {
    const h = Number(e.target.value);
    if (!h) return;
    try { await api("/api/schedules", {name: cur.title, actor: cur.name, input: read(props, box), every_minutes: h * 60, project: S.pid}); toast(`${cur.title} runs ${HOURS[h].toLowerCase()} while Scrape Studio is open.`); await schedules() } catch (x) { toast(x.message, true) }
    e.target.value = "";
  };
}
async function schedules() {
  scheds = (await api("/api/schedules")).filter(s => (s.project || S.all.main) === S.pid);
  const title = n => (tools.find(t => t.name === n) || {}).title || n;
  $("[data-scheds]", box).innerHTML = scheds.length ? `<details class="fold" ${scheds.length < 4 ? "open" : ""}><summary>Repeats by itself <span>${many(scheds.length, "tool")}</span></summary><div class="scroll"><table><tbody>${scheds.map(s => `<tr><td><b>${esc(s.name)}</b>${s.name === title(s.actor) ? "" : `<div class="muted sm">${esc(title(s.actor))}</div>`}</td><td class="w">${esc(HOURS[s.every_minutes / 60] || `Every ${num(s.every_minutes)} minutes`)}</td><td class="w hide muted">${s.last_at ? `last ${when(new Date(s.last_at * 1000).toISOString())}` : "not run yet"}</td><td class="w r"><button type="button" class="btn quiet sm" data-act="pause" data-v="${esc(s.id)}">${s.enabled ? "Pause" : "Go on"}</button> <button type="button" class="btn quiet sm red" data-act="unrepeat" data-v="${esc(s.id)}">Delete</button></td></tr>`).join("")}</tbody></table></div></details>` : "";
}
async function show() {
  const at = $("[data-run]", box);
  if (!run) { at.innerHTML = ""; return }
  const r = await api(`/api/runs/${encodeURIComponent(run)}`), folds = $$("details[open]>summary", at).map(x => x.textContent.split(" ")[0]), inside = await runPanel(run, {}, true);
  if (!at.isConnected) return;
  at.innerHTML = `<div class="panel" style="margin-top:10px"><h2>Its run <span class="pill ${{RUNNING: "going", SUCCEEDED: "ok", THIN: "warn", ABORTED: "none"}[r.status] || "bad"}">${{RUNNING: "Running", SUCCEEDED: "Done", THIN: "Too few rows", ABORTED: "Stopped", BLOCKED: "Refused by the site", FAILED: "Failed"}[r.status]}</span></h2><div style="margin-top:10px">${inside}</div><p class="sm" style="margin-top:10px"><a href="#/${esc(S.pid)}/checks/runs">All runs of this project</a></p></div>`;
  for (const x of $$("details", at)) if (folds.includes($("summary", x).textContent.split(" ")[0])) x.open = true;
  if (r.status !== "RUNNING") live = false;
}
let live = false;

export async function draw(root) {
  box = root;
  tools = (await api("/api/actors")).filter(t => !t.inside && mine(t));
  cur = tools.find(t => cur && t.name === cur.name) || tools[0];
  const broken = Object.entries(S.all.broken);
  root.innerHTML = `<div class="head"><div><h1>Tools</h1><p>Each scraper by itself. What it finds belongs to ${esc(S.card.name)}.</p></div></div>
    ${broken.map(([f, why]) => `<p class="say bad" style="margin-bottom:10px"><b>${esc(f)}</b> could not be loaded: ${esc(why)}</p>`).join("")}
    <div class="railbox" style="margin-bottom:12px"><div class="rail">${tools.map(t => `<button type="button" class="card" data-act="tool" data-v="${esc(t.name)}" aria-pressed="${t === cur}"><b>${esc(t.title)}</b><span class="cut">${esc(t.description)}</span></button>`).join("")}</div></div>
    <div data-form></div><div data-run></div><div data-scheds></div>
    <p class="sm muted" style="margin-top:14px">A tool of your own is a Python file in <code>${esc(S.all.home)}${S.all.home.includes("\\") ? "\\" : "/"}tools</code>.</p>`;
  rail($(".railbox", root));
  form();
  root.onclick = async e => {
    const b = e.target.closest("[data-act]");
    if (!b) return;
    const act = b.dataset.act;
    if (act === "tool") { cur = tools.find(t => t.name === b.dataset.v); $$("[data-act=tool]", box).forEach(x => x.setAttribute("aria-pressed", x === b)); run = null; form(); return show() }
    if (act === "run") return work(b, async () => { const r = await api("/api/runs", {actor: cur.name, input: read(cur.input_schema.properties, box), project: S.pid}); run = r.id; live = true; await show(); $("[data-run]", box).scrollIntoView({block: "nearest"}); follow() });
    if (act === "stop") return work(b, async () => { const d = await api(`/api/runs/${encodeURIComponent(run)}/abort`, {}); toast(d.aborted ? "It stops after this page." : "It is not running here any more.", !d.aborted) });
    if (act === "pause") return work(b, async () => { await api(`/api/schedules/${b.dataset.v}/toggle`, {}); await schedules() });
    if (act === "unrepeat") return work(b, async () => { if (await sure("Delete this repeat?", "The tool then runs only when you press Run. What it found stays.", "Delete", {red: true})) { await api(`/api/schedules/${b.dataset.v}`, undefined, "DELETE"); await schedules() } });
  };
  run = null;
  await schedules();
}
async function follow() { const mine = run; while (live && run === mine && box.isConnected) { await new Promise(t => setTimeout(t, 1500)); try { await show() } catch { return } } }
export async function tick() { if (!box.querySelector("[data-scheds]").contains(document.activeElement)) await schedules() }
