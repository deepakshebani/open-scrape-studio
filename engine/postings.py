"""Reading a job from a web page, and saying honestly what the page proves.

  jsonld(html, url)        the page's own schema.org JobPosting data
  embedded(html, url)      job lists inside the page's app data: JSON scripts, window.__STATE__ = {...}, and the ways
                           Next.js, Nuxt, Astro and Inertia hide theirs
  job_list(html, url)      a list of jobs found by its shape: links that repeat in one place and read like job titles
  find_jobs(html, url)     the three above in order; the first that finds jobs wins
  page_says(html, asked, final, title)   what one job page proves: open, closed (with the words), expired, moved,
                           or one of the "cannot tell" answers. A page nobody could read is never called closed.

Jobs come back as dicts: id, title, url, place, posted, until, text, mode, type, pay, dept, company.
Nothing here uses the network, and nothing raises on a broken page: bad data is skipped.
"""
import datetime as dt
import html as H
import json
import re
from collections import defaultdict
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit

from bs4 import BeautifulSoup

TEXT_MAX = 12_000
ROLE = re.compile(r"(?i)\b(?:engineers?|developers?|managers?|analysts?|assistants?|associates?|executives?|specialists?|consultants?|designers?"
                  r"|architects?|directors?|leads?|leaders?|officers?|administrators?|co-?ordinators?|representatives?|advis[eo]rs?|accountants?"
                  r"|technicians?|scientists?|recruiters?|interns?|internship|graduates?|trainees?|apprentices?|apprenticeship|nurses?|chefs?|drivers?"
                  r"|operators?|operatives?|supervisors?|agents?|clerks?|planners?|buyers?|writers?|editors?|teachers?|tutors?|lecturers?|solicitors?"
                  r"|counsel|lawyers?|paralegals?|programmers?|testers?|head of|vp|president|chief|partners?|strategists?|researchers?|producers?"
                  r"|controllers?|auditors?|bookkeepers?|receptionists?|secretary|mechanics?|electricians?|fitters?|installers?|carers?|therapists?"
                  r"|pharmacists?|doctors?|physicians?|dentists?|psychologists?|scrum master|product owner|owner|sdr|bdr|sre|devops|cto|cfo|coo|ceo"
                  r"|host|hostess|waiter|waitress|barista|cleaner|housekeeper|steward|merchandiser|stylist|ambassador|evangelist|marketer|copywriter"
                  r"|underwriter|actuary|trader|broker|economist|statistician|surveyor|estimator|inspector|instructor|trainer|coach|curator|librarian"
                  r"|welders?|plumbers?|carpenters?|joiners?|labourers?|bakers?|butchers?|cooks?|porters?|guards?|pickers?|packers?|postdoc\w*|professors?|fellows?"
                  r"|physiotherapists?|radiographers?|midwi(?:fe|ves)|pilots?)\b")
NOT_TITLE = re.compile(r"(?i)^(?:careers?|jobs?|all jobs|view .{0,20}(?:jobs?|roles?|openings?|positions?|details?)|see .{0,20}(?:jobs|roles|positions|openings)"
                       r"|(?:open|current) (?:roles|positions|vacancies|jobs)|apply.{0,20}|learn more|read more|find out more|more( info)?|details|join us"
                       r"|life at .*|our .*|about.*|benefits|perks.*|internships?|graduates?|early careers|students?|search jobs|job alerts?|privacy.*|cookie.*"
                       r"|terms.*|back|next|previous|home|log ?in|sign ?in|sign ?up|contact.*|blog.*|news.*|press.*|how we .*|why .*|what we .*|meet .*"
                       r"|diversity.*|inclusion.*|accessib.*|faqs?|help.*|locations?|teams?|departments?|english|deutsch|français|español|\d+|show .*|load .*"
                       r"|talent (?:community|network|pool)|join our talent.*|general application|speculative application.*|share.*|save.*)$")
GO = re.compile(r"(?i)^(?:apply.*|view.*|see.*|learn more|read more|find out more|more( info| details)?|details|open|go|→|›|»|>)$")
JOB_URL = re.compile(r"(?i)/(?:jobs?|careers?|positions?|vacanc\w*|openings?|roles?|opportunit\w*|stellen\w*|offres?|vacatures?|empleos?|join-us|work-with-us|o|j|p)"
                     r"/(?:\d|[^/?#]{2,})|[?&](?:gh_jid|job_?id|jobid|jid|jk|vacancy|position)=[\w-]+")
