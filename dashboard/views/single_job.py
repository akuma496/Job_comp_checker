import pandas as pd
import streamlit as st

from dashboard.charts import category_label, req_type_badge
from dashboard.ui import flash, md_escape, render_eligibility
from db.connection import get_conn
from db.queries import job_statuses, load_profile, load_resume_versions, set_job_status
from matching.eligibility import assess_job
from matching.engine import compute_match, compute_match_batch, result_from_row
from requirements_extraction.models import CATEGORIES

MAX_PROOF_POINTS = 12


def _load_jobs() -> list[dict]:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT jobs.id, jobs.title, companies.name AS company,
                   COALESCE(job_status.status, 'new') AS triage
            FROM jobs
            JOIN companies ON companies.id = jobs.company_id
            LEFT JOIN job_status ON job_status.job_id = jobs.id
            WHERE jobs.status = 'active'
            ORDER BY jobs.last_seen_at DESC
            """
        ).fetchall()
    return [dict(r) for r in rows]


def _load_job(job_id: int) -> dict:
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT jobs.*, companies.name AS company FROM jobs
            JOIN companies ON companies.id = jobs.company_id WHERE jobs.id = ?
            """,
            (job_id,),
        ).fetchone()
    return dict(row)


def _stored_matches(job_id: int) -> dict[int, dict]:
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM matches WHERE job_id = ?", (job_id,)).fetchall()
    return {r["resume_version_id"]: dict(r) for r in rows}


def _gap_item(gap: dict) -> str:
    """One markdown list item: type badge, status word, category, requirement, and
    the details on a second line."""
    status = "Partial" if gap.get("credit", 0) > 0 else "Missing"
    line = (
        f"- {req_type_badge(gap['req_type'])} **{status}** · {md_escape(category_label(gap['category']))} · "
        f"{md_escape(gap['raw_text'])}"
    )
    details = []
    if gap.get("missing_skills"):
        details.append("missing: " + ", ".join(gap["missing_skills"]))
    if gap.get("how") == "embedding" and gap.get("evidence"):
        details.append(f'closest resume line: "{gap["evidence"]}" (similarity {gap.get("similarity", 0):.2f})')
    elif gap.get("how") == "degree" and gap.get("evidence"):
        details.append(gap["evidence"])
    if gap.get("source_detail"):
        details.append(f"why: {gap['source_detail']}")
    if details:
        line += "  \n  :small[" + md_escape(" · ".join(details)) + "]"
    return line


def _proof_item(item: dict) -> str:
    evidence = item.get("evidence") or ""
    how = {"keyword": "keyword", "embedding": "similar wording", "degree": "degree"}.get(item.get("how"), "")
    line = f"- {md_escape(item['raw_text'])}"
    if evidence:
        line += "  \n  :small[" + md_escape(f"{how}: {evidence}") + "]"
    return line


def _markdown_list(items: list[str]) -> None:
    """One st.markdown call per list, so it is a real list (screen readers announce
    "list, 12 items") rather than 12 separate paragraphs."""
    if items:
        st.markdown("\n".join(items))


def _status_buttons(job_id: int, resume_version_id: int, current: str, posting_url: str | None) -> None:
    cols = st.columns(5)
    if posting_url:
        cols[0].link_button("Open posting", posting_url, icon=":material/open_in_new:", width="stretch")
    actions = [("Mark applied", "applied"), ("Shortlist", "shortlisted"), ("Skip", "skipped"), ("Reset to new", "new")]
    for col, (label, status) in zip(cols[1:], actions):
        if col.button(label, key=f"status_{status}_{job_id}", disabled=current == status, width="stretch"):
            set_job_status(job_id, status, resume_version_id=resume_version_id if status == "applied" else None)
            flash(f"Marked {status}.")
            st.rerun()


def _resume_comparison(job_id: int, resume_versions: list[dict]) -> None:
    stored = _stored_matches(job_id)
    rows = []
    for r in resume_versions:
        m = stored.get(r["id"])
        score = m["overall_score"] if m else None
        rows.append({
            "Resume": f"{r['display_name']} / {r['version_label']}",
            "Match %": round(score * 100) if score is not None else None,
            "Computed": "yes" if m else "no",
        })
    st.dataframe(
        pd.DataFrame(rows).sort_values("Match %", ascending=False, na_position="last"),
        hide_index=True,
        width="stretch",
        column_config={"Match %": st.column_config.ProgressColumn(format="%d%%", min_value=0, max_value=100)},
    )
    missing = [r["id"] for r in resume_versions if r["id"] not in stored]
    if missing and st.button(f"Score the other {len(missing)} resume(s) for this job (local, free)"):
        with st.spinner("Scoring..."):
            for rv_id in missing:
                compute_match_batch(rv_id, [job_id])
        st.rerun()


