import json
from collections import Counter

import pandas as pd
import streamlit as st

from dashboard.charts import build_gap_bar_figure, build_heatmap_figure, category_label
from dashboard.ui import flash
from db.connection import get_conn
from db.queries import JOB_STATUSES, NOT_ARCHIVED_SQL, job_statuses, load_profile, load_resume_versions
from matching.eligibility import assess_job
from matching.engine import compute_match_batch
from requirements_extraction.models import CATEGORIES

TOP_N_GAPS = 15
HEATMAP_MAX_ROWS = 40


def _active_job_ids() -> list[int]:
    """Live jobs you might apply to (archived ones are reference text only)."""
    with get_conn() as conn:
        rows = conn.execute(f"SELECT id FROM jobs WHERE status = 'active' AND {NOT_ARCHIVED_SQL}").fetchall()
    return [r["id"] for r in rows]


def _matched_job_ids(resume_version_id: int) -> set[int]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT job_id FROM matches WHERE resume_version_id = ?", (resume_version_id,)
        ).fetchall()
    return {r["job_id"] for r in rows}


def _load_matches_with_jobs(resume_version_id: int) -> list[dict]:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT matches.*, jobs.title, jobs.posting_url, jobs.location, jobs.remote_flag, jobs.raw_text,
                   companies.name AS company
            FROM matches
            JOIN jobs ON jobs.id = matches.job_id
            JOIN companies ON companies.id = jobs.company_id
            WHERE matches.resume_version_id = ? AND jobs.status = 'active'
            ORDER BY matches.overall_score IS NULL, matches.overall_score DESC
            """,
            (resume_version_id,),
        ).fetchall()
    return [dict(r) for r in rows]


def _skill_names() -> dict[int, str]:
    with get_conn() as conn:
        return {r["id"]: r["canonical_name"] for r in conn.execute("SELECT id, canonical_name FROM skills")}


def render() -> None:
    st.caption(
        "Your most common gaps across many jobs, and how well one resume covers each category. "
        "To triage single jobs, use the Apply queue."
    )

    resume_versions = load_resume_versions()
    if not resume_versions:
        st.info('No resumes uploaded yet. Add one on the "Resumes" page.')
        return

    resume_options = {f"{r['display_name']} / {r['version_label']}": r["id"] for r in resume_versions}
    resume_version_id = resume_options[st.selectbox("Resume version", list(resume_options), key="insights_resume")]

    active_ids = set(_active_job_ids())
    missing_ids = active_ids - _matched_job_ids(resume_version_id)

    def _run_matches(job_ids: list[int]) -> None:
        progress = st.progress(0.0, text="Scoring (local, no API cost)...")

        def _on_progress(i: int, total: int, job_id: int) -> None:
            progress.progress((i + 1) / total, text=f"Scoring job {job_id} ({i + 1}/{total})...")

        results = compute_match_batch(resume_version_id, job_ids, progress_callback=_on_progress)
        failed = {job_id: r for job_id, r in results.items() if isinstance(r, Exception)}
        flash(f"Scored {len(results) - len(failed)} job(s).")
        for job_id, error in failed.items():
            flash(f"Job {job_id} failed: {error}", "warning")
        st.rerun()

    col1, col2 = st.columns(2)
    with col1:
        if missing_ids and st.button(f"Score {len(missing_ids)} unscored job(s) (local, no API cost)"):
            _run_matches(sorted(missing_ids))
    with col2:
        if active_ids and st.button(
            f"Rescore all {len(active_ids)} non-archived job(s) (local, no API cost)",
            help="Redo every match, not just missing ones: after tuning changes, or to fill in proof points on old scores.",
        ):
            _run_matches(sorted(active_ids))

    matches = _load_matches_with_jobs(resume_version_id)
    if not matches:
        st.info("No jobs scored yet for this resume version.")
        return

    profile = load_profile()
    statuses = job_statuses()
    for m in matches:
        m["eligibility"], _ = assess_job(m["raw_text"], m["location"], m["remote_flag"], profile)
        m["job_status"] = statuses.get(m["job_id"], {}).get("status", "new")

    # --- Filters -------------------------------------------------------------------
    with st.container(border=True):
        f1, f2, f3 = st.columns([2, 2, 1])
        search = f1.text_input("Search title or company", key="insights_search")
        status_filter = f2.multiselect(
            "Your status", list(JOB_STATUSES), format_func=str.capitalize, key="insights_status",
            help="Leave empty to include every job, archived ones too.",
        )
        min_score = f3.slider("Minimum fit %", 0, 100, 0, step=5, key="insights_min_fit")
        hide_blockers = st.checkbox(
            "Leave out dealbreakers", value=False, key="insights_hide_blockers",
            help='Uses your facts under "My eligibility" in the sidebar.',
        )

    def keep(m: dict) -> bool:
        if m["overall_score"] is None:
            return False
        if search and search.lower() not in f"{m['title']} {m['company']}".lower():
            return False
        if status_filter and m["job_status"] not in status_filter:
            return False
        if hide_blockers and m["eligibility"] == "blocker":
            return False
        return m["overall_score"] * 100 >= min_score

    shown = [m for m in matches if keep(m)]
    st.write(f"{len(shown)} scored job(s) included")

    scored = [m for m in shown if m["overall_score"] is not None]
    if not scored:
        return

    # Gaps are counted per canonical skill when the requirement maps to one, so
    # "Python", "python" and "Strong Python skills" are one bar.
    names = _skill_names()
    gap_counter: Counter[str] = Counter()
    for m in scored:
        seen_in_job = set()
        for gap in json.loads(m["gap_list_json"]):
            if gap.get("status") != "missing" or not gap.get("scored", True):
                continue
            key = names.get(gap.get("skill_id")) or " ".join(gap["raw_text"].lower().split())
            if key not in seen_in_job:
                seen_in_job.add(key)
                gap_counter[key] += 1

    st.header(f"Most frequent gaps (top {TOP_N_GAPS})")
    if gap_counter:
        top_gaps = gap_counter.most_common(TOP_N_GAPS)
        st.plotly_chart(build_gap_bar_figure([g[0] for g in top_gaps], [g[1] for g in top_gaps]), width="stretch")
        with st.expander("Show as a table"):
            st.dataframe(
                pd.DataFrame(top_gaps, columns=["Requirement", "Jobs missing it"]), hide_index=True, width="stretch"
            )
    else:
        st.success("No missing requirements across the jobs shown.")

    categories = list(CATEGORIES)
    heatmap_matches = sorted(scored, key=lambda m: m["overall_score"])[:HEATMAP_MAX_ROWS]
    row_labels, heatmap_z = [], []
    for m in heatmap_matches:
        # The job id keeps labels unique: Plotly merges rows with the same label.
        row_labels.append(f"{m['title']} — {m['company']} (#{m['job_id']})")
        cat_scores = json.loads(m["category_scores_json"])
        heatmap_z.append([
            (cat_scores[c]["resume_weighted"] / cat_scores[c]["job_weighted"]) if cat_scores[c]["job_weighted"] > 0 else None
            for c in categories
        ])
    st.header("Coverage heatmap")
    st.caption(f"Weakest {len(heatmap_matches)} of the jobs shown: how much of each category this resume covers.")
    st.plotly_chart(build_heatmap_figure(row_labels, categories, heatmap_z), width="stretch")
    with st.expander("Show as a table"):
        table = pd.DataFrame(
            [[label] + [round(v * 100) if v is not None else None for v in row] for label, row in zip(row_labels, heatmap_z)],
            columns=["Job"] + [category_label(c) for c in categories],
        )
        percent = st.column_config.ProgressColumn(format="%d%%", min_value=0, max_value=100)
        st.dataframe(
            table, hide_index=True, width="stretch",
            column_config={category_label(c): percent for c in categories},
        )
