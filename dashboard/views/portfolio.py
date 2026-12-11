import json
from collections import Counter

import pandas as pd
import streamlit as st

from dashboard.charts import build_gap_bar_figure, build_heatmap_figure, category_label
from dashboard.ui import eligibility_label, flash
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
    st.caption("Every tracked job for one resume version: what to apply to next, and your most common gaps.")

    resume_versions = load_resume_versions()
    if not resume_versions:
        st.info('No resumes uploaded yet. Add one on the "Resumes" page.')
        return

    resume_options = {f"{r['display_name']} / {r['version_label']} (#{r['id']})": r["id"] for r in resume_versions}
    resume_version_id = resume_options[st.selectbox("Resume version", list(resume_options.keys()))]

    active_ids = set(_active_job_ids())
    missing_ids = active_ids - _matched_job_ids(resume_version_id)

    def _run_matches(job_ids: list[int]) -> None:
        progress = st.progress(0.0)
        status = st.empty()

        def _on_progress(i: int, total: int, job_id: int) -> None:
            status.write(f"Matching job {job_id} ({i + 1}/{total})...")
            progress.progress((i + 1) / total)

        results = compute_match_batch(resume_version_id, job_ids, progress_callback=_on_progress)
        status.empty()
        failed = {job_id: r for job_id, r in results.items() if isinstance(r, Exception)}
        flash(f"Matched {len(results) - len(failed)} job(s).")
        for job_id, error in failed.items():
            flash(f"Job {job_id} failed: {error}", "warning")
        st.rerun()

    col1, col2 = st.columns(2)
    with col1:
        if missing_ids and st.button(f"Score {len(missing_ids)} unscored job(s) (local, no API cost)"):
            _run_matches(sorted(missing_ids))
    with col2:
        if active_ids and st.button(
            f"Rescore all {len(active_ids)} job(s) (local, no API cost)",
            help="Force-redo every match, not just missing ones — useful after tuning changes (thresholds, taxonomy, etc.)",
        ):
            _run_matches(sorted(active_ids))

    matches = _load_matches_with_jobs(resume_version_id)
    if not matches:
        st.info("No matches computed yet for this resume version.")
        return

    profile = load_profile()
    statuses = job_statuses()
    for m in matches:
        m["eligibility"], _ = assess_job(m["raw_text"], m["location"], m["remote_flag"], profile)
        m["job_status"] = statuses.get(m["job_id"], {}).get("status", "new")

    # --- Filters -------------------------------------------------------------------
    with st.container(border=True):
        f1, f2, f3 = st.columns([2, 2, 1])
        search = f1.text_input("Search title or company", key="portfolio_search")
        status_filter = f2.multiselect("Status", list(JOB_STATUSES), default=["new", "shortlisted"])
        min_score = f3.slider("Min match %", 0, 100, 0, step=5)
        g1, g2 = st.columns(2)
        hide_blockers = g1.checkbox("Hide dealbreakers", value=True, help='Set your facts under "My eligibility" in the sidebar.')
        hide_incomplete = g2.checkbox("Hide jobs that need extraction", value=True)

    def keep(m: dict) -> bool:
        if search and search.lower() not in f"{m['title']} {m['company']}".lower():
            return False
        if status_filter and m["job_status"] not in status_filter:
            return False
        if hide_blockers and m["eligibility"] == "blocker":
            return False
        if m["overall_score"] is None:
            return not hide_incomplete
        return m["overall_score"] * 100 >= min_score

    shown = [m for m in matches if keep(m)]
    st.write(f"{len(shown)} of {len(matches)} job(s) shown")
    if not profile:
        st.caption('Tip: fill in "My eligibility" in the sidebar so jobs you can\'t take are flagged.')

    st.header("Best matches")
    best_matches_df = pd.DataFrame(
        [
            {
                "Rank": i + 1,
                "Job": m["title"],
                "Company": m["company"],
                "Location": m["location"] or "",
                "Match %": round(m["overall_score"] * 100) if m["overall_score"] is not None else None,
                "Eligible": eligibility_label(m["eligibility"]),
                "Status": m["job_status"],
            }
            for i, m in enumerate(shown)
        ]
    )
    if shown:
        selection = st.dataframe(
            best_matches_df,
            hide_index=True,
            width="stretch",
            on_select="rerun",
            selection_mode="single-row",
            column_config={
                "Match %": st.column_config.ProgressColumn(
                    format="%d%%", min_value=0, max_value=100,
                    help="Blank means this job still needs requirement extraction",
                ),
                "Eligible": st.column_config.TextColumn(help='Set your facts under "My eligibility" in the sidebar'),
            },
        )
        selected_rows = selection.selection.rows if selection and selection.selection else []
        if selected_rows:
            selected_match = shown[selected_rows[0]]
            name = f"{selected_match['title']} — {selected_match['company']}"
            open_col, posting_col = st.columns(2)
            if open_col.button(f"Open match details: {name}", icon=":material/arrow_forward:", width="stretch"):
                from dashboard.navigation import SINGLE_JOB  # imported here: navigation imports this module

                st.session_state["_jump_to_job_id"] = selected_match["job_id"]
                st.session_state["_jump_to_resume_version_id"] = resume_version_id
                st.switch_page(SINGLE_JOB)
            if selected_match["posting_url"]:
                posting_col.link_button(
                    f"Open posting: {name}", selected_match["posting_url"], icon=":material/open_in_new:", width="stretch"
                )
        else:
            st.caption("Select a row to open its match details or its posting.")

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
