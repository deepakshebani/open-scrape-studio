"""Readers for the job board systems employers use: public lists, no sign-in, one polite request at a time.

A board is written "system:slug", for example greenhouse:stripe or workday:mastercard/wd1/CorporateCareers.

  detect(url)                     which board (and which job) an address belongs to, or None
  find(html, url)                 the boards a page links to or shows inside itself
  read(spec, fetch, want, skip)   every open job on a board, as a Board
  fill(spec, jobs, fetch)         adds the advert text and dates to jobs whose list does not carry them
  check(spec, job_id, fetch)      asks the board about one job: {"code": "api_open"} or {"code": "gone"}, None when it cannot be asked

`fetch` is Scrape Studio's own fetcher (robots.txt, one pace per site, no way around a refusal). Its errors are passed on as
they are: a board that could not be read is never an empty board. `want` and `skip` are the project's places. They only
narrow what is asked of the very large boards (Workday, Amazon); the project's own filter still decides.

Not here on purpose: Pinpoint (its robots.txt says no) and SmartRecruiters' API (robots.txt says no; its public careers page
is read instead).
"""
import datetime as dt
import re
from dataclasses import dataclass, field
from urllib.parse import parse_qs, quote, urljoin, urlsplit

from bs4 import BeautifulSoup
from lxml import etree

from studio import places
from studio.fetch import HTTPError

from .postings import UUID, day, plain, squash

CAP = 400          # most jobs read from one very large board; a longer list is "read in part"
SLUG = r"[A-Za-z0-9][A-Za-z0-9_.-]{0,80}"


@dataclass
class Board:
    label: str
    url: str
    jobs: list = field(default_factory=list)
    complete: bool = True
    note: str = ""


def _job(**kw):
    row = {"id": "", "title": "", "url": "", "place": "", "posted": "", "until": "", "text": "", "mode": "", "type": "", "pay": "", "dept": "", "company": "", "apply_url": ""}
    row.update({k: squash(v) if k != "text" else v for k, v in kw.items() if v not in (None, "")})
    return row


def _join(*parts, by=", "):
    return by.join(dict.fromkeys(squash(p) for p in parts if squash(p)))


COUNTRY = {"IE": "Ireland", "GB": "United Kingdom", "UK": "United Kingdom", "US": "United States", "CA": "Canada", "DE": "Germany", "FR": "France", "NL": "Netherlands", "ES": "Spain",
           "PT": "Portugal", "IT": "Italy", "BE": "Belgium", "AT": "Austria", "CH": "Switzerland", "PL": "Poland", "SE": "Sweden", "DK": "Denmark", "NO": "Norway", "FI": "Finland", "IN": "India",
           "AU": "Australia", "NZ": "New Zealand", "SG": "Singapore", "JP": "Japan", "BR": "Brazil", "MX": "Mexico", "RO": "Romania", "CZ": "Czechia", "HU": "Hungary", "GR": "Greece",
           "IL": "Israel", "AE": "United Arab Emirates", "ZA": "South Africa", "LT": "Lithuania", "LV": "Latvia", "EE": "Estonia", "BG": "Bulgaria", "HR": "Croatia", "LU": "Luxembourg"}
ISO3 = {"Ireland": "IRL", "United Kingdom": "GBR", "Germany": "DEU", "France": "FRA", "Netherlands": "NLD", "Spain": "ESP", "Portugal": "PRT", "Italy": "ITA", "Belgium": "BEL", "Poland": "POL",
        "Sweden": "SWE", "Denmark": "DNK", "United States": "USA", "Canada": "CAN", "India": "IND", "Australia": "AUS", "Luxembourg": "LUX", "Romania": "ROU", "Czechia": "CZE", "Austria": "AUT"}


SHORT = {"United States": r"USA?|U\.S\.A?\.?", "United Kingdom": r"UK|GB|U\.K\.", "United Arab Emirates": "UAE"}


def _with_country(place, country):
    """Dublin + IE -> Dublin, Ireland: a town's name alone can mean the wrong continent. "London, UK" already says it."""
    name, place = COUNTRY.get(str(country or "").upper(), squash(country)), squash(place)
    said = name.lower() in place.lower() or bool(name in SHORT and re.search(rf"(?<![A-Za-z])(?:{SHORT[name]})(?![A-Za-z])", place))
    return place if said else _join(place, name)


def _need(ok, url):
    """A slug that no longer exists often answers 200 with something else: that is an address that is gone."""
    if not ok:
        raise HTTPError(404, url)


# ---- Greenhouse ----
def _greenhouse_base(slug, eu):
    return f"https://boards-api{'.eu' if eu else ''}.greenhouse.io/v1/boards/{slug}/jobs"


