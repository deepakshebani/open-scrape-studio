// Checks: every job, every source and every run of the project, each with its verdict: true, false, or to be scraped again.
import {$, S, List, ago, api, away, day, esc, facts, full, many, num, opener, pill, put, query, toast, when, work} from "/static/kit.js";
import {runPanel} from "/static/run.js";

let list = null, sub = "jobs", box = null, only = "", sort = "changed", source = null, shown = "";
const SUBS = {jobs: "Jobs", sources: "Sources", runs: "Runs"};
const one = h => `<li>${pill(h.verdict)}<span>${esc(h.reason)}${h.proof && h.proof.url ? " " + away(h.proof.url, "See the proof") : ""} <span class="muted sm">${when(h.last_at || h.at)}${h.by === "you" ? ", by you" : h.times > 1 ? `, ${num(h.times)} looks in a row since ${when(h.at)}` : ""}</span></span></li>`;
const past = (rows, looks) => `<h3>Every look <span class="muted">${num(looks)}</span></h3><ol class="past">${rows.slice(0, 8).map(one).join("")}</ol>${rows.length > 8 ? `<details><summary>Older looks</summary><ol class="past">${rows.slice(8).map(one).join("")}</ol></details>` : ""}`;
const button = (act, words, more = "") => `<button type="button" class="btn quiet sm" data-act="${act}" ${more}>${esc(words)}</button>`;
const next = r => r.needs_you ? "None: it is left to you" : !r.next_check ? "" : new Date(r.next_check) <= Date.now() ? "Due now" : when(r.next_check);
const who = by => by === "auto" ? "by itself" : by === "schedule" ? "by its schedule" : by ? `by ${by.slice(by.indexOf(" ") + 1)}` : "by you";       // a program's runs carry its id and its name
const started = (d, what) => toast(d.run ? `${what} now.` : d.message);