def render() -> None:
    all_jobs = _load_jobs()
    resume_versions = load_resume_versions()
    if not all_jobs:
        st.info("No jobs ingested yet.")
        return
    if not resume_versions:
        st.info('No resumes uploaded yet. Add one on the "Resumes" page.')
        return

    jump_job_id = st.session_state.pop("_jump_to_job_id", None)
    jump_resume_id = st.session_state.pop("_jump_to_resume_version_id", None)
    if jump_job_id is not None:
        st.session_state["single_job_search"] = ""

    search_col, archived_col = st.columns([3, 1], vertical_alignment="bottom")
    search_term = search_col.text_input(
        "Search jobs (title or company)", placeholder='e.g. "AI Engineer" or "mistral"', key="single_job_search"
    )
    show_archived = archived_col.checkbox("Include archived jobs", key="single_job_archived")
    jobs = [j for j in all_jobs if show_archived or j["triage"] != "archived" or j["id"] == jump_job_id]
    if not jobs:
        st.info('Every job is archived. Tick "Include archived jobs" to see them.')
        return
    filtered_jobs = [
        j for j in jobs if search_term.lower() in j["title"].lower() or search_term.lower() in j["company"].lower()
    ]
    if search_term and not filtered_jobs:
        st.warning("No jobs match that search.")
        return

    job_options = {f"{j['title']} — {j['company']} (#{j['id']})": j["id"] for j in filtered_jobs}
    resume_options = {f"{r['display_name']} / {r['version_label']} (#{r['id']})": r["id"] for r in resume_versions}
    job_labels = list(job_options.keys())
    resume_labels = list(resume_options.keys())
    default_job_index = next((i for i, l in enumerate(job_labels) if job_options[l] == jump_job_id), 0)
    default_resume_index = next((i for i, l in enumerate(resume_labels) if resume_options[l] == jump_resume_id), 0)

    col1, col2 = st.columns(2)
    job_id = job_options[col1.selectbox("Job", job_labels, index=default_job_index)]
    resume_version_id = resume_options[col2.selectbox("Resume version", resume_labels, index=default_resume_index)]

    job = _load_job(job_id)
    status = job_statuses().get(job_id, {}).get("status", "new")

    # --- Decision card ---------------------------------------------------------------
    st.header(md_escape(f"{job['title']} — {job['company']}"))
    where = job["location"] or "location not listed"
    if job["remote_flag"]:
        where += " · remote"
    st.markdown(md_escape(where) + f" · status: **{status}**")
    _status_buttons(job_id, resume_version_id, status, job["posting_url"])

    _, gate_results = assess_job(job["raw_text"], job["location"], job["remote_flag"], load_profile())
    render_eligibility(gate_results)

    existing = _stored_matches(job_id).get(resume_version_id)
    recompute = st.button("Recompute match", help="Local embeddings only — no API cost")
    if recompute or existing is None:
        with st.spinner("Computing match (local, no API cost)..."):
            result = compute_match(resume_version_id, job_id)
    else:
        result = result_from_row(existing)

    if result["needs_extraction"] or result["overall_score"] is None:
        st.warning(
            "This job has no extracted requirements yet, so there's no score. "
            "Extract it on the Jobs Browser page (1 Claude call)."
        )
        with st.expander("Posting text"):
            st.text(job["raw_text"])
        return

    metric_col, compare_col = st.columns([1, 2])
    metric_col.metric("Match score", f"{result['overall_score'] * 100:.0f}%")
    if len(resume_versions) > 1:
        with compare_col:
            _resume_comparison(job_id, resume_versions)

    scored_gaps = [g for g in result["gap_list"] if g.get("scored", True)]
    explicit_gaps = [g for g in scored_gaps if g["req_type"] == "explicit"]
    inferred_gaps = [g for g in scored_gaps if g["req_type"] == "context_inferred"]
    hints = [g for g in result["gap_list"] if not g.get("scored", True)]

    gaps_col, proof_col = st.columns(2)
    with gaps_col:
        st.subheader(f"Gaps stated in the posting ({len(explicit_gaps)})")
        if not explicit_gaps:
            st.success("Every stated requirement is covered.")
        _markdown_list([_gap_item(g) for g in explicit_gaps])
    with proof_col:
        matched = result.get("matched_list", [])
        st.subheader(f"What matched ({len(matched)})")
        st.caption("Proof points to echo in screening answers.")
        _markdown_list([_proof_item(i) for i in matched[:MAX_PROOF_POINTS]])
        if len(matched) > MAX_PROOF_POINTS:
            with st.expander(f"{len(matched) - MAX_PROOF_POINTS} more"):
                _markdown_list([_proof_item(i) for i in matched[MAX_PROOF_POINTS:]])

    with st.expander(f"Implied requirements not covered ({len(inferred_gaps)})"):
        _markdown_list([_gap_item(g) for g in inferred_gaps])
    if result.get("eligibility_requirements"):
        with st.expander(f"Eligibility lines left out of the score ({len(result['eligibility_requirements'])})"):
            _markdown_list([f"- {md_escape(text)}" for text in result["eligibility_requirements"]])
    with st.expander(f"Often paired with these skills, not scored ({len(hints)})"):
        _markdown_list([_gap_item(g) for g in hints])

    with st.expander("Coverage by category and resume credibility"):
        cat_scores = result["category_scores"]
        total_ask = sum(cat_scores[c]["job_weighted"] for c in CATEGORIES) or 1
        coverage_rows = [
            {
                "Category": category_label(c),
                "Share of the job's asks": round(100 * cat_scores[c]["job_weighted"] / total_ask),
                "Covered by this resume": (
                    round(100 * cat_scores[c]["resume_weighted"] / cat_scores[c]["job_weighted"])
                    if cat_scores[c]["job_weighted"] > 0 else None
                ),
            }
            for c in CATEGORIES
        ]
        percent = st.column_config.ProgressColumn(format="%d%%", min_value=0, max_value=100)
        st.dataframe(
            pd.DataFrame(coverage_rows),
            hide_index=True,
            width="stretch",
            column_config={"Share of the job's asks": percent, "Covered by this resume": percent},
        )
        if result["credibility_score"] is not None:
            detail = result["credibility_detail"]
            st.metric("Credibility score", f"{result['credibility_score']:.0f}/100")
            st.caption(f"Total experience: {detail['total_experience_years']} years")
            for flag in detail["flags"]:
                st.warning(md_escape(f"{flag['severity']} · {flag['kind']}: {flag['detail']}"))
        else:
            st.caption('Credibility needs a structured resume ("Resumes" page → "Parse structure").')

    with st.expander("Posting text"):
        st.text(job["raw_text"])
