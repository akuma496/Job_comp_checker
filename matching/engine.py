import json
import re
from dataclasses import asdict, dataclass

from db.connection import get_conn
from matching.degrees import Education, degree_satisfied, parse_degree_requirement, resume_education
from matching.eligibility import is_gate_text
from matching.embeddings import embed_texts
from requirements_extraction.models import CATEGORIES, is_negated
from resume.credibility import check_internal_consistency
from resume.parser import EducationEntry, parsed_resume_from_json, resume_evidence_phrases
from resume.taxonomy import _load_candidates, curated_skill_ids, find_all_skills

# How much each requirement type counts toward the score. Inferred requirements
# are further scaled by Claude's own confidence in them. Co-occurring suggestions
# come from a small corpus, so they are shown as hints but not scored.
REQ_TYPE_WEIGHTS = {"explicit": 1.0, "context_inferred": 0.6, "cooccurring": 0.0}
REQ_TYPE_PRIORITY = {"explicit": 0, "context_inferred": 1, "cooccurring": 2}

# Embedding similarity earns credit gradually instead of all-or-nothing at one
# threshold: nothing below the floor, full credit at the ceiling, linear between.
# all-MiniLM-L6-v2 scored a clean "Led a 6-person engineering team" ~0.50 against
# "ability to guide and inspire a team", so 0.50 earns partial credit.
EMBEDDING_FLOOR = 0.45
EMBEDDING_FULL = 0.70
SEVERITY_PENALTY = {"low": 5, "medium": 10, "high": 20}
_UNPARSED_DEGREE_LINE_RE = re.compile(r"\b(bachelor|master|ph\.?d|doctorate|b\.s\.|m\.s\.|b\.e\.|degree)\b", re.I)


def embedding_credit(similarity: float) -> float:
    if similarity <= EMBEDDING_FLOOR:
        return 0.0
    if similarity >= EMBEDDING_FULL:
        return 1.0
    return (similarity - EMBEDDING_FLOOR) / (EMBEDDING_FULL - EMBEDDING_FLOOR)


def requirement_weight(req: dict) -> float:
    weight = REQ_TYPE_WEIGHTS[req["req_type"]]
    if req["req_type"] == "context_inferred":
        weight *= min(1.0, max(0.0, req["confidence"] if req["confidence"] is not None else 0.5))
    return weight


@dataclass
class _ResumeContext:
    """Everything about a resume_version that's invariant across every job it's
    matched against — computed once and reused, instead of once per job."""

    phrases: list[str]
    phrase_embeddings: object  # np.ndarray | None
    resume_skill_ids: set[int]
    education: Education
    candidates: list[tuple[str, int]]
    curated_ids: set[int]
    credibility_score: float | None
    credibility_detail: dict | None


def _compute_credibility(parsed, candidates) -> tuple[float | None, dict | None]:
    """Credibility is a property of the resume alone, not the job. None until the
    resume has been structured, since the checks need real dates."""
    if parsed is None:
        return None, None
    consistency = check_internal_consistency(parsed, candidates=candidates)
    penalty = sum(SEVERITY_PENALTY[f.severity] for f in consistency.flags)
    detail = {
        "flags": [asdict(f) for f in consistency.flags],
        "total_experience_years": consistency.total_experience_years,
    }
    return max(0.0, 100.0 - penalty), detail


def resume_phrases(resume_version: dict) -> list[str]:
    """Phrases that can count as evidence: from the structured resume when there is
    one (skills, titles, bullets, education, projects), otherwise every non-empty
    line of the raw text."""
    if resume_version["parsed_json"]:
        return resume_evidence_phrases(parsed_resume_from_json(resume_version["parsed_json"]))
    raw_text = resume_version["raw_text"] or ""
    return [line.strip() for line in raw_text.splitlines() if line.strip()]


def _load_resume_context(resume_version_id: int) -> _ResumeContext:
    with get_conn() as conn:
        resume_version = conn.execute(
            "SELECT * FROM resume_versions WHERE id = ?", (resume_version_id,)
        ).fetchone()
        if resume_version is None:
            raise ValueError(f"No resume_version with id {resume_version_id}")
        resume_version = dict(resume_version)
        candidates = _load_candidates(conn)

    parsed = parsed_resume_from_json(resume_version["parsed_json"]) if resume_version["parsed_json"] else None
    phrases = resume_phrases(resume_version)
    if parsed is not None:
        education = resume_education(parsed.education)
    else:
        degree_lines = [line for line in phrases if _UNPARSED_DEGREE_LINE_RE.search(line)]
        education = resume_education([EducationEntry(degree=line, institution="") for line in degree_lines])
    credibility_score, credibility_detail = _compute_credibility(parsed, candidates)

    return _ResumeContext(
        phrases=phrases,
        phrase_embeddings=embed_texts(phrases) if phrases else None,
        resume_skill_ids=find_all_skills("\n".join(phrases), candidates=candidates),
        education=education,
        candidates=candidates,
        curated_ids=curated_skill_ids(candidates),
        credibility_score=credibility_score,
        credibility_detail=credibility_detail,
    )


