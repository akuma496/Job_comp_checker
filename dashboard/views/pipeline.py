from datetime import date, timedelta

import streamlit as st

from dashboard.ui import flash
from dashboard.views.keywords import clear_report_cache
from db.queries import archive_jobs_first_seen_before, count_archivable, unarchive_all
from ingestion.discovery import MAX_PAGES, SearchSpec, build_query
from ingestion.manual import ingest_manual_posting
from ingestion.pipeline import run_pipeline
from ingestion.registry import ATS_REGISTRY
from requirements_extraction.pipeline import (
    finalize_cooccurrence_for_batch,
    incomplete_job_ids,
    process_job,
    rebuild_taxonomy_links,
)


@st.dialog("Run ingestion?")
def _confirm_ingestion(spec: SearchSpec, refresh_all: bool) -> None:
    searches = len(ATS_REGISTRY) * spec.pages
    st.write(
        f'This searches for "{spec.label}" and uses up to **{searches} Serper.dev searches** '
        "(paid credit). Reading the job boards themselves is free."
    )
    st.caption(f"Example query: `{build_query(spec, 'ashby')}`")
    confirm_col, cancel_col = st.columns(2)
    if cancel_col.button("Cancel", width="stretch"):
        st.rerun()
    if confirm_col.button(f"Run ({searches} searches)", type="primary", width="stretch"):
        with st.spinner(f'Searching and pulling postings for "{spec.label}"...'):
            try:
                stats = run_pipeline(spec, refresh_all=refresh_all)
            except Exception as exc:
                st.error(f"Ingestion failed: {exc}")
                return
        flash(
            f"New companies: {stats['new_companies']} · Postings seen: {stats['jobs_seen']} · "
            f"Postings matching: {stats['jobs_matched']} · Serper searches: up to {stats['search_queries']}"
        )
        for error in stats["errors"]:
            flash(f"Skipped {error}", "warning")
        st.rerun()


def _ingestion_section() -> None:
    st.header("1. Pull jobs (Serper.dev search + ATS boards)")
    st.caption(
        f"Searches Greenhouse, Lever, Ashby, Workable and SmartRecruiters. Costs one Serper.dev "
        f"search per ATS per results page ({len(ATS_REGISTRY)} × pages per run), not per job."
    )
    titles_text = st.text_area("Role titles (one per line, any of them can match)", value="AI Engineer", height=90)
    col_kw, col_loc, col_pages = st.columns([3, 2, 1])
    keywords_text = col_kw.text_input(
        "Required keywords (comma-separated)", placeholder="LLM, Python",
        help="Every search result and every kept posting must mention all of these.",
    )
    location = col_loc.text_input(
        "Location", placeholder="San Francisco",
        help="Added to the search, and postings elsewhere are skipped. Remote postings always pass.",
    )
    pages = col_pages.number_input("Result pages", min_value=1, max_value=MAX_PAGES, value=1)
    refresh_all = st.checkbox(
        "Also re-read every company found by earlier searches",
        help="Slower. Without it, only the companies this search finds are read.",
    )

    titles = [t.strip() for t in titles_text.splitlines() if t.strip()]
    keywords = [k.strip() for k in keywords_text.split(",") if k.strip()]
    if not titles:
        st.caption("Add at least one role title to run ingestion.")
    if st.button("Run ingestion…", disabled=not titles):
        _confirm_ingestion(SearchSpec(titles=titles, keywords=keywords, location=location, pages=int(pages)), refresh_all)


def _manual_section() -> None:
    st.header("2. Add a job by hand")
    st.caption("For postings from LinkedIn, Workday or a company site. Extract it afterwards (1 Claude call).")
    # A new key empties the form after a successful add; after an error the text stays.
    form_round = st.session_state.setdefault("_manual_form_round", 0)
    with st.form(f"manual_job_form_{form_round}"):
        c1, c2 = st.columns(2)
        company = c1.text_input("Company")
        title = c2.text_input("Job title")
        c3, c4 = st.columns(2)
        url = c3.text_input("Link to the posting", help="Used to open it later and to spot duplicates.")
        location = c4.text_input("Location")
        text = st.text_area("Posting text (paste the whole description)", height=200)
        extract_now = st.checkbox("Extract requirements now (1 Claude call)")
        submitted = st.form_submit_button("Add job")
    if submitted:
        empty = [name for name, value in (("Company", company), ("Job title", title), ("Posting text", text)) if not value.strip()]
        if empty:
            st.error(f"Required but empty: {', '.join(empty)}. Fill them in and add the job again.")
            return
        job_id = ingest_manual_posting(text, title.strip(), company.strip(), posting_url=url, location=location)
        message = f'Added "{title.strip()}" at {company.strip()} (job #{job_id}).'
        if extract_now:
            try:
                stats = process_job(job_id)
                message += f" Extracted {stats['explicit']} explicit requirement(s)."
            except Exception as exc:
                flash(f"Job added, but extraction failed: {exc}", "error")
        flash(message)
        st.session_state["_manual_form_round"] = form_round + 1
        st.rerun()


