"""Places: does a job's place text fit what a project wants? Three answers, never a guess.

fits(place, want, skip) -> True, False, or None when the text does not say ("Remote", "2 Locations", empty).

A project names its places in plain words. A name in PRESETS stands for a whole area ("Ireland" also knows Cork,
Naas and Sandyford, and knows that Northern Ireland and Dublin, Ohio are somewhere else). Any other word is matched
as it is written ("Lisbon"). No places at all, or "Anywhere", takes every job.
"""
import re

IRISH = ("dublin|cork|galway|limerick|waterford|kilkenny|sligo|athlone|letterkenny|dundalk|drogheda|kildare|wicklow|meath|louth"
         "|wexford|carlow|laois|offaly|westmeath|longford|roscommon|mayo|donegal|leitrim|cavan|monaghan|clare|tipperary|kerry"
         "|tralee|killarney|ennis|shannon|naas|maynooth|leixlip|celbridge|newbridge|bray|greystones|navan|ashbourne|swords"
         "|tullamore|portlaoise|mullingar|clonmel|castlebar|ballina|westport|tuam|cobh|mallow|ringaskiddy|little island"
         "|carrigtwohill|midleton|bandon|thurles|nenagh|enniscorthy|new ross|arklow|gorey|balbriggan|skerries|malahide")
DUBLIN = ("dublin|sandyford|dun laoghaire|dún laoghaire|swords|blanchardstown|tallaght|ballsbridge|cherrywood|leopardstown"
          "|citywest|clondalkin|sandymount|ringsend|smithfield|docklands|grand canal|ifsc|ballymount|damastown|ballycoolin"
          "|santry|dundrum|stillorgan|blackrock|clonskeagh|finglas|parkwest|park west|malahide|balbriggan|skerries|lucan")
NORTH = "northern ireland|belfast|derry|londonderry|lisburn|newry|antrim|armagh|craigavon|coleraine|bangor|omagh|enniskillen"
UK = ("united kingdom|uk|u\\.k\\.|gb|gbr|great britain|england|scotland|wales|london|manchester|birmingham|leeds|bristol|edinburgh"
      "|glasgow|liverpool|cambridge|oxford|cardiff|sheffield|nottingham|reading|brighton|newcastle|milton keynes|" + NORTH)
# A Dublin that is not in Ireland: "Dublin, CA", "Dublin, OH, United States", "US-GA-Dublin". State codes only after a
# comma or a bracket and in capitals, so "Co. Dublin" and the word "or" stay Irish.
FAR = re.compile(r"\bUS-[A-Z]{2}\b|[,(]\s*(?:A[LKZR]|C[AOT]|D[CE]|FL|GA|HI|I[DLNA]|K[SY]|LA|M[EDAINSOT]|N[EVHJMYCD]|O[HKR]|PA|RI"
                 r"|S[CD]|T[NX]|UT|V[TA]|W[AVIY]|ON|BC|AB|QC|NSW|VIC|QLD)\b|\bUSA?\b")
FAR_WORDS = re.compile(r"(?i)united states|\bcanada\b|\baustralia\b|new zealand|south africa|\b(?:california|ohio|georgia|virginia|texas"
                       r"|pennsylvania|new hampshire|new york|new jersey|massachusetts|illinois|michigan|florida|ontario|new south wales)\b")
FAR_LAND = re.compile(r"(?i)united states|\bUSA\b|\bcanada\b|\baustralia\b")
# "Virginia, Co. Cavan" is a town in Ireland: a text that says so is only somewhere else when it also names the country
HOME = re.compile(rf"(?i)(?<!northern )\b(?:ireland|éire|irl)\b|\bco(?:\.|unty)\s*(?:{IRISH})\b")
# Words that say how, not where: alone they leave the place unknown.
VAGUE = re.compile(r"(?i)\b(?:remote|distributed|hybrid|on-?\s?site|office|in|or|and|fully|home|based|work|from|wfh|flexible|multiple|various|several"
                   r"|locations?|cities|countries|anywhere|global|worldwide|field|tbc|tbd|n/?a|see|description|with|travel|\d+)\b|[\W_]+")
EUROPE = r"europe|european union|\beu\b|emea|\beea\b"
STATES = ("alabama|alaska|arizona|arkansas|california|colorado|connecticut|delaware|florida|georgia|hawaii|idaho|illinois|indiana|iowa|kansas|kentucky|louisiana|maine|maryland|massachusetts|michigan"
          "|minnesota|mississippi|missouri|montana|nebraska|nevada|new hampshire|new jersey|new mexico|new york|north carolina|north dakota|ohio|oklahoma|oregon|pennsylvania|rhode island|south carolina"
          "|south dakota|tennessee|texas|utah|vermont|virginia|washington|west virginia|wisconsin|wyoming|district of columbia")
