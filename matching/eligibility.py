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

_CITIZENSHIP_RE = re.compile(
    r"\b(?:U\.?S\.?|United States|American)\s+citizen(?:ship)?\b[^\n]{0,60}?\b(?:required|requirement|must|only|mandatory)\b"
    r"|\bmust\s+be\s+(?:a\s+)?(?:U\.?S\.?|United States)\s+citizen"
    r"|\b(?:requires?|required)\s+(?:U\.?S\.?|United States)\s+citizenship"
    r"|\bcitizenship\s+(?:is\s+)?required\b",
    re.IGNORECASE,
)
_CLEARANCE_RE = re.compile(
    # [^\n], not [^.\n]: "U.S." has periods inside the phrase.
    r"\b(?:active|current|existing|possess(?:ion of)?|obtain|maintain|eligib\w*\s+(?:for|to\s+obtain))\b[^\n]{0,60}?"
    r"\b(?:security\s+clearance|top\s+secret|TS/SCI|secret\s+clearance)\b"
    r"|\b(?:security\s+clearance|top\s+secret|TS/SCI)\b[^\n]{0,40}?\b(?:required|must)\b",
    re.IGNORECASE,
)
_NO_SPONSORSHIP_RE = re.compile(
    r"\b(?:unable|not\s+able|cannot|can't|can\s+not|do(?:es)?\s+not|don't|doesn't|will\s+not|won't|not)\s+"
    r"(?:to\s+)?(?:currently\s+)?(?:provide|offer|support|sponsor)\w*\s*(?:any\s+)?(?:employment\s+)?(?:visa\s+|work\s+)?sponsor"
    r"|\b(?:unable|not\s+able|cannot|can't|can\s+not|will\s+not|won't|do(?:es)?\s+not|don't|doesn't)\s+"
    r"(?:to\s+)?(?:currently\s+)?sponsor"
    r"|\bsponsorship\s+(?:is\s+)?(?:not|un)\s*available\b"
    r"|\bno\s+(?:visa\s+)?sponsorship\b"
    r"|\bwithout\s+(?:the\s+need\s+for\s+)?(?:current\s+or\s+future\s+|future\s+)?(?:visa\s+|employer\s+)?sponsorship\b"
    r"|\bnot\s+(?:able\s+to\s+)?sponsor\b",
    re.IGNORECASE,
)
_SPONSORSHIP_OFFERED_RE = re.compile(
    r"\b(?:will|can|able\s+to|happy\s+to|we)\s+(?:provide\s+)?sponsor\w*\b(?!\s+(?:is|are)\s+not)"
    r"|\bvisa\s+sponsorship\s+(?:is\s+)?(?:available|provided|offered)\b",
    re.IGNORECASE,
)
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

US_MARKERS = re.compile(
    r"\b(united states|usa|u\.s\.a?\.?|us|namer|north america|remote[- ]us|us[- ]remote|"
    r"alabama|alaska|arizona|arkansas|california|colorado|connecticut|delaware|florida|georgia|hawaii|idaho|"
    r"illinois|indiana|iowa|kansas|kentucky|louisiana|maine|maryland|massachusetts|michigan|minnesota|"
    r"mississippi|missouri|montana|nebraska|nevada|new hampshire|new jersey|new mexico|new york|north carolina|"
    r"north dakota|ohio|oklahoma|oregon|pennsylvania|rhode island|south carolina|south dakota|tennessee|texas|"
    r"utah|vermont|virginia|washington|west virginia|wisconsin|wyoming|district of columbia|"
    r"san francisco|bay area|los angeles|seattle|boston|austin|chicago|denver|atlanta|miami|pittsburgh|"
    r"phoenix|tempe|scottsdale|san diego|san jose|palo alto|mountain view|nyc|sf|"
    r"[A-Z][a-z]+,\s*(?:AL|AK|AZ|AR|CA|CO|CT|DE|FL|GA|HI|ID|IL|IN|IA|KS|KY|LA|ME|MD|MA|MI|MN|MS|MO|MT|NE|NV|NH|NJ|NM|NY|NC|ND|OH|OK|OR|PA|RI|SC|SD|TN|TX|UT|VT|VA|WA|WV|WI|WY|DC))\b",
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
    "Poland": r"\b(poland|warsaw|krakow)\b",
    "Israel": r"\b(israel|tel aviv)\b",
    "Singapore": r"\bsingapore\b",
    "Australia": r"\b(australia|sydney|melbourne)\b",
    "Japan": r"\b(japan|tokyo)\b",
    "Brazil": r"\b(brazil|são paulo|sao paulo)\b",
    "Mexico": r"\b(mexico|ciudad de méxico|guadalajara)\b",
    "Europe": r"\b(emea|europe|eu remote|remote[- ]eu)\b",
    "Asia-Pacific": r"\b(apac|asia)\b",
    "Latin America": r"\b(latam|latin america)\b",
}
_FOREIGN_RES = {name: re.compile(p, re.IGNORECASE) for name, p in FOREIGN_MARKERS.items()}