def _greenhouse_place(j):
    """Some employers write only "Hybrid" where the place belongs, and keep the place itself in a field of their own or in the job's offices."""
    said = squash((j.get("location") or {}).get("name"))
    if not places.vague(said):
        return said
    own = []
    for m in j.get("metadata") or []:
        if re.search(r"(?i)\b(?:locations?|offices?|city|cities|country|countries)\b", str(m.get("name") or "")):
            own += m["value"] if isinstance(m.get("value"), list) else [m.get("value")]
    for named in (own, [o.get("name") for o in j.get("offices") or [] if isinstance(o, dict)]):
        real = [x for x in named if isinstance(x, str) and not places.vague(x)]
        if real:
            return _join(*real[:12], by=" / ")
    return said


def _greenhouse_row(j):
    text, said = plain(j.get("content")), str((j.get("location") or {}).get("name") or "").lower()
    return _job(id=str(j.get("id") or ""), title=j.get("title"), url=j.get("absolute_url"), place=_greenhouse_place(j), posted=day(j.get("first_published") or ""),
                mode="hybrid" if "hybrid" in said else "remote" if re.search(r"\bremote\b|\bdistributed\b", said) else "", until=day(j.get("application_deadline") or ""), text=text, dept=_join(*[d.get("name") for d in j.get("departments") or []], by=" / "), company=j.get("company_name"))


def greenhouse(slug, fetch, want=(), skip=(), eu=False):
    d = fetch.get_json(_greenhouse_base(slug, eu))
    rows = [_greenhouse_row(j) for j in d["jobs"]]
    return Board("Greenhouse", f"https://{'job-boards.eu' if eu else 'boards'}.greenhouse.io/{slug}", rows)


def _greenhouse_fill(slug, jobs, fetch, eu=False):
    if len(jobs) > 12:       # one long answer instead of many short ones
        full = {str(j.get("id")): _greenhouse_row(j) for j in fetch.get_json(_greenhouse_base(slug, eu) + "?content=true")["jobs"]}
        for j in jobs:
            _merge(j, full.get(j["id"]))
        return
    for j in jobs:
        _merge(j, _greenhouse_row(fetch.get_json(f"{_greenhouse_base(slug, eu)}/{j['id']}")))


# ---- Lever ----
def _lever_base(slug, eu):
    return f"https://api{'.eu' if eu else ''}.lever.co/v0/postings/{slug}"


def _lever_row(j):
    c, pay = j.get("categories") or {}, j.get("salaryRange") or {}
    spots = c.get("allLocations") or [c.get("location")]
    place = " / ".join(dict.fromkeys(_with_country(p, j.get("country")) if len(spots) == 1 else squash(p) for p in spots if p))
    lists = "\n".join(f"{x.get('text') or ''}\n{plain(x.get('content'))}" for x in j.get("lists") or [])
    money = f"{pay.get('currency') or ''} {pay.get('min')} to {pay.get('max')}" if pay.get("min") and pay.get("max") else ""
    return _job(id=j.get("id"), title=j.get("text"), url=j.get("hostedUrl"), apply_url=j.get("applyUrl"), place=place, posted=day(j.get("createdAt")), dept=_join(c.get("department"), c.get("team"), by=" / "),
                type=c.get("commitment"), mode={"remote": "remote", "hybrid": "hybrid", "on-site": "on site", "onsite": "on site"}.get(str(j.get("workplaceType") or "").lower(), ""), pay=money,
                text="\n".join(t for t in (squash_lines(j.get("descriptionPlain")), lists, squash_lines(j.get("additionalPlain"))) if t.strip())[:12_000])


def squash_lines(t):
    return re.sub(r"\n\s*\n\s*", "\n", str(t or "").replace("\r", "")).strip()


def lever(slug, fetch, want=(), skip=(), eu=False):
    d = fetch.get_json(_lever_base(slug, eu) + "?mode=json")
    _need(isinstance(d, list), slug)
    return Board("Lever", f"https://jobs{'.eu' if eu else ''}.lever.co/{slug}", [_lever_row(j) for j in d])


# ---- Ashby ----
def ashby(slug, fetch, want=(), skip=()):
    d = fetch.get_json(f"https://api.ashbyhq.com/posting-api/job-board/{quote(slug)}?includeCompensation=true")
    rows = []
    for j in d["jobs"]:
        if j.get("isListed") is False:
            continue
        a = ((j.get("address") or {}).get("postalAddress") or {}).get("addressCountry") or ""
        spots = [_with_country(j.get("location"), a)] + [x.get("location") for x in j.get("secondaryLocations") or []]
        mode = str(j.get("workplaceType") or ("remote" if j.get("isRemote") else "")).lower()
        rows.append(_job(id=j.get("id"), title=j.get("title"), url=j.get("jobUrl"), apply_url=j.get("applyUrl"), place=_join(*spots, by=" / "), posted=day(j.get("publishedAt")), dept=_join(j.get("department"), j.get("team"), by=" / "),
                         type=re.sub(r"(?<=[a-z])(?=[A-Z])", " ", str(j.get("employmentType") or "")).lower(), mode={"onsite": "on site"}.get(mode, mode),
                         pay=(j.get("compensation") or {}).get("scrapeableCompensationSalarySummary") or (j.get("compensation") or {}).get("compensationTierSummary"), text=squash_lines(j.get("descriptionPlain"))[:12_000] or plain(j.get("descriptionHtml"))))
    return Board("Ashby", f"https://jobs.ashbyhq.com/{slug}", rows)


