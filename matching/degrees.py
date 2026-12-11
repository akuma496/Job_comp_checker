"""Degree requirements are ordinal ("Bachelor's or higher"), which keyword and
embedding matching can't express: a resume with a Master's never literally says
"Bachelor's". This module reads the minimum degree a requirement asks for and the
highest degree on a resume, and compares them."""

import re
from dataclasses import dataclass

from resume.parser import EducationEntry

BACHELOR, MASTER, DOCTORATE = 1, 2, 3
LEVEL_NAMES = {BACHELOR: "Bachelor's", MASTER: "Master's", DOCTORATE: "PhD"}

_LEVEL_PATTERNS = [
    (DOCTORATE, re.compile(r"\b(ph\.?\s?d|doctorate|doctoral)\b", re.IGNORECASE)),
    (MASTER, re.compile(r"\b(master'?s?|m\.?\s?s\.?|m\.?\s?sc|m\.?\s?tech|m\.?\s?eng|mba|graduate degree)\b", re.IGNORECASE)),
    (BACHELOR, re.compile(
        # "B.E." needs its dots: a bare "be" is the English verb ("must be in CS").
        r"\b(bachelor'?s?|b\.?\s?s\.?|b\.?\s?a\.?|b\.?\s?sc|b\.?\s?tech|b\.\s?e\.|undergraduate degree|"
        r"4-year degree|four-year degree|college degree|university degree)\b",
        re.IGNORECASE,
    )),
]
_DEGREE_WORD_RE = re.compile(r"\b(degree|bachelor|master|ph\.?\s?d|doctorate|b\.?s\.?|m\.?s\.?)\b", re.IGNORECASE)
_TECH_FIELD_RE = re.compile(
    r"\b(computer science|software engineering|computer engineering|electrical engineering|"
    r"information technology|data science|mathematics|statistics|physics|engineering|cs|ece|stem)\b",
    re.IGNORECASE,
)
_RELATED_FIELD_RE = re.compile(r"\b(related|technical|quantitative|stem|equivalent)\b", re.IGNORECASE)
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
    if not text or not _DEGREE_WORD_RE.search(text):
        return None
    levels = _levels_in(text)
    if not levels:
        if not re.search(r"\bdegree\b", text, re.IGNORECASE):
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
    if education.max_level == 0:
        return False, "no degree found on the resume"
    if education.max_level < requirement.min_level:
        return False, f"asks for {LEVEL_NAMES[requirement.min_level]}, resume has {LEVEL_NAMES[education.max_level]}"
    if requirement.needs_technical_field and not education.technical_field:
        return False, f"{LEVEL_NAMES[education.max_level]} found, but not in a technical field"
    return True, f"resume has a {LEVEL_NAMES[education.max_level]}"
