// Projects: what each one looks for, which jobs it keeps, how it checks them, and how gently it reads.
import {$, $$, S, api, count, esc, field, lines, many, num, rail, read, sure, toast, work} from "/static/kit.js";
import {table} from "/static/run.js";

let box = null, p = null, tried = null, unsaved = false;
const HOW = {
  employers: "Stripe | stripe.com reads the employer's own site and finds its job board. Stripe | greenhouse:stripe reads that board directly. An address of a careers page or of a job board works too. When a page is not read right, add the CSS selector of one job at the end: Acme | https://acme.com/jobs | .job",
  pages: "Name | address of the page. For a page that lists jobs of several employers. A CSS selector of one job may follow: Name | https://… | .vacancy",
  feeds: "Name | address of the RSS or Atom feed.",
  searches: "One search per line, in plain words. The job sites below are asked, in the place below. For one in another place: data analyst | Cork, Ireland.",
};

function cards() {
  return `<div class="railbox"><div class="rail">${S.all.projects.map(c => `<button type="button" class="card" data-act="go" data-v="${esc(c.id)}" ${c.id === S.pid ? 'aria-current="true"' : ""}><b>${esc(c.name)}</b><span class="sm muted">${num(c.counts.true)} true, ${num(c.counts.false)} false, ${num(c.counts.again)} to scrape again</span><br><span class="sm muted">${many(c.sources, "source")}${c.links.length ? `, ${many(c.links.length, "connection")}` : ""}</span></button>`).join("")}<button type="button" class="card" data-act="new"><b>New project</b><span class="sm muted">Start empty, or with the settings of another one. Its jobs, results and connections are kept apart.</span></button></div></div>`;
}
function gist(name) {             // what a closed section holds, in a few words
  const s = p.settings, some = (k, one, more) => s[k].length ? many(s[k].length, one, more) : "", first = (rows, k = 3) => rows.slice(0, k).join(", ") + (rows.length > k ? ` and ${rows.length - k} more` : "");
  const text = {
    "Where to look": () => [some("employers", "employer"), ...Object.entries(S.all.form).filter(([k, x]) => x.gist && s[k]).map(([, x]) => x.gist), some("pages", "page"), some("feeds", "feed"), some("searches", "search", "searches")].filter(Boolean).join(", ") || "nothing yet",
    "Which jobs to keep": () => [s.places.length ? `in ${first(s.places)}` : "anywhere", s.titles.length ? `titles with ${first(s.titles)}` : "any title", s.max_age_days ? `not older than ${s.max_age_days} days` : ""].filter(Boolean).join("; "),
    "Checking": () => `a true job again after ${s.recheck_days} days; false after ${many(s.misses, "look")} without it`,
    "Speed and limits": () => `${s.sources_per_run} sources in one run, ${s.parallel} sites at a time, ${s.seconds} s between two pages of one site`,
  }[name];
  return text ? text() : "";
}
function wrongs(k) {
  return p.wrong.filter(w => w.field === k).slice(0, 8).map(w => `<p class="wrong">Line ${w.line} is skipped: ${esc(w.why)} (${esc(w.text)})</p>`).join("");
}
function extra(k, s) {
  if (HOW[k]) return `<button type="button" class="btn quiet sm" data-act="try" data-v="${k}">Try the line I am on</button><details><summary>How to write a line</summary><p class="sm">${esc(HOW[k])}</p></details>`;
  if (s.offer === "places") return S.all.places.map(w => `<button type="button" class="btn quiet sm" data-act="place" data-v="${esc(w)}" data-to="${k}">${esc(w)}</button>`).join("");
  return "";
}
function form() {
  const all = Object.entries(S.all.form);
  $("[data-form]", box).innerHTML = S.all.sections.map((name, i) => {
    const mine = all.filter(([, s]) => s.section === name), long = mine.filter(([, s]) => s.type === "array" && !s.items.enum), short = mine.filter(x => !long.includes(x));
    const one = ([k, s]) => `<div data-one="${k}" class="${k === "employers" ? "whole" : ""}">${field(k, s, p.settings[k], `p-${k}`)}${wrongs(k)}<div data-tried="${k}"></div></div>`;
    return `<details class="fold" data-section="${esc(name)}" ${i === 0 || wrongs_in(mine) ? "open" : ""}><summary>${esc(name)} <span>${esc(gist(name))}</span></summary><div><div class="grid2">${long.map(one).join("")}</div><div class="grid2">${short.map(one).join("")}</div></div></details>`;
  }).join("") + `<details class="fold"><summary>Name and description <span>${esc(p.name)}</span></summary><div><div class="f"><label for="p-name">Name</label><input id="p-name" data-name maxlength="60" autocomplete="off" value="${esc(p.name)}"></div><div class="f"><label for="p-about">Description</label><input id="p-about" data-about maxlength="300" autocomplete="off" value="${esc(p.about)}"></div>
    <div class="acts" style="margin-top:14px">${p.built_in ? (p.changed ? `<button type="button" class="btn quiet sm" data-act="reset">Back to how it came</button>` : "") : `<button type="button" class="btn quiet sm red" data-act="delete">Delete this project</button>`}</div></div></details>`;
  for (const [k, s] of all) { const under = $(`[data-under="${k}"]`, box); if (under) under.insertAdjacentHTML("beforeend", extra(k, s)) }
  bar(false);
}
const wrongs_in = mine => mine.some(([k]) => p.wrong.some(w => w.field === k));
function bar(on) {
  unsaved = on;
  $("[data-bar]", box).innerHTML = on ? `<div class="savebar"><span>Not saved yet</span><button type="button" class="btn quiet" data-act="undo">Undo</button><button type="button" class="btn" data-act="save">Save</button></div>` : "";
}
function head() {
  $("[data-head]", box).innerHTML = `<div class="head"><div><h1>${esc(p.name)}</h1><p>${esc(p.about)}</p></div><div class="acts"><label for="every">Scrape all sources</label><select id="every" style="width:auto">${Object.entries(S.all.every).map(([h, w]) => `<option value="${h}" ${Number(h) === S.card.every ? "selected" : ""}>${esc(w)}</option>`).join("")}</select></div></div>`;
  $("#every").onchange = e => api(`/api/projects/${S.pid}/every`, {hours: Number(e.target.value)}).then(async d => { await S.load(); toast(d.hours ? `All sources are scraped ${S.all.every[d.hours].toLowerCase()} while Scrape Studio is open.` : "All sources are scraped only when you press Scrape now.") }).catch(x => { toast(x.message, true); head() });
}