def _keyword_assessment(req: dict, context: _ResumeContext) -> tuple[float, list[str], list[str]]:
    """(fraction of the requirement's skills the resume has, skills found, skills missing).
    A requirement naming several skills ("Python, SQL and Spark") gets partial credit."""
    skills = find_all_skills(req["raw_text"], candidates=context.candidates)
    if req["normalized_skill_id"] in context.curated_ids:
        skills.add(req["normalized_skill_id"])
    if not skills:
        return 0.0, [], []
    names = _skill_names(skills)
    have = [names[s] for s in skills if s in context.resume_skill_ids]
    missing = [names[s] for s in skills if s not in context.resume_skill_ids]
    return len(have) / len(skills), sorted(have), sorted(missing)


_skill_name_cache: dict[int, str] = {}


def _skill_names(skill_ids: set[int]) -> dict[int, str]:
    unknown = [s for s in skill_ids if s not in _skill_name_cache]
    if unknown:
        with get_conn() as conn:
            placeholders = ",".join("?" * len(unknown))
            for row in conn.execute(f"SELECT id, canonical_name FROM skills WHERE id IN ({placeholders})", unknown):
                _skill_name_cache[row["id"]] = row["canonical_name"]
    return {s: _skill_name_cache.get(s, str(s)) for s in skill_ids}


