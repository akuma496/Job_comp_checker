import hashlib

from db.connection import get_conn, get_or_create
from db.queries import clear_job_analysis, text_hash


def ingest_manual_posting(
    raw_text: str,
    title: str,
    company_name: str,
    role_query: str | None = None,
    posting_url: str | None = None,
    location: str | None = None,
) -> int:
    """Insert a pasted job posting through the same jobs table the ATS ingestors use.

    The same posting pasted again (same link, or the same text with different
    spacing) updates the existing job instead of creating a duplicate."""
    raw_text = raw_text.strip()
    posting_url = (posting_url or "").strip() or None
    location = (location or "").strip() or None
    new_hash = text_hash(raw_text)
    external_id = new_hash[:16]

    with get_conn() as conn:
        company_id, _ = get_or_create(
            conn,
            "companies",
            {"ats_type": "manual", "name": company_name},
            {
                "ats_board_token": f"manual-{hashlib.sha256(company_name.encode()).hexdigest()[:12]}",
                "discovered_via": "manual_paste",
            },
        )

        existing = None
        if posting_url:
            existing = conn.execute(
                "SELECT id, raw_text, raw_text_hash FROM jobs WHERE company_id = ? AND posting_url = ?",
                (company_id, posting_url),
            ).fetchone()
        if existing is None:
            existing = conn.execute(
                "SELECT id, raw_text, raw_text_hash FROM jobs WHERE company_id = ? AND external_id = ?",
                (company_id, external_id),
            ).fetchone()

        if existing is None:
            cursor = conn.execute(
                """
                INSERT INTO jobs (company_id, external_id, title, role_query, location, posting_url,
                                  raw_text, raw_text_hash, source_type)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'manual')
                """,
                (company_id, external_id, title, role_query, location, posting_url, raw_text, new_hash),
            )
            return cursor.lastrowid

        job_id = existing["id"]
        old_hash = existing["raw_text_hash"] or text_hash(existing["raw_text"])
        conn.execute(
            """
            UPDATE jobs SET title = ?, raw_text = ?, raw_text_hash = ?,
                location = COALESCE(?, location), posting_url = COALESCE(?, posting_url),
                last_seen_at = datetime('now'), status = 'active'
            WHERE id = ?
            """,
            (title, raw_text, new_hash, location, posting_url, job_id),
        )
        if old_hash != new_hash:
            clear_job_analysis(conn, job_id)
    return job_id
