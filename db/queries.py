"""Small queries shared by more than one module, so each one doesn't hand-roll its
own copy of the same SQL."""

import hashlib
import json

from db.connection import get_conn


def load_resume_versions() -> list[dict]:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT resume_versions.id, resumes.display_name, resume_versions.version_label
            FROM resume_versions JOIN resumes ON resumes.id = resume_versions.resume_id
            ORDER BY resume_versions.id DESC
            """
        ).fetchall()
    return [dict(r) for r in rows]


def text_hash(text: str | None) -> str:
    """Hash of the text with whitespace collapsed, so re-fetching the same posting
    with different spacing doesn't count as a change."""
    return hashlib.sha256(" ".join((text or "").split()).encode("utf-8")).hexdigest()


def clear_job_matches(conn, job_id: int) -> None:
    """Match results are computed from a job's requirements, so they go stale
    whenever those change."""
    conn.execute("DELETE FROM matches WHERE job_id = ?", (job_id,))


def clear_job_analysis(conn, job_id: int) -> None:
    """The posting text changed: its requirements and matches no longer apply, and
    the job shows up as needing extraction again."""
    conn.execute("DELETE FROM requirements WHERE job_id = ?", (job_id,))
    clear_job_matches(conn, job_id)


def clear_all_matches(conn) -> None:
    conn.execute("DELETE FROM matches")


# --- Job status (where you are with each job) ---------------------------------------

JOB_STATUSES = ("new", "shortlisted", "applied", "skipped", "rejected", "archived")

# SQL condition for "not archived", for queries that select from jobs. Archived jobs
# are kept only as reference text, so they skip extraction and the applying views.
NOT_ARCHIVED_SQL = "jobs.id NOT IN (SELECT job_id FROM job_status WHERE status = 'archived')"


def job_statuses() -> dict[int, dict]:
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM job_status").fetchall()
    return {r["job_id"]: dict(r) for r in rows}


def set_job_status(job_id: int, status: str, resume_version_id: int | None = None, note: str | None = None) -> None:
    if status not in JOB_STATUSES:
        raise ValueError(f"Unknown status: {status}")
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO job_status (job_id, status, resume_version_id, note, updated_at)
            VALUES (?, ?, ?, ?, datetime('now'))
            ON CONFLICT (job_id) DO UPDATE SET
                status = excluded.status,
                resume_version_id = COALESCE(excluded.resume_version_id, job_status.resume_version_id),
                note = COALESCE(excluded.note, job_status.note),
                updated_at = datetime('now')
            """,
            (job_id, status, resume_version_id, note),
        )


_ARCHIVABLE_SQL = """
    SELECT jobs.id FROM jobs
    LEFT JOIN job_status ON job_status.job_id = jobs.id
    WHERE date(jobs.first_seen_at) < date(?)
      AND (job_status.status IS NULL OR job_status.status = 'new')
"""


def count_archivable(first_seen_before: str) -> int:
    """How many jobs archive_jobs_first_seen_before would change."""
    with get_conn() as conn:
        return conn.execute(f"SELECT COUNT(*) FROM ({_ARCHIVABLE_SQL})", (first_seen_before,)).fetchone()[0]


def archive_jobs_first_seen_before(first_seen_before: str) -> int:
    """Archive every job first seen before the date (YYYY-MM-DD) that you haven't
    triaged yet. Jobs marked shortlisted, applied, skipped or rejected keep their
    status. Returns the number archived."""
    with get_conn() as conn:
        ids = [row[0] for row in conn.execute(_ARCHIVABLE_SQL, (first_seen_before,))]
        conn.executemany(
            """
            INSERT INTO job_status (job_id, status, updated_at) VALUES (?, 'archived', datetime('now'))
            ON CONFLICT (job_id) DO UPDATE SET status = 'archived', updated_at = datetime('now')
            """,
            [(job_id,) for job_id in ids],
        )
    return len(ids)


def unarchive_all() -> int:
    """Put every archived job back to 'new'. Returns the number changed."""
    with get_conn() as conn:
        return conn.execute(
            "UPDATE job_status SET status = 'new', updated_at = datetime('now') WHERE status = 'archived'"
        ).rowcount


# --- Profile facts (eligibility) ----------------------------------------------------


def load_profile() -> dict:
    with get_conn() as conn:
        rows = conn.execute("SELECT key, value_json FROM profile_facts").fetchall()
    return {r["key"]: json.loads(r["value_json"]) for r in rows}


def save_profile(values: dict) -> None:
    """None removes a fact (back to 'unknown')."""
    with get_conn() as conn:
        for key, value in values.items():
            if value is None:
                conn.execute("DELETE FROM profile_facts WHERE key = ?", (key,))
            else:
                conn.execute(
                    """
                    INSERT INTO profile_facts (key, value_json, updated_at) VALUES (?, ?, datetime('now'))
                    ON CONFLICT (key) DO UPDATE SET value_json = excluded.value_json, updated_at = datetime('now')
                    """,
                    (key, json.dumps(value)),
                )
