"""Hard eligibility gates: things that make a job impossible to take no matter how
well the skills match (citizenship, security clearance, no visa sponsorship,
country, on-site). Detected locally from the posting text with regular
expressions, so no API call is needed and existing jobs are covered without
re-extraction. Compared against the user's profile facts; an unset fact gives
"unknown", never a dealbreaker."""

import re
from dataclasses import dataclass
from datetime import date

from ingestion.base import strip_html

# --- Profile facts ------------------------------------------------------------------
# key -> (label, kind). kind "bool" stores True/False; "list" stores a list of strings.
PROFILE_FIELDS = {
    "us_citizen": ("I am a U.S. citizen", "bool"),
    "has_clearance": ("I hold an active U.S. security clearance", "bool"),
    "needs_sponsorship": ("I need visa sponsorship now or in the future", "bool"),
    "onsite_ok": ("I can work on-site or hybrid", "bool"),
    "work_countries": ("Countries I can work in", "list"),
}

# --- Detection ----------------------------------------------------------------------

# Citizenship, clearance and sponsorship are read one sentence at a time, on text from
# _normalize() ("U.S." becomes "US", curly apostrophes become straight), so a "not" only
# affects its own sentence: "U.S. citizenship is not required" is not a dealbreaker.
_US_CITIZEN = r"(?:US|United States|American)\s+citizen(?:s|ship)?"
_CITIZENSHIP_RE = re.compile(
    rf"\b{_US_CITIZEN}\b[^;]{{0,60}}?\b(?:required|requirement|must|only|mandatory)\b"
    rf"|\b(?:must|required\s+to)\s+(?:be|hold|have|possess)\b[^;]{{0,30}}?\b(?:{_US_CITIZEN}|US\s+persons?)\b"
    rf"|\b(?:requires?|required:?|only|(?:limited|restricted|open\s+only)\s+to)\s+(?:an?\s+)?(?:{_US_CITIZEN}|US\s+persons?)\b"
    r"|\bUS\s+persons?\s+(?:only|required)\b"
    r"|\bcitizenship\s+(?:is\s+)?required\b",
    re.IGNORECASE,
)
# The posting also takes permanent residents, so "not a citizen" alone doesn't rule you out.
_PERMANENT_RESIDENT_RE = re.compile(r"\bpermanent\s+residen\w+|\bgreen\s+card|\bUS\s+persons?\b", re.IGNORECASE)

_CLEARANCE_TERM = r"(?:security\s+clearance|secret\s+clearance|top\s+secret|TS/SCI|public\s+trust|clearance)"
_CLEARANCE_RE = re.compile(
    rf"\b(?:active|current|existing|possess(?:ion\s+of)?|obtain|maintain|eligib\w*\s+(?:for|to\s+obtain))\b[^;]{{0,60}}?"
    rf"\b(?:security\s+clearance|top\s+secret|TS/SCI|secret\s+clearance|public\s+trust\s+clearance)\b"
    rf"|\b(?:security\s+clearance|top\s+secret|TS/SCI)\b[^;]{{0,40}}?\b(?:required|must|obtain)\b"
    rf"|\b(?:must|requires?)\b[^;]{{0,60}}?\b(?:security\s+clearance|top\s+secret|TS/SCI|secret\s+clearance)\b"
    # The word alone ("customs clearance", "fits and clearances") only counts when you must hold one.
    r"|\bactive\s+(?:[\w()/.-]+\s+){0,6}?clearance\b"
    r"|\b(?:must|requires?)\s+(?:\w+\s+){0,4}?(?:have|hold|possess|obtain|maintain)\s+(?:[\w/-]+\s+){0,4}?clearance\b",
    re.IGNORECASE,
)
_CAN_OBTAIN_RE = re.compile(r"\b(?:obtain|eligib)", re.IGNORECASE)

