"""Keyword Scanner: the skills, phrases, verbs and format the postings use, next to
what one resume says. Local only, no API cost."""

import pandas as pd
import streamlit as st

from db.connection import get_conn
from db.queries import load_resume_versions
from matching.corpus import Posting, TermCount, build_report
from resume.taxonomy import _load_candidates

SCOPES = {"Archived jobs": "archived", "All jobs": "all"}


def _load_postings(scope: str) -> list[dict]:
    where = "WHERE job_status.status = 'archived'" if scope == "archived" else ""
    with get_conn() as conn:
        rows = conn.execute(
            f"""
            SELECT jobs.id, companies.name AS company, jobs.title, jobs.raw_text
            FROM jobs
            JOIN companies ON companies.id = jobs.company_id
            LEFT JOIN job_status ON job_status.job_id = jobs.id
            {where}
            """
        ).fetchall()
    return [dict(r) for r in rows]


def _resume_text(resume_version_id: int | None) -> str:
    if resume_version_id is None:
        return ""
    with get_conn() as conn:
        row = conn.execute("SELECT raw_text FROM resume_versions WHERE id = ?", (resume_version_id,)).fetchone()
    return (row["raw_text"] or "") if row else ""


@st.cache_data(ttl=600, show_spinner="Scanning postings (local, no API cost)...")
def _report(scope: str, title_terms: tuple[str, ...], resume_version_id: int | None, min_companies: int):
    postings = [
        Posting(r["id"], r["company"], r["title"], r["raw_text"])
        for r in _load_postings(scope)
        if not title_terms or any(t in r["title"].lower() for t in title_terms)
    ]
    with get_conn() as conn:
        candidates = _load_candidates(conn)
        names = {r["id"]: r["canonical_name"] for r in conn.execute("SELECT id, canonical_name FROM skills")}
    return build_report(postings, _resume_text(resume_version_id), candidates, names, min_companies=min_companies)


def clear_report_cache() -> None:
    """Call after archiving or restoring jobs: the "Archived jobs" scope changed."""
    _report.clear()


def _term_table(terms: list[TermCount], total_companies: int, label: str, has_resume: bool, missing_only: bool) -> None:
    rows = [t for t in terms if not (missing_only and t.in_resume)]
    if not rows:
        st.success("Nothing to show: your resume already has every item in this list." if missing_only else "Nothing found.")
        return
    table = pd.DataFrame(
        {
            label: [t.term for t in rows],
            "Share of companies": [round(100 * t.companies / total_companies) for t in rows],
            "Companies": [t.companies for t in rows],
            "Postings": [t.postings for t in rows],
            "In your resume": [("Yes" if t.in_resume else "No") if has_resume else "—" for t in rows],
        }
    )
    st.dataframe(
        table,
        hide_index=True,
        width="stretch",
        column_config={
            "Share of companies": st.column_config.ProgressColumn(format="%d%%", min_value=0, max_value=100),
        },
    )


def render() -> None:
    st.caption(
        "What the postings ask for, in their own words, next to what your resume says. Counted per company, "
        "so one company's repeated template doesn't dominate. Local only, no API cost."
    )

    resume_versions = load_resume_versions()
    with st.container(border=True):
        c1, c2, c3 = st.columns([2, 3, 3])
        scope_label = c1.radio("Postings to scan", list(SCOPES), horizontal=True)
        titles_text = c2.text_input(
            "Only titles containing (comma-separated)", placeholder="AI Engineer, ML Engineer",
            help="Leave empty to scan every posting.",
        )
        resume_labels = {f"{r['display_name']} / {r['version_label']} (#{r['id']})": r["id"] for r in resume_versions}
        resume_choice = c3.selectbox("Compare with resume", list(resume_labels) or ["No resumes uploaded"])
        d1, d2 = st.columns(2)
        min_companies = d1.slider(
            "Minimum companies", 1, 10, 2, help="Hide terms that fewer companies than this mention."
        )
        missing_only = d2.checkbox("Only show what your resume is missing", disabled=not resume_labels)

    scope = SCOPES[scope_label]
    title_terms = tuple(t.strip().lower() for t in titles_text.split(",") if t.strip())
    resume_version_id = resume_labels.get(resume_choice)
    report = _report(scope, title_terms, resume_version_id, min_companies)

    if report.postings == 0:
        if scope == "archived":
            st.info('No archived jobs yet. Archive older jobs under Pipeline Controls → "Archive jobs", or scan all jobs.')
        else:
            st.info("No postings match those titles.")
        return

    has_resume = resume_version_id is not None
    top_skills = report.skills[:20]
    m1, m2, m3 = st.columns(3)
    m1.metric("Postings scanned", report.postings)
    m2.metric("Companies", report.companies)
    if has_resume and top_skills:
        m3.metric("Top 20 skills on your resume", f"{sum(t.in_resume for t in top_skills)} of {len(top_skills)}")

    skills_tab, phrases_tab, verbs_tab, format_tab = st.tabs(["Skills", "Phrases", "Action verbs", "Format"])
    with skills_tab:
        st.caption("Skills from the curated skills list, by how many companies ask for them.")
        _term_table(report.skills, report.companies, "Skill", has_resume, missing_only)
    with phrases_tab:
        st.caption(
            "Two- and three-word phrases recruiters repeat across companies (hiring boilerplate left out). "
            "Phrases your resume lacks are wording you could mirror, where it's true for you."
        )
        _term_table(report.phrases, report.companies, "Phrase", has_resume, missing_only)
    with verbs_tab:
        st.caption("How postings describe the work. Starting resume bullets with the same verbs helps keyword filters.")
        _term_table(report.verbs, report.companies, "Verb", has_resume, missing_only)
    with format_tab:
        st.subheader("Sections and details postings include")
        st.dataframe(
            pd.DataFrame(
                {
                    "Section or detail": [name for name, _ in report.sections],
                    "Share of postings": [round(100 * n / report.postings) for _, n in report.sections],
                    "Postings": [n for _, n in report.sections],
                }
            ),
            hide_index=True,
            width="stretch",
            column_config={
                "Share of postings": st.column_config.ProgressColumn(format="%d%%", min_value=0, max_value=100)
            },
        )
        st.subheader("Years of experience asked")
        stated = sorted((y, n) for y, n in report.years.items() if y is not None)
        not_stated = report.years.get(None, 0)
        if stated:
            st.dataframe(
                pd.DataFrame({"Years asked (lowest figure in the posting)": [y for y, _ in stated], "Postings": [n for _, n in stated]}),
                hide_index=True,
                width="stretch",
            )
        st.caption(f"{not_stated} of {report.postings} posting(s) state no years figure.")