// ---- jobs ----
const ONLY = {"": "Jobs this project wants", you: "Left to me", queue: "Waiting for another look", dupes: "Double adverts", unwanted: "Dropped after a filter change", all: "Everything"};
const SORT = {changed: "Newest change first", posted: "Newest advert first", next: "Next look first", company: "By employer"};
const job = {
  name_id: "jobs", url: "/api/jobs", id: r => r.key, name: r => r.title,
  params: () => ({only, sort, source: source ? source.key : ""}),
  tiles: c => [["true", "True: still open", c.true], ["false", "False: closed or gone", c.false], ["again", "Scrape again", c.again]],
  cols: [["Job"], ["Verdict", "w"], ["Why", "hide"], ["Found on", "w hide"], ["Checked", "w hide"]],
  cells: (r, open) => [`${opener(r.title, open)}<div class="muted sm">${esc([r.company, r.place].filter(Boolean).join(", "))}</div>`, pill(r.verdict) + (r.needs_you ? `<div class="sm muted">left to you</div>` : ""), esc(r.reason), esc(r.found_on), when(r.checked_at)],
  none: l => l.q || l.verdict || only || source ? "No job fits." : "No jobs yet. Press Scrape now to start.",
  picks: [["again", "Scrape again"], ["true", "Mark true"], ["false", "Mark false"]],
  get tools() {
    const pick = (id, words, all, now) => `<label class="vh" for="${id}">${words}</label><select id="${id}" style="width:auto">${Object.entries(all).map(([k, w]) => `<option value="${k}" ${k === now ? "selected" : ""}>${esc(w)}</option>`).join("")}</select>`;
    return `${pick("only", "Which jobs", ONLY, only)}${pick("sort", "Order", SORT, sort)}<span data-also></span>`;
  },
  async detail(r) {
    const j = await api(`/api/jobs/${encodeURIComponent(r.key)}?${query({project: S.pid})}`);
    return `<div class="two"><div>${facts([["Why", esc(j.reason) + (j.proof.url ? " " + away(j.proof.url, "See the proof") : "")], ["Next look", next(j) || "None"], ["Employer", esc(j.company)], ["Place", esc(j.place) || "Not stated"], ["Way of work", esc(j.mode)], ["Kind of job", esc(j.type)], ["Pay", esc(j.pay)],
      ["Posted", day(j.posted)], ["Open until", day(j.until)], ["First seen", when(j.first_seen)], ["From", esc(j.source_name || j.found_on)], ["Asked for by", esc(j.asked_by.join(", "))], ["Not wanted", esc(j.why_not)],
      j.dupe && ["Same job as", away(j.dupe.url, `${j.dupe.title} on ${j.dupe.found_on}`) || esc(j.dupe.title)],
      ...j.there.map(t => [t.link, `${{open: "Sent", closed: "Sent, then reported closed", dropped: "Taken back"}[t.told] || "Sent"} ${when(t.sent_at)}${t.state ? `, there it is <b>${esc(t.state)}</b>${t.state_at ? " since " + esc(day(t.state_at)) : ""}` : ""}${t.note && t.told === "open" ? `. ${esc(t.note)}` : ""}`])])}
      <div class="acts" style="margin-top:12px">${away(j.url, "Open the job").replace("<a ", '<a class="btn sm" ')}${button("again", "Scrape again")}${button("true", "It is true")}${button("false", "It is false")}</div></div>
      <div>${past(j.history, j.looks)}</div></div>${j.text ? `<details><summary>The advert</summary><div class="advert">${esc(j.text)}</div></details>` : ""}`;
  },
  async act(act, keys, b) {
    if (act === "again-all") return work(b, async () => { const d = await api("/api/jobs/again", {project: S.pid, all: {verdict: list.verdict, q: list.q, only, source: source ? source.key : ""}}); started(d, `Scraping ${many(d.asked, "job")} again`); await after() });
    if (act === "all-sources") { source = null; return draw(box, "jobs") }
    const send = async () => {
      if (act === "again") { const d = await api("/api/jobs/again", {project: S.pid, keys}); started(d, `Scraping ${many(d.asked, "job")} again`) }
      else { const d = await api("/api/jobs/mark", {project: S.pid, keys, verdict: act}); toast(`${many(d.marked, "job")} marked ${act}. That stays until you ask for another look.`) }
      await after();
    };
    return b.dataset.act === "bulk" ? send() : work(b, send);
  },
};

// ---- sources ----
const src = {
  name_id: "sources", url: "/api/sources", id: r => r.key, name: r => r.name,
  tiles: c => [["true", "True: scraped in full", c.true], ["false", "False: wrong address", c.false], ["again", "Scrape again", c.again]],
  cols: [["Source"], ["Verdict", "w"], ["What it said", "hide"], ["Jobs kept", "w r"], ["Scraped", "w hide"]],
  cells: (r, open) => [`${opener(r.name || r.url, open)}<div class="muted sm">${esc([r.kind_name, r.method].filter(Boolean).join(", "))}</div>`, r.checked_at ? pill(r.verdict) : pill("none", "Not scraped yet"), esc(r.reason), `${num(r.kept)} <span class="muted">of ${num(r.jobs)}</span>`, when(r.checked_at)],
  none: l => l.q || l.verdict ? "No source fits." : "No sources scraped yet. Add them under Projects, then press Scrape now.",
  picks: [["again", "Scrape again"]],
  tools: button("failed", "Scrape again what failed"),
  async detail(r) {
    const j = await api(`/api/sources/${encodeURIComponent(r.key)}?${query({project: S.pid})}`), left = Object.entries(j.left_out || {}).sort((a, b) => b[1] - a[1]);
    return `<div class="two"><div>${facts([["Address", away(j.url, j.url)], ["Your line", `<code>${esc(j.line)}</code>`], ["Scraped as", esc(j.method)], ["Left out", left.map(([w, k]) => `${num(k)} ${esc(w.toLowerCase())}`).join(", ")], ["Most jobs ever", num(j.most)], ["Next look", next(j) || "With the next full scrape"]])}
      <div class="acts" style="margin-top:12px">${button("again", "Scrape again")}${button("jobs", "Show its jobs")}</div></div><div>${past(j.history, j.looks)}</div></div>`;
  },
  async act(act, keys, b) {
    if (act === "failed") return work(b, async () => { started(await api("/api/sources/again", {project: S.pid, failed: true}), "Scraping what failed"); await after() });
    if (act === "jobs") { const r = list.rows.find(x => x.key === keys[0]); source = {key: r.key, name: r.name}; location.hash = `#/${S.pid}/checks/jobs`; return }
    const send = async () => { const d = await api("/api/sources/again", {project: S.pid, keys}); started(d, `Scraping ${many(d.asked, "source")}`); await after() };
    return b.dataset.act === "bulk" ? send() : work(b, send);
  },
};