# ---- Workable ----
def workable(slug, fetch, want=(), skip=()):
    d = fetch.get_json(f"https://apply.workable.com/api/v1/widget/accounts/{slug}?details=true")
    rows = {}
    for j in d["jobs"]:
        code = j.get("shortcode") or j.get("url")
        spots = [_join(x.get("city"), x.get("region"), x.get("country")) for x in j.get("locations") or [] if not x.get("hidden")] or [_join(j.get("city"), j.get("state"), j.get("country"))]
        row = _job(id=code, title=j.get("title"), url=j.get("url"), apply_url=j.get("application_url"), place=_join(*spots, by=" / "), posted=day(j.get("published_on") or j.get("created_at")), dept=j.get("department"),
                   type=str(j.get("employment_type") or "").lower(), mode="remote" if j.get("telecommuting") else "", text=plain(j.get("description")), company=d.get("name"))
        if code in rows:       # one job in several towns comes as several rows
            rows[code]["place"] = _join(rows[code]["place"], row["place"], by=" / ")
        else:
            rows[code] = row
    return Board("Workable", f"https://apply.workable.com/{slug}/", list(rows.values()))


# ---- Recruitee ----
def recruitee(slug, fetch, want=(), skip=()):
    host = slug if "." in slug else f"{slug}.recruitee.com"
    d = fetch.get_json(f"https://{host}/api/offers/")
    rows = []
    for j in d["offers"]:
        spots = [_join(x.get("city"), x.get("state"), x.get("country")) for x in j.get("locations") or []] or [_join(j.get("city"), j.get("state_name"), j.get("country"))]
        rows.append(_job(id=str(j.get("id") or j.get("guid") or j.get("slug")), title=j.get("title"), url=j.get("careers_url"), apply_url=j.get("careers_apply_url"), place=_join(*spots, by=" / "),
                         posted=day(j.get("published_at")), until=day(j.get("close_at")), dept=j.get("department"), type=str(j.get("employment_type_code") or "").replace("_", " "),
                         mode="remote" if j.get("remote") else "hybrid" if j.get("hybrid") else "on site" if j.get("on_site") else "", text=plain(f"{j.get('description') or ''}\n{j.get('requirements') or ''}"), company=j.get("company_name")))
    return Board("Recruitee", f"https://{host}/", rows)


# ---- Rippling ----
def rippling(slug, fetch, want=(), skip=()):
    d = fetch.get_json(f"https://api.rippling.com/platform/api/ats/v1/board/{slug}/jobs")
    _need(isinstance(d, list), slug)
    rows = {}
    for j in d:
        place = (j.get("workLocation") or {}).get("label")
        row = _job(id=j.get("uuid"), title=j.get("name"), url=j.get("url"), place=place, dept=(j.get("department") or {}).get("label"), mode="remote" if "remote" in str(place).lower() else "")
        if row["id"] in rows:
            rows[row["id"]]["place"] = _join(rows[row["id"]]["place"], place, by=" / ")
        else:
            rows[row["id"]] = row
    return Board("Rippling", f"https://ats.rippling.com/{slug}/jobs", list(rows.values()))


# ---- Workday ----
def _workday(slug):
    tenant, wd, site = (slug.split("/") + ["", ""])[:3]
    if not (tenant and re.fullmatch(r"wd\d+", wd) and site):
        raise ValueError("a Workday board is written workday:tenant/wd3/site")
    return tenant, wd, site, f"https://{tenant}.{wd}.myworkdayjobs.com"


def _facets(nodes):
    """Every filter Workday offers, flat: (parameter, its name, [(value name, id)])."""
    for f in nodes or []:
        values = f.get("values") or []
        plain_values = [(v.get("descriptor") or "", v.get("id")) for v in values if v.get("id") and "facetParameter" not in v]
        if plain_values:
            yield f.get("facetParameter") or "", f.get("descriptor") or "", plain_values
        yield from _facets([v for v in values if "facetParameter" in v])


def _workday_filter(facets, want, skip):
    """The filter that asks for the project's places: by country when a country filter has it, else by every office whose
    name fits. None when Workday offers no place filter at all; {} when it does and no office fits."""
    offices = None
    for param, name, values in _facets(facets):
        low = f"{param} {name}".lower()
        if "country" in low:
            ids = [i for label, i in values if places.fits(label, want, skip) is True]
            if ids:
                return {param: ids}
        elif re.search(r"\blocations?\b", low) and "type" not in low:
            ids = [i for label, i in values if places.fits(label, want, skip) is not False]
            offices = {**(offices or {}), **({param: ids[:60]} if ids else {})}
    return offices


def _workday_day(text):
    t, today = str(text or "").lower(), dt.date.today()
    if "today" in t:
        return today.isoformat()
    if "yesterday" in t:
        return (today - dt.timedelta(days=1)).isoformat()
    m = re.search(r"(\d+)\+? days? ago", t)
    return (today - dt.timedelta(days=int(m[1]))).isoformat() if m else ""