# "... is not required", "we don't require ...", "no clearance needed"
_NOT_NEEDED_RE = re.compile(
    r"\b(?:not|never|isn't|aren't|don't|doesn't)\s+(?:\w+\s+){0,2}?(?:require[ds]?|requirement|necessary|needed|need|mandatory)\b"
    rf"|\bno\s+(?:\w+\s+){{0,3}}?(?:citizenship|{_CLEARANCE_TERM})\b",
    re.IGNORECASE,
)
# "... is a plus", unless the sentence also requires something ("TS/SCI required, polygraph preferred")
_OPTIONAL_RE = re.compile(r"^(?!.*\b(?:required|requires|must)\b).*\b(?:preferred|a\s+plus|nice[- ]to[- ]have|bonus)\b", re.IGNORECASE)
# Equal-opportunity text mentions citizenship without asking for it.
_EQUAL_OPPORTUNITY_RE = re.compile(
    r"\b(?:regardless|without\s+regard|discriminat\w+|equal\s+opportunity|protected\s+(?:class|status|characteristic)\w*)\b",
    re.IGNORECASE,
)

# Business uses of the word that have nothing to do with visas.
_OTHER_SPONSOR_RE = re.compile(
    r"\b(?:executive|exec|c-level|senior|leadership|business|project|program|stakeholder|event|community|clinical|study|"
    r"corporate|financial|customer|client)\s+sponsor\w*",
    re.IGNORECASE,
)
# The refusal and "sponsor" have to belong together: nothing between them may start a new
# thought ("if you don't have a visa, we will sponsor one").
_NO_SPONSORSHIP_RE = re.compile(
    r"\b(?:unable|not|cannot|can't|won't|don't|doesn't|isn't|aren't|never|no|without|nor|neither)\b"
    r"(?:(?!\b(?:but|however|will|can|only|we|if|please)\b)[^;]){0,200}?\bsponsor\w*"
    r"|\bsponsor\w*\b[^;]{0,60}?\b(?:unavailable|cannot|can't|won't|isn't|not\s+(?:\w+\s+)?"
    r"(?:available|offered|provided|be|considered|possible|supported|eligible|something))\b"
    r"|\bsponsorship\s*[:-]\s*no\b",
    re.IGNORECASE,
)
# "We may not be able to support H-1B sponsorship": ask, don't rule the job out.
_HEDGED_RE = re.compile(r"\b(?:may|might)\s+not\b|\bnot\s+(?:all|every|always)\b|\bcase[- ]by[- ]case\b", re.IGNORECASE)
_SPONSORSHIP_OFFERED_RE = re.compile(
    r"\b(?:will|can|do|we|also|able\s+to|happy\s+to|glad\s+to|open\s+to|willing\s+to)\s+(?:provide\s+|offer\s+|consider\s+)?"
    r"(?:visa\s+|H-?1B\s+|immigration\s+)?sponsor(?:s|ing|ship)?\b"
    r"|\b(?:visa|H-?1B|immigration)\s+sponsorship\s+(?:is\s+)?(?:available|provided|offered|possible)\b"
    r"|\b(?:offers?|provides?)\s+(?:visa|H-?1B|immigration)\s+sponsorship\b"
    r"|^\W*visa\s+sponsorship[^\w:]*$",  # a line in a benefits list
    re.IGNORECASE,
)
_VISA_CONTEXT_RE = re.compile(r"\b(?:visas?|H-?1B|immigration|work\s+(?:permit|authori[sz]ation)|sponsorship|candidates?)\b", re.IGNORECASE)

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?;])\s+|\s*\n\s*")


def _normalize(text: str) -> str:
    text = text.replace("’", "'").replace("‘", "'")
    return re.sub(r"\bU\.\s?S\.(?:\s?A\.)?|\bUSA\b", "US", text)


def _sentences(text: str) -> list[str]:
    return [s for s in _SENTENCE_SPLIT_RE.split(_normalize(text)) if s]


