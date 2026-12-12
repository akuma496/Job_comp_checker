"""Apply queue: the ranked list of jobs you might apply to, and the selected job's
card next to it, so triage happens on one page."""

import pandas as pd
import streamlit as st

from dashboard.job_card import TRIAGED_KEY, render_job_card
from dashboard.ui import eligibility_label, flash
from db.connection import get_conn
from db.queries import JOB_STATUSES, load_profile, load_resume_versions
from matching.eligibility import assess_job
from matching.engine import compute_match_batch

_SELECTED_KEY = "queue_job_id"
OPEN_STATUSES = ["new", "shortlisted"]


def _load_queue(resume_version_id: int) -> list[dict]:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT jobs.id AS job_id, jobs.title, companies.name AS company, jobs.location,
                   jobs.remote_flag, jobs.raw_text,
                   COALESCE(job_status.status, 'new') AS status,
                   matches.overall_score, matches.job_id IS NOT NULL AS scored,
                   EXISTS (SELECT 1 FROM requirements
                           WHERE requirements.job_id = jobs.id AND req_type = 'explicit') AS extracted
            FROM jobs
            JOIN companies ON companies.id = jobs.company_id
            LEFT JOIN job_status ON job_status.job_id = jobs.id
            LEFT JOIN matches ON matches.job_id = jobs.id AND matches.resume_version_id = ?
            WHERE jobs.status = 'active'
            """,
            (resume_version_id,),
        ).fetchall()
    return [dict(r) for r in rows]


def _score_unscored(resume_version_id: int, job_ids: list[int]) -> None:
    progress = st.progress(0.0, text="Scoring (local, no API cost)...")

    def _on_progress(i: int, total: int, job_id: int) -> None:
        progress.progress((i + 1) / total, text=f"Scoring job {job_id} ({i + 1}/{total})...")

    results = compute_match_batch(resume_version_id, job_ids, progress_callback=_on_progress)
    failed = {job_id: r for job_id, r in results.items() if isinstance(r, Exception)}
    flash(f"Scored {len(results) - len(failed)} job(s).")
    for job_id, error in failed.items():
        flash(f"Job {job_id} failed: {error}", "warning")
    st.rerun()


def render() -> None:
    st.caption(
        "Triage in one place: check eligibility, pick the best resume, read the gaps, then open the "
        "posting and set your status."
    )
    resume_versions = load_resume_versions()
    if not resume_versions:
        st.info('No resumes uploaded yet. Add one on the "Resumes" page.')
        return

    # --- Filters -------------------------------------------------------------------------
    with st.container(border=True):
        r1, r2, r3 = st.columns([2, 2, 2])
        resume_labels = {f"{r['display_name']} / {r['version_label']}": r["id"] for r in resume_versions}
        resume_version_id = resume_labels[r1.selectbox("Rank with resume", list(resume_labels), key="queue_resume")]
        search = r2.text_input("Search title, company or location", key="queue_search")
        status_filter = r3.multiselect(
            "Your status", list(JOB_STATUSES), default=OPEN_STATUSES, format_func=str.capitalize, key="queue_status"
        )
        c1, c2, c3 = st.columns([2, 2, 2], vertical_alignment="bottom")
        min_fit = c1.slider("Minimum fit %", 0, 100, 0, step=5, key="queue_min_fit")
        hide_blockers = c2.checkbox(
            "Hide dealbreakers", value=True, key="queue_hide_blockers",
            help='Uses your facts under "My eligibility" in the sidebar.',
        )
        hide_unextracted = c3.checkbox("Hide jobs that need extraction", value=True, key="queue_hide_unextracted")

    jobs = _load_queue(resume_version_id)
    profile = load_profile()
    for job in jobs:
        job["eligibility"], _ = assess_job(job["raw_text"], job["location"], job["remote_flag"], profile)

    def matches_filters(job: dict, ignore_blockers: bool = False) -> bool:
        haystack = f"{job['title']} {job['company']} {job['location'] or ''}".lower()
        if search and search.lower() not in haystack:
            return False
        if status_filter and job["status"] not in status_filter:
            return False
        if not job["extracted"]:
            return not hide_unextracted
        if hide_blockers and not ignore_blockers and job["eligibility"] == "blocker":
            return False
        if job["overall_score"] is None:
            return min_fit == 0
        return job["overall_score"] * 100 >= min_fit

    shown = [j for j in jobs if matches_filters(j)]
    shown.sort(key=lambda j: (j["overall_score"] is None, -(j["overall_score"] or 0)))
    hidden_blockers = sum(1 for j in jobs if j["eligibility"] == "blocker" and matches_filters(j, ignore_blockers=True)) if hide_blockers else 0
    ready = sum(1 for j in shown if j["overall_score"] is not None and j["eligibility"] != "blocker" and j["status"] in OPEN_STATUSES)
    applied = sum(1 for j in jobs if j["status"] == "applied")
    unscored = [j["job_id"] for j in jobs if j["extracted"] and not j["scored"] and j["status"] != "archived"]

    # --- Summary -------------------------------------------------------------------------
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Ready to apply", ready, help="Shown, scored, new or shortlisted, and no dealbreaker")
    k2.metric("Dealbreakers hidden", hidden_blockers)
    k3.metric("Applied", applied)
    k4.metric("Not scored yet", len(unscored), help="Extracted jobs this resume hasn't been scored against")
    if unscored and st.button(f"Score {len(unscored)} job(s) for this resume (local, no API cost)"):
        _score_unscored(resume_version_id, unscored)

    if not shown:
        st.info(
            "No jobs match these filters. Try another status, lower the minimum fit, or add jobs "
            '(sidebar → "Add a job", or Pipeline Controls).'
        )
        return

    # --- List and card -------------------------------------------------------------------
    list_col, card_col = st.columns([5, 7], gap="large")
    shown_ids = [j["job_id"] for j in shown]
    with list_col:
        st.header(f"Jobs ({len(shown)})")
        table = pd.DataFrame(
            {
                "Fit %": [round(j["overall_score"] * 100) if j["overall_score"] is not None else None for j in shown],
                "Job": [f"{j['title']} · {j['company']}" for j in shown],
                "Eligible": [eligibility_label(j["eligibility"]) for j in shown],
                "Status": [j["status"].capitalize() for j in shown],
            }
        )
        # The key changes with the list, so a stale row selection never points at a
        # different job after a filter or status change.
        selection = st.dataframe(
            table,
            hide_index=True,
            width="stretch",
            height=min(38 + 35 * len(shown), 640),
            on_select="rerun",
            selection_mode="single-row",
            key=f"queue_table_{hash(tuple(shown_ids))}_{resume_version_id}",
            column_config={
                "Fit %": st.column_config.ProgressColumn(format="%d%%", min_value=0, max_value=100, width=90),
                "Job": st.column_config.TextColumn(width="medium", help="Title · company"),
                "Eligible": st.column_config.TextColumn(width=120, help='Set your facts under "My eligibility" in the sidebar'),
                "Status": st.column_config.TextColumn(width=100),
            },
        )
        rows = selection.selection.rows if selection and selection.selection else []
        if rows:
            st.session_state[_SELECTED_KEY] = shown_ids[rows[0]]
        st.caption("Select a row to show that job on the right.")

    selected = st.session_state.get(_SELECTED_KEY)
    just_triaged = next((j for j in jobs if j["job_id"] == selected == st.session_state.get(TRIAGED_KEY)), None)
    if selected not in shown_ids and not just_triaged:
        selected = shown_ids[0]
        st.session_state[_SELECTED_KEY] = selected
    with card_col:
        if selected not in shown_ids:
            # Its new status took it off the list. Keep its card up, so another job's status
            # buttons don't appear under your cursor.
            note_col, next_col = st.columns([3, 1], vertical_alignment="center")
            note_col.info(f"Marked {just_triaged['status']}, so this job is no longer in the list.")
            if next_col.button("Next job", icon=":material/arrow_forward:", width="stretch"):
                st.session_state[_SELECTED_KEY] = shown_ids[0]
                st.rerun()
        render_job_card(selected, resume_version_id, resume_versions)
