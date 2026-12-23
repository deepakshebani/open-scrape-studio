// One run: what it did, its first rows, its log and its downloads. Used by Checks and by Tools.
import {api, esc, facts, full, num, when} from "/static/kit.js";

const cell = v => { const t = String((typeof v === "object" && v !== null ? JSON.stringify(v) : v) ?? ""); return t.length > 200 ? t.slice(0, 200) + "…" : t };
export function table(rows, most = 9) {
  const cols = [...new Set(rows.flatMap(r => Object.keys(r)))].filter(c => rows.some(r => cell(r[c]))).slice(0, most);
  return `<div class="scroll"><table><thead><tr>${cols.map(c => `<th>${esc(c.replace(/_/g, " "))}</th>`).join("")}</tr></thead><tbody>${rows.map(r => `<tr>${cols.map(c => `<td>${esc(cell(r[c]))}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
}

export async function runPanel(id, judged = {}, tools = false) {
  const at = `/api/runs/${encodeURIComponent(id)}`;
  let r;
  try { r = await api(at) } catch { return `<p class="muted">The files of this run are gone.</p>` }
  const [rows, log] = await Promise.all([api(`${at}/items?limit=10`), api(`${at}/log`)]), going = r.status === "RUNNING";
  const tiers = ((r.progress || {}).tiers || []).filter(t => t.pages || t.items);
  const input = Object.entries(r.input || {}).filter(([, v]) => v !== "" && v !== false && !(Array.isArray(v) && !v.length)).slice(0, 8);
  const act = (a, w) => `<button type="button" class="btn quiet sm" data-act="${a}">${w}</button>`;
  return `<div class="two"><div>${facts([["Said", esc(r.message)], ["Verdict", judged.reason && esc(judged.reason)], ["Next try", judged.next_check && when(judged.next_check)], ["Started", esc(full(r.started))], ["Finished", esc(full(r.finished))], ["Pages read", num(r.requests)], ["Rows", num(r.items)]])}
    <div class="acts" style="margin-top:12px">${going ? act("stop", "Stop") : tools ? "" : act("again", "Run it again") + (judged.verdict ? act("true", "It is true") + act("false", "It is false") : "")}${r.items ? `<a class="btn quiet sm" href="${at}/export?format=csv" download>Download CSV</a><a class="btn quiet sm" href="${at}/export?format=json" download>Download JSON</a>` : ""}</div></div>
    <div><h3>With</h3>${facts(input.map(([k, v]) => [k.replace(/_/g, " "), esc(cell(v))])) || ""}</div></div>
    ${tiers.length ? `<details><summary>Ways it tried</summary>${table(tiers.map(t => ({way: t.tool, pages: t.pages, rows: t.items, refused: t.blocked, note: t.usable ? t.role : t.why})))}</details>` : ""}
    ${rows.length ? `<details ${tools ? "open" : ""}><summary>${r.items > rows.length ? `The first ${rows.length} of ${num(r.items)} rows` : "Its rows"}</summary>${table(rows)}</details>` : ""}
    <details><summary>Log</summary><pre>${esc(log)}</pre></details>`;
}
