import logging

from db.connection import get_conn
from db.queries import NOT_ARCHIVED_SQL, clear_all_matches, clear_job_matches
from requirements_extraction.combined import extract_requirements
from requirements_extraction.cooccurrence import generate_cooccurring_requirements, recompute_cooccurrence_matrix
from requirements_extraction.models import RequirementDraft
from resume.taxonomy import _load_candidates, normalize_skill

logger = logging.getLogger(__name__)

REQ_TYPES = ("explicit", "context_inferred", "cooccurring")


def _clear_requirements(conn, job_id: int) -> None:
    conn.execute(
        "DELETE FROM requirements WHERE job_id = ? AND req_type IN (?, ?, ?)",
        (job_id, *REQ_TYPES),
    )


def _insert_drafts(conn, job_id: int, req_type: str, drafts: list[RequirementDraft]) -> None:
    conn.executemany(
        """
        INSERT INTO requirements (job_id, req_type, category, raw_text, normalized_skill_id, confidence, source_detail)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (job_id, req_type, d.category, d.raw_text, d.skill_id, d.confidence, d.source_detail)
            for d in drafts
        ],
    )


def _store_cooccurring(job_id: int) -> list[RequirementDraft]:
    """Assumes the co-occurrence matrix is already up to date — caller is
    responsible for calling recompute_cooccurrence_matrix() first. Best-effort:
    a failure here shouldn't lose the explicit/inferred requirements already saved."""
    try:
        cooccurring_drafts = generate_cooccurring_requirements(job_id)
    except Exception:
        logger.exception("co-occurrence step failed for job %d, continuing without it", job_id)
        cooccurring_drafts = []

    with get_conn() as conn:
        conn.execute("DELETE FROM requirements WHERE job_id = ? AND req_type = 'cooccurring'", (job_id,))
        _insert_drafts(conn, job_id, "cooccurring", cooccurring_drafts)
        clear_job_matches(conn, job_id)
    return cooccurring_drafts


def process_job(job_id: int, recompute_cooccurrence: bool = True) -> dict:
    """Idempotent: clears this job's prior requirements rows before reinserting,
    so reruns after prompt tweaks don't duplicate. Each requirement is linked to
    its curated taxonomy skill at insert time, and the job's stored match results
    are deleted because they were computed from the old requirements.

    recompute_cooccurrence=False skips the full-corpus matrix rebuild here — used
    by batch callers, which rebuild once after the whole batch instead."""
    with get_conn() as conn:
        job = conn.execute(
            """
            SELECT jobs.*, companies.name AS company_name FROM jobs
            JOIN companies ON companies.id = jobs.company_id WHERE jobs.id = ?
            """,
            (job_id,),
        ).fetchone()
        candidates = _load_candidates(conn)
    if job is None:
        raise ValueError(f"No job with id {job_id}")

    explicit_drafts, inferred_drafts = extract_requirements(job)
    for draft in explicit_drafts + inferred_drafts:
        draft.skill_id = normalize_skill(draft.raw_text, candidates=candidates)

    with get_conn() as conn:
        _clear_requirements(conn, job_id)
        _insert_drafts(conn, job_id, "explicit", explicit_drafts)
        _insert_drafts(conn, job_id, "context_inferred", inferred_drafts)
        clear_job_matches(conn, job_id)

    cooccurring_drafts = []
    if recompute_cooccurrence:
        recompute_cooccurrence_matrix()
        cooccurring_drafts = _store_cooccurring(job_id)

    logger.info(
        "job %d: %d explicit, %d context-inferred, %d cooccurring",
        job_id,
        len(explicit_drafts),
        len(inferred_drafts),
        len(cooccurring_drafts),
    )
    return {
        "explicit": len(explicit_drafts),
        "context_inferred": len(inferred_drafts),
        "cooccurring": len(cooccurring_drafts),
    }


def finalize_cooccurrence_for_batch(job_ids: list[int]) -> None:
    """One matrix rebuild + one co-occurring pass across all of job_ids, instead of
    rebuilding the full matrix after every single job. Callers that process many
    jobs in a loop should call process_job(..., recompute_cooccurrence=False) in
    the loop and then this once at the end."""
    if not job_ids:
        return
    recompute_cooccurrence_matrix()
    for job_id in job_ids:
        _store_cooccurring(job_id)


def incomplete_job_ids() -> list[int]:
    """Active, non-archived jobs with no explicit requirements: never extracted,
    cleared because the posting changed, or a failed extraction."""
    with get_conn() as conn:
        rows = conn.execute(
            f"""
            SELECT id FROM jobs WHERE status = 'active' AND {NOT_ARCHIVED_SQL}
            AND id NOT IN (SELECT DISTINCT job_id FROM requirements WHERE req_type = 'explicit')
            """
        ).fetchall()
    return [row["id"] for row in rows]


def process_all_jobs(only_unprocessed: bool = True) -> dict:
    """Extract every incomplete active job (or every active job), skipping archived ones. A job that fails
    is logged and skipped; the rest still run, and co-occurrence is finalized for
    the ones that succeeded."""
    if only_unprocessed:
        job_ids = incomplete_job_ids()
    else:
        with get_conn() as conn:
            job_ids = [
                row["id"] for row in conn.execute(f"SELECT id FROM jobs WHERE status = 'active' AND {NOT_ARCHIVED_SQL}")
            ]

    succeeded, failed = [], {}
    for job_id in job_ids:
        try:
            process_job(job_id, recompute_cooccurrence=False)
            succeeded.append(job_id)
        except Exception as exc:  # one bad job shouldn't stop the batch
            logger.exception("extraction failed for job %d", job_id)
            failed[job_id] = str(exc)
    finalize_cooccurrence_for_batch(succeeded)
    return {"succeeded": succeeded, "failed": failed}


def rebuild_taxonomy_links() -> dict:
    """Local only, no API calls: load the seed taxonomy, re-link every requirement
    to curated skills, rebuild co-occurrence, regenerate every active job's
    co-occurring requirements, and drop all stored matches (they're recomputed on
    demand from the dashboard)."""
    from resume.taxonomy import backfill_normalized_skills, load_seed_taxonomy

    load_seed_taxonomy()
    relinked = backfill_normalized_skills()
    with get_conn() as conn:
        job_ids = [row["id"] for row in conn.execute("SELECT id FROM jobs WHERE status = 'active'")]
    finalize_cooccurrence_for_batch(job_ids)
    with get_conn() as conn:
        clear_all_matches(conn)
        cooccurring = conn.execute("SELECT COUNT(*) FROM requirements WHERE req_type = 'cooccurring'").fetchone()[0]
    return {"relinked": relinked, "jobs": len(job_ids), "cooccurring": cooccurring}
