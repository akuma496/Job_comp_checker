import logging
import re

from db.connection import get_conn, init_db
from ingestion.discovery import SearchSpec, discover_boards
from ingestion.registry import ATS_REGISTRY

logger = logging.getLogger(__name__)


def _title_matches_role(title: str, role_title: str) -> bool:
    """Every word of role_title appears as a whole word in title, so "ML"
    doesn't match "HTML" (lookarounds instead of \\b keep "C++" working)."""
    title_lower = title.lower()
    return all(
        re.search(rf"(?<!\w){re.escape(word)}(?!\w)", title_lower)
        for word in role_title.lower().split()
    )


def _title_matches_spec(title: str, spec: SearchSpec) -> bool:
    return any(_title_matches_role(title, t) for t in spec.titles)


def _location_matches(posting, spec: SearchSpec) -> bool:
    """Remote postings pass any location filter; otherwise the posting's
    location text has to mention the requested place."""
    if not spec.location:
        return True
    location = (posting.location or "").lower()
    if posting.remote_flag or "remote" in location:
        return True
    return spec.location.lower() in location


def _upsert_job(conn, company_id: int, posting, role_query: str) -> None:
    conn.execute(
        """
        INSERT INTO jobs (
            company_id, external_id, title, role_query, location, remote_flag,
            seniority_raw, department, posting_url, raw_text, source_type, status
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'ats', 'active')
        ON CONFLICT (company_id, external_id) DO UPDATE SET
            title = excluded.title,
            raw_text = excluded.raw_text,
            last_seen_at = datetime('now'),
            status = 'active'
        """,
        (
            company_id,
            posting.external_id,
            posting.title,
            role_query,
            posting.location,
            int(posting.remote_flag),
            posting.seniority_raw,
            posting.department,
            posting.posting_url,
            posting.raw_text,
        ),
    )


def run_pipeline(spec: SearchSpec | str) -> dict:
    """Discover boards for spec across every registered ATS, fetch each board's
    postings, upsert matching jobs, and mark postings that vanished as removed.
    A plain string is treated as a single role title."""
    if isinstance(spec, str):
        spec = SearchSpec(titles=[spec])
    init_db()

    stats = {"new_companies": 0, "jobs_seen": 0, "jobs_matched": 0, "search_queries": 0}

    for ats_type in ATS_REGISTRY:
        new_tokens = discover_boards(spec, ats_type)
        stats["new_companies"] += len(new_tokens)
        stats["search_queries"] += spec.pages
        logger.info("discovered %d new %s boards", len(new_tokens), ats_type)

    with get_conn() as conn:
        companies = conn.execute(
            "SELECT id, ats_board_token, ats_type FROM companies WHERE ats_type != 'manual'"
        ).fetchall()

    ingestor_instances = {ats_type: cls() for ats_type, cls in ATS_REGISTRY.items()}

    def wanted(title: str) -> bool:
        return _title_matches_spec(title, spec)

    for company in companies:
        ingestor = ingestor_instances.get(company["ats_type"])
        if ingestor is None:
            continue

        postings = ingestor.fetch_postings(company["ats_board_token"], wanted=wanted)
        stats["jobs_seen"] += len(postings)
        title_matches = [p for p in postings if wanted(p.title)]
        # raw_text is empty when a per-posting description request failed.
        matching = [p for p in title_matches if _location_matches(p, spec) and p.raw_text]
        stats["jobs_matched"] += len(matching)

        # Still-live postings that only failed the location filter or a
        # description fetch this run shouldn't be marked removed.
        seen_external_ids = {p.external_id for p in title_matches}
        with get_conn() as conn:
            for posting in matching:
                _upsert_job(conn, company["id"], posting, spec.label)

            # Key this off `postings` (the raw fetch), not `seen_external_ids` (the
            # role-filtered subset) — a board can genuinely have zero postings that
            # still match the search while the fetch itself succeeded, and we still
            # want previously-tracked jobs marked removed in that case. Only skip
            # when `postings` is empty too, since fetch_postings() returns [] on a
            # failed request as well as on a real empty board, and we'd rather not
            # mark things removed on an ambiguous/failed fetch.
            if postings:
                if seen_external_ids:
                    placeholders = ",".join("?" * len(seen_external_ids))
                    conn.execute(
                        f"""
                        UPDATE jobs SET status = 'removed'
                        WHERE company_id = ? AND source_type = 'ats'
                          AND external_id NOT IN ({placeholders})
                        """,
                        (company["id"], *seen_external_ids),
                    )
                else:
                    conn.execute(
                        "UPDATE jobs SET status = 'removed' WHERE company_id = ? AND source_type = 'ats'",
                        (company["id"],),
                    )

    return stats
