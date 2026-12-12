import json
import logging
import re
from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path

import pdfplumber
from docx import Document

from requirements_extraction.claude_client import call_claude_tool
from requirements_extraction.models import coerce_items

logger = logging.getLogger(__name__)

SUPPORTED_RESUME_TYPES = ("pdf", "docx", "txt", "md", "tex")

_TEX_COMMENT_RE = re.compile(r"(?<!\\)%.*")
_TEX_ENV_RE = re.compile(r"\\(?:begin|end)\{[^}]*\}(?:\{[^}]*\}|\[[^\]]*\])*")
_TEX_ITEM_RE = re.compile(r"\\item\b\s*")
_TEX_DROP_RE = re.compile(r"\\(?:documentclass|usepackage|hypersetup|titleformat|titlespacing|setlength|pagestyle|vspace|hspace|newcommand|renewcommand)\*?(?:\[[^\]]*\])?(?:\{(?:[^{}]|\{[^{}]*\})*\})*")
_TEX_LINK_RE = re.compile(r"\\href\{[^}]*\}\{([^}]*)\}")
_TEX_CMD_RE = re.compile(r"\\[a-zA-Z]+\*?(?:\[[^\]]*\])?")
_TEX_ESCAPES = {r"\&": "&", r"\%": "%", r"\$": "$", r"\#": "#", r"\_": "_", "~": " ", r"\\": "\n", "--": "-"}


def latex_to_text(source: str) -> str:
    """Rough LaTeX resume to plain text: keeps the words, drops preamble and
    formatting commands. Good enough for skill matching and for Claude to
    structure; not a LaTeX renderer."""
    text = _TEX_COMMENT_RE.sub("", source)
    if "\\begin{document}" in text:
        text = text.split("\\begin{document}", 1)[1].split("\\end{document}", 1)[0]
    text = _TEX_DROP_RE.sub(" ", text)
    text = _TEX_LINK_RE.sub(r"\1", text)
    text = _TEX_ENV_RE.sub("\n", text)
    text = _TEX_ITEM_RE.sub("\n- ", text)
    text = _TEX_CMD_RE.sub(" ", text)
    for escaped, plain in _TEX_ESCAPES.items():
        text = text.replace(escaped, plain)
    text = text.replace("{", " ").replace("}", " ")
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line).strip()


def _docx_text(path: Path) -> str:
    """Paragraphs and table cells (multi-column resumes and skill grids live in tables)."""
    document = Document(path)
    parts = [p.text for p in document.paragraphs]
    for table in document.tables:
        for row in table.rows:
            seen = []
            for cell in row.cells:
                if cell.text not in seen:  # merged cells repeat their text
                    seen.append(cell.text)
            parts.append(" | ".join(t for t in seen if t.strip()))
    return "\n".join(p for p in parts if p.strip()).strip()


def extract_raw_text(path: str | Path) -> str:
    """Pull raw text out of a resume file."""
    path = Path(path)
    suffix = path.suffix.lower()

    if suffix == ".pdf":
        with pdfplumber.open(path) as pdf:
            return "\n".join(page.extract_text() or "" for page in pdf.pages).strip()
    elif suffix == ".docx":
        return _docx_text(path)
    elif suffix in (".txt", ".md"):
        return path.read_text(encoding="utf-8").strip()
    elif suffix == ".tex":
        return latex_to_text(path.read_text(encoding="utf-8"))
    else:
        raise ValueError(f"Unsupported resume file type: {suffix}")


@dataclass
class ExperienceEntry:
    title: str
    company: str
    start_date: date | None
    end_date: date | None  # None means "present" / ongoing
    bullets: list[str] = field(default_factory=list)


@dataclass
class EducationEntry:
    degree: str
    institution: str
    field_of_study: str | None = None
    graduation_date: date | None = None
    start_date: date | None = None


@dataclass
class ProjectEntry:
    name: str
    bullets: list[str] = field(default_factory=list)


@dataclass
class ParsedResume:
    experience: list[ExperienceEntry]
    education: list[EducationEntry]
    skills_claimed: list[str]
    projects: list[ProjectEntry] = field(default_factory=list)


STRUCTURE_SYSTEM_PROMPT = """You convert a resume's raw text into structured data. Extract every
work experience entry (title, company, start date, end date, bullet points), every education
entry (degree, institution, field of study, start date, graduation date), every project
(name and bullet points, including academic, personal and hackathon projects), and a flat
list of skills the person explicitly claims (from a skills section or clearly stated
proficiencies).

Dates: use "YYYY-MM" format when a month is known, "YYYY" if only the year is known, and null
for an end_date that means the role is current/ongoing (e.g. "Present"). Do not guess a date
that isn't stated or clearly implied."""

STRUCTURE_INPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "experience": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "company": {"type": "string"},
                    "start_date": {"type": ["string", "null"]},
                    "end_date": {"type": ["string", "null"]},
                    "bullets": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["title", "company"],
            },
        },
        "education": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "degree": {"type": "string"},
                    "institution": {"type": "string"},
                    "field_of_study": {"type": ["string", "null"]},
                    "start_date": {"type": ["string", "null"]},
                    "graduation_date": {"type": ["string", "null"]},
                },
                "required": ["degree", "institution"],
            },
        },
        "projects": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "bullets": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["name"],
            },
        },
        "skills_claimed": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["experience", "education", "skills_claimed"],
}