def workday(slug, fetch, want=(), skip=()):
    tenant, _, site, host = _workday(slug)
    api, home = f"{host}/wday/cxs/{tenant}/{site}/jobs", f"{host}/{site}"
    ask = lambda f, n: fetch.get_json(api, "POST", {"appliedFacets": f, "limit": 20, "offset": n, "searchText": ""})
    first, applied = ask({}, 0), {}
    everywhere = places.everywhere(want)
    if not everywhere:
        applied = _workday_filter(first.get("facets"), want, skip)
        if applied == {}:
            return Board("Workday", home, [], True, "None of its offices are in your places.")
        if applied:
            first = ask(applied, 0)
    rows, total = {}, int(first.get("total") or 0)
    page, seen = first, 0
    while page.get("jobPostings"):
        for j in page["jobPostings"]:
            path = j.get("externalPath") or ""
            if not path:
                continue
            m = re.search(r"_([A-Za-z0-9-]+)$", path)
            rows[path] = _job(id=m[1] if m else path.rsplit("/", 1)[-1], title=j.get("title"), url=f"{home}{path}", place=j.get("locationsText"), posted=_workday_day(j.get("postedOn")))
        seen += len(page["jobPostings"])
        if seen >= total or seen >= CAP:
            break
        page = ask(applied or {}, seen)
    complete = seen >= total and (everywhere or applied is not None)
    return Board("Workday", home, list(rows.values()), complete, "" if complete else f"The newest {seen} of {total}.")


def _workday_detail(slug, job, fetch):
    tenant, _, site, host = _workday(slug)
    path = urlsplit(job["url"]).path.split(f"/{site}", 1)[-1]
    info = fetch.get_json(f"{host}/wday/cxs/{tenant}/{site}{path}")["jobPostingInfo"]
    spots = [info.get("location"), *(info.get("additionalLocations") or [])]
    country = (info.get("country") or {}).get("descriptor") or ""
    return _job(id=job["id"], title=info.get("title"), place=_with_country(_join(*spots, by=" / "), country), posted=day(info.get("startDate")), until=day(info.get("endDate")),
                text=plain(info.get("jobDescription")), type=str(info.get("timeType") or "").lower(), mode=str(info.get("remoteType") or "").lower()), bool(info.get("posted", True) and info.get("canApply", True))


# ---- Personio ----
def personio(slug, fetch, want=(), skip=()):
    hosts = [slug] if "." in slug else [f"{slug}.jobs.personio.de", f"{slug}.jobs.personio.com"]
    for i, host in enumerate(hosts):
        try:
            xml, _ = fetch.get_text(f"https://{host}/xml?language=en")
            break
        except HTTPError as e:
            if e.status not in (404, 410) or i == len(hosts) - 1:
                raise
    root = etree.fromstring(xml.encode("utf-8"), etree.XMLParser(resolve_entities=False, no_network=True, recover=True))
    _need(root is not None and "workzag" in str(root.tag), host)
    rows = []
    for p in root.iter("position"):
        get = lambda k: squash(p.findtext(k))
        text = "\n".join(f"{squash(x.findtext('name'))}\n{plain(x.findtext('value'))}" for x in p.iter("jobDescription"))
        more = [squash(x.text) for x in p.findall("additionalOffices/office")]
        rows.append(_job(id=get("id"), title=get("name"), url=f"https://{host}/job/{get('id')}", place=_join(get("office"), *more, by=" / "), posted=day(get("createdAt")), dept=get("department"),
                         type=_join(get("employmentType"), get("schedule"), by=" / ").replace("-", " "), text=text[:12_000], company=get("subcompany")))
    return Board("Personio", f"https://{host}/", rows)


# ---- Teamtailor ----
def teamtailor(slug, fetch, want=(), skip=()):
    host = slug if "." in slug else f"{slug}.teamtailor.com"
    xml, _ = fetch.get_text(f"https://{host}/jobs.rss")
    root = etree.fromstring(xml.encode("utf-8"), etree.XMLParser(resolve_entities=False, no_network=True, recover=True))
    _need(root is not None and str(root.tag).endswith("rss"), host)
    rows = []
    for it in root.iter("item"):
        spots = []
        for loc in it.iter():
            if isinstance(loc.tag, str) and loc.tag.endswith("}location"):
                part = {etree.QName(x).localname: squash(x.text) for x in loc if isinstance(x.tag, str)}
                spots.append(_join(part.get("city") or part.get("name"), part.get("country")))
        link = squash(it.findtext("link"))
        m = re.search(r"/jobs/(\d+)", link)
        remote = next((squash(x.text) for x in it.iter() if isinstance(x.tag, str) and etree.QName(x).localname == "remoteStatus"), "")
        rows.append(_job(id=m[1] if m else link, title=it.findtext("title"), url=link, place=_join(*spots, by=" / "), posted=day(it.findtext("pubDate")), text=plain(it.findtext("description")),
                         mode={"fully": "remote", "hybrid": "hybrid", "none": "on site"}.get(remote.lower(), "")))
    full = len(rows) < 100
    return Board("Teamtailor", f"https://{host}/jobs", rows, full, "" if full else "Its feed shows the newest 100.")


