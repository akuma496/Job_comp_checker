"""Local clean-up of stored posting text. No network, no API calls."""

import re

from db.connection import get_conn
from db.queries import text_hash
from ingestion.base import strip_html

# Tags that only appear when a posting was stored before strip_html decoded
# entity-encoded markup (Greenhouse) first.
_HTML_TAG_RE = re.compile(
    r"</?\s*(?:p|div|span|li|ul|ol|br|h[1-6]|strong|em|b|i|u|a|section|table|tr|td|th)\b[^>]*>", re.IGNORECASE
)


def _jobs_with_html(conn) -> list[tuple[int, str]]:
    rows = conn.execute("SELECT id, raw_text FROM jobs WHERE raw_text LIKE '%<%'").fetchall()
    return [(row["id"], row["raw_text"]) for row in rows if _HTML_TAG_RE.search(row["raw_text"])]


def count_html_postings() -> int:
    with get_conn() as conn:
        return len(_jobs_with_html(conn))


def clean_stored_html() -> int:
    """Strip HTML left in stored postings. Their requirements and match scores stay,
    because the text says the same thing. The stored hash becomes the clean text's,
    which is what the next ingestion of the same posting computes, so the posting
    isn't mistaken for a changed one (that would clear its requirements).
    Returns the number of postings cleaned."""
    with get_conn() as conn:
        jobs = _jobs_with_html(conn)
        for job_id, raw_text in jobs:
            clean = strip_html(raw_text)
            conn.execute("UPDATE jobs SET raw_text = ?, raw_text_hash = ? WHERE id = ?", (clean, text_hash(clean), job_id))
    return len(jobs)
