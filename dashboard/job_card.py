"""The detail card for one job: what you need to decide whether to apply, in the
order you need it. Eligibility first (can I take it?), then which resume fits best,
then coverage, then the details in tabs."""

import pandas as pd
import streamlit as st

from dashboard.charts import category_label, req_type_badge
from dashboard.ui import eligibility_label, flash, md_escape, render_eligibility, web_url
from db.connection import get_conn
from db.queries import JOB_STATUSES, job_statuses, load_profile, set_job_status
from matching.eligibility import assess_job
from matching.engine import compute_match, compute_match_batch, result_from_row
from requirements_extraction.models import CATEGORIES

MAX_PROOF_POINTS = 12
# The job whose status you just set. The Apply queue keeps showing it even when its new
# status drops it from the list.
TRIAGED_KEY = "triaged_job_id"


def load_job(job_id: int) -> dict:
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


def _stated_gaps(result: dict) -> list[dict]:
    return [g for g in result["gap_list"] if g.get("scored", True) and g["req_type"] == "explicit"]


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


def _on_status_change(job_id: int, resume_version_id: int, key: str, previous: str) -> None:
    status = st.session_state.get(key)
    if status is None:  # clicking the selected option clears it; keep the old status
        st.session_state[key] = previous
        return
    set_job_status(job_id, status, resume_version_id=resume_version_id if status == "applied" else None)
    st.session_state[TRIAGED_KEY] = job_id
    flash(f"Marked {status}.")


def _actions(job: dict, resume_version_id: int, current: str) -> None:
    link_col, status_col = st.columns([1, 3], vertical_alignment="bottom")
    url = web_url(job["posting_url"])
    if url:
        link_col.link_button(
            f"Open {md_escape(job['company'])} posting", url, icon=":material/open_in_new:", width="stretch"
        )
    else:
        link_col.caption("No posting link stored.")
    key = f"status_{job['id']}"
    status_col.segmented_control(
        "Your status",
        options=list(JOB_STATUSES),
        default=current,
        format_func=str.capitalize,
        key=key,
        on_change=_on_status_change,
        args=(job["id"], resume_version_id, key, current),
        help='"Applied" also records which resume you used.',
    )


def _best_resume(job_id: int, resume_versions: list[dict], selected_id: int) -> None:
    stored = _stored_matches(job_id)
    rows = []
    for r in resume_versions:
        m = stored.get(r["id"])
        result = result_from_row(m) if m else None
        score = result["overall_score"] if result else None
        rows.append({
            "Resume": f"{r['display_name']} / {r['version_label']}" + (" (details below)" if r["id"] == selected_id else ""),
            "Fit %": round(score * 100) if score is not None else None,
            "Stated gaps": len(_stated_gaps(result)) if score is not None else None,
            "Matched": len(result.get("matched_list", [])) if score is not None else None,
        })
    table = pd.DataFrame(rows).sort_values("Fit %", ascending=False, na_position="last")
    scored = table.dropna(subset=["Fit %"])
    if len(scored) > 1:
        best = scored.iloc[0]["Resume"].replace(" (details below)", "")
        st.markdown(f"Best pick: **{md_escape(best)}** ({int(scored.iloc[0]['Fit %'])}% fit)")
    st.dataframe(
        table,
        hide_index=True,
        width="stretch",
        column_config={"Fit %": st.column_config.ProgressColumn(format="%d%%", min_value=0, max_value=100)},
    )
    missing = [r["id"] for r in resume_versions if r["id"] not in stored]
    if missing and st.button(f"Score the other {len(missing)} resume(s) for this job (local, free)", key=f"score_others_{job_id}"):
        with st.spinner("Scoring..."):
            for rv_id in missing:
                compute_match_batch(rv_id, [job_id])
        st.rerun()


def _coverage(result: dict) -> None:
    cat_scores = result["category_scores"]
    total_ask = sum(cat_scores[c]["job_weighted"] for c in CATEGORIES) or 1
    rows = [
        {
            "Category": category_label(c),
            "Share of the job's asks": round(100 * cat_scores[c]["job_weighted"] / total_ask),
            "Covered": (
                round(100 * cat_scores[c]["resume_weighted"] / cat_scores[c]["job_weighted"])
                if cat_scores[c]["job_weighted"] > 0 else None
            ),
        }
        for c in CATEGORIES
    ]
    percent = st.column_config.ProgressColumn(format="%d%%", min_value=0, max_value=100)
    st.dataframe(
        pd.DataFrame(rows), hide_index=True, width="stretch",
        column_config={"Share of the job's asks": percent, "Covered": percent},
    )