def _score_job(resume_version_id: int, job_id: int, context: _ResumeContext) -> dict:
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM requirements WHERE job_id = ?", (job_id,)).fetchall()
    requirements, eligibility_requirements = [], []
    for row in rows:
        req = dict(row)
        if is_negated(req["raw_text"]):
            continue  # "a degree is not required" is not a requirement
        if is_gate_text(req["raw_text"]):
            eligibility_requirements.append(req["raw_text"])
            continue
        requirements.append(req)

    category_scores = {cat: {"job_weighted": 0.0, "resume_weighted": 0.0} for cat in CATEGORIES}
    gap_list, matched_list, hints = [], [], []
    job_weighted_total = resume_weighted_total = 0.0
    needs_extraction = not any(r["req_type"] == "explicit" for r in requirements)

    assessments = {}
    for i, req in enumerate(requirements):
        degree = parse_degree_requirement(req["raw_text"])
        if degree is not None:
            ok, why = degree_satisfied(degree, context.education)
            assessments[i] = {"credit": 1.0 if ok else 0.0, "how": "degree", "evidence": why}
            continue
        fraction, have, missing = _keyword_assessment(req, context)
        assessments[i] = {
            "credit": fraction,
            "how": "keyword" if fraction > 0 else "none",
            "evidence": ", ".join(have) if have else None,
            "missing_skills": missing,
        }

    # Embeddings only for requirements keywords didn't fully cover, in one batch.
    fallback = [i for i, a in assessments.items() if a["how"] != "degree" and a["credit"] < 1.0]
    if fallback and context.phrases:
        embeddings = embed_texts([requirements[i]["raw_text"] for i in fallback])
        scores = embeddings @ context.phrase_embeddings.T
        for row_index, i in enumerate(fallback):
            best = int(scores[row_index].argmax())
            similarity = float(scores[row_index][best])
            credit = embedding_credit(similarity)
            assessments[i]["similarity"] = round(similarity, 2)
            if credit > assessments[i]["credit"]:
                assessments[i].update(credit=credit, how="embedding", evidence=context.phrases[best])

    for i, req in enumerate(requirements):
        a = assessments[i]
        credit = round(a["credit"], 3)
        weight = requirement_weight(req)
        category = req["category"]
        category_scores[category]["job_weighted"] += weight
        category_scores[category]["resume_weighted"] += weight * credit
        job_weighted_total += weight
        resume_weighted_total += weight * credit

        entry = {
            "requirement_id": req["id"],
            "req_type": req["req_type"],
            "category": category,
            "raw_text": req["raw_text"],
            "skill_id": req["normalized_skill_id"] if req["normalized_skill_id"] in context.curated_ids else None,
            "credit": credit,
            "how": a["how"],
            "evidence": a.get("evidence"),
            "similarity": a.get("similarity"),
            "missing_skills": a.get("missing_skills") or [],
            "requirement_confidence": req["confidence"],
            "source_detail": req["source_detail"],
            "scored": weight > 0,
            # Kept for older readers of gap_list_json.
            "status": "matched" if credit >= 1.0 else ("weak_match" if credit > 0 else "missing"),
            "match_confidence": credit,
            "matched_phrase": a.get("evidence") if a["how"] == "embedding" else None,
        }
        if req["req_type"] == "cooccurring":
            hints.append(entry)
        elif credit >= 1.0:
            matched_list.append(entry)
        else:
            gap_list.append(entry)

    gap_list.sort(key=lambda g: (REQ_TYPE_PRIORITY[g["req_type"]], g["credit"], -(g["requirement_confidence"] or 0)))
    gap_list.extend(sorted(hints, key=lambda g: -(g["requirement_confidence"] or 0)))
    matched_list.sort(key=lambda g: REQ_TYPE_PRIORITY[g["req_type"]])

    if needs_extraction or job_weighted_total <= 0:
        overall_score = None
    else:
        overall_score = resume_weighted_total / job_weighted_total

    result = {
        "overall_score": overall_score,
        "needs_extraction": needs_extraction,
        "category_scores": category_scores,
        "gap_list": gap_list,
        "matched_list": matched_list,
        "eligibility_requirements": eligibility_requirements,
        "credibility_score": context.credibility_score,
        "credibility_detail": context.credibility_detail,
    }

    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO matches (
                resume_version_id, job_id, overall_score, category_scores_json, gap_list_json,
                matched_json, credibility_score, credibility_detail_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (resume_version_id, job_id) DO UPDATE SET
                computed_at = datetime('now'),
                overall_score = excluded.overall_score,
                category_scores_json = excluded.category_scores_json,
                gap_list_json = excluded.gap_list_json,
                matched_json = excluded.matched_json,
                credibility_score = excluded.credibility_score,
                credibility_detail_json = excluded.credibility_detail_json
            """,
            (
                resume_version_id,
                job_id,
                overall_score,
                json.dumps(category_scores),
                json.dumps(gap_list),
                json.dumps({
                    "matched": matched_list,
                    "eligibility_requirements": eligibility_requirements,
                    "needs_extraction": needs_extraction,
                }),
                context.credibility_score,
                json.dumps(context.credibility_detail) if context.credibility_detail else None,
            ),
        )

    return result


def result_from_row(row: dict) -> dict:
    """A stored matches row in the same shape compute_match returns."""
    extra = json.loads(row["matched_json"]) if row.get("matched_json") else {}
    return {
        "overall_score": row["overall_score"],
        "needs_extraction": extra.get("needs_extraction", row["overall_score"] is None),
        "category_scores": json.loads(row["category_scores_json"]),
        "gap_list": json.loads(row["gap_list_json"]),
        "matched_list": extra.get("matched", []),
        "eligibility_requirements": extra.get("eligibility_requirements", []),
        "credibility_score": row["credibility_score"],
        "credibility_detail": json.loads(row["credibility_detail_json"]) if row["credibility_detail_json"] else None,
    }


def compute_match(resume_version_id: int, job_id: int) -> dict:
    context = _load_resume_context(resume_version_id)
    return _score_job(resume_version_id, job_id, context)


def compute_match_batch(resume_version_id: int, job_ids: list[int], progress_callback=None) -> dict[int, dict | Exception]:
    """Same as calling compute_match() once per job_id, but the resume-side setup
    (phrase list, taxonomy candidates, phrase embeddings, credibility scoring) is
    computed once for the whole batch instead of redundantly per job.

    progress_callback(index, total, job_id), if given, is called after each job is
    scored (for a UI progress bar). A per-job exception is caught, stored as the
    result for that job_id, and does not stop the rest of the batch."""
    context = _load_resume_context(resume_version_id)
    results: dict[int, dict | Exception] = {}
    for i, job_id in enumerate(job_ids):
        try:
            results[job_id] = _score_job(resume_version_id, job_id, context)
        except Exception as exc:
            results[job_id] = exc
        if progress_callback:
            progress_callback(i, len(job_ids), job_id)
    return results