LIST_PATH = re.compile(r"(?i)/(?:jobs?|careers?|search|job-search|search-jobs|vacancies|positions|openings|open-positions|roles|opportunities|join-us|work-with-us)/?$")
CLOSED = re.compile(r"(?i)" + "|".join((
    r"no longer accepting applications", r"no longer (?:open|available|active) (?:for|to) applications?",
    r"(?:job|role|position|vacancy|posting|requisition|opportunity|advert|ad) (?:(?:is|was|has|now|already|since|been|just|currently) ){0,4}(?:no longer (?:available|open|active|exists?|accepting|being advertised)|expired|closed|filled|removed|withdrawn|deactivated|taken down|unavailable)",
    r"(?:job|role|position|vacancy|posting) (?:you(?:'|’)?(?:re| are| were) looking for|you requested) (?:is no longer|could not be|cannot be|can(?:'|’)t be|was not|isn(?:'|’)t|does not|doesn(?:'|’)t|has)",
    r"applications? (?:for this (?:job|role|position|vacancy) )?(?:are|have|is|has) (?:now |been )?closed", r"we(?:'|’)?(?:re| are) no longer (?:accepting|hiring|recruiting|taking)",
    r"(?:job|vacancy|posting|position) (?:was )?not found", r"could ?n(?:o|'|’)t find (?:the|that|this) (?:job|role|position|vacancy|posting)",
    r"this (?:job|role|position|vacancy) (?:is|has) (?:now )?(?:not available|ended|finished)", r"hiring for this (?:job|role|position) (?:is|has) (?:now )?(?:closed|finished|ended)",
    r"sorry, (?:but )?(?:this|the) (?:job|role|position|vacancy|posting) (?:is|has|was)",
    # other languages, so a project outside Ireland is read as honestly
    r"stelle(?:nanzeige)? ist (?:leider )?(?:nicht mehr|bereits|schon)", r"nicht mehr (?:verfügbar|ausgeschrieben|aktiv|online)", r"position (?:ist|wurde) bereits besetzt",
    r"(?:offre|annonce|poste) (?:n(?:'|’)est plus|a expiré|a été pourvue?|est (?:clôturée?|expirée?|pourvue?))", r"n(?:'|’)est plus disponible",
    r"(?:oferta|vacante|puesto) (?:ya no está|ha (?:caducado|finalizado|expirado)|cerrad[ao])", r"ya no está disponible",
    r"vacature is (?:niet meer|gesloten|vervuld|verlopen)", r"niet meer beschikbaar", r"(?:vaga|oferta) (?:já não está|encerrada|expirou)", r"já não está disponível",
    r"(?:posizione|offerta|annuncio) (?:non è più|chius[ao]|scadut[ao])", r"non è più disponibile", r"(?:oferta|ogłoszenie) (?:wygasł[ao]|jest nieaktualn[ae])")))
NOT_THERE = re.compile(r"(?i)^\W*(?:error\W*)?404\b|page (?:was |is )?not found|page (?:cannot|can(?:'|’)t|could not|couldn(?:'|’)t) be found|(?:cannot|can(?:'|’)t|couldn(?:'|’)t|could not) find (?:that|this|the) page"
                       r"|page (?:does not|doesn(?:'|’)t|no longer) exists?|nothing (?:was )?found here|seite (?:wurde )?nicht gefunden|page (?:introuvable|non trouvée)|página no encontrada")
IFFY = re.compile(r"(?i)^\W*(?:if|when|once|should|unless|in case|in the event|where|wenn|falls|si|se|als|indien|jeśli)\b")
APPLY = re.compile(r"(?i)^\s*(?:apply(?: now| here| online| today| for this (?:job|role|position|vacancy)| to this (?:job|role|position)| with .{1,20})?|submit (?:your |an )?application"
                   r"|easy apply|quick apply|start (?:your )?application|i(?:'|’)?m interested|jetzt bewerben|bewerben|postuler|candidatar|inscribirme|solliciteer.{0,12}|candidati|aplikuj)\s*[→›»>]?\s*$")
SECTION = re.compile(r"(?i)\b(?:responsibilities|requirements|qualifications|what you(?:'|’)?ll (?:do|bring|need|be doing)|about the (?:role|job|position)|the role|who you are"
                     r"|your (?:mission|profile|role|tasks)|key (?:skills|duties|tasks)|job description|what we(?:'|’)?re looking for|essential (?:criteria|skills)|skills and experience|aufgaben|profil)\b")
STOP = {"and", "the", "for", "with", "of", "in", "at", "to", "a", "an", "mfd", "mwd", "fmd", "mfx", "hf", "all", "genders", "job", "role"}
UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
JUNK_PARAM = re.compile(r"(?i)^(?:utm_.*|gh_src|gh_jobboard|source|src|ref|refid|referrer|referer|lever-(?:source|origin|via).*|trk.*|trackingid|tracking|fbclid|gclid|gclsrc|msclkid|mc_.*|_ga|_gl"
                        r"|position|pagenum|eid|ebp|recommendedflavor|sid|session.*|campaign.*|medium|cmp|cid|icid|from|vjs|advn|adid|sjdu|acatk|pub|tk|xkcb|jobboard|language|lang|locale)$")


# ---- text ----
def soup(html):
    return BeautifulSoup(html or "", "lxml")


def squash(s):
    return " ".join(H.unescape(str(s or "")).split())


def plain(html, limit=TEXT_MAX):
    """The readable text of an HTML fragment (an advert), with line breaks where its paragraphs are."""
    t = str(html or "")
    if "&lt;" in t and "<" not in t.replace("&lt;", ""):
        t = H.unescape(t)       # Greenhouse sends its HTML escaped once more
    t = re.sub(r"(?is)<(script|style|noscript|template)\b.*?</\1\s*>|<!--.*?-->", " ", t)
    t = re.sub(r"(?i)<(?:br|/p|/div|/li|/h[1-6]|/tr)\b[^>]*>", "\n", t)
    t = H.unescape(re.sub(r"(?s)<[^>]+>", " ", t)).replace("\xa0", " ").replace("​", "")
    t = re.sub(r"[ \t\r\f\v]+", " ", t)
    return re.sub(r"\s*\n\s*", "\n", t).strip()[:limit]


def _hidden(el):
    if el.has_attr("hidden") or str(el.get("aria-hidden", "")).lower() == "true":
        return True
    if re.search(r"(?i)display\s*:\s*none|visibility\s*:\s*hidden", el.get("style") or ""):
        return True
    return bool({"hidden", "d-none", "hide", "is-hidden", "visually-hidden", "sr-only"} & {c.lower() for c in (el.get("class") or [])})