def _requires_citizenship(sentence: str) -> re.Match | None:
    if _NOT_NEEDED_RE.search(sentence) or _OPTIONAL_RE.search(sentence) or _EQUAL_OPPORTUNITY_RE.search(sentence):
        return None
    return _CITIZENSHIP_RE.search(sentence)


def _requires_clearance(sentence: str) -> re.Match | None:
    # "Not required to start, but you must be able to obtain one" still rules people out.
    if _NOT_NEEDED_RE.search(sentence) and not _CAN_OBTAIN_RE.search(sentence) or _OPTIONAL_RE.search(sentence):
        return None
    return _CLEARANCE_RE.search(sentence)


def _refuses_sponsorship(sentence: str) -> re.Match | None:
    return _NO_SPONSORSHIP_RE.search(_OTHER_SPONSOR_RE.sub(" ", sentence))


def _offers_sponsorship(sentence: str) -> re.Match | None:
    sentence = _OTHER_SPONSOR_RE.sub(" ", sentence)
    if _refuses_sponsorship(sentence) or not _VISA_CONTEXT_RE.search(sentence):
        return None
    return _SPONSORSHIP_OFFERED_RE.search(sentence)


_ONSITE_RE = re.compile(
    r"\b(?:on-?site|in[- ]office|in[- ]person)\b[^.\n]{0,50}?\b(?:required|must|days?\s+(?:a|per)\s+week|full[- ]time)\b"
    r"|\b(?:must|required\s+to|expected\s+to)\s+(?:work|be)\s+(?:on-?site|in\s+(?:the\s+|our\s+)?office|in[- ]person)\b"
    r"|\bhybrid\b[^.\n]{0,40}?\b\d\s+days?\b",
    re.IGNORECASE,
)

_MONTHS = ("january february march april may june july august september october november december").split()
_START_BY_RE = re.compile(
    r"\b(?:start|begin|join|available)\w*\b[^\n]{0,50}?\b(?:by|before|prior\s+to|no\s+later\s+than|on\s+or\s+before)\s+"
    r"(?P<month>" + "|".join(_MONTHS) + r"|jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec)\.?\s+"
    r"(?P<day>\d{1,2})(?:st|nd|rd|th)?,?\s+(?P<year>20\d{2})",
    re.IGNORECASE,
)