// ---- runs ----
const run = {
  name_id: "runs", url: "/api/judged", id: r => r.id, name: r => r.title,
  tiles: c => [["true", "True: good runs", c.true], ["false", "False: wrong settings", c.false], ["again", "Scrape again", c.again]],
  cols: [["Run"], ["Verdict", "w"], ["What it said", "hide"], ["Rows", "w r"], ["When", "w hide"]],
  cells: (r, open) => [`${opener(r.title, open)}<div class="muted sm">${esc(who(r.by))}</div>`, r.status === "RUNNING" ? pill("going", "Running") : r.verdict ? pill(r.verdict) + (r.needs_you ? `<div class="sm muted">left to you</div>` : "") : pill("none", "No verdict"), esc(r.reason || r.message), num(r.items), when(r.started)],
  none: l => l.verdict || l.q ? "No run fits." : "No runs yet.",
  detail: r => runPanel(r.id, r),
  async act(act, keys, b) {
    const id = encodeURIComponent(keys[0]);
    if (act === "again") return work(b, async () => { await api(`/api/runs/${id}/again`, {}); toast("Running it again now."); await after() });
    if (act === "stop") return work(b, async () => { const d = await api(`/api/runs/${id}/abort`, {}); toast(d.aborted ? "It stops after this page." : "Another program runs it: stop it there.", !d.aborted); await after() });
    return work(b, async () => { await api(`/api/runs/${id}/mark`, {verdict: act}); toast(`Marked ${act}.`); await after() });
  },
};

