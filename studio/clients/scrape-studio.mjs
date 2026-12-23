// Scrape Studio from JavaScript (Node 18 or newer). One file, nothing to install: copy it into your project.
//
//   import {Studio} from "./scrape-studio.mjs";
//
//   const studio = new Studio();                                  // the key from SCRAPE_STUDIO_KEY, the address from SCRAPE_STUDIO_URL
//   (await studio.checkJob("https://...")).verdict;               // "true": still open, "false": closed, "again": no answer yet
//   for await (const job of studio.everyJob())                    // every open job of your project, page after page
//     console.log(job.title, job.company, job.url);
//
//   const run = await studio.runTool("rss-feed", {feeds: ["https://..."]}, {wait: 0});
//   for await (const row of studio.everyRow(await studio.finish(run))) { }     // a longer scrape: start it, wait for its end, read all its rows
//
// Each method is one request of the web API, with its fields as an object: GET /v1/openapi.json describes them all.
// When the studio says no, a StudioError has its sentence and the HTTP status.
// Use it on your server, never in a web page: whoever opens the page could read the key. Keep the key in the environment.

export class StudioError extends Error {
  // status: the HTTP status of the answer (0 when the studio could not be reached). retryAfter: seconds to wait, when it said so.
  constructor(message, status = 0, retryAfter = null) { super(message); this.name = "StudioError"; this.status = status; this.retryAfter = retryAfter }
}

const env = name => (typeof process === "undefined" ? "" : process.env[name]) || "";
const part = text => encodeURIComponent(String(text));

export class Studio {
  #key;
  constructor(key = env("SCRAPE_STUDIO_KEY"), url = env("SCRAPE_STUDIO_URL") || "http://127.0.0.1:8830", timeout = 30) {
    if (!key) throw new StudioError("no key: make one on the Integrations page and put it in SCRAPE_STUDIO_KEY");
    this.#key = key;
    this.url = url.replace(/\/+$/, "");
    this.timeout = timeout;
  }

  async #ask(method, path, fields = {}) {
    fields = Object.fromEntries(Object.entries(fields).filter(([, v]) => v !== undefined && v !== null));
    const get = method === "GET", words = new URLSearchParams(Object.entries(fields).map(([k, v]) => [k, v === true ? "1" : v === false ? "0" : String(v)])).toString();
    const seconds = this.timeout + Number(fields.wait ?? (get ? 0 : 45));
    let r, text;
    try {
      r = await fetch(this.url + path + (get && words ? "?" + words : ""), {
        method, body: get ? undefined : JSON.stringify(fields), redirect: "error", signal: AbortSignal.timeout(seconds * 1000),        // the key goes to the studio and nowhere else
        headers: {Authorization: `Bearer ${this.#key}`, "Content-Type": "application/json", Accept: "application/json"},
      });
      text = await r.text();
    } catch (e) { throw new StudioError(`Scrape Studio does not answer at ${this.url}: ${e.cause?.message || e.message}`) }
    let got = null;
    try { got = JSON.parse(text) } catch { if (r.ok) throw new StudioError("the answer is not from Scrape Studio: check the address") }
    if (!r.ok) throw new StudioError(got?.error || `HTTP ${r.status}`, r.status, Number(r.headers.get("Retry-After")) || null);
    return got;
  }

  // ---- the project ----
  aboutProject() { return this.#ask("GET", "/v1/project") }                                                       // what it looks for, its jobs in numbers, its last scrape
  changeProject({settings, add, remove} = {}) { return this.#ask("POST", "/v1/project", {settings, add, remove}) }  // changeProject({add: {employers: ["stripe.com"]}})
  scrapeProject(which = "due", fields = {}) { return this.#ask("POST", "/v1/project/scrape", {which, ...fields}) }  // "all", "due" or "failed". It takes minutes: use finish()

  // ---- jobs ----
  listJobs(fields = {}) { return this.#ask("GET", "/v1/jobs", fields) }                                           // verdict, q, since, handed_in, texts, limit, offset
  everyJob(fields = {}) { return pages(offset => this.listJobs({limit: 500, ...fields, offset}), "jobs", fields.offset) }
  getJob(id) { return this.#ask("GET", `/v1/jobs/${part(id)}`) }                                                  // with its text, the proof and every look at it
  checkJob(url, fields = {}) { return this.#ask("POST", "/v1/check", {url, ...fields}) }                          // is it still open? title, company, place, ref, watch, max_age, wait
  trackJobs(jobs, watch = true) { return this.#ask("POST", "/v1/jobs", {jobs, watch}) }                           // up to 500: {url, ref, title, ...}. Looked at now and every few days
  untrackJobs({ids, refs, all} = {}) { return this.#ask("POST", "/v1/jobs/drop", {ids, refs, all}) }
  checkJobsAgain(ids) { return this.#ask("POST", "/v1/jobs/again", {ids}) }
  reportStates(states) { return this.#ask("POST", "/v1/states", {states}) }                                       // [{id or ref, state: "applied", at, note}]

  // ---- searching and scraping ----
  searchJobs(words, fields = {}) { return this.#ask("POST", "/v1/search", {words, ...fields}) }                   // place, days, sites, wait, limit
  companyJobs(employer, fields = {}) { return this.#ask("POST", "/v1/employer", {employer, ...fields}) }          // "stripe.com"
  listTools() { return this.#ask("GET", "/v1/tools") }
  runTool(tool, input = {}, fields = {}) { return this.#ask("POST", "/v1/runs", {tool, input, ...fields}) }       // wait, limit, offset, texts
  listRuns(fields = {}) { return this.#ask("GET", "/v1/runs", fields) }
  getRun(id, fields = {}) { return this.#ask("GET", `/v1/runs/${part(id)}`, fields) }
  stopRun(id) { return this.#ask("POST", `/v1/runs/${part(id)}/stop`) }
  listResults() { return this.#ask("GET", "/v1/results") }

  // ---- more than one request ----
  async finish(run, most = 3600) {                 // wait until a run has ended, at most this many seconds. run: its id, or the answer that started it
    const id = typeof run === "string" ? run : run.run, end = Date.now() + most * 1000;
    for (;;) {
      const left = (end - Date.now()) / 1000, got = await this.getRun(id, {wait: Math.max(0, Math.min(50, Math.floor(left)))});
      if (got.status !== "running" || left <= 0) return got;
    }
  }
  everyRow(run, fields = {}) {                     // the rows of a run one by one, with their texts in full
    const id = typeof run === "string" ? run : run.run;
    return pages(offset => this.getRun(id, {limit: 500, texts: true, ...fields, offset}), "rows", fields.offset);
  }
}

async function* pages(page, name, at = 0) {
  while (at != null) { const got = await page(at); yield* got[name]; at = got.next_offset }
}

// Did this webhook post come from your studio? body: the raw bytes or text, signature: its X-Studio-Signature header.
export async function signed(body, signature, secret) {
  const {createHmac, timingSafeEqual} = await import("node:crypto");
  const right = Buffer.from("sha256=" + createHmac("sha256", secret).update(body).digest("hex")), got = Buffer.from(String(signature || ""));
  return right.length === got.length && timingSafeEqual(right, got);
}