_US_STATE_CODES = (
    "AL|AK|AZ|AR|CA|CO|CT|DE|FL|GA|HI|ID|IL|IN|IA|KS|KY|LA|ME|MD|MA|MI|MN|MS|MO|MT|NE|NV|NH|NJ|NM|NY|NC|ND|OH|OK|OR|PA|"
    "RI|SC|SD|TN|TX|UT|VT|VA|WA|WV|WI|WY|DC"
)
_US_STATE_CODE_RE = re.compile(rf",\s*({_US_STATE_CODES})\b")  # case-sensitive: "Portland, OR", not "this, or that"
_US_PLACE_RE = re.compile(
    r"\b(united states|usa|u\.s\.a?\.?|us|namer|north america|"
    r"alabama|alaska|arizona|arkansas|california|colorado|connecticut|delaware|florida|georgia|hawaii|idaho|"
    r"illinois|indiana|iowa|kansas|kentucky|louisiana|maine|maryland|massachusetts|michigan|minnesota|"
    r"mississippi|missouri|montana|nebraska|nevada|new hampshire|new jersey|new mexico|new york|north carolina|"
    r"north dakota|ohio|oklahoma|oregon|pennsylvania|rhode island|south carolina|south dakota|tennessee|texas|"
    r"utah|vermont|virginia|washington|west virginia|wisconsin|wyoming|district of columbia|"
    r"san francisco|bay area|los angeles|seattle|boston|austin|chicago|denver|atlanta|miami|pittsburgh|"
    r"phoenix|tempe|scottsdale|san diego|san jose|palo alto|mountain view|nyc|sf)\b",
    re.IGNORECASE,
)
# country -> pattern; checked when a job's location doesn't look like the U.S.
FOREIGN_MARKERS = {
    "United Kingdom": r"\b(united kingdom|uk|england|london|manchester|edinburgh|scotland)\b",
    "India": r"\b(india|bengaluru|bangalore|mumbai|pune|hyderabad|delhi|gurgaon|gurugram|chennai|noida)\b",
    "Canada": r"\b(canada|toronto|vancouver|montreal|ottawa|calgary)\b",
    "Germany": r"\b(germany|berlin|munich|hamburg|frankfurt)\b",
    "France": r"\b(france|paris)\b",
    "Ireland": r"\b(ireland|dublin)\b",
    "Netherlands": r"\b(netherlands|amsterdam)\b",
    "Spain": r"\b(spain|madrid|barcelona)\b",
    "Italy": r"\b(italy|milan|rome)\b",
    "Portugal": r"\b(portugal|lisbon|porto)\b",
    "Switzerland": r"\b(switzerland|zurich|zürich|geneva|lausanne)\b",
    "Austria": r"\b(austria|vienna)\b",
    "Belgium": r"\b(belgium|brussels)\b",
    "Sweden": r"\b(sweden|stockholm)\b",
    "Denmark": r"\b(denmark|copenhagen)\b",
    "Norway": r"\b(norway|oslo)\b",
    "Finland": r"\b(finland|helsinki)\b",
    "Poland": r"\b(poland|warsaw|krakow)\b",
    "Czechia": r"\b(czechia|czech republic|prague)\b",
    "Romania": r"\b(romania|bucharest)\b",
    "Israel": r"\b(israel|tel aviv)\b",
    "United Arab Emirates": r"\b(united arab emirates|uae|dubai|abu dhabi)\b",
    "Saudi Arabia": r"\b(saudi arabia|riyadh)\b",
    "Morocco": r"\b(morocco|casablanca)\b",
    "Singapore": r"\bsingapore\b",
    "South Korea": r"\b(south korea|korea|seoul)\b",
    "Japan": r"\b(japan|tokyo)\b",
    "China": r"\b(china|beijing|shanghai|shenzhen|hong kong)\b",
    "Taiwan": r"\b(taiwan|taipei)\b",
    "Philippines": r"\b(philippines|manila)\b",
    "Australia": r"\b(australia|sydney|melbourne)\b",
    "Brazil": r"\b(brazil|são paulo|sao paulo)\b",
    "Mexico": r"\b(mexico|ciudad de méxico|guadalajara)\b",
    "Argentina": r"\b(argentina|buenos aires)\b",
    "Colombia": r"\b(colombia|bogot[aá])\b",
    "Europe": r"\b(emea|europe|eu remote|remote[- ]eu)\b",
    "Asia-Pacific": r"\b(apac|asia)\b",
    "Latin America": r"\b(latam|latin america)\b",
}
_FOREIGN_RES = {name: re.compile(p, re.IGNORECASE) for name, p in FOREIGN_MARKERS.items()}
# Two-letter country codes that are also U.S. state codes: "Berlin, DE" is not Delaware.
_CODE_COUNTRIES = {"DE": "Germany", "IN": "India", "CA": "Canada", "IL": "Israel", "CO": "Colombia", "AR": "Argentina", "MA": "Morocco"}
_REGION_COUNTRIES = {
    "Europe": {
        "united kingdom", "germany", "france", "ireland", "netherlands", "spain", "italy", "portugal", "switzerland",
        "austria", "belgium", "sweden", "denmark", "norway", "finland", "poland", "czechia", "romania",
    },
    "Asia-Pacific": {"india", "singapore", "south korea", "japan", "china", "taiwan", "philippines", "australia"},
    "Latin America": {"brazil", "mexico", "argentina", "colombia"},
}
_COUNTRY_ALIASES = {
    "us": "united states", "usa": "united states", "america": "united states", "united states of america": "united states",
    "uk": "united kingdom", "great britain": "united kingdom", "britain": "united kingdom", "england": "united kingdom",
    "uae": "united arab emirates", "czech republic": "czechia", "korea": "south korea",
}


