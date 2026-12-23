// Programs: your own apps, scripts and AI agents that use this project through the door (/v1 and /mcp).
import {$, $$, S, api, esc, many, num, pill, sure, toast, when, work} from "/static/kit.js";

let box = null, d = null, shown = "", open = "", may = "scrape", tab = {agent: "claude", program: "python"};
const keys = new Map();               // a key that was just made: only this page has it, and only until it is left
const NAMES = {claude: "Claude Code", codex: "Codex", other: "Other AI apps", python: "Python", js: "JavaScript", web: "Any language", far: "AI agent"};
const button = (act, words, cls = "quiet") => `<button type="button" class="btn sm ${cls}" data-p="${act}">${esc(words)}</button>`;
const choose = (id, now) => `<select id="${id}" data-may>${Object.entries(d.may).map(([k, w]) => `<option value="${k}" ${k === now ? "selected" : ""}>${esc(w)}</option>`).join("")}</select>`;

// ---- the text to copy ----
// The two dashes stand in quotes because PowerShell keeps bare ones from a command that is a script.
const windows = /win/i.test(navigator.userAgentData?.platform || navigator.platform);
const quoted = x => /^[\w./:=-]+$/.test(x) ? x : `"${x}"`;
const named = () => "scrape-studio" + (S.pid === S.all.main ? "" : `-${S.pid}`);
function text(kind, key) {
  const at = d.shared || location.origin, own = [d.start.command, ...d.start.args, ...(may === "scrape" ? [] : ["--may", may])], file = `${at}/v1/clients`;
  return {
    claude: [`claude mcp add ${named()} "--" ${own.map(quoted).join(" ")}`, "Run it once in a terminal. Then ask Claude, for example: is this job still open?"],
    codex: [`codex mcp add ${named()} "--" ${own.map(quoted).join(" ")}`, "Run it once in a terminal."],
    other: [JSON.stringify({mcpServers: {[named()]: {command: own[0], args: own.slice(1)}}}, null, 2), "For the MCP settings of Claude Desktop, Cursor and other apps. Start the app again after that."],
    python: [`from scrape_studio import Studio\n\nstudio = Studio("${key}", "${at}")\nprint(studio.check_job("https://...")["verdict"])\nfor job in studio.every_job():\n    print(job["title"], job["company"], job["url"])`, `Save <a href="${esc(file)}/scrape_studio.py" download>scrape_studio.py</a> beside your script: one file, nothing to install. In code you share, write Studio() and put the key into SCRAPE_STUDIO_KEY.`],
    js: [`import {Studio} from "./scrape-studio.mjs";\n\nconst studio = new Studio("${key}", "${at}");\nconsole.log((await studio.checkJob("https://...")).verdict);\nfor await (const job of studio.everyJob())\n  console.log(job.title, job.company, job.url);`, `Save <a href="${esc(file)}/scrape-studio.mjs" download>scrape-studio.mjs</a> beside your code (Node 18 or newer). In code you share, write new Studio() and put the key into SCRAPE_STUDIO_KEY. Never in a web page: its visitors could read the key.`],
    web: [windows ? `Invoke-RestMethod ${at}/v1/check -Method Post -ContentType "application/json" -Headers @{Authorization = "Bearer ${key}"} -Body '{"url": "https://..."}'`
      : `curl ${at}/v1/check -H "Authorization: Bearer ${key}" -H "Content-Type: application/json" -d '{"url": "https://..."}'`, `Every request and its answer: <a href="${esc(at)}/v1/openapi.json" target="_blank" rel="noopener">OpenAPI description</a>.`],
    far: [`claude mcp add --transport http ${named()} ${at}/mcp --header "Authorization: Bearer ${key}"`, "For an AI agent that connects to an address. Scrape Studio must be open."],
  }[kind];
}
function how(group, kinds, key) {
  const now = tab[group], [words, under] = text(now, key || "YOUR-KEY");
  return `<div class="tabs" role="group" aria-label="Where you use it">${kinds.map(k => `<button type="button" data-p="tab" data-v="${k}" aria-pressed="${k === now}">${NAMES[k]}</button>`).join("")}</div>
    <pre tabindex="0" data-text>${esc(words)}</pre><div class="acts" style="margin-top:8px">${button("copy", "Copy", "")}<span class="sm muted">${under}</span></div>`;
}

// ---- the parts ----
const part = (id, name, tag, about, act, body) => `<section class="link" data-program="${esc(id)}" aria-label="${esc(name)}"><header><div><h2>${esc(name)} ${tag}</h2><p class="sm muted" style="margin-top:3px">${about}</p></div><div class="acts">${act}</div></header>${open === id ? `<div class="body">${body()}</div>` : ""}</section>`;
const shut = (id, words, name) => `<button type="button" class="btn quiet sm" data-p="open" aria-expanded="${open === id}" aria-label="${open === id ? "Close" : words} ${esc(name)}">${open === id ? "Close" : words}</button>`;
const seen = p => `${p.used_at ? `Last request ${when(p.used_at)}, ${many(p.calls, "request")} so far.` : "It has not asked anything yet."} Its key ends in ${esc(p.hint)}.`;