@st.dialog("Extract requirements?")
def _confirm_extraction(job_ids: list[int]) -> None:
    st.write(
        f"This makes about **{len(job_ids)} Claude API calls** (paid credit), one per job. "
        "Archived jobs are not included."
    )
    confirm_col, cancel_col = st.columns(2)
    if cancel_col.button("Cancel", width="stretch"):
        st.rerun()
    if confirm_col.button(f"Extract {len(job_ids)} job(s)", type="primary", width="stretch"):
        _run_extraction(job_ids)


def _extraction_section() -> None:
    st.header("3. Extract requirements")
    st.caption("Costs Anthropic API credit — one Claude call per job processed. Archived jobs are skipped.")
    incomplete_ids = incomplete_job_ids()
    st.write(
        f"Jobs needing extraction (never processed, posting changed, or failed before): **{len(incomplete_ids)}**"
    )
    if incomplete_ids and st.button(f"Extract {len(incomplete_ids)} job(s)…"):
        _confirm_extraction(incomplete_ids)


def _run_extraction(incomplete_ids: list[int]) -> None:
    if incomplete_ids:
        progress = st.progress(0.0)
        status = st.empty()
        succeeded, failed = [], []
        for i, job_id in enumerate(incomplete_ids):
            status.write(f"Processing job {job_id} ({i + 1}/{len(incomplete_ids)})...")
            try:
                process_job(job_id, recompute_cooccurrence=False)
                succeeded.append(job_id)
            except Exception as exc:
                failed.append((job_id, str(exc)))
            progress.progress((i + 1) / len(incomplete_ids))

        status.write("Finalizing co-occurrence...")
        finalize_cooccurrence_for_batch(succeeded)
        status.empty()
        flash(f"Extracted {len(succeeded)} job(s).")
        for job_id, error in failed:
            flash(f"Job {job_id} failed: {error}", "error")
        st.rerun()


def _taxonomy_section() -> None:
    st.header("4. Rebuild skill links")
    st.caption(
        "Loads the curated skills list (reference/skills_seed.csv), re-links every requirement to it, "
        "rebuilds co-occurrence suggestions and clears stored matches so they're recomputed. "
        "Local only — no API cost. Run it after editing the seed CSV."
    )
    if st.button("Rebuild skill links"):
        with st.spinner("Rebuilding..."):
            result = rebuild_taxonomy_links()
        flash(
            f"{result['relinked']} requirement link(s) changed; {result['cooccurring']} co-occurring hint(s) "
            f"across {result['jobs']} job(s). Recompute matches on the Portfolio page."
        )
        st.rerun()


def _archive_section() -> None:
    st.header("5. Archive jobs you won't apply to")
    st.caption(
        "Archived jobs leave Portfolio and Single Job Match and are skipped by extraction, but stay in the "
        "database as reference text for the Keyword Scanner. Jobs you shortlisted, applied to, skipped or "
        "were rejected from keep their status."
    )
    before = st.date_input(
        "Archive untriaged jobs first seen before",
        value=date.today() - timedelta(days=14),
        max_value=date.today(),
        format="YYYY-MM-DD",
    )
    count = count_archivable(before.isoformat())
    archive_col, restore_col = st.columns(2)
    if archive_col.button(f"Archive {count} job(s)", disabled=count == 0, width="stretch"):
        archived = archive_jobs_first_seen_before(before.isoformat())
        clear_report_cache()
        flash(f"Archived {archived} job(s) first seen before {before.isoformat()}.")
        st.rerun()
    if restore_col.button("Move all archived jobs back to new", width="stretch"):
        flash(f"Moved {unarchive_all()} archived job(s) back to new.")
        clear_report_cache()
        st.rerun()


def render() -> None:
    st.caption("Trigger ingestion and requirement extraction without leaving the browser.")
    _ingestion_section()
    st.divider()
    _manual_section()
    st.divider()
    _extraction_section()
    st.divider()
    _taxonomy_section()
    st.divider()
    _archive_section()