# "Austin, TX": a comma, then the two capitals of a state. Some are also the code of a country: "Berlin, DE", "Pune, IN"
STATE = r", ?(?-i:A[LKZR]|C[AOT]|D[CE]|FL|GA|HI|I[DLNA]|K[SY]|LA|M[EDAINSOT]|N[EVHJMYCD]|O[HKR]|PA|RI|S[CD]|T[NX]|UT|V[TA]|W[AVIY])\b"
NOT_STATE = (r"\b(?:berlin|munich|münchen|hamburg|frankfurt|cologne|köln|stuttgart|bangalore|bengaluru|mumbai|delhi|hyderabad|pune|chennai|gurgaon|gurugram|noida|kolkata|tel aviv|jerusalem|haifa|herzliya"
             r"|jakarta|casablanca|rabat|tunis|bogot[aá]|medell[ií]n|buenos aires|toronto|vancouver|montr[eé]al|ottawa|calgary|waterloo|canada|india|germany|israel|colombia|argentina|(?<!new )mexico|tbilisi)\b")

PRESETS = {
    "ireland": {"title": "Ireland", "yes": rf"(?<!northern )\b(?:ireland|éire|eire|irl)\b|\b(?:{IRISH}|{DUBLIN})\b", "no": NORTH, "far": True},
    "dublin": {"title": "Dublin", "yes": rf"\b(?:{DUBLIN})\b", "no": "", "far": True},
    "cork": {"title": "Cork", "yes": r"\b(?:cork|cobh|mallow|ringaskiddy|little island|carrigtwohill|midleton|bandon)\b", "no": "", "far": True},
    "northern ireland": {"title": "Northern Ireland", "yes": rf"\b(?:{NORTH})\b", "no": "", "far": False},
    "united kingdom": {"title": "United Kingdom", "yes": rf"\b(?:{UK})\b", "no": "", "far": True},
    "london": {"title": "London", "yes": r"\blondon\b", "no": "", "far": True},
    "united states": {"title": "United States", "yes": rf"\bunited states\b|(?-i:\bUSA?\b)|\bu\.s\.a?\b|\b(?:{STATES})\b|{STATE}|\b(?:nyc|san francisco|bay area|los angeles|chicago|boston|seattle|austin)\b", "no": NOT_STATE, "far": False},
    "remote in europe": {"title": "Remote in Europe", "yes": rf"(?:{EUROPE})", "no": "", "far": False},
    "anywhere": {"title": "Anywhere", "yes": r"", "no": "", "far": False},
}
SAME = {"uk": "united kingdom", "great britain": "united kingdom", "usa": "united states", "us": "united states", "united states of america": "united states", "republic of ireland": "ireland", "ie": "ireland",
        "remote europe": "remote in europe", "remote emea": "remote in europe", "emea": "remote in europe",
        "europe": "remote in europe", "any": "anywhere", "worldwide": "anywhere", "everywhere": "anywhere"}


def _key(word):
    w = " ".join(str(word or "").lower().split())
    return SAME.get(w, w)


def _word(text, word):
    return bool(re.search(rf"(?<!\w){re.escape(word)}(?!\w)", text, re.I))


def _far(part):
    """Is this Dublin (London, Cork ...) one on another continent?"""
    if HOME.search(part):
        return bool(FAR_LAND.search(part))
    return bool(FAR.search(part) or FAR_WORDS.search(part))


def _one(part, word):
    """Does one place ("Dublin 2, Ireland") match one wanted word?"""
    p = PRESETS.get(_key(word))
    if not p:
        return _word(part, " ".join(str(word).split()))
    if not p["yes"]:
        return True
    if not re.search(p["yes"], part, re.I):
        return False
    if p["no"] and re.search(rf"\b(?:{p['no']})\b", part, re.I) and not (p["title"] == "United States" and re.search(r"(?i)united states|\bUSA\b", part)):
        return False
    return not (p["far"] and _far(part))


def parts(place):
    """A place text can name several places: "Dublin / London", "Dublin; Cork", "Dublin or Remote"."""
    return [x.strip() for x in re.split(r"\s*(?:/|;|\||•|·|\n|\bor\b)\s*", str(place or "")) if x.strip()]


def vague(place):
    """True when the text names no place: empty, "Remote", "Hybrid", "2 Locations"."""
    return not VAGUE.sub("", str(place or ""))


def everywhere(want):
    return not [w for w in (want or []) if str(w).strip()] or any(_key(w) == "anywhere" for w in want)


def fits(place, want=(), skip=()):
    """True when any of the job's places is wanted, False when none is, None when the text does not say."""
    here = parts(place)
    clear = [p for p in here if not vague(p)]
    left = [p for p in clear if not any(_one(p, w) for w in (skip or []) if str(w).strip())]
    if clear and not left:
        return False
    if everywhere(want):
        return True
    if not clear:
        return None
    if any(_one(p, w) for p in left for w in want if str(w).strip()):
        return True
    # "Remote, Europe" names no country a person must be in: unknown for a project that wants one country
    if all(not re.sub(rf"(?i){EUROPE}", "", VAGUE.sub(" ", p)).strip() for p in left):
        return None
    return False


def title(word):
    p = PRESETS.get(_key(word))
    return p["title"] if p else str(word)


def names():
    """The areas a form can offer."""
    return [p["title"] for p in PRESETS.values()]