def _country_key(name: str) -> str:
    key = " ".join(name.lower().replace(".", "").split())
    return _COUNTRY_ALIASES.get(key, key)


@dataclass
class Gate:
    # citizenship | clearance | no_sponsorship | sponsorship_mixed | sponsorship_offered | location | onsite | start_date
    kind: str
    evidence: str
    deadline: date | None = None
    places: tuple[str, ...] = ()  # countries or regions, for "location"


@dataclass
class GateResult:
    kind: str
    status: str  # "blocker" | "warning" | "ok" | "unknown"
    message: str


def _evidence(match: re.Match, text: str, width: int = 70) -> str:
    start = max(0, match.start() - 20)
    snippet = " ".join(text[start : match.end() + width].split())
    return ("…" if start else "") + snippet[: width + 60]


def _sentence_evidence(match: re.Match, sentence: str) -> str:
    if len(sentence) <= 200:
        return " ".join(sentence.split())
    start = max(0, match.start() - 20)
    return ("…" if start else "") + " ".join(sentence[start : match.end() + 40].split())


def job_countries(location: str | None) -> tuple[bool, list[str]]:
    """(looks like the U.S., foreign countries/regions named) for a location string."""
    location = location or ""
    foreign = [name for name, pattern in _FOREIGN_RES.items() if pattern.search(location)]
    us = bool(_US_PLACE_RE.search(location))
    if not us:
        us = any(_CODE_COUNTRIES.get(code) not in foreign for code in _US_STATE_CODE_RE.findall(location))
    return us, foreign


def detect_gates(raw_text: str | None, location: str | None, remote_flag: bool = False) -> list[Gate]:
    text = raw_text or ""
    if "<" in text:  # rows saved before the HTML-stripping fix still hold markup
        text = strip_html(text)
    gates: list[Gate] = []

    found: dict[str, str] = {}  # kind -> evidence from the first sentence that shows it
    for sentence in _sentences(text):
        for kind, detect in (
            ("citizenship", _requires_citizenship),
            ("clearance", _requires_clearance),
            ("no_sponsorship", _refuses_sponsorship),
            ("sponsorship_offered", _offers_sponsorship),
        ):
            if kind not in found:
                match = detect(sentence)
                if match:
                    if kind == "no_sponsorship" and _HEDGED_RE.search(sentence):
                        kind = "sponsorship_mixed"
                    found.setdefault(kind, _sentence_evidence(match, sentence))
    if "no_sponsorship" in found and "sponsorship_offered" in found:
        # "We sponsor visas, but not for every role": worth a look, not a dealbreaker.
        found["sponsorship_mixed"] = f"{found.pop('sponsorship_offered')} / {found.pop('no_sponsorship')}"
    elif "sponsorship_mixed" in found:
        if "no_sponsorship" in found:
            del found["sponsorship_mixed"]  # a flat refusal elsewhere settles it
        found.pop("sponsorship_offered", None)
    gates.extend(Gate(kind, evidence) for kind, evidence in found.items())

    match = _ONSITE_RE.search(text)
    if match:
        gates.append(Gate("onsite", _evidence(match, text)))

    match = _START_BY_RE.search(text)
    if match:
        month_word = match.group("month").lower()[:3]
        month = [m[:3] for m in _MONTHS].index(month_word) + 1
        try:
            deadline = date(int(match.group("year")), month, int(match.group("day")))
        except ValueError:
            deadline = None
        if deadline:
            gates.append(Gate("start_date", _evidence(match, text), deadline))

    us, foreign = job_countries(location)
    if foreign and not us:
        gates.append(Gate("location", f"{location} ({', '.join(foreign)})", places=tuple(foreign)))
    if remote_flag or "remote" in (location or "").lower():
        gates = [g for g in gates if g.kind != "onsite"]
    return gates


