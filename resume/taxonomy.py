import csv
import logging
import re
from pathlib import Path

from rapidfuzz import fuzz, process

from config import BASE_DIR
from db.connection import get_conn, get_or_create
from requirements_extraction.models import is_negated

logger = logging.getLogger(__name__)

# Tracked in git (reference/), so a fresh clone can seed the taxonomy.
SEED_CSV_PATH = BASE_DIR / "reference" / "skills_seed.csv"
_LEGACY_SEED_CSV_PATH = BASE_DIR / "data" / "reference" / "skills_seed.csv"

FUZZY_SCORE_CUTOFF = 90
FUZZY_MAX_WORDS = 4  # fuzzy matching is for typos in short phrases, not sentences
FUZZY_MIN_TERM_CHARS = 4

# Terms that are also everyday English (or another acronym) are matched on the
# original-case text with extra context, instead of case-insensitively:
# "Excel in communication" is not Microsoft Excel, "the rest of the team" is not
# REST, "Go above and beyond" is not Go, "TS/SCI" is a clearance, not TypeScript.
_CASE_SENSITIVE: dict[str, re.Pattern] = {
    "r": re.compile(r"(?<![\w&/.-])R(?![\w&/+.-])"),
    "go": re.compile(
        r"(?<![\w-])Go(?![\w-])"
        r"(?!\s+(?:to|beyond|above|back|live|out|through|deep|further|far|ahead|after|over|get|for)\b)"
    ),
    "excel": re.compile(r"(?<!\w)Excel(?!\w)(?!\s+(?:in|at|with|as|on)\b)"),
    "rest": re.compile(r"(?<!\w)REST(?!\w)"),
    "swift": re.compile(r"(?<!\w)Swift(?!\w)"),
    "spark": re.compile(r"(?<!\w)Spark(?!\w)"),
    "rust": re.compile(r"(?<!\w)Rust(?!\w)"),
    "ruby": re.compile(r"(?<!\w)Ruby(?!\w)"),
    "ts": re.compile(r"(?<!\w)TS(?![\w/])"),
    "sap": re.compile(r"(?<!\w)SAP(?!\w)"),
    "bi": re.compile(r"(?<!\w)BI(?!\w)"),
    "dl": re.compile(r"(?<!\w)DL(?!\w)"),
    "rl": re.compile(r"(?<!\w)RL(?!\w)"),
    "ray": re.compile(r"(?<!\w)Ray(?!\w)"),
    "oracle": re.compile(r"(?<!\w)Oracle(?!\w)"),
    "lambda": re.compile(r"(?<!\w)Lambda(?!\w)"),
    "chroma": re.compile(r"(?<!\w)Chroma(?!\w)"),
    "codex": re.compile(r"(?<!\w)Codex(?!\w)"),
    "copilot": re.compile(r"(?<!\w)Copilot(?!\w)"),
    # "react quickly" and "the confluence of" are English; job security isn't AppSec, and
    # a security clearance is its own skill.
    "react": re.compile(r"(?<!\w)(?:React|REACT|react(?!\s+(?:to|quickly|fast|well|appropriately|calmly)\b))(?!\w)(?!\s+to\b)"),
    "confluence": re.compile(r"(?<!\w)Confluence(?!\w)(?!\s+of\b)"),
    "security": re.compile(
        r"(?<!\w)(?<!social )(?<!job )security(?!\w)(?!\s+(?:clearance|deposit|guard|number)s?\b)", re.IGNORECASE
    ),
    "shell": re.compile(r"(?<!\w)[Ss]hell(?!\w)(?!\s+(?:company|game)\b)"),
}


def _seed_path(csv_path: Path | None) -> Path:
    if csv_path is not None:
        return csv_path
    return SEED_CSV_PATH if SEED_CSV_PATH.exists() else _LEGACY_SEED_CSV_PATH