_MONTH_NAMES = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_YEAR_RE = re.compile(r"\b(?:19|20)\d{2}\b")


def _parse_partial_date(value: str | None) -> date | None:
    """First of the month. The prompt asks for "YYYY-MM" or "YYYY", but "May 2024" and
    "05/2024" are read too: an end date that fails to parse becomes None, which means
    "present", so a finished job would keep adding years of experience."""
    text = str(value or "").strip()
    year = _YEAR_RE.search(text)
    if not year:
        if text and text.lower() not in ("present", "current", "now", "ongoing"):
            logger.warning("could not parse date %r, treating as unknown", value)
        return None
    rest = (text[: year.start()] + " " + text[year.end() :]).lower()
    month = next((i for i, name in enumerate(_MONTH_NAMES, 1) if re.search(rf"\b{name}", rest)), None)
    if month is None:
        number = re.search(r"\d{1,2}", rest)
        month = int(number.group()) if number and 1 <= int(number.group()) <= 12 else 1
    return date(int(year.group()), month, 1)


def _strings(value) -> list[str]:
    return [s for s in coerce_items(value or []) if isinstance(s, str) and s.strip()]


def structure_resume(raw_text: str) -> ParsedResume:
    """One Claude call per resume version — infrequent (per-upload, not per-match),
    so the cost is negligible compared to per-job requirement extraction."""
    result = call_claude_tool(
        system_prompt=STRUCTURE_SYSTEM_PROMPT,
        user_prompt=f"Resume text:\n{raw_text}",
        tool_name="record_resume_structure",
        tool_description="Record the structured experience, education, projects and claimed skills from this resume.",
        input_schema=STRUCTURE_INPUT_SCHEMA,
        max_tokens=8192,
    )

    experience = []
    for item in coerce_items(result.get("experience", [])):
        if not isinstance(item, dict) or "title" not in item or "company" not in item:
            logger.warning("skipping malformed experience item: %r", item)
            continue
        experience.append(
            ExperienceEntry(
                title=item["title"] or "",
                company=item["company"] or "",
                start_date=_parse_partial_date(item.get("start_date")),
                end_date=_parse_partial_date(item.get("end_date")),
                bullets=_strings(item.get("bullets")),
            )
        )

    education = []
    for item in coerce_items(result.get("education", [])):
        if not isinstance(item, dict) or "degree" not in item or "institution" not in item:
            logger.warning("skipping malformed education item: %r", item)
            continue
        education.append(
            EducationEntry(
                degree=item["degree"] or "",
                institution=item["institution"] or "",
                field_of_study=item.get("field_of_study"),
                graduation_date=_parse_partial_date(item.get("graduation_date")),
                start_date=_parse_partial_date(item.get("start_date")),
            )
        )

    projects = []
    for item in coerce_items(result.get("projects", [])):
        if not isinstance(item, dict) or not item.get("name"):
            logger.warning("skipping malformed project item: %r", item)
            continue
        projects.append(ProjectEntry(name=item["name"], bullets=_strings(item.get("bullets"))))

    return ParsedResume(
        experience=experience,
        education=education,
        skills_claimed=_strings(result.get("skills_claimed")),
        projects=projects,
    )


def parsed_resume_to_json(parsed: ParsedResume) -> str:
    return json.dumps(asdict(parsed), default=lambda v: v.isoformat() if isinstance(v, date) else str(v))


def _iso_date(value) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def parsed_resume_from_json(raw_json: str) -> ParsedResume:
    """Uses .get() throughout rather than direct indexing — parsed_json may have been
    written by an older schema version (no projects, no education start date), so a
    missing key degrades gracefully instead of crashing the match computation."""
    data = json.loads(raw_json)
    return ParsedResume(
        experience=[
            ExperienceEntry(
                title=e.get("title") or "",
                company=e.get("company") or "",
                start_date=_iso_date(e.get("start_date")),
                end_date=_iso_date(e.get("end_date")),
                bullets=e.get("bullets") or [],
            )
            for e in data.get("experience") or []
        ],
        education=[
            EducationEntry(
                degree=e.get("degree") or "",
                institution=e.get("institution") or "",
                field_of_study=e.get("field_of_study"),
                graduation_date=_iso_date(e.get("graduation_date")),
                start_date=_iso_date(e.get("start_date")),
            )
            for e in data.get("education") or []
        ],
        skills_claimed=data.get("skills_claimed") or [],
        projects=[
            ProjectEntry(name=p.get("name") or "", bullets=p.get("bullets") or [])
            for p in data.get("projects") or []
        ],
    )


def resume_evidence_phrases(parsed: ParsedResume) -> list[str]:
    """Every phrase that can count as evidence for a requirement: claimed skills,
    role titles ("Lead AI Engineer at Acme"), experience bullets, education
    ("Master of Science in Software Engineering, State University"),
    and project names and bullets."""
    phrases = list(parsed.skills_claimed)
    for exp in parsed.experience:
        if exp.title:
            phrases.append(f"{exp.title} at {exp.company}" if exp.company else exp.title)
        phrases.extend(exp.bullets)
    for edu in parsed.education:
        field_part = f" in {edu.field_of_study}" if edu.field_of_study else ""
        phrases.append(f"{edu.degree}{field_part}, {edu.institution}".strip(", "))
    for project in parsed.projects:
        if project.name:
            phrases.append(project.name)
        phrases.extend(project.bullets)
    return [p.strip() for p in phrases if isinstance(p, str) and p.strip()]
