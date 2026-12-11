"""Years-of-experience figures stated in posting text."""

import re

_YEARS_RE = re.compile(
    r"\b(\d{1,2})\s*(?:\+|(?:-|–|to)\s*\d{1,2})?\s*\+?\s*years?\b[^.\n]{0,60}?\bexperience", re.IGNORECASE
)


def years_asked(text: str) -> int | None:
    """The smallest years-of-experience figure in the posting. Postings often add
    larger numbers that aren't the bar ("3+ years ... or 8 years without a degree",
    "a company with 15 years of experience"), so the largest is the wrong pick."""
    values = [int(n) for n in _YEARS_RE.findall(text or "") if 0 < int(n) <= 20]
    return min(values) if values else None