// ---- the page ----
const state = c => {
  const last = c.last, hours = S.all.every[c.every || 0], next = c.counts.next;
  if (!c.sources && !c.counts.last) return "No sources yet. Add employers, pages, feeds or searches under Projects.";
  if (!last && !c.counts.last) return `${many(c.sources, "source")}, never scraped. Press Scrape now to start.`;
  return `${last ? `Last scraped ${ago(last.finished || last.started)}` : `Last look ${ago(c.counts.last)}`}. ${c.every ? `All sources are scraped ${hours.toLowerCase()}.` : "All sources are scraped only when you press Scrape now."}${next && S.all.autopilot.on ? ` Next look at a job ${ago(next) === "just now" || new Date(next) < Date.now() ? "within the hour" : ago(next)}.` : ""}`;
};
function top() {
  const c = S.card, g = c.going, left = Object.entries(c.counts.left_out).sort((a, b) => b[1] - a[1]);
  const at = $("[data-top]", box), held = at.contains(document.activeElement);
  // While something runs its progress stands where the state stood, and Stop where Scrape now stood: nothing below it moves.
  const fresh = put(at, `<div class="head"><div><h1>${esc(c.name)}</h1>${g ? `<div class="going"><span class="pill going">${g.actor === "job-check" ? "Checking jobs" : "Scraping"}</span><span class="track" role="progressbar" aria-label="Progress" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${share(g)}"><i style="transform:scaleX(${share(g) / 100})"></i></span><span class="sm muted">${esc(g.progress ? `${num(g.progress.done)} of ${num(g.progress.total)} ${g.progress.label || ""}` : "Starting")}</span></div>` : `<p title="${esc(full(c.last && c.last.finished))}">${esc(state(c))}</p>`}</div>
    <div class="acts">${g ? `<button type="button" class="btn quiet" data-go="stop">Stop</button>` : `<button type="button" class="btn" data-go="read" ${c.sources ? "" : "disabled"}>Scrape now</button>`}</div></div>`);
  if (held && fresh) $("[data-go]", at).focus({preventScroll: true});
  put($("[data-left]", box), sub === "jobs" && left.length ? `<details class="fold"><summary>What the filters left out <span>${num(left.reduce((a, x) => a + x[1], 0))} adverts</span></summary><div>${facts(left.map(([w, k]) => [w, num(k)]))}<p class="sm muted" style="margin-top:8px">They are counted, not stored. What is kept is set under Projects, "Which jobs to keep".</p></div></details>` : "");
  const log = S.all.autopilot.log.filter(x => x.project === S.pid);
  put($("[data-log]", box), sub === "runs" && log.length ? `<details class="fold"><summary>What the studio did by itself <span>${num(log.length)} lately</span></summary><div><ol class="past">${log.map(x => `<li><span class="muted sm">${when(x.at)}</span><span>${esc({sources: "Sources that were due", jobs: "Jobs that were due", again: "A run that had failed"}[x.why] || x.actor)}: ${esc(x.message)}</span></li>`).join("")}</ol></div></details>` : "");
}
const share = g => g.progress && g.progress.total ? Math.min(100, Math.round(100 * g.progress.done / g.progress.total)) : 2;
const also = () => { const at = $("[data-also]", box); if (at) put(at, (source ? `${button("all-sources", `Only from ${source.name}: show all`)} ` : "") + (["again", "false"].includes(list.verdict) && list.total ? button("again-all", `Scrape ${list.total > 1000 ? "1,000 of them" : list.total === 1 ? "it" : `all ${num(list.total)}`} again`) : "")) };
async function after() { await S.load(); top(); await list.load(); also() }

export function draw(root, which) {
  sub = SUBS[which] ? which : "jobs";
  box = root;
  if (shown !== S.pid) { shown = S.pid; only = ""; sort = "changed"; source = null }
  root.innerHTML = `<div data-top></div><nav class="tabs" aria-label="Checks">${Object.entries(SUBS).map(([k, w]) => `<a href="#/${esc(S.pid)}/checks/${k}" ${k === sub ? 'aria-current="page"' : ""}>${w}</a>`).join("")}</nav><section data-body></section><div data-left></div><div data-log></div>`;
  const cfg = {jobs: job, sources: src, runs: run}[sub];
  list = new List($("[data-body]", root), cfg);
  const paint = list.paint.bind(list);
  list.paint = () => { paint(); also() };
  const pick = (id, f) => { const el = $("#" + id, root); if (el) el.onchange = () => { f(el.value); list.again() } };
  pick("only", v => { only = v });
  pick("sort", v => { sort = v });
  $("[data-top]", root).onclick = e => {
    const b = e.target.closest("[data-go]");
    if (!b) return;
    if (b.dataset.go === "read") return work(b, async () => { await api(`/api/projects/${S.pid}/read`, {which: "all"}); toast("Scraping all sources now."); await after() });
    return work(b, async () => { const d = await api(`/api/runs/${encodeURIComponent(S.card.going.id)}/abort`, {}); toast(d.aborted ? "It stops after this page." : "Another program runs it: stop it there.", !d.aborted) });
  };
  top();
  before = now();
  return list.load();
}

// Every few seconds: the head always, the list only when something may have changed and nobody is reading or typing in it.
let before = "";
const now = () => JSON.stringify([S.card.counts, S.card.going && S.card.going.id, S.card.last && S.card.last.id]);
export async function tick() {
  top();
  if (now() === before || list.picked.size) return;
  before = now();
  await list.load();
}