def _credibility(result: dict) -> None:
    if result["credibility_score"] is None:
        st.caption('Credibility needs a structured resume (Resumes page → "Parse structure").')
        return
    detail = result["credibility_detail"]
    st.metric("Credibility score", f"{result['credibility_score']:.0f}/100")
    st.caption(f"Total experience: {detail['total_experience_years']} years")
    for flag in detail["flags"]:
        st.warning(md_escape(f"{flag['severity']} · {flag['kind']}: {flag['detail']}"))
    if not detail["flags"]:
        st.success("No credibility flags.")


def render_job_card(job_id: int, resume_version_id: int, resume_versions: list[dict]) -> None:
    job = load_job(job_id)
    status = job_statuses().get(job_id, {}).get("status", "new")
    eligibility, gate_results = assess_job(job["raw_text"], job["location"], job["remote_flag"], load_profile())

    existing = _stored_matches(job_id).get(resume_version_id)
    if existing is None:
        with st.spinner("Scoring this job (local, no API cost)..."):
            result = compute_match(resume_version_id, job_id)
    else:
        result = result_from_row(existing)

    # --- Header and actions ------------------------------------------------------------
    st.header(md_escape(f"{job['title']} — {job['company']}"))
    where = job["location"] or "location not listed"
    if job["remote_flag"]:
        where += " · remote"
    fit = f"{result['overall_score'] * 100:.0f}% fit" if result["overall_score"] is not None else "not scored yet"
    st.markdown(f"{md_escape(where)} · **{fit}** · eligibility: **{eligibility_label(eligibility)}**")
    _actions(job, resume_version_id, status)

    # --- 1. Eligibility ----------------------------------------------------------------
    st.subheader("1. Can you take it?")
    render_eligibility(gate_results)
    if result.get("eligibility_requirements"):
        with st.expander(f"Eligibility lines left out of the score ({len(result['eligibility_requirements'])})"):
            _markdown_list([f"- {md_escape(text)}" for text in result["eligibility_requirements"]])

    if result["needs_extraction"] or result["overall_score"] is None:
        st.warning(
            "This job has no extracted requirements yet, so there's no fit score. "
            "Extract it on the Jobs Browser page (1 Claude call)."
        )
        with st.expander("Posting text"):
            st.text(job["raw_text"])
        return

    # --- 2. Best resume ----------------------------------------------------------------
    st.subheader("2. Which resume fits best?")
    _best_resume(job_id, resume_versions, resume_version_id)

    # --- 3. Coverage -------------------------------------------------------------------
    st.subheader("3. Coverage by category")
    _coverage(result)

    # --- 4. Details --------------------------------------------------------------------
    scored_gaps = [g for g in result["gap_list"] if g.get("scored", True)]
    stated = [g for g in scored_gaps if g["req_type"] == "explicit"]
    implied = [g for g in scored_gaps if g["req_type"] == "context_inferred"]
    hints = [g for g in result["gap_list"] if not g.get("scored", True)]
    matched = result.get("matched_list", [])

    st.subheader("4. Details")
    gaps_tab, matched_tab, implied_tab, cred_tab, text_tab = st.tabs([
        f"Stated gaps ({len(stated)})",
        f"What matched ({len(matched)})",
        f"Implied and often paired ({len(implied) + len(hints)})",
        "Resume credibility",
        "Posting text",
    ])
    with gaps_tab:
        if not stated:
            st.success("Every stated requirement is covered.")
        _markdown_list([_gap_item(g) for g in stated])
    with matched_tab:
        st.caption("Proof points to echo in screening answers.")
        _markdown_list([_proof_item(i) for i in matched[:MAX_PROOF_POINTS]])
        if len(matched) > MAX_PROOF_POINTS:
            with st.expander(f"{len(matched) - MAX_PROOF_POINTS} more"):
                _markdown_list([_proof_item(i) for i in matched[MAX_PROOF_POINTS:]])
        if not matched:
            st.caption("No proof points stored. Rescore this job (button below) to fill them in.")
    with implied_tab:
        st.caption("Implied requirements are scored at lower weight. Often-paired skills are hints only, not scored.")
        _markdown_list([_gap_item(g) for g in implied + hints])
    with cred_tab:
        _credibility(result)
    with text_tab:
        st.text(job["raw_text"])

    if st.button("Rescore this job", help="Local embeddings only — no API cost", key=f"rescore_{job_id}"):
        with st.spinner("Scoring (local, no API cost)..."):
            compute_match(resume_version_id, job_id)
        st.rerun()