# ---- Breezy ----
def breezy(slug, fetch, want=(), skip=()):
    d = fetch.get_json(f"https://{slug}.breezy.hr/json")
    _need(isinstance(d, list), slug)
    rows = []
    for j in d:
        loc = j.get("location") or {}
        spots = [_join(x.get("city") or x.get("name"), (x.get("country") or {}).get("name")) for x in [loc, *(j.get("locations") or [])] if x]
        rows.append(_job(id=j.get("id"), title=j.get("name"), url=j.get("url"), place=_join(*spots, by=" / "), posted=day(j.get("published_date")), type=(j.get("type") or {}).get("name"), dept=j.get("department"),
                         pay=j.get("salary"), mode="remote" if loc.get("is_remote") else "", company=(j.get("company") or {}).get("name")))
    return Board("Breezy", f"https://{slug}.breezy.hr/", rows)


# ---- HireHive ----
def hirehive(slug, fetch, want=(), skip=()):
    rows, n, more = [], 1, True
    while more and n <= 10:
        d = fetch.get_json(f"https://{slug}.hirehive.com/api/v2/jobs?page={n}&page_size=100")
        for j in d["items"]:
            rows.append(_job(id=str(j.get("id") or "").removeprefix("job_"), title=j.get("title"), url=j.get("hosted_url"), place=_join(j.get("location"), (j.get("country") or {}).get("name")), posted=day(j.get("published_date")),
                             type=str((j.get("type") or {}).get("name") or "").lower(), pay=j.get("salary"), dept=(j.get("category") or {}).get("name") if isinstance(j.get("category"), dict) else j.get("category"),
                             text=squash_lines((j.get("description") or {}).get("text"))[:12_000] or plain((j.get("description") or {}).get("html"))))
        more, n = bool((d.get("meta") or {}).get("has_next_page")), n + 1
    return Board("HireHive", f"https://{slug}.hirehive.com/", rows, not more)


# ---- BambooHR ----
def bamboohr(slug, fetch, want=(), skip=()):
    url = f"https://{slug}.bamboohr.com/careers/list"
    st, text, final = fetch.request(url, headers={"Accept": "application/json"})
    if st >= 400:
        raise HTTPError(st, url)
    _need(f"{slug.lower()}.bamboohr.com" in str(final).lower(), url)      # an unknown name is sent to BambooHR's own home page
    import json
    rows = []
    for j in json.loads(text)["result"]:
        a, b = j.get("atsLocation") or {}, j.get("location") or {}
        rows.append(_job(id=str(j.get("id")), title=j.get("jobOpeningName"), url=f"https://{slug}.bamboohr.com/careers/{j.get('id')}", place=_join(a.get("city") or b.get("city"), a.get("state") or a.get("province") or b.get("state"), a.get("country")),
                         dept=j.get("departmentLabel"), type=str(j.get("employmentStatusLabel") or "").lower(), mode={"1": "remote", "2": "hybrid"}.get(str(j.get("locationType")), "remote" if j.get("isRemote") else "")))
    return Board("BambooHR", f"https://{slug}.bamboohr.com/careers", rows)


def _bamboohr_detail(slug, job, fetch):
    o = fetch.get_json(f"https://{slug}.bamboohr.com/careers/{job['id']}/detail")["result"]["jobOpening"]
    loc = o.get("location") or {}
    return _job(id=job["id"], title=o.get("jobOpeningName"), place=_join(loc.get("city"), loc.get("state"), loc.get("addressCountry")), posted=day(o.get("datePosted")), text=plain(o.get("description")), pay=o.get("compensation"))


# ---- SmartRecruiters: its public careers page ----
def _smart_rows(html, base):
    s = BeautifulSoup(html, "lxml")
    out = []
    for li in s.select("li.opening-job"):
        a = li.select_one("a.js-job-ad-link, a.details[href], a[href*='jobs.smartrecruiters.com']")
        if a is None or "js-more" in (a.get("class") or []):
            continue
        title, place = li.select_one(".details-title, .job-title, h4"), li.select_one(".details-desc, .job-desc, p")
        m = re.search(r"/(\d{9,})", a["href"])
        if title is not None:
            out.append(_job(id=m[1] if m else a["href"], title=title.get_text(" "), url=urljoin(base, a["href"]), place=place.get_text(" ") if place is not None else ""))
    more = [(a["data-more"], a.get("data-type") or "", a.get("data-value") or "", int(a.get("data-page") or 0)) for a in s.select("a.js-more[data-more]")]
    load = s.select_one(".js-openings-load[data-more]")
    groups = (load["data-more"], int(load.get("data-groups-pages") or 1)) if load is not None else ("", 1)
    return out, more, groups


