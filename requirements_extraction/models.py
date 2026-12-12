import json
import logging
import re
from dataclasses import dataclass

logger = logging.getLogger(__name__)

CATEGORIES = ("core_skill", "tool", "domain_knowledge", "seniority_leadership")
MAX_REQUIREMENT_CHARS = 300

# Phrases that say something is NOT needed ("A degree is not required",
# "No prior experience necessary"). Extraction sometimes returns these as
# requirements; scoring or normalizing them would invert their meaning.
_NEGATION_RE = re.compile(
    r"\b(?:is|are|isn't|aren't)\s+not\s+(?:required|necessary|needed|mandatory|a\s+requirement|a\s+must)\b"
    r"|\b(?:isn't|aren't|not)\s+(?:required|necessary|needed|mandatory)\b"
    r"|\bno\s+(?!less\b|fewer\b|more\b|later\b|sooner\b)(?:\S+\s+){0,3}?(?:is\s+|are\s+)?(?:required|necessary|needed)\b"
    # "You don't need a degree", but not "you do need Python" or "doesn't need hand-holding".
    r"|\b(?:(?:do|does)\s+not|don't|doesn't)\s+need\b(?!\s+(?:hand|micro|much|constant|close|a\s+lot|to\s+be\s+told))",
    re.IGNORECASE,
)


def is_negated(text: str) -> bool:
    return bool(_NEGATION_RE.search((text or "").replace("\u2019", "'")))


@dataclass
class RequirementDraft:
    raw_text: str
    category: str
    confidence: float = 1.0
    source_detail: str | None = None
    skill_id: int | None = None  # curated taxonomy skill, when one matches


def coerce_items(raw) -> list:
    """Claude's tool-use output is usually a proper list of dicts, but occasionally
    the array comes back malformed in one of a few observed shapes:
    - JSON-encoded as a string instead of a real array
    - a single item dict instead of a one-item list
    - an object keyed by index (e.g. {"0": {...}, "1": {...}}) instead of an array
    - one level of extra list-nesting (e.g. [[{...}, {...}]] instead of [{...}, {...}])
    Recover each of these instead of silently iterating/dropping the data."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError:
            logger.warning("requirements field was a non-JSON string, dropping: %r", raw[:200])
            return []

    if isinstance(raw, dict):
        if "raw_text" in raw:
            return [raw]
        raw = list(raw.values())

    if not isinstance(raw, list):
        logger.warning("requirements field was an unrecognized type: %r", type(raw))
        return []

    flattened = []
    for item in raw:
        if isinstance(item, list):
            flattened.extend(item)
        else:
            flattened.append(item)
    return flattened