@dataclass
class Gate:
    kind: str  # citizenship | clearance | no_sponsorship | sponsorship_offered | location | onsite | start_date
    evidence: str
    deadline: date | None = None


@dataclass
class GateResult:
    kind: str
    status: str  # "blocker" | "warning" | "ok" | "unknown"
    message: str


def _evidence(match: re.Match, text: str, width: int = 70) -> str:
    start = max(0, match.start() - 20)
    snippet = " ".join(text[start : match.end() + width].split())
    return ("…" if start else "") + snippet[: width + 60]


def job_countries(location: str | None) -> tuple[bool, list[str]]:
    """(looks like the U.S., foreign countries/regions named) for a location string."""
    location = location or ""
    us = bool(US_MARKERS.search(location))
    foreign = [name for name, pattern in _FOREIGN_RES.items() if pattern.search(location)]
    return us, foreign


def detect_gates(raw_text: str | None, location: str | None, remote_flag: bool = False) -> list[Gate]:
    text = raw_text or ""
    if "<" in text:  # rows saved before the HTML-stripping fix still hold markup
        text = strip_html(text)
    gates: list[Gate] = []
    for kind, pattern in (
        ("citizenship", _CITIZENSHIP_RE),
        ("clearance", _CLEARANCE_RE),
        ("no_sponsorship", _NO_SPONSORSHIP_RE),
        ("onsite", _ONSITE_RE),
    ):
        match = pattern.search(text)
        if match:
            gates.append(Gate(kind, _evidence(match, text)))
    if not any(g.kind == "no_sponsorship" for g in gates):
        match = _SPONSORSHIP_OFFERED_RE.search(text)
        if match:
            gates.append(Gate("sponsorship_offered", _evidence(match, text)))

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
        gates.append(Gate("location", f"{location} ({', '.join(foreign)})"))
    if remote_flag or "remote" in (location or "").lower():
        gates = [g for g in gates if g.kind != "onsite"]
    return gates


def is_gate_text(text: str) -> bool:
    """A requirement that is really an eligibility rule (citizenship, clearance,
    sponsorship, a start-by date). These are judged as gates, not scored as skills."""
    return bool(
        _START_BY_RE.search(text)
        or _CITIZENSHIP_RE.search(text)
        or _CLEARANCE_RE.search(text)
        or _NO_SPONSORSHIP_RE.search(text)
        or re.search(r"\b(security clearance|work authori[sz]ation|authori[sz]ed to work|visa sponsorship)\b", text, re.I)
    )


def evaluate_gates(gates: list[Gate], profile: dict, today: date | None = None) -> list[GateResult]:
    today = today or date.today()
    results = []
    countries = [c.lower() for c in profile.get("work_countries") or []]
    for gate in gates:
        if gate.kind == "citizenship":
            value = profile.get("us_citizen")
            status = "unknown" if value is None else ("ok" if value else "blocker")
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
        elif gate.kind == "sponsorship_offered":
            results.append(GateResult("sponsorship", "ok", f"Sponsorship mentioned: {gate.evidence}"))
        elif gate.kind == "location":
            if not countries:
                status = "unknown"
            else:
                named = gate.evidence.lower()
                status = "ok" if any(c in named for c in countries) else "blocker"
            results.append(GateResult("location", status, f"Location outside your countries: {gate.evidence}"))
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