def visible(s):
    """The text a person sees: no scripts, no hidden parts (a page can carry "Job not found" for its error state)."""
    s = BeautifulSoup(str(s), "lxml")
    for el in s.find_all(["script", "style", "noscript", "template", "svg", "head"]):
        el.decompose()
    for el in [e for e in s.find_all(True) if not getattr(e, "decomposed", False) and e.attrs is not None and _hidden(e)]:
        if not el.decomposed:
            el.decompose()
    lines = (" ".join(x.split()) for x in s.get_text("\n").split("\n"))
    return "\n".join(x for x in lines if x)


def words_of(title):
    t = re.sub(r"(?i)\(?\b[mwfdhx](?:\s*[/|*]\s*[mwfdhx])+\b\)?", " ", str(title or ""))
    return {w for w in re.findall(r"[^\W_]+(?:[+#]+)?", t.lower()) if (len(w) > 1 or w in "cr") and w not in STOP}


def same_title(a, b, floor=0.6):
    """How alike two job titles are read as one job: most words of the shorter one are in the longer one."""
    x, y = words_of(a), words_of(b)
    if not x or not y:
        return False
    both = len(x & y)
    if min(len(x), len(y)) == 1:
        return x == y
    return both >= 2 and both / min(len(x), len(y)) >= 0.75 and both / len(x | y) >= floor - 0.2


def title_like(text):
    """Could this be a job title? 1 to 16 words, not a menu word."""
    t = squash(text)
    return 3 <= len(t) <= 140 and 1 <= len(t.split()) <= 16 and bool(re.search(r"[^\W\d_]{2}", t)) and "@" not in t and not NOT_TITLE.match(t)


def is_role(text):
    """Does it name a role ("Data Engineer")? "Engineering" and "Our offices" do not."""
    return bool(ROLE.search(str(text or "")))


# ---- addresses ----
def clean_url(url):
    """One job, one address: no tracking, no fragment, LinkedIn and Indeed links by their job number."""
    u = str(url or "").strip()
    try:
        p = urlsplit(u)
        host = (p.hostname or "").lower()
        port = f":{p.port}" if p.port and p.port not in (80, 443) else ""
    except ValueError:
        return u
    if p.scheme not in ("http", "https") or not host:
        return u
    if host.endswith("linkedin.com"):
        m = re.search(r"/jobs/view/(?:[^/?#]*?-)?(\d{6,})", p.path) or re.search(r"currentJobId=(\d{6,})", p.query)
        if m:
            return f"https://www.linkedin.com/jobs/view/{m[1]}"
    if re.search(r"(?:^|\.)indeed\.", host):
        m = re.search(r"[?&](?:jk|vjk)=([0-9a-f]{8,})", "?" + p.query)
        if m:
            return f"https://www.indeed.com/viewjob?jk={m[1]}"
    q = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=False) if not JUNK_PARAM.match(k)]
    frag = p.fragment if re.match(r"^!?/", p.fragment or "") else ""      # some apps route by "#/job/12"
    path = re.sub(r"/{2,}", "/", p.path).rstrip("/")
    return f"https://{host.removeprefix('www.')}{port}{path}" + (f"?{urlencode(sorted(q))}" if q else "") + (f"#{frag.rstrip('/')}" if frag else "")


def ids_in(url):
    """The parts of an address that name one job: long numbers, UUIDs, a last path part with a slug."""
    p = urlsplit(str(url or ""))
    s = p.path + "?" + p.query + "#" + p.fragment
    out = set(re.findall(r"(?<!\d)\d{4,}(?!\d)", s)) | {x.lower() for x in re.findall(rf"(?i){UUID}|\b[0-9a-f]{{10,}}\b|\b[A-Z0-9]{{9,12}}\b", s)}
    last = [x for x in p.path.split("/") if x][-1:]
    if last and "-" in last[0]:
        out.add(last[0].lower())
    return {x.lower() for x in out}