def smartrecruiters(slug, fetch, want=(), skip=()):
    home = f"https://careers.smartrecruiters.com/{slug}"
    html, _ = fetch.get_text(home)
    rows, more, (groups, pages) = _smart_rows(html, home)
    _need("smartrecruiters" in html.lower() and (rows or "openings" in html), home)
    left = 40        # requests, at the site's own pace; a longer list is "read in part"
    for n in range(1, pages if groups else 1):
        if not left:
            break
        left -= 1
        got, extra, _ = _smart_rows(fetch.get_text(f"{urljoin(home, groups)}?page={n}")[0], home)
        rows, more = rows + got, more + extra
    unread = 0
    for path, kind, value, at in more:
        while left:
            at, left = at + 1, left - 1
            got, _, _ = _smart_rows(fetch.get_text(f"{urljoin(home, path)}?type={quote(kind)}&value={quote(value)}&page={at}")[0], home)
            rows += got
            if len(got) < 9:       # a full step shows nine or more
                break
        else:
            unread += 1
    rows = list({r["id"]: r for r in rows}.values())
    return Board("SmartRecruiters", home, rows, not unread, f"{unread} of its teams were not read to the end." if unread else "")


# ---- Amazon ----
def amazon(slug, fetch, want=(), skip=()):
    country = next((ISO3[c] for c in ([slug] if slug else [places.title(w) for w in want]) if c in ISO3), slug if re.fullmatch(r"[A-Z]{3}", slug or "") else "IRL" if any("dublin" in str(w).lower() or "cork" in str(w).lower() for w in want) else "")
    if not country:
        raise ValueError("Amazon needs a country: write amazon:IRL, or give the project a country as its place")
    rows, total, seen = {}, 1, 0
    while seen < min(total, CAP):
        d = fetch.get_json(f"https://www.amazon.jobs/en/search.json?country={country}&result_limit=100&offset={seen}&sort=recent")
        total, page = int(d.get("hits") or 0), d.get("jobs") or []
        for j in page:
            jid = str(j.get("id_icims") or j.get("id"))
            rows[jid] = _job(id=jid, title=j.get("title"), url=f"https://www.amazon.jobs{j.get('job_path')}", place=j.get("normalized_location") or j.get("location"), posted=day(j.get("posted_date")),
                             dept=j.get("job_category") or j.get("business_category"), type=str(j.get("job_schedule_type") or "").replace("-", " "), text=plain(f"{j.get('description') or ''}\n{j.get('basic_qualifications') or ''}"), company="Amazon")
        seen += len(page)
        if not page:
            break
    return Board("Amazon Jobs", f"https://www.amazon.jobs/en/search?country={country}", list(rows.values()), seen >= total, "" if seen >= total else f"The newest {seen} of {total}.")


# ---- the table of systems ----
READERS = {
    "greenhouse": greenhouse, "greenhouse_eu": lambda s, f, w=(), k=(): greenhouse(s, f, w, k, eu=True), "lever": lever, "lever_eu": lambda s, f, w=(), k=(): lever(s, f, w, k, eu=True),
    "ashby": ashby, "workable": workable, "recruitee": recruitee, "rippling": rippling, "workday": workday, "personio": personio, "teamtailor": teamtailor, "breezy": breezy,
    "hirehive": hirehive, "bamboohr": bamboohr, "smartrecruiters": smartrecruiters, "amazon": amazon}
LABELS = {"greenhouse": "Greenhouse", "greenhouse_eu": "Greenhouse (EU)", "lever": "Lever", "lever_eu": "Lever (EU)", "ashby": "Ashby", "workable": "Workable", "recruitee": "Recruitee", "rippling": "Rippling",
          "workday": "Workday", "personio": "Personio", "teamtailor": "Teamtailor", "breezy": "Breezy", "hirehive": "HireHive", "bamboohr": "BambooHR", "smartrecruiters": "SmartRecruiters", "amazon": "Amazon Jobs"}
CLOSED_TO_US = {"pinpoint": "Pinpoint's robots.txt says its job lists may not be read."}
API = {"greenhouse": "boards-api.greenhouse.io", "greenhouse_eu": "boards-api.eu.greenhouse.io", "lever": "api.lever.co", "lever_eu": "api.eu.lever.co", "ashby": "api.ashbyhq.com",
       "workable": "apply.workable.com", "rippling": "api.rippling.com", "smartrecruiters": "careers.smartrecruiters.com", "amazon": "amazon.jobs"}
OWN = {"recruitee": "recruitee.com", "personio": "jobs.personio.de", "teamtailor": "teamtailor.com", "breezy": "breezy.hr", "hirehive": "hirehive.com", "bamboohr": "bamboohr.com"}


def host(spec):
    """The site a board is asked at, so that one that wants a rest can be left alone."""
    system, slug = spec["system"], spec["slug"]
    if system == "workday":
        return ".".join(slug.split("/")[:2]) + ".myworkdayjobs.com"
    return API.get(system) or (slug if "." in slug else f"{slug}.{OWN[system]}").lower()