async function try_line(k, b) {
  const el = $(`[data-f="${k}"]`, box), to = $(`[data-tried="${k}"]`, box), rows = el.value.split("\n"), n = el.value.slice(0, el.selectionStart).split("\n").length - 1;
  const line = (rows[n] || "").trim() || lines(el.value).at(-1);
  if (!line) throw new Error("Write a line first.");
  to.innerHTML = `<p class="say" style="margin-top:8px">Trying: ${esc(line)}</p>`;
  const run = await api("/api/runs", {actor: "try-source", input: {line, kind: k}, project: S.pid});
  let r = run;
  while (r.status === "RUNNING") { await new Promise(t => setTimeout(t, 700)); r = await api(`/api/runs/${encodeURIComponent(run.id)}`); if (!to.isConnected) return }
  const got = await api(`/api/runs/${encodeURIComponent(run.id)}/items?limit=300`), good = r.status === "SUCCEEDED" && got.length;
  tried = {k, got};
  to.innerHTML = `<p class="say ${good ? "ok" : "bad"}" style="margin-top:8px"><b>${esc(line)}</b><br>${esc(r.message.replace(/^\w+Error: /, "") || "Nothing found.")}</p>${good ? show(got, 6) : ""}`;
}
const show = (rows, most) => `${table(rows.slice(0, most).map(({title, company, place, posted, fits}) => ({title, company, place, posted: (posted || "").slice(0, 10), "wanted here": fits})))}${rows.length > most ? `<button type="button" class="btn quiet sm" data-act="all-tried" style="margin-top:6px">Show all ${rows.length}</button>` : ""}`;