def is_gate_text(text: str) -> bool:
    """A requirement that is really an eligibility rule (citizenship, clearance,
    sponsorship, a start-by date). These are judged as gates, not scored as skills."""
    return bool(
        _START_BY_RE.search(text)
        or any(
            _requires_citizenship(s) or _requires_clearance(s) or _refuses_sponsorship(s) for s in _sentences(text)
        )
        or re.search(r"\b(security clearance|work authori[sz]ation|authori[sz]ed to work|visa sponsorship)\b", text, re.I)
    )


def evaluate_gates(gates: list[Gate], profile: dict, today: date | None = None) -> list[GateResult]:
    today = today or date.today()
    results = []
    countries = {_country_key(c) for c in profile.get("work_countries") or []}
    for gate in gates:
        if gate.kind == "citizenship":
            value = profile.get("us_citizen")
            if value is None:
                status = "unknown"
            elif value:
                status = "ok"
            elif _PERMANENT_RESIDENT_RE.search(gate.evidence) and not profile.get("needs_sponsorship"):
                status = "warning"  # you may be a permanent resident; the profile doesn't record it
            else:
                status = "blocker"
            results.append(GateResult("citizenship", status, f"U.S. citizenship required: {gate.evidence}"))
        elif gate.kind == "clearance":
            value = profile.get("has_clearance")
            if value:
                status = "ok"
            elif profile.get("us_citizen") is False:
                status = "blocker"  # a clearance needs U.S. citizenship
            elif value is False:
                status = "warning" if re.search(r"\b(obtain|eligib)", gate.evidence, re.I) else "blocker"
            else:
                status = "unknown"
            results.append(GateResult("clearance", status, f"Security clearance: {gate.evidence}"))
        elif gate.kind == "no_sponsorship":
            value = profile.get("needs_sponsorship")
            status = "unknown" if value is None else ("blocker" if value else "ok")
            results.append(GateResult("sponsorship", status, f"No visa sponsorship: {gate.evidence}"))
        elif gate.kind == "sponsorship_mixed":
            value = profile.get("needs_sponsorship")
            status = "unknown" if value is None else ("warning" if value else "ok")
            results.append(GateResult("sponsorship", status, f"Sponsorship may not be available, ask: {gate.evidence}"))
        elif gate.kind == "sponsorship_offered":
            results.append(GateResult("sponsorship", "ok", f"Sponsorship mentioned: {gate.evidence}"))
        elif gate.kind == "location":
            allowed = any(
                _country_key(place) in countries or _REGION_COUNTRIES.get(place, set()) & countries for place in gate.places
            )
            status = "unknown" if not countries else ("ok" if allowed else "blocker")
            label = "Location outside your countries" if status == "blocker" else "Location outside the U.S."
            results.append(GateResult("location", status, f"{label}: {gate.evidence}"))
        elif gate.kind == "start_date":
            if gate.deadline < today:
                results.append(GateResult("start_date", "blocker", f"Start date has passed ({gate.deadline:%b %d, %Y}): {gate.evidence}"))
            else:
                results.append(GateResult("start_date", "warning", f"Must start by {gate.deadline:%b %d, %Y}: {gate.evidence}"))
        elif gate.kind == "onsite":
            value = profile.get("onsite_ok")
            status = "unknown" if value is None else ("ok" if value else "warning")
            results.append(GateResult("onsite", status, f"On-site or hybrid: {gate.evidence}"))
    return results


def assess_job(raw_text: str | None, location: str | None, remote_flag, profile: dict) -> tuple[str, list[GateResult]]:
    """(worst status, every gate result) for one job against the profile."""
    results = evaluate_gates(detect_gates(raw_text, location, bool(remote_flag)), profile)
    return worst_status(results), results


def worst_status(results: list[GateResult]) -> str:
    """'blocker' > 'warning' > 'unknown' > 'ok'; 'ok' when there are no gates."""
    order = {"blocker": 3, "warning": 2, "unknown": 1, "ok": 0}
    return max((r.status for r in results), key=lambda s: order[s], default="ok")
