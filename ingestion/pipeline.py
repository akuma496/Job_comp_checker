import logging
import re

import requests

from db.connection import get_conn, init_db
from db.queries import clear_job_analysis, text_hash
from ingestion.discovery import SearchProvider, SearchSpec, default_provider, discover_boards
from ingestion.registry import ATS_REGISTRY

logger = logging.getLogger(__name__)

# What reading one board can raise: network trouble, invalid JSON, or JSON in a shape the
# adapter doesn't expect. Any of them skips that board, not the rest of the run.
_BOARD_ERRORS = (requests.RequestException, ValueError, KeyError, TypeError, AttributeError)


def _whole_word(term: str, text_lower: str) -> bool:
    """Lookarounds instead of \\b so terms like "C++" still work."""
    return re.search(rf"(?<!\w){re.escape(term.lower())}(?!\w)", text_lower) is not None


def _title_matches_role(title: str, role_title: str) -> bool:
    """Every word of role_title appears as a whole word in title, so "ML"
    doesn't match "HTML"."""
    title_lower = title.lower()
    return all(_whole_word(word, title_lower) for word in role_title.split())


def _title_matches_spec(title: str, spec: SearchSpec) -> bool:
    return any(_title_matches_role(title, t) for t in spec.titles)


def _keywords_match(posting, spec: SearchSpec) -> bool:
    """Every required keyword appears in the title or description."""
    if not spec.keywords:
        return True
    text = f"{posting.title}\n{posting.raw_text}".lower()
    return all(_whole_word(keyword, text) for keyword in spec.keywords)


def _location_matches(posting, spec: SearchSpec) -> bool:
    """Remote postings and postings with no location pass; otherwise the
    posting's location text has to mention the requested place."""
    if not spec.location:
        return True
    location = (posting.location or "").lower()
    if not location or posting.remote_flag or "remote" in location:
        return True
    return spec.location.lower() in location


def upsert_job(conn, company_id: int, posting, role_query: str | None) -> int:
    """Insert a new posting, or refresh a known one. When the posting's text has
    changed, its requirements and matches are cleared so it gets re-extracted."""
    new_hash = text_hash(posting.raw_text)
    existing = conn.execute(
        "SELECT id, raw_text, raw_text_hash FROM jobs WHERE company_id = ? AND external_id = ?",
        (company_id, posting.external_id),
    ).fetchone()

    if existing is None:
        cursor = conn.execute(
            """
            INSERT INTO jobs (
                company_id, external_id, title, role_query, location, remote_flag, seniority_raw,
                department, posting_url, raw_text, raw_text_hash, source_type, status
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'ats', 'active')
            """,
            (
                company_id, posting.external_id, posting.title, role_query, posting.location,
                int(posting.remote_flag), posting.seniority_raw, posting.department,
                posting.posting_url, posting.raw_text, new_hash,
            ),
        )
        return cursor.lastrowid

    job_id = existing["id"]
    old_hash = existing["raw_text_hash"] or text_hash(existing["raw_text"])
    conn.execute(
        """
        UPDATE jobs SET
            title = ?, location = COALESCE(?, location), remote_flag = ?,
            seniority_raw = COALESCE(?, seniority_raw), department = COALESCE(?, department),
            posting_url = COALESCE(?, posting_url), raw_text = ?, raw_text_hash = ?,
            last_seen_at = datetime('now'), status = 'active'
        WHERE id = ?
        """,
        (
            posting.title, posting.location, int(posting.remote_flag), posting.seniority_raw,
            posting.department, posting.posting_url, posting.raw_text, new_hash, job_id,
        ),
    )
    if old_hash != new_hash:
        logger.info("job %d: posting text changed, clearing its requirements and matches", job_id)
        clear_job_analysis(conn, job_id)
    return job_id


def run_pipeline(
    spec: SearchSpec | str, refresh_all: bool = False, provider: SearchProvider | None = None
) -> dict:
    """Discover boards for spec across every registered ATS, fetch the boards it
    found (every known board when refresh_all), upsert matching jobs, and mark
    postings that are gone from their board as removed.

    A board that fails (network, invalid or unexpected JSON) is listed in
    stats["errors"] and skipped; the run carries on. A plain string spec is treated as a single role title."""
    if isinstance(spec, str):
        spec = SearchSpec(titles=[spec])
    provider = provider or default_provider()
    init_db()

    stats = {"new_companies": 0, "jobs_seen": 0, "jobs_matched": 0, "search_queries": 0, "errors": []}
    found_company_ids: set[int] = set()

    for ats_type in ATS_REGISTRY:
        stats["search_queries"] += provider.searches_per_ats(spec)
        try:
            result = discover_boards(spec, ats_type, provider=provider)
        except (requests.RequestException, ValueError) as exc:
            stats["errors"].append(f"search on {ats_type} failed: {exc}")
            logger.warning("discovery failed for %s: %s", ats_type, exc)
            continue
        found_company_ids.update(result.company_ids)
        stats["new_companies"] += len(result.new_tokens)
        logger.info("found %d %s boards (%d new)", len(result.company_ids), ats_type, len(result.new_tokens))

    with get_conn() as conn:
        companies = conn.execute(
            "SELECT id, ats_board_token, ats_type FROM companies WHERE ats_type != 'manual'"
        ).fetchall()
    if not refresh_all:
        companies = [c for c in companies if c["id"] in found_company_ids]

    ingestor_instances = {ats_type: cls() for ats_type, cls in ATS_REGISTRY.items()}

    def wanted(title: str) -> bool:
        return _title_matches_spec(title, spec)

    for company in companies:
        ingestor = ingestor_instances.get(company["ats_type"])
        if ingestor is None:
            continue

        try:
            postings = ingestor.fetch_postings(company["ats_board_token"], wanted=wanted)
        except _BOARD_ERRORS as exc:
            stats["errors"].append(f"{company['ats_type']}:{company['ats_board_token']}: {type(exc).__name__}: {exc}")
            logger.warning("could not read %s board %s: %s", company["ats_type"], company["ats_board_token"], exc)
            continue
        if not postings:  # an empty board, or one that answered with an error status
            logger.warning("%s board %s returned no postings", company["ats_type"], company["ats_board_token"])
        stats["jobs_seen"] += len(postings)
        matching = [
            p for p in postings
            if wanted(p.title) and p.raw_text and _keywords_match(p, spec) and _location_matches(p, spec)
        ]
        stats["jobs_matched"] += len(matching)

        with get_conn() as conn:
            for posting in matching:
                upsert_job(conn, company["id"], posting, spec.label)

            # A job is removed only when it is gone from its board. Jobs that are
            # still listed but don't match this search (another role, location,
            # keyword) stay as they are. An empty fetch can mean a failed request, and
            # a partial one misses live jobs, so neither removes anything.
            live_ids = {p.external_id for p in postings}
            if live_ids and ingestor.complete:
                placeholders = ",".join("?" * len(live_ids))
                conn.execute(
                    f"""
                    UPDATE jobs SET status = 'removed'
                    WHERE company_id = ? AND source_type = 'ats' AND status = 'active'
                      AND external_id NOT IN ({placeholders})
                    """,
                    (company["id"], *live_ids),
                )

    return stats