async function click(e) {
  const b = e.target.closest("[data-act]");
  if (!b) return;
  const act = b.dataset.act, v = b.dataset.v;
  if (act === "go") { if (v !== S.pid && await leave()) location.hash = `#/${v}/projects`; return }
  if (act === "all-tried") { b.parentElement.querySelector(".scroll").remove(); b.outerHTML = show(tried.got, 1000); return }
  if (act === "place") { const el = $(`[data-f="${b.dataset.to}"]`, box); if (!lines(el.value).includes(v)) { el.value = [...lines(el.value), v].join("\n"); el.dispatchEvent(new Event("input", {bubbles: true})) } return }
  if (act === "try") return work(b, () => try_line(v, b));
  if (act === "undo") return form();
  if (act === "new") return work(b, async () => {
    const got = await sure("New project", "", "Make it", {inside: `<div class="f"><label for="n-name">Name</label><input id="n-name" name="name" maxlength="60" required autocomplete="off"></div><div class="f"><label for="n-about">Description</label><input id="n-about" name="about" maxlength="300" autocomplete="off"></div><div class="f"><label for="n-like">Start with</label><select id="n-like" name="like"><option value="">Empty settings</option>${S.all.projects.map(x => `<option value="${esc(x.id)}">The settings of ${esc(x.name)}</option>`).join("")}</select></div>`});
    if (!got) return;
    const made = await api("/api/projects", got);
    unsaved = false;
    toast(`${made.name} is there. Add its sources.`);
    location.hash = `#/${made.id}/projects`;
  });
  if (act === "save") return work(b, async () => {
    p = {...p, ...await api(`/api/projects/${S.pid}`, {name: $("[data-name]", box).value, about: $("[data-about]", box).value, settings: read(S.all.form, $("[data-form]", box))})};
    await S.load();
    const open = $$("details[data-section][open]", box).map(x => x.dataset.section);
    form(); head(); rails();
    for (const x of $$("details[data-section]", box)) x.open = open.includes(x.dataset.section) || x.open;
    toast(p.wrong.length ? `Saved. ${many(p.wrong.length, "line")} cannot be read: see the red text.` : "Saved.", p.wrong.length > 0);
  });
  if (act === "reset") return work(b, async () => { if (await sure("Back to how it came?", "Your changes to this project's settings go. Its jobs stay.", "Reset", {red: true})) { p = {...p, ...await api(`/api/projects/${S.pid}/reset`, {})}; await S.load(); form(); head(); rails(); toast("It is as it came.") } });
  if (act === "delete") return work(b, async () => {
    if (!await sure(`Delete ${p.name}?`, "Its jobs, sources, notes, schedules and connections are deleted. This cannot be undone. The files of its runs stay on this PC.", "Delete", {red: true})) return;
    await api(`/api/projects/${S.pid}`, undefined, "DELETE");
    unsaved = false;
    toast(`${p.name} is deleted.`);
    location.hash = `#/${S.all.main}/projects`;
  });
}
const rails = () => { const r = $("[data-rail]", box); r.innerHTML = cards(); rail($(".railbox", r)) };
export const leave = async () => !unsaved || !box || !box.isConnected || !$("[data-bar] .savebar", box) || !!await sure("Leave without saving?", "What you changed on this page is not saved.", "Leave", {red: true});

export async function draw(root) {
  box = root;
  p = await api(`/api/projects/${S.pid}`);
  root.innerHTML = `<div data-rail style="margin-bottom:18px"></div><div data-head></div><div data-form></div><div data-bar></div>`;
  rails(); head(); form();
  root.onclick = click;
  root.oninput = e => {
    if (!e.target.closest("[data-form]")) return;
    const k = e.target.dataset.f, note = k && $(`[data-under="${k}"] [data-count]`, box);
    if (note) note.textContent = count(S.all.form[k], lines(e.target.value));
    if (!unsaved) bar(true);
  };
}
export async function tick() { if (!$("[data-rail]", box).contains(document.activeElement)) { const at = $(".rail", box).scrollLeft; rails(); $(".rail", box).scrollLeft = at } }