def moved_away(asked, final):
    """True when a job's address now leads to the site's home or its job list instead of that job."""
    a, b = clean_url(asked), clean_url(final or asked)
    if not final or a == b:
        return False
    want, got = ids_in(asked), str(final).lower()
    if want and any(i in got for i in want):
        return False
    pa, pb = urlsplit(a), urlsplit(b)
    if pb.path in ("", "/") or LIST_PATH.search(pb.path):
        return True
    return bool(want) and (pa.hostname != pb.hostname or len(pb.path) < len(pa.path) // 2)


# ---- dates ----
def day(value):
    """YYYY-MM-DD from the many ways a page writes a date, or ""."""
    v = squash(value)
    if not v:
        return ""
    if re.fullmatch(r"\d{12,13}", v):
        return dt.datetime.fromtimestamp(int(v) / 1000, dt.timezone.utc).date().isoformat()
    if re.fullmatch(r"\d{10}", v):
        return dt.datetime.fromtimestamp(int(v), dt.timezone.utc).date().isoformat()
    m = re.match(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", v)
    try:
        if m:
            return dt.date(int(m[1]), int(m[2]), int(m[3])).isoformat()
    except ValueError:
        return ""
    for f in ("%d %B %Y", "%d %b %Y", "%B %d, %Y", "%b %d, %Y", "%a, %d %b %Y"):
        for cut in (v, v[:16], re.sub(r"(\d)(?:st|nd|rd|th)\b", r"\1", v)):
            try:
                return dt.datetime.strptime(cut.strip(), f).date().isoformat()
            except ValueError:
                continue
    m = re.match(r"(\d{1,2})[/.](\d{1,2})[/.](\d{4})", v)      # 31/12/2026: day first, as Europe writes it
    if m and int(m[2]) <= 12:
        try:
            return dt.date(int(m[3]), int(m[2]), int(m[1])).isoformat()
        except ValueError:
            return ""
    return ""


# ---- schema.org JobPosting ----
def _first(v):
    return v[0] if isinstance(v, list) and v else (None if isinstance(v, list) else v)


def _name(v):
    v = _first(v)
    if isinstance(v, dict):
        v = v.get("name") or v.get("value") or v.get("@value") or v.get("legalName")
        return _name(v) if isinstance(v, (dict, list)) else squash(v)
    return squash(v)


def _place(v):
    """One jobLocation in any of its shapes: a Place, an address, a list of them, or plain text."""
    if isinstance(v, list):
        got = [x for x in (_place(i) for i in v) if x]
        return " / ".join(dict.fromkeys(got))
    if isinstance(v, dict):
        a = v.get("address", v)
        if isinstance(a, list):
            return _place(a)
        if isinstance(a, dict):
            bits = [_name(a.get(k)) for k in ("addressLocality", "addressRegion", "addressCountry")]
            got = ", ".join(dict.fromkeys(b for b in bits if b))
            return got or squash(a.get("streetAddress")) or squash(v.get("name"))
        return squash(a) or squash(v.get("name"))
    return squash(v) if isinstance(v, str) else ""


def _pay(v):
    v = _first(v)
    if not isinstance(v, dict):
        return squash(v) if isinstance(v, (str, int, float)) else ""
    cur, val = squash(v.get("currency")), v.get("value")
    val = _first(val)
    if isinstance(val, dict):
        lo, hi, one, unit = val.get("minValue"), val.get("maxValue"), val.get("value"), squash(val.get("unitText"))
        money = f"{lo} to {hi}" if lo and hi and lo != hi else str(lo or hi or one or "")
        return squash(f"{cur} {money} {('a ' + unit.lower()) if unit and money else ''}") if money else ""
    return squash(f"{cur} {val}") if val else ""


def _load(text):
    t = re.sub(r"^\s*(?:<!--|//<!\[CDATA\[|<!\[CDATA\[|/\*<!\[CDATA\[\*/)|(?:-->|//\]\]>|\]\]>|/\*\]\]>\*/)\s*$", "", (text or "").strip())
    for attempt in (t, re.sub(r",\s*([}\]])", r"\1", t), re.sub(r"[\x00-\x1f]+", " ", t)):
        try:
            return json.loads(attempt, strict=False)
        except (ValueError, RecursionError):
            continue
    return None


def _walk(node, depth=0):
    """Every dict inside a JSON value, outermost first."""
    if depth > 14:
        return
    if isinstance(node, dict):
        yield node
        for v in node.values():
            if isinstance(v, (dict, list)):
                yield from _walk(v, depth + 1)
    elif isinstance(node, list):
        for v in node[:3000]:
            if isinstance(v, (dict, list)):
                yield from _walk(v, depth + 1)


def _is_posting(d):
    t = d.get("@type")
    return any(str(x).rsplit("/", 1)[-1].lower() == "jobposting" for x in (t if isinstance(t, list) else [t]))


def jsonld(html, url):
    """Every JobPosting the page describes in its own data."""
    out, seen = [], set()
    if "jobposting" not in (html or "").lower():
        return out
    for tag in soup(html).find_all("script", type=re.compile(r"(?i)ld\+json")):
        for d in _walk(_load(tag.string or tag.get_text())):
            if not _is_posting(d):
                continue
            title = _name(d.get("title") or d.get("name"))
            if not title:
                continue
            link = d.get("url") or d.get("sameAs") or ""
            link = _first(link) if isinstance(link, list) else link
            try:
                link = urljoin(url, link) if isinstance(link, str) and link.strip() else url
            except ValueError:
                link = url
            place = _place(d.get("jobLocation"))
            far = d.get("jobLocationType")
            remote = "telecommute" in str(far).lower()
            if not place and remote:
                place = f"Remote {_place(d.get('applicantLocationRequirements'))}".strip()
            kind = d.get("employmentType")
            kind = ", ".join(squash(x) for x in kind) if isinstance(kind, list) else squash(kind)
            row = {"id": _name(d.get("identifier")), "title": title, "url": link, "place": place, "posted": day(d.get("datePosted")),
                   "until": day(d.get("validThrough")), "text": plain(d.get("description")), "mode": "remote" if remote else "",
                   "type": kind.replace("_", " ").lower(), "pay": _pay(d.get("baseSalary")), "company": _name(d.get("hiringOrganization"))}
            k = (title.lower(), place.lower(), link)
            if k not in seen:
                seen.add(k)
                out.append(row)
    return out


# ---- the page's app data ----
KEYS = {"title": ("title", "jobtitle", "job_title", "name", "text", "positiontitle", "displaytitle", "postingtitle", "jobopeningname", "role"),
        "url": ("absolute_url", "absoluteurl", "hostedurl", "joburl", "job_url", "canonicalurl", "url", "link", "href", "permalink", "external_link", "externallink", "external_url", "externalurl", "applyurl", "apply_url",
                "applylink", "apply_link", "path", "externalpath"),
        "id": ("id", "jobid", "job_id", "uuid", "requisitionid", "reqid", "posting_id", "postingid", "shortcode", "slug", "ref", "reference"),
        "place": ("all_locations", "alllocations", "location", "locations", "locationname", "location_name", "joblocation", "city", "office", "offices", "place", "primarylocation", "locationstext"),
        "posted": ("dateposted", "publishedat", "published_at", "postedat", "posted_at", "postingdate", "publisheddate", "published_date", "ashby_published_date", "first_published", "createdat", "created_at", "date"),
        "until": ("application_deadline", "applicationdeadline", "closingdate", "closing_date", "validthrough", "valid_through", "expirydate", "expiry_date"),
        "type": ("employmenttype", "employment_type", "jobtype", "job_type", "contracttype", "contract_type", "commitment"),
        "pay": ("compensation_tier_summary", "salary", "salaryrange", "salary_range", "compensation"),
        "text": ("descriptionplain", "description", "jobdescription", "job_description", "full_job_description", "content", "body"),
        "dept": ("department", "department_name", "departmentname", "team", "team_name", "category", "function")}
MARKS = ("location", "locations", "department", "team", "employmenttype", "employment_type", "jobid", "job_id", "requisitionid", "joblocation", "absolute_url",
         "hostedurl", "joburl", "workplacetype", "office", "offices", "commitment", "contracttype", "city", "dateposted", "postingdate", "location_name", "all_locations", "department_name")
WRAPS = ("attributes", "node", "job", "posting", "fields", "_source", "document", "item", "data")      # Strapi, GraphQL, search engines: the job sits one level down


def _text_of(v):
    if isinstance(v, dict):
        got = [_text_of(v.get(k)) for k in ("name", "label", "title", "text", "location", "city", "value", "country") if v.get(k)]
        return ", ".join(dict.fromkeys(x for x in got if x))
    if isinstance(v, list):
        return " / ".join(dict.fromkeys(x for x in (_text_of(i) for i in v[:15]) if x))
    return squash(v) if isinstance(v, (str, int, float)) and not isinstance(v, bool) else ""


def _raw(text, at=0):
    """The JSON value that starts here, or None."""
    try:
        return json.JSONDecoder(strict=False).raw_decode(text, at)[0]
    except (ValueError, RecursionError):
        return None


def _stream(text):
    """The values in the data Next.js streams into a page: lines of "id:value", where a value is JSON or a long text (T, its
    length, a comma) that other values point to as "$id"."""
    raw, at, rows, texts = text.encode("utf-8", "replace"), 0, [], {}
    while at < len(raw):
        m = re.compile(rb"([0-9a-f]*):").match(raw, at)
        long = re.compile(rb"T([0-9a-f]+),").match(raw, m.end()) if m else None
        if long:
            at = long.end() + int(long[1], 16)
            texts["$" + m[1].decode()] = raw[long.end():at].decode("utf-8", "replace")
            continue
        end = raw.find(b"\n", at)
        end = len(raw) if end < 0 else end
        if m and raw[m.end():m.end() + 1] in (b"[", b"{"):
            rows.append(raw[m.end():end].decode("utf-8", "replace"))
        at = end + 1

    def clear(v):
        if isinstance(v, str):
            return texts.get(v, "" if v == "$undefined" else v[1:] if v.startswith("$$") else v)
        return [clear(x) for x in v] if isinstance(v, list) else {k: clear(x) for k, x in v.items()} if isinstance(v, dict) else v
    for row in rows:
        v = _raw(row)
        try:
            if v is not None:
                yield clear(v)
        except RecursionError:
            continue


def _numbered(table):
    """Nuxt keeps its data as one flat list in which every value is the number of another entry."""
    done = {}

    def at(i, depth):
        if not isinstance(i, int) or isinstance(i, bool) or not 0 <= i < len(table) or depth > 60:
            return None
        if i in done:
            return done[i]
        v = table[i]
        if isinstance(v, dict):
            done[i] = out = {}
            out.update((k, at(x, depth + 1)) for k, x in v.items())
        elif isinstance(v, list) and v and isinstance(v[0], str):       # ["Reactive", 4], ["Date", "2026-12-01T..."]
            done[i] = v[1] if v[0] == "Date" and len(v) > 1 else at(v[1], depth + 1) if len(v) > 1 else None
        elif isinstance(v, list):
            done[i] = out = []
            out.extend(at(x, depth + 1) for x in v)
        else:
            done[i] = v
        return done[i]
    return at(0, 0)


def _island(v):
    """Astro writes each value as [kind, value]; kind 1 is a list of such pairs."""
    if isinstance(v, list) and len(v) == 2 and v[0] in (0, 1) and not isinstance(v[0], bool):
        return [_island(x) for x in v[1]] if v[0] == 1 and isinstance(v[1], list) else {k: _island(x) for k, x in v[1].items()} if isinstance(v[1], dict) else v[1]
    return {k: _island(x) for k, x in v.items()} if isinstance(v, dict) else v


def _blobs(html):
    s, streamed = soup(html), []
    for tag in s.find_all("script"):
        t = tag.string or tag.get_text() or ""
        if len(t) < 60 or "ld+json" in str(tag.get("type", "")).lower():
            continue
        if "json" in str(tag.get("type", "")).lower():
            v = _load(t)
            if v is not None:
                yield _numbered(v) if isinstance(v, list) and "nuxt" in str(tag.get("id", "")).lower() else v
            continue
        if "__next_f" in t:
            got = [_raw(t, m.end()) for m in re.finditer(r"__next_f\.push\(\s*(?=\[)", t)]
            streamed += [v[1] for v in got if isinstance(v, list) and len(v) > 1 and isinstance(v[1], str)]
            continue
        for m in re.finditer(r"(?:window\.|self\.|var |let |const )?[\w$.\[\]\"']{2,60}\s*=\s*(?=[{\[])", t):
            try:
                v, _ = json.JSONDecoder(strict=False).raw_decode(t[m.end():])
            except (ValueError, RecursionError):
                continue
            if isinstance(v, (dict, list)) and v:
                yield v
    if streamed:
        yield from _stream("".join(streamed))
    for el in s.find_all(True):
        for k, v in el.attrs.items():
            if (k == "props" or k.startswith("data-")) and isinstance(v, str) and len(v) > 60 and v.lstrip()[:1] in ("[", "{"):
                got = _load(v)
                if isinstance(got, (dict, list)) and got:
                    yield _island(got) if el.name == "astro-island" else got


def _lists(node):
    """Every list of objects inside a JSON value, outermost first. The trees of modern pages are deep, so no recursion."""
    todo, n = [(node, 0)], 0
    while todo and n < 400_000:
        v, depth = todo.pop()
        n += 1
        if isinstance(v, list) and v and all(isinstance(x, dict) for x in v):
            yield v
        if depth < 200:
            kids = v[:3000] if isinstance(v, list) else list(v.values())
            todo.extend((k, depth + 1) for k in reversed(kids) if isinstance(k, (dict, list)))


def _opened(d):
    """One entry of a list with plain lower-case names; an entry that only wraps the job is opened."""
    low = {str(k).lower().replace("-", "_"): v for k, v in d.items()}
    if title_like(_text_of(_pick(low, "title"))):
        return low
    for k in WRAPS:
        if isinstance(low.get(k), dict):
            inner = {str(a).lower().replace("-", "_"): b for a, b in low[k].items()}
            if title_like(_text_of(_pick(inner, "title"))):
                return {**{a: b for a, b in low.items() if a != "id" or _pick(inner, "id") is None}, **inner}
    return low


def _pick(low, what):
    for k in KEYS[what]:
        if low.get(k) not in (None, "", [], {}):
            return low[k]
    return None


def embedded(html, url, data=()):
    """Job rows from the data a page loads its own list from. The best list wins: titles that read like roles, and
    fields only jobs have (a department, a location). A menu or a blog list has neither.
    data: JSON the page fetched for itself while a browser had it open."""
    best, score = [], 0
    links = None
    for blob in [*_blobs(html), *data]:
        for lst in _lists(blob):
            rows, marks = [], 0
            for d in lst[:2000]:
                low = _opened(d)
                title = _text_of(_pick(low, "title"))
                if not title_like(title) or low.get("is_listed") is False or low.get("islisted") is False:
                    continue
                marks += any(k in low for k in MARKS)
                link, jid = _pick(low, "url"), _pick(low, "id")
                rows.append({"id": _text_of(jid)[:80], "title": title, "url": link if isinstance(link, str) else "", "place": _text_of(_pick(low, "place")),
                             "posted": day(_text_of(_pick(low, "posted"))), "until": day(_text_of(_pick(low, "until"))), "text": plain(_first(_pick(low, "text")) if isinstance(_pick(low, "text"), (str, list)) else ""),
                             "mode": "", "type": _text_of(_pick(low, "type")).replace("_", " ").lower()[:60], "pay": _pay(_pick(low, "pay"))[:120], "dept": _text_of(_pick(low, "dept"))[:80], "company": ""})
            roles = sum(is_role(r["title"]) for r in rows)
            if not rows or roles < max(1, 0.4 * len(rows)) or marks < 0.6 * len(rows) or roles <= score:
                continue
            if links is None:
                links = [a["href"] for a in soup(html).find_all("a", href=True)]
            for r in rows:
                if not r["url"] and r["id"]:      # no address in the data: the page's own link that carries this id
                    r["url"] = next((h for h in links if re.search(rf"(?<![\w]){re.escape(r['id'])}(?![\w])", h)), "")
                try:
                    r["url"] = urljoin(url, r["url"]) if r["url"] else ""
                except ValueError:
                    r["url"] = ""
            best, score = [r for r in rows if r["url"].startswith("http")], roles
    return _unique(best)


# ---- a list of jobs by its shape ----
def _card(a, most=600):
    """The largest box around a link that holds only this job: where its place, team and date are."""
    box, el = a, a
    mine = (a.get("href") or "").split("#")[0]
    for _ in range(6):
        el = el.parent
        if el is None or el.name in ("body", "html", "[document]", "main", "ul", "ol", "tbody", "table", "nav"):
            break
        others = {(x.get("href") or "").split("#")[0] for x in el.find_all("a", href=True)} - {mine, ""}
        if any(JOB_URL.search(h) for h in others) or len(squash(el.get_text(" "))) > most:
            break
        box = el
    return box


def _title_in(a, box):
    """The job's title: a heading in the link, the link's text, or (for an "Apply" button) the heading of its card."""
    for tag in (a.find(["h1", "h2", "h3", "h4", "h5", "h6"]), a.find(class_=re.compile(r"(?i)title|name|position|role"))):
        if tag is not None and title_like(tag.get_text(" ")):
            return squash(tag.get_text(" "))
    own = squash(a.get_text(" "))
    if own and not GO.match(own) and title_like(own) and len(own.split()) <= 12:
        return own
    for tag in (box.find(["h1", "h2", "h3", "h4", "h5", "h6"]), box.find(class_=re.compile(r"(?i)title|position|role|name")), box.find(["strong", "b"]), box.find("td")):
        if tag is not None and title_like(tag.get_text(" ")) and not GO.match(squash(tag.get_text(" "))):
            return squash(tag.get_text(" "))
    label = squash(a.get("aria-label") or a.get("title"))
    label = re.sub(r"(?i)^(?:apply (?:for|to)|view|see|open|read more about|learn more about)\s+(?:the\s+)?", "", label)
    if title_like(label):
        return label
    first = squash(next((x for x in a.stripped_strings), ""))
    return first if title_like(first) and not GO.match(first) else ""


def _path(a):
    """Where a link sits, as a pattern its siblings share: li.job > div.card > a."""
    out, el = [], a
    for _ in range(4):
        if el is None or el.name in ("body", "html", "[document]"):
            break
        cls = [c for c in (el.get("class") or []) if re.fullmatch(r"[A-Za-z][\w-]*", c) and not re.search(r"\d{2,}|active|first|last|odd|even|selected|featured", c)]
        out.append(el.name + ("." + cls[0] if cls else ""))
        el = el.parent
    return ">".join(reversed(out))


def job_list(html, url, item="", title="", link="", place=""):
    """Jobs found by how a list looks. With `item` (a CSS selector, and optional ones for its parts) that list is read
    exactly; without it the group of links that looks most like jobs is taken."""
    s = soup(html)
    host = (urlsplit(url).hostname or "").removeprefix("www.")
    if item:
        return _by_selector(s, url, item, title, link, place)
    groups = defaultdict(list)
    for a in s.find_all("a", href=True):
        h = a["href"].strip()
        if not h or h.startswith(("#", "mailto:", "tel:", "javascript:")) or a.find_parent(["nav", "footer"]) is not None:
            continue
        try:
            u = urljoin(url, h).split("#")[0] if not re.search(r"#!?/", h) else urljoin(url, h)
            p = urlsplit(u)
        except ValueError:       # one malformed link never spoils the page
            continue
        if p.scheme not in ("http", "https") or clean_url(u) == clean_url(url):
            continue
        box = _card(a)
        t = _title_in(a, box)
        if t:
            groups[_path(a)].append((t, u, box, bool(JOB_URL.search(u)), (p.hostname or "").removeprefix("www.")))
    best, score = [], 0.0
    for rows in groups.values():
        uniq = {clean_url(r[1]): r for r in rows}
        n = len(uniq)
        roles = sum(is_role(r[0]) for r in uniq.values()) / n
        joby = sum(r[3] for r in uniq.values()) / n
        near = sum(r[4] == host or r[3] for r in uniq.values()) / n
        if n == 1 and not (roles and joby):
            continue
        if roles < 0.3 or roles + joby < 0.7 or near < 0.5:      # menus, blogs and product lists end here
            continue
        value = n ** 0.5 * (roles * 2 + joby)
        if value > score:
            best, score = list(uniq.values()), value
    return _unique([{"id": "", "title": t, "url": u, "place": place_in(box, t), "posted": "", "until": "", "text": "", "mode": "", "type": "", "pay": "",
                     "dept": "", "company": ""} for t, u, box, _, _ in best])


def _by_selector(s, url, item, title, link, place):
    def get(el, sel):
        if not sel:
            return None
        sel, _, attr = sel.partition("@")
        hit = el.select_one(sel) if sel.strip() else el
        return None if hit is None else (hit.get(attr) if attr else squash(hit.get_text(" ")))
    out = []
    for el in s.select(item):
        a = el if el.name == "a" and el.get("href") else el.find("a", href=True)
        t = get(el, title) or (_title_in(a, el) if a is not None else squash(el.get_text(" "))[:140])
        h = get(el, link if "@" in link else (link + "@href" if link else "")) or (a.get("href") if a is not None else "")
        if not t:
            continue
        try:
            u = urljoin(url, h) if h else url
        except ValueError:
            continue
        out.append({"id": "", "title": squash(t), "url": u, "place": get(el, place) or place_in(el, t), "posted": "", "until": "", "text": "", "mode": "",
                    "type": "", "pay": "", "dept": "", "company": ""})
    return _unique(out)


PLACE_CLASS = re.compile(r"(?i)locat|place|city|office|region|geo|where")
PLACE_WORDS = re.compile(r"(?i)\b(?:remote|hybrid|on-?site)\b")


def place_in(box, title=""):
    """The place text in a job's card: a part named location, else a short line that names a known area."""
    from studio import places
    for el in box.find_all(class_=PLACE_CLASS):
        t = squash(el.get_text(" "))
        if t and t != title and len(t) <= 90:
            return re.sub(r"(?i)^locations?\s*:?\s*", "", t)
    known = re.compile("|".join(p["yes"] for p in places.PRESETS.values() if p["yes"]), re.I)
    for t in (squash(x) for x in box.stripped_strings):
        if t and t != title and len(t) <= 80 and not title_like_role(t, title) and (known.search(t) or PLACE_WORDS.search(t)):
            return re.sub(r"(?i)^locations?\s*:?\s*", "", t)
    return ""


def title_like_role(t, title):
    return bool(title) and (t in title or title in t) or is_role(t)


def _unique(rows):
    out, seen = [], set()
    for r in rows:
        k = clean_url(r["url"]) + ("|" + r["title"].lower() if not JOB_URL.search(r["url"]) else "")
        if k not in seen:
            seen.add(k)
            out.append(r)
    return out


def next_page(html, url):
    """The address of a list's next page, or ""."""
    s = soup(html)
    for el in s.find_all(["a", "link"], href=True):
        rel = " ".join(el.get("rel") or []).lower()
        t = squash(el.get_text(" ") or el.get("aria-label")).lower()
        if "next" in rel.split() or re.fullmatch(r"(?:next(?: page)?|older|›|»|→|weiter|suivant|siguiente|volgende)\s*[›»→>]?", t) or re.fullmatch(r"next(?: page)?", str(el.get("aria-label", "")).lower()):
            try:
                u = urljoin(url, el["href"])
            except ValueError:
                continue
            if u.startswith("http") and u.split("#")[0] != url.split("#")[0] and urlsplit(u).hostname == urlsplit(url).hostname:
                return u
    return ""


def find_jobs(html, url, data=(), **selectors):
    """(jobs, how) from one page: how is "page data", "app data", "page list" or "your selectors", or "" when it shows no jobs."""
    if selectors.get("item"):
        got = job_list(html, url, **selectors)
        return got, "your selectors" if got else ""
    posts = jsonld(html, url)
    if len(posts) > 1 or (posts and clean_url(posts[0]["url"]) != clean_url(url)):
        return posts, "page data"
    got = embedded(html, url, data)
    listed = job_list(html, url)
    if got and len(got) >= len(listed):
        return got, "app data"
    if listed:
        return listed, "page list"
    return (posts, "page data") if posts else ([], "")


# ---- what one job page proves ----
def js_only(html):
    """Almost no text, but an app shell or scripts: a browser is needed to see anything."""
    from studio.fetch import visible_words
    h = html or ""
    return visible_words(h) < 80 and (h.count("<script") >= 2 or any(m in h for m in ('id="root"', 'id="__next"', 'id="app"', "id='root'", "<app-root", "__NUXT__")))


def closed_words(text):
    """The words on the page that say the job is closed, or "". "If this job is no longer available, ..." says nothing."""
    for line in str(text or "").split("\n"):
        for m in CLOSED.finditer(line):
            start = max(line.rfind(c, 0, m.start()) for c in ".!?:;")
            sentence = line[start + 1:]
            if IFFY.match(sentence) or re.search(r"(?i)\b(?:may|might|could|until|before|if)\b[^.]{0,40}$", line[start + 1:m.start()]):
                continue
            return squash(sentence)[:140] if len(squash(sentence)) <= 140 else squash(line[max(0, m.start() - 40):m.end() + 40])
    return ""


def page_says(html, asked, final="", title="", today=None):
    """What one job page proves, as {code, note, until, place, posted, text, pay, type, title, company}.

    open:    page_data (its own JobPosting data matches), page_open (the title is there and it can be applied to)
    closed:  closed_text (note = the page's words), expired (until), moved (note = where it leads now)
    gone:    not_there (the page answers, but says "page not found")
    unclear: js_only, sign_in, title_missing, job_list (a list or category page, not one job), thin
    """
    today = today or dt.date.today().isoformat()
    final = final or asked
    out = {"code": "", "note": "", "until": "", "place": "", "posted": "", "text": "", "pay": "", "type": "", "title": "", "company": ""}
    posts = jsonld(html, final)
    mine = next((p for p in posts if same_title(p["title"], title)), None) if title else (posts[0] if len(posts) == 1 else None)
    if mine is None and len(posts) == 1 and title and set(words_of(title)) & set(words_of(posts[0]["title"])) and not moved_away(asked, final):
        mine = posts[0]          # one posting on its own page, renamed a little
    if mine:
        out.update({k: mine[k] for k in ("until", "place", "posted", "text", "pay", "type", "title", "company")})
    s = soup(html)
    text = visible(s)
    words = len(text.split())
    said = closed_words(text)
    if said and not (mine and said.lower() in squash(mine["text"]).lower()):      # words inside the advert itself are the employer's prose
        return {**out, "code": "closed_text", "note": said}
    if out["until"] and out["until"] < today:
        return {**out, "code": "expired", "note": out["until"]}
    heads = [squash(h.get_text(" ")) for h in s.find_all(["h1", "h2"])][:12] + [squash(t.get_text(" ")) for t in s.find_all("title")[:1]]
    on_page = bool(title) and (any(same_title(h, title) or squash(title).lower() in h.lower() for h in heads))
    if moved_away(asked, final) and not mine and not on_page:
        return {**out, "code": "moved", "note": final}
    if mine:
        return {**out, "code": "page_data", "note": out["until"]}
    if not on_page and any(NOT_THERE.search(h) for h in heads):
        return {**out, "code": "not_there", "note": next(h for h in heads if NOT_THERE.search(h))[:140]}
    if js_only(html):
        return {**out, "code": "js_only"}
    if s.find("input", type="password") is not None and words < 250:
        return {**out, "code": "sign_in"}
    can_apply = any(APPLY.match(squash(b.get_text(" ") or b.get("value") or b.get("aria-label"))) for b in s.find_all(["a", "button", "input"]))
    can_apply = can_apply or any(f.find("input", type="file") is not None for f in s.find_all("form"))
    sections = len(set(m.lower() for m in SECTION.findall(text)))
    if not title:
        on_page = any(is_role(h) for h in heads)
    if on_page and (can_apply or sections >= 2):
        body = s.find("main") or s.find("article") or s.body or s
        return {**out, "code": "page_open", "text": visible(body)[:TEXT_MAX], "place": out["place"] or place_near(s, title)}
    if len(job_list(html, final)) >= 3:
        return {**out, "code": "job_list"}
    if words < 40:
        return {**out, "code": "thin"}
    return {**out, "code": "title_missing"}


def place_near(s, title=""):
    """The place on a job's own page: a part named location near the top, or a "Location: ..." line."""
    for el in s.find_all(class_=PLACE_CLASS)[:12]:
        if el.find_parent(["nav", "footer"]) is not None:
            continue
        t = re.sub(r"(?i)^(?:job )?locations?\s*:?\s*", "", squash(el.get_text(" ")))
        if t and t != title and len(t) <= 90:
            return t
    m = re.search(r"(?im)^\s*(?:job |work )?locations?\s*[:\-–]\s*(.{2,90})$", visible(s.body or s))
    if m:
        return squash(m[1])
    lines = visible(s.body or s).split("\n")
    for i, line in enumerate(lines[:-1]):
        if re.fullmatch(r"(?i)(?:job |work )?locations?:?", line.strip()) and len(lines[i + 1]) <= 90:
            return squash(lines[i + 1])
    return ""