function agent() {
  return `<div class="two"><div><div class="f"><label for="p-agent-may">What it may do</label>${choose("p-agent-may", may)}</div>
      <p class="sm muted" style="margin-top:10px">The AI app starts it by itself, so it needs no key and also works while this page is closed. It sees this project only, and never rows about people.</p></div>
    <div style="margin-top:12px">${how("agent", ["claude", "codex", "other"])}</div></div>`;
}
function make() {
  return `<form data-new novalidate><div class="grid2"><div class="f"><label for="p-name">Name</label><input id="p-name" name="name" maxlength="60" autocomplete="off"></div>
      <div class="f"><label for="p-may">What it may do</label>${choose("p-may", "scrape")}</div></div><div class="acts" style="margin-top:12px"><button class="btn sm">Make its key</button></div></form>`;
}
function one(p) {
  const key = keys.get(p.id);
  return `${key ? `<div class="say ok" style="margin-top:12px" role="status"><b>Its key. Copy it now: it is not shown again.</b><div class="acts" style="margin-top:8px"><code data-key style="overflow-wrap:anywhere">${esc(key)}</code>${button("copy-key", "Copy the key")}</div></div>` : ""}
    <div class="two"><div><div class="f"><label for="p-${esc(p.id)}">What it may do</label>${choose(`p-${esc(p.id)}`, p.may)}</div>
      <p class="sm muted" style="margin-top:10px">It sees this project only, and never rows about people. What it hands in is shown under Checks with its name.</p>
      <div class="acts" style="margin-top:12px">${button("key", "Make another key")}<button type="button" class="btn quiet sm red" data-p="drop">Disconnect</button></div></div>
    <div style="margin-top:12px">${how("program", ["python", "js", "web", "far"], key)}</div></div>`;
}

function draw_all() {
  box.innerHTML = `<h2 style="margin:20px 0 0">Your own programs</h2>
    ${part("agent", "AI agent on this PC", "", "Claude, Codex and other AI apps can use this project as their own tools: check a job, search, scrape, read results.", shut("agent", "Show how", "AI agent on this PC"), agent)}
    ${d.programs.map(p => part(p.id, p.name, pill("none", d.may[p.may]), `<span data-seen>${seen(p)}</span>`, shut(p.id, "Open", p.name), () => one(p))).join("")}
    ${part("new", "App, website or script", "", "It asks through a web address, with a key of its own: is this job still open, which jobs are there, scrape this now.", shut("new", "Connect", "an app, website or script"), make)}`;
}
const card = id => $$("section.link", box).find(s => s.dataset.program === id);

async function copy(el, what) {
  try { await navigator.clipboard.writeText(el.textContent) } catch {
    getSelection().selectAllChildren(el);
    if (!document.execCommand("copy")) throw new Error("The browser did not allow it. The text is selected: press Ctrl+C.");
  }
  toast(`${what} is copied.`);
}
async function click(e) {
  const b = e.target.closest("[data-p]");
  if (!b) return;
  const id = b.closest("section.link").dataset.program, act = b.dataset.p, p = d.programs.find(x => x.id === id);
  if (act === "open") { open = open === id ? "" : id; draw_all(); $(open === "new" ? "#p-name" : "[data-p=open]", card(id)).focus({preventScroll: true}); return }
  if (act === "tab") { tab[id === "agent" ? "agent" : "program"] = b.dataset.v; draw_all(); return $(`[data-v="${b.dataset.v}"]`, card(id)).focus({preventScroll: true}) }
  if (act === "copy") return work(b, () => copy($("[data-text]", card(id)), "The text"));
  if (act === "copy-key") return work(b, () => copy($("[data-key]", card(id)), "The key"));
  if (act === "key") return work(b, async () => {
    if (!await sure(`Another key for ${p.name}?`, "The key it uses now stops working at once.", "Make another key")) return;
    const got = await api(`/api/programs/${id}/key`, {});
    keys.set(id, got.key);
    await load();
  });
  if (act === "drop") return work(b, async () => {
    if (!await sure(`Disconnect ${p.name}?`, "Its key stops working at once, and the jobs only it asked for are not looked at any more.", "Disconnect", {red: true})) return;
    await api(`/api/programs/${id}`, undefined, "DELETE");
    keys.delete(id);
    open = "";
    await load();
    toast(`${p.name} is disconnected.`);
  });
}
async function change(e) {
  const el = e.target.closest("[data-may]"), id = el && el.closest("section.link").dataset.program;
  if (!el || id === "new") return;
  if (id === "agent") { may = el.value; draw_all(); return $("#p-agent-may", box).focus({preventScroll: true}) }
  try { await api(`/api/programs/${id}`, {may: el.value}); toast("Saved.") } catch (x) { toast(x.message, true) }
  await load();
}
async function send(e) {
  e.preventDefault();
  const f = e.target;
  return work($("button.btn", f), async () => {
    const got = await api("/api/programs", {project: S.pid, name: f.name.value, may: $("select", f).value});
    keys.set(got.id, got.key);
    open = got.id;
    await load();
    card(got.id).scrollIntoView({block: "nearest"});
  });
}

async function load() { d = await api(`/api/programs?project=${S.pid}`); draw_all() }

export async function draw(root) {
  box = root;
  if (shown !== S.pid) { shown = S.pid; open = ""; keys.clear() }
  root.onclick = click;
  root.onchange = change;
  root.onsubmit = send;
  await load();
}
// Only the line that says when it last asked is kept true by itself: an open part may be in use.
export async function tick() {
  const got = await api(`/api/programs?project=${S.pid}`);
  if (got.programs.map(p => p.id).join() !== d.programs.map(p => p.id).join() && open !== "new") { d = got; return draw_all() }
  d = {...got, programs: d.programs.map(p => got.programs.find(x => x.id === p.id) || p)};
  for (const p of d.programs) { const at = card(p.id) && $("[data-seen]", card(p.id)), words = seen(p); if (at && at.innerHTML !== words) at.innerHTML = words }
}
