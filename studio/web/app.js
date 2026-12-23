// The frame: which project, which page, and the switch that lets the studio scrape again by itself.
import {$, S, api, esc, num, put, toast, work} from "/static/kit.js";
import * as checks from "/static/checks.js";
import * as links from "/static/links.js";
import * as projects from "/static/projects.js";
import * as tools from "/static/tools.js";

const PAGES = {checks: ["Checks", checks], integrations: ["Integrations", links], projects: ["Projects", projects], tools: ["Tools", tools]};
let page = "", now = "", drawn = 0;

function side() {
  const c = S.card, paused = c.links.filter(x => x.paused).length, pick = $("#pick");
  const options = S.all.projects.map(p => `<option value="${esc(p.id)}" ${p.id === S.pid ? "selected" : ""}>${esc(p.name)}</option>`).join("");
  if (pick.innerHTML !== options && document.activeElement !== pick) pick.innerHTML = options;
  pick.value = S.pid;
  $("#home").href = `#/${S.pid}/checks`;
  const note = {checks: c.counts.again ? `<span class="n" title="Jobs to be scraped again">${num(c.counts.again)}</span>` : "", integrations: paused ? `<span class="n bad" title="Connections that wait for you">${paused}</span>` : "", projects: c.wrong ? `<span class="n bad" title="Lines that cannot be read">${c.wrong}</span>` : ""};
  put($("#nav"), Object.entries(PAGES).map(([k, [w]]) => `<a href="#/${esc(S.pid)}/${k}" ${k === page ? 'aria-current="page"' : ""}>${w}${note[k] || ""}</a>`).join("") + S.all.pages.map(p => `<a href="${esc(p.at)}?project=${esc(S.pid)}">${esc(p.title)}</a>`).join(""));
  const a = S.all.autopilot, at = a.now && S.all.projects.find(p => p.id === a.now.project);
  const fresh = put($("#pilot"), `<button type="button" class="switch" role="switch" aria-checked="${a.on}" id="auto"><i></i><span>Scrape again by itself</span></button><span>${a.on ? (a.now ? `Now: ${esc(at ? at.name : a.now.project)}` : "What is due, once an hour") : "Off: nothing is looked at again by itself"}</span>`);
  if (fresh) $("#auto").onclick = e => work(e.currentTarget, async () => { S.all.autopilot = await api("/api/autopilot", {on: !S.all.autopilot.on}); side(); $("#auto").focus() });
}

async function route() {
  const [, pid, want, sub] = location.hash.split("/"), mine = ++drawn;
  if (page === "projects" && now && location.hash !== now && !(await projects.leave())) { history.replaceState(null, "", now); return }
  let saved = "";
  try { saved = localStorage.getItem("studio.project") || "" } catch {}
  S.pid = pid ? decodeURIComponent(pid) : saved;
  await S.load();
  if (mine !== drawn) return;
  const moved = page !== want || !now.startsWith(`#/${S.pid}/`);
  page = PAGES[want] ? want : "checks";
  now = `#/${S.pid}/${page}${sub ? "/" + sub : ""}`;
  if (location.hash !== now) history.replaceState(null, "", now);
  try { localStorage.setItem("studio.project", S.pid) } catch {}
  document.title = `${PAGES[page][0]}, ${S.card.name}`;
  side();
  const root = document.createElement("div");
  $("#page").replaceChildren(root);
  if (moved) window.scrollTo(0, 0);
  await PAGES[page][1].draw(root, sub);
}

// Looks for news every few seconds while something is going, else twice a minute, and not at all in a tab nobody sees.
let down = false;
async function news() {
  const going = S.all && (S.all.projects.some(p => p.going) || S.all.autopilot.now);
  await new Promise(t => setTimeout(t, going ? 2500 : 12000));
  if (document.hidden || !S.all) return;
  const mine = drawn;
  try {
    await S.load();
    if (mine !== drawn) return;
    await PAGES[page][1].tick();
    if (down) { down = false; toast("Scrape Studio answers again.") }
  } catch (e) { if (!down) { down = true; toast(e.message, true) } }
}

S.seen = side;
$("#pick").onchange = e => { location.hash = `#/${e.target.value}/${page}` };
addEventListener("hashchange", () => route().catch(e => toast(e.message, true)));
route().catch(e => { $("#page").innerHTML = `<p class="say bad">${esc(e.message)}</p>` }).then(async () => { for (;;) await news() });