def parse(text):
    """"greenhouse:stripe" -> {"system", "slug"}, or None when it is not written like a board."""
    m = re.fullmatch(r"\s*([a-z_]+)\s*:\s*([^\s:|]{0,160})\s*", str(text or ""))
    if not m or m[1] not in READERS or (not m[2] and m[1] != "amazon"):
        return None
    if m[1] not in ("workday", "ashby", "amazon") and not re.fullmatch(SLUG, m[2]):
        return None
    return {"system": m[1], "slug": m[2].strip("/")}


def text_of(spec):
    return f"{spec['system']}:{spec['slug']}"


def read(spec, fetch, want=(), skip=()):
    board = READERS[spec["system"]](spec["slug"], fetch, want, skip)
    board.jobs = [j for j in board.jobs if j["title"] and j["id"] and j["url"].startswith("http")]
    return board


def _merge(job, more):
    for k, v in (more or {}).items():
        if v and k not in ("id", "url") and (not job.get(k) or k in ("text", "place", "posted") and k != "title"):
            job[k] = v


NEEDS_FILL = {"greenhouse", "greenhouse_eu", "workday", "bamboohr"}


def fill(spec, jobs, fetch, on_error=None):
    """Text, dates and full places for jobs whose list does not carry them. One job that cannot be read does not stop the others,
    but a refusal does: on_error(job, error) returns True to stop."""
    system, slug = spec["system"], spec["slug"]
    if system not in NEEDS_FILL or not jobs:
        return
    if system.startswith("greenhouse"):
        try:
            _greenhouse_fill(slug, jobs, fetch, system.endswith("_eu"))
        except Exception as e:
            if on_error is None:
                raise
            on_error(None, e)
        return
    for j in jobs:
        try:
            _merge(j, _workday_detail(slug, j, fetch)[0] if system == "workday" else _bamboohr_detail(slug, j, fetch))
        except Exception as e:
            if on_error is None:
                raise
            if on_error(j, e):
                return


def check(spec, job, fetch):
    """Ask a board about one job. {"code": "api_open", ...facts} when it is there, {"code": "gone"} when it is not, None when this system has no such question."""
    system, slug = spec["system"], spec["slug"]
    try:
        if system.startswith("greenhouse"):
            row = _greenhouse_row(fetch.get_json(f"{_greenhouse_base(slug, system.endswith('_eu'))}/{job['id']}"))
        elif system.startswith("lever"):
            row = _lever_row(fetch.get_json(f"{_lever_base(slug, system.endswith('_eu'))}/{job['id']}"))
        elif system == "workday":
            row, still = _workday_detail(slug, job, fetch)
            if not still:
                return {"code": "gone", "note": "Workday takes no more applications for it"}
        else:
            return None
    except HTTPError as e:
        if e.status in (404, 410):
            return {"code": "gone", "note": f"HTTP {e.status}"}
        raise
    return {"code": "api_open", "facts": {k: v for k, v in row.items() if v and k not in ("id", "url")}}


# ---- which board is this? ----
def _p(pattern):
    return re.compile(pattern, re.I)


HOSTS = [
    ("greenhouse_eu", _p(rf"^(?:job-boards|boards)\.eu\.greenhouse\.io/(?!embed)({SLUG})(?:/jobs/(\d+))?")),
    ("greenhouse", _p(rf"^(?:job-boards|boards)\.greenhouse\.io/(?!embed)({SLUG})(?:/jobs/(\d+))?")),
    ("greenhouse_eu", _p(rf"^boards-api\.eu\.greenhouse\.io/v1/boards/({SLUG})(?:/jobs/(\d+))?")),
    ("greenhouse", _p(rf"^(?:boards-api|api)\.greenhouse\.io/v1/boards/({SLUG})(?:/jobs/(\d+))?")),
    ("lever_eu", _p(rf"^(?:jobs|api)\.eu\.lever\.co/(?:v0/postings/)?({SLUG})(?:/({UUID}))?")),
    ("lever", _p(rf"^(?:jobs|api)\.lever\.co/(?:v0/postings/)?({SLUG})(?:/({UUID}))?")),
    ("ashby", _p(rf"^(?:jobs\.ashbyhq\.com|api\.ashbyhq\.com/posting-api/job-board)/([^/?#]+)(?:/({UUID}))?")),
    ("workable", _p(rf"^apply\.workable\.com/(?!api/|j/)({SLUG})(?:/j/([A-Z0-9]+))?")),
    ("workable", _p(rf"^(?!www\.|apply\.|jobs\.|help\.|resources\.)({SLUG})\.workable\.com(?:/j/([A-Z0-9]+))?")),
    ("rippling", _p(rf"^ats\.rippling\.com/(?:[a-z]{{2}}(?:-[A-Z]{{2}})?/)?({SLUG})/jobs(?:/({UUID}))?")),
    ("smartrecruiters", _p(rf"^(?:careers|jobs)\.smartrecruiters\.com/(?:oneclick-ui/company/)?({SLUG})(?:/(?:publication/)?(\d{{9,}}))?")),
]
SUBS = [("recruitee", "recruitee.com", r"^/o/([^/?#]+)"), ("teamtailor", "teamtailor.com", r"^/jobs/(\d+)"), ("breezy", "breezy.hr", r"^/p/([0-9a-f]+)"), ("hirehive", "hirehive.com", r"^/.*-([A-Za-z0-9]{6})$"),
        ("bamboohr", "bamboohr.com", r"^/careers/(\d+)"), ("personio", "jobs.personio.de", r"^/job/(\d+)"), ("personio", "jobs.personio.com", r"^/job/(\d+)")]


