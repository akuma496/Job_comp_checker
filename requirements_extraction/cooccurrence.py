import itertools
import logging
from collections import defaultdict

from db.connection import get_conn
from requirements_extraction.models import RequirementDraft
from resume.taxonomy import _load_candidates, curated_skill_ids

logger = logging.getLogger(__name__)

# A suggestion needs real evidence. Without these, a skill seen in just two jobs
# made every skill of the other job a "50% co-occurring" requirement.
MIN_SKILL_SUPPORT = 5  # jobs that explicitly require the trigger skill
MIN_PAIR_COUNT = 3  # jobs that explicitly require both skills
DEFAULT_THRESHOLD = 0.4  # P(partner | trigger)
MAX_SUGGESTIONS_PER_JOB = 5


def _job_skill_sets(conn, curated: set[int]) -> dict[int, set[int]]:
    """Curated skills each job explicitly requires."""
    job_skills: dict[int, set[int]] = defaultdict(set)
    rows = conn.execute(
        "SELECT job_id, normalized_skill_id FROM requirements WHERE req_type = 'explicit' AND normalized_skill_id IS NOT NULL"
    ).fetchall()
    for row in rows:
        if row["normalized_skill_id"] in curated:
            job_skills[row["job_id"]].add(row["normalized_skill_id"])
    return job_skills


def recompute_cooccurrence_matrix() -> None:
    """Rebuild skill_cooccurrence from scratch: for every pair of curated skills,
    the number of jobs whose explicit requirements include both. Inferred and
    co-occurring rows are left out to avoid feedback loops, and free-text phrases
    that match no curated skill are left out because each one is unique."""
    with get_conn() as conn:
        curated = curated_skill_ids(_load_candidates(conn))
        conn.execute("DELETE FROM skill_cooccurrence")
        pair_counts: dict[tuple[int, int], int] = defaultdict(int)
        for skill_ids in _job_skill_sets(conn, curated).values():
            for a, b in itertools.combinations(sorted(skill_ids), 2):
                pair_counts[(a, b)] += 1
        conn.executemany(
            "INSERT INTO skill_cooccurrence (skill_a_id, skill_b_id, cooccurrence_count) VALUES (?, ?, ?)",
            [(a, b, count) for (a, b), count in pair_counts.items()],
        )
    logger.info("recomputed co-occurrence matrix: %d skill pairs", len(pair_counts))


def generate_cooccurring_requirements(job_id: int, threshold: float = DEFAULT_THRESHOLD) -> list[RequirementDraft]:
    """Skills that often appear alongside this job's explicit skills in other
    postings, weighted by P(partner | trigger) over the jobs collected so far.

    Triggers are the job's explicit curated skills only. Each partner keeps its
    strongest trigger; at most MAX_SUGGESTIONS_PER_JOB are returned, strongest first."""
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT DISTINCT r.normalized_skill_id AS skill_id, s.canonical_name
            FROM requirements r JOIN skills s ON s.id = r.normalized_skill_id
            WHERE r.job_id = ? AND r.req_type = 'explicit'
            """,
            (job_id,),
        ).fetchall()
        curated = curated_skill_ids(_load_candidates(conn))
        triggers = {r["skill_id"]: r["canonical_name"] for r in rows if r["skill_id"] in curated}
        if not triggers:
            return []

        # Everything the job already asks for, of any type, is never suggested.
        present = {
            r["normalized_skill_id"]
            for r in conn.execute(
                "SELECT normalized_skill_id FROM requirements WHERE job_id = ? AND normalized_skill_id IS NOT NULL",
                (job_id,),
            )
        }

        best: dict[int, tuple[float, str]] = {}
        for skill_id, trigger_name in triggers.items():
            total = conn.execute(
                """
                SELECT COUNT(DISTINCT job_id) AS total FROM requirements
                WHERE req_type = 'explicit' AND normalized_skill_id = ?
                """,
                (skill_id,),
            ).fetchone()["total"]
            if total < MIN_SKILL_SUPPORT:
                continue
            partner_rows = conn.execute(
                """
                SELECT CASE WHEN skill_a_id = ? THEN skill_b_id ELSE skill_a_id END AS partner_id,
                       cooccurrence_count
                FROM skill_cooccurrence
                WHERE (skill_a_id = ? OR skill_b_id = ?) AND cooccurrence_count >= ?
                """,
                (skill_id, skill_id, skill_id, MIN_PAIR_COUNT),
            ).fetchall()
            for partner in partner_rows:
                partner_id = partner["partner_id"]
                if partner_id in present:
                    continue
                probability = partner["cooccurrence_count"] / total
                if probability >= threshold and probability > best.get(partner_id, (0.0, ""))[0]:
                    best[partner_id] = (probability, trigger_name)

        drafts = []
        for partner_id, (probability, trigger_name) in sorted(best.items(), key=lambda kv: -kv[1][0])[
            :MAX_SUGGESTIONS_PER_JOB
        ]:
            skill = conn.execute("SELECT canonical_name, category FROM skills WHERE id = ?", (partner_id,)).fetchone()
            drafts.append(
                RequirementDraft(
                    raw_text=skill["canonical_name"],
                    category=skill["category"] or "core_skill",
                    confidence=round(probability, 2),
                    source_detail=f'co-occurs with "{trigger_name}" in {round(probability * 100)}% of postings requiring it',
                    skill_id=partner_id,
                )
            )
    return drafts