def _read_seed_rows(csv_path: Path | None = None) -> list[dict]:
    with open(_seed_path(csv_path), newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def load_seed_taxonomy(csv_path: Path | None = None) -> None:
    """Idempotent: upserts canonical skills + aliases from the seed CSV."""
    rows = _read_seed_rows(csv_path)

    with get_conn() as conn:
        for row in rows:
            canonical_name = row["canonical_name"].strip()
            category = row["category"].strip()

            skill_id, _ = get_or_create(conn, "skills", {"canonical_name": canonical_name}, {"category": category})

            aliases = [a.strip() for a in (row.get("aliases") or "").split("|") if a.strip()]
            for alias in aliases:
                conn.execute(
                    "INSERT OR IGNORE INTO skill_aliases (alias_text, skill_id) VALUES (?, ?)",
                    (alias, skill_id),
                )

    logger.info("loaded seed taxonomy: %d canonical skills", len(rows))


def _load_candidates(conn, csv_path: Path | None = None) -> list[tuple[str, int]]:
    """(lowercased term, skill_id) pairs built ONLY from the curated seed CSV's canonical
    names + aliases — deliberately excludes the per-phrase skills older versions
    auto-created from requirement text, which would "self-match" trivially.
    Sorted longest-first so matching prefers more specific terms
    (e.g. "Security Clearance" over "Security", "JavaScript" over "Java")."""
    rows = _read_seed_rows(csv_path)
    skill_id_by_name = {r["canonical_name"]: r["id"] for r in conn.execute("SELECT canonical_name, id FROM skills")}

    candidates = []
    for row in rows:
        canonical_name = row["canonical_name"].strip()
        skill_id = skill_id_by_name.get(canonical_name)
        if skill_id is None:
            continue
        candidates.append((canonical_name.lower(), skill_id))
        for alias in (row.get("aliases") or "").split("|"):
            alias = alias.strip()
            if alias:
                candidates.append((alias.lower(), skill_id))

    candidates.sort(key=lambda pair: len(pair[0]), reverse=True)
    return candidates


def curated_skill_ids(candidates: list[tuple[str, int]]) -> set[int]:
    return {skill_id for _, skill_id in candidates}


def term_in_text(term: str, text: str, text_lower: str | None = None) -> bool:
    """Whole-word test of one taxonomy term (lowercase) against text. Ambiguous
    terms use their case-sensitive pattern on the original text."""
    pattern = _CASE_SENSITIVE.get(term)
    if pattern is not None:
        return pattern.search(text) is not None
    if len(term) < 2:
        return False
    text_lower = text.lower() if text_lower is None else text_lower
    return re.search(rf"(?<!\w){re.escape(term)}(?!\w)", text_lower) is not None


def _candidates_or_load(candidates):
    if candidates is not None:
        return candidates
    with get_conn() as conn:
        return _load_candidates(conn)


def normalize_skill(raw_text: str, candidates: list[tuple[str, int]] | None = None) -> int | None:
    """Match one requirement phrase to one canonical seed skill id, or None.

    1. Phrases saying something is NOT required map to nothing.
    2. Whole-word containment, longest term first.
    3. For short phrases only (a typo like "Kubernets"), fuzzy whole-string
       similarity. A subset-style scorer is not used: it made "APIs" match
       "REST APIs" and long sentences match any word inside them."""
    if not raw_text or is_negated(raw_text):
        return None
    candidates = _candidates_or_load(candidates)
    text_lower = raw_text.lower()

    for term, skill_id in candidates:
        if term_in_text(term, raw_text, text_lower):
            return skill_id

    if len(text_lower.split()) > FUZZY_MAX_WORDS:
        return None
    terms = [term for term, _ in candidates if len(term) >= FUZZY_MIN_TERM_CHARS and term not in _CASE_SENSITIVE]
    if not terms:
        return None
    match = process.extractOne(text_lower, terms, scorer=fuzz.ratio, score_cutoff=FUZZY_SCORE_CUTOFF)
    if match is None:
        return None
    for term, skill_id in candidates:
        if term == match[0]:
            return skill_id
    return None


def find_all_skills(text: str, candidates: list[tuple[str, int]] | None = None) -> set[int]:
    """Find every taxonomy skill mentioned anywhere in a longer piece of text (e.g. a
    resume's full bullet list), unlike normalize_skill which assumes the input is about
    a single skill and stops at the first (longest) match — wrong here, since a bullet
    like "Built Python microservices" legitimately references two distinct skills."""
    if not text:
        return set()
    candidates = _candidates_or_load(candidates)
    text_lower = text.lower()
    return {skill_id for term, skill_id in candidates if term_in_text(term, text, text_lower)}


def backfill_normalized_skills() -> int:
    """Re-normalize every requirement's raw_text against the seed taxonomy.

    A requirement that matches a curated skill gets that id. One that used to point
    at a curated skill but no longer matches (for example a negated phrase, or a
    false match fixed since) is cleared. Ids of old per-phrase skills are left as
    they are; nothing uses them for matching."""
    updated = 0
    with get_conn() as conn:
        candidates = _load_candidates(conn)
        curated = curated_skill_ids(candidates)
        rows = conn.execute("SELECT id, raw_text, normalized_skill_id FROM requirements").fetchall()

        for row in rows:
            old = row["normalized_skill_id"]
            new = normalize_skill(row["raw_text"], candidates=candidates)
            if new is None and old not in curated:
                continue
            if new != old:
                conn.execute("UPDATE requirements SET normalized_skill_id = ? WHERE id = ?", (new, row["id"]))
                updated += 1

    logger.info("backfilled normalized_skill_id for %d requirement(s)", updated)
    return updated