def detect(url):
    """{"system", "slug", "id"} for an address on a board we can read, else None. `id` is "" for the board itself."""
    u = str(url or "").strip()
    if u.startswith("//"):
        u = "https:" + u
    try:
        p = urlsplit(u)
        host = (p.hostname or "").lower()
        q = parse_qs(p.query)
    except ValueError:
        return None
    if p.scheme not in ("http", "https") or not host:
        return None
    if host.endswith("greenhouse.io") and "/embed/" in p.path:
        slug = (q.get("for") or [""])[0]
        return {"system": "greenhouse_eu" if ".eu." in host else "greenhouse", "slug": slug.lower(), "id": (q.get("token") or [""])[0]} if re.fullmatch(SLUG, slug) else None
    tail = f"{host}{p.path}"
    for system, rx in HOSTS:
        m = rx.match(tail)
        if m and m[1].lower() not in ("embed", "api", "v0", "v1", "www", "static", "assets"):
            return {"system": system, "slug": m[1] if system in ("smartrecruiters", "ashby") else m[1].lower(), "id": (m[2] or "") if system != "workable" else (m[2] or "").upper()}
    m = re.match(r"^([a-z0-9-]+)\.(wd\d+)\.myworkdayjobs\.com$", host)
    if m:
        parts = [x for x in p.path.split("/") if x]
        if parts[:2] == ["wday", "cxs"] and len(parts) >= 4:
            return {"system": "workday", "slug": f"{m[1]}/{m[2]}/{parts[3]}", "id": ""}
        if parts and re.fullmatch(r"[a-z]{2}-[A-Z]{2}", parts[0]):
            parts = parts[1:]
        if parts and parts[0] != "wday":
            j = re.search(r"/job/.*_([A-Za-z0-9-]+)/?$", p.path)
            return {"system": "workday", "slug": f"{m[1]}/{m[2]}/{parts[0]}", "id": j[1] if j else ""}
    m = re.match(r"^(wd\d+)\.myworkdaysite\.com$", host)
    if m:
        parts = re.search(r"/recruiting/([^/]+)/([^/]+)", p.path)
        return {"system": "workday", "slug": f"{parts[1]}/{m[1]}/{parts[2]}", "id": ""} if parts else None
    for system, base, rx in SUBS:
        if host.endswith("." + base) and host != "www." + base:
            slug, j = host[:-len(base) - 1], re.search(rx, p.path)
            if slug in ("app", "api", "support", "help", "docs", "status", "blog", "careers", "developer", "partners", "info", "get", "try") or "." in slug:
                return None
            return {"system": system, "slug": f"{slug}.{base}" if system == "personio" and base.endswith(".com") else slug, "id": j[1] if j else ""}
    if re.search(r"(?:^|\.)amazon\.jobs$", host):
        j = re.search(r"/jobs/(\d+)", p.path)
        return {"system": "amazon", "slug": "", "id": j[1] if j else ""}
    return None


ANY = re.compile(r"(?i)(?:https?:)?(?:\\?/){2}[a-z0-9.-]+\.(?:greenhouse\.io|lever\.co|ashbyhq\.com|workable\.com|recruitee\.com|rippling\.com|myworkdayjobs\.com|myworkdaysite\.com|jobs\.personio\.(?:de|com)"
                 r"|teamtailor\.com|breezy\.hr|hirehive\.com|bamboohr\.com|smartrecruiters\.com)(?:\\?/[^\s\"'<>\\)]*)*(?:\?[^\s\"'<>\\)]*)?")


def find(html, url=""):
    """The boards a page links to or loads, most mentioned first."""
    seen = {}
    text = str(html or "")
    for m in ANY.finditer(text):
        got = detect(m[0].replace("\\/", "/").replace("&amp;", "&"))
        if got:
            k = (got["system"], got["slug"])
            seen[k] = seen.get(k, 0) + 1
    for m in re.finditer(r"""(?i)(?:ashbyhq\.com/(?P<a>[\w.-]+)/embed|Grnhse\.Settings\s*=.{0,200}?boardToken["']?\s*:\s*["'](?P<g>[\w-]+)|data-(?:board|company)-?(?:token|slug)=["'](?P<d>[\w-]+)["'])""", text):
        if m["a"]:
            seen[("ashby", m["a"])] = seen.get(("ashby", m["a"]), 0) + 1
        elif m["g"]:
            seen[("greenhouse", m["g"].lower())] = seen.get(("greenhouse", m["g"].lower()), 0) + 1
    return [{"system": s, "slug": g} for (s, g), _ in sorted(seen.items(), key=lambda kv: -kv[1])]
