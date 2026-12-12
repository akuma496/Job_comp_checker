"""Degree requirements are ordinal ("Bachelor's or higher"), which keyword and
embedding matching can't express: a resume with a Master's never literally says
"Bachelor's". This module reads the minimum degree a requirement asks for and the
highest degree on a resume, and compares them."""

import re
from dataclasses import dataclass

from resume.parser import EducationEntry

BACHELOR, MASTER, DOCTORATE = 1, 2, 3
LEVEL_NAMES = {BACHELOR: "Bachelor's", MASTER: "Master's", DOCTORATE: "PhD"}

# Abbreviations are matched in capitals and kept away from their other meanings:
# "MS SQL Server" and "MS Office" are Microsoft, "200 ms" is a latency, "BA" alone is a
# business analyst. "master" needs a degree word next to it ("Scrum Master" has none).
_MICROSOFT = (
    r"(?!\s+(?:Office|SQL|Excel|Word|Teams|Azure|Access|Project|Dynamics|Windows|Visio|PowerPoint|Power|Exchange|"
    r"SharePoint|Copilot|Fabric|Graph|Intune|Entra|Suite|365)\b)"
)
_LEVEL_PATTERNS = [
    (DOCTORATE, re.compile(r"\b(?:ph\.?\s?d|doctorate|doctoral)\b", re.IGNORECASE)),
    (MASTER, re.compile(
        r"\b(?i:master['’]s|masters|master\s+(?:of|degree|in)|(?:post)?graduate\s+degree|advanced\s+degree|mba|"
        r"m\.\s?s\.|m\.?\s?sc|m\.?\s?tech|m\.?\s?eng)(?![\w-])"
        rf"|(?<!\d)(?<!\d\s)\bMS\b{_MICROSOFT}"
        r"|(?i:\bb\.?s\.?\s*/\s*m\.?s\b)"
    )),
    (BACHELOR, re.compile(
        # "B.E." needs its dots: a bare "be" is the English verb ("must be in CS").
        r"\b(?i:bachelor['’]?s?|b\.\s?s\.|b\.?\s?sc|b\.\s?a\.|b\.?\s?tech|b\.\s?e\.|undergraduate\s+degree|"
        r"4-year\s+degree|four-year\s+degree|college\s+degree|university\s+degree)(?!\w)"
        r"|\bBS\b(?=\s*(?:/|,|\(|$|or\b|and\b|in\b|degree\b|[A-Z]))"
        r"|\bBA\b(?=\s*(?:/|,|\(|or\b|in\b|degree\b))|(?<=/)BA\b"
        r"|(?i:\bb\.?s\.?\s*/\s*m\.?s\b)"
    )),
]
# "a degree in CS", but not "a high degree of ownership" or "360-degree feedback".
_DEGREE_WORD_RE = re.compile(
    r"(?<!\d[\s-])(?<!\d)\bdegree\b(?!\s+of\s+(?!bachelor|master|science|arts|engineering|doctor)\w)", re.IGNORECASE
)
_TECH_FIELD_RE = re.compile(
    r"\b(computer science|software engineering|computer engineering|electrical engineering|"
    r"information technology|data science|mathematics|statistics|physics|engineering|cs|ece|stem)\b",
    re.IGNORECASE,
)
_EQUIVALENT_EXPERIENCE_RE = re.compile(r"\bor equivalent (practical |work |professional )?experience\b", re.IGNORECASE)


@dataclass
class DegreeRequirement:
    min_level: int
    needs_technical_field: bool
    accepts_experience: bool


@dataclass
class Education:
    max_level: int  # 0 when no degree is recognized
    technical_field: bool


def _levels_in(text: str) -> list[int]:
    return [level for level, pattern in _LEVEL_PATTERNS if pattern.search(text)]


def parse_degree_requirement(text: str) -> DegreeRequirement | None:
    """None when the text isn't a degree requirement. A list of degrees ("BS, MS, or
    PhD in CS") is an OR, so the lowest one is the minimum."""
    if not text:
        return None
    levels = _levels_in(text)
    if not levels:
        if not _DEGREE_WORD_RE.search(text):
            return None
        levels = [BACHELOR]  # "a degree in computer science"
    return DegreeRequirement(
        min_level=min(levels),
        needs_technical_field=bool(_TECH_FIELD_RE.search(text)),
        accepts_experience=bool(_EQUIVALENT_EXPERIENCE_RE.search(text)),
    )


def resume_education(entries: list[EducationEntry]) -> Education:
    max_level, technical = 0, False
    for entry in entries:
        text = f"{entry.degree} {entry.field_of_study or ''}"
        levels = _levels_in(entry.degree or "")
        if levels:
            max_level = max(max_level, max(levels))
        if _TECH_FIELD_RE.search(text):
            technical = True
    return Education(max_level=max_level, technical_field=technical)


def degree_satisfied(requirement: DegreeRequirement, education: Education) -> tuple[bool, str]:
    """(satisfied, explanation)."""
    # Whether your experience counts as "equivalent" is the employer's call, so it is
    # pointed out rather than scored.
    note = " (the posting also accepts equivalent experience)" if requirement.accepts_experience else ""
    if education.max_level == 0:
        return False, "no degree found on the resume" + note
    if education.max_level < requirement.min_level:
        return False, f"asks for {LEVEL_NAMES[requirement.min_level]}, resume has {LEVEL_NAMES[education.max_level]}{note}"
    if requirement.needs_technical_field and not education.technical_field:
        return False, f"{LEVEL_NAMES[education.max_level]} found, but not in a technical field{note}"
    return True, f"resume has a {LEVEL_NAMES[education.max_level]}"
