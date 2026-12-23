"""Job Search: search Indeed and Google Jobs through JobSpy.

LinkedIn and Glassdoor are left out on purpose: their terms forbid scraping.
"""
from studio import about

META = {
    "name": "job-search", "order": 6,
    "repeats": True,
    "title": "Job Search (Indeed, Google Jobs)",
    "description": "Search Indeed and Google Jobs for jobs by words and place, the newest first.",
    "min_items": 0,
    "input_schema": {
        "type": "object",
        "required": ["search"],
        "properties": {
            "search": {"type": "string", "minLength": 2, "title": "Words to search for"},
            "location": {"type": "string", "default": about.SEARCH_IN, "maxLength": 120, "title": "Place"},
            "country": {"type": "string", "default": "", "maxLength": 60, "title": "Country of the job site (empty: from the place)"},
            "sites": {"type": "array", "items": {"type": "string", "enum": ["indeed", "google"]}, "default": ["indeed"], "title": "Job sites"},
            "hours_old": {"type": "integer", "default": 72, "minimum": 1, "maximum": 720, "title": "Posted within this many hours"},
            "results": {"type": "integer", "default": 50, "minimum": 1, "maximum": 500, "title": "Most jobs"},
        },
    },
}


def run(ctx):
    from engine.collect import scrape
    from engine.sources import COUNTRIES, country_of
    from studio.schema import InputError

    inp = ctx.input
    country = country_of(inp["country"] or inp["location"])
    if not country and "indeed" in inp["sites"]:
        raise InputError(f"Indeed needs the country. Write it in the country's field. Known: {', '.join(sorted(COUNTRIES))}")
    ctx.check()
    ctx.fetch.requests += 1
    ask = dict(site_name=inp["sites"], search_term=inp["search"], location=inp["location"], results_wanted=inp["results"], hours_old=inp["hours_old"], country_indeed=country or "usa", verbose=0)
    if "google" in inp["sites"]:
        ask["google_search_term"] = f"{inp['search']} jobs{' near ' + inp['location'] if inp['location'] else ''} since {max(1, inp['hours_old'] // 24)} days ago"
    seen = set()
    for r in scrape(**ask):
        url = str(r.get("job_url") or "")
        if not url or url in seen:
            continue
        seen.add(url)
        ctx.push({"site": r.get("site", ""), "title": r.get("title", ""), "company": r.get("company", ""), "location": r.get("location", ""), "url": url, "posted": str(r.get("date_posted", ""))[:10],
                  "job_type": str(r.get("job_type", "")), "remote": bool(r.get("is_remote")) if r.get("is_remote") != "" else None, "min_pay": r.get("min_amount") or None, "max_pay": r.get("max_amount") or None,
                  "description": str(r.get("description", ""))[:4000]})
