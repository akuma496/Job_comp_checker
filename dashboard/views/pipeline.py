from datetime import date, timedelta

import streamlit as st

from dashboard.ui import flash, md_escape
from dashboard.views.keywords import clear_report_cache
from db.queries import archive_jobs_first_seen_before, count_archivable, unarchive_all
from ingestion.discovery import MAX_PAGES, SearchProvider, SearchSpec, TavilySearchProvider, default_provider
from ingestion.cleanup import clean_stored_html, count_html_postings
from ingestion.job_bank import count_unloaded, load_bank
from ingestion.pipeline import run_pipeline
from ingestion.registry import ATS_REGISTRY
from requirements_extraction.pipeline import (
    finalize_cooccurrence_for_batch,
    incomplete_job_ids,
    process_job,
    rebuild_taxonomy_links,
)


@st.dialog("Run ingestion?")
def _confirm_ingestion(spec: SearchSpec, refresh_all: bool, provider: SearchProvider) -> None:
    searches = len(ATS_REGISTRY) * provider.searches_per_ats(spec)
    st.write(
        f'This searches for "{spec.label}" and uses up to **{searches} {provider.name} searches** '
        "(paid credit). Reading the job boards themselves is free."
    )
    st.caption(f"Example query: `{provider.example_query(spec, 'ashby')}`")
    confirm_col, cancel_col = st.columns(2)
    if cancel_col.button("Cancel", width="stretch"):
        st.rerun()
    if confirm_col.button(f"Run ({searches} searches)", type="primary", width="stretch"):
        with st.spinner(f'Searching and pulling postings for "{spec.label}"...'):
            try:
                stats = run_pipeline(spec, refresh_all=refresh_all, provider=provider)
            except Exception as exc:
                st.error(md_escape(f"Ingestion failed: {exc}"))
                return
        flash(
            f"New companies: {stats['new_companies']} · Postings seen: {stats['jobs_seen']} · "
            f"Postings matching: {stats['jobs_matched']} · {provider.name} searches: up to {stats['search_queries']}"
        )
        for error in stats["errors"]:
            flash(f"Skipped {error}", "warning")
        st.rerun()


def _ingestion_section() -> None:
    st.subheader("Pull jobs (web search + ATS boards)")
    try:
        provider = default_provider()
    except RuntimeError as exc:
        st.warning(md_escape(str(exc)))
        return
    uses_tavily = isinstance(provider, TavilySearchProvider)
    st.caption(
        f"Searches Greenhouse, Lever, Ashby, Workable and SmartRecruiters. Costs one {provider.name} "
        f"search per ATS per {'role title' if uses_tavily else 'results page'} "
        f"({len(ATS_REGISTRY)} × {'titles' if uses_tavily else 'pages'} per run), not per job."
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
    pages = col_pages.number_input(
        "Pages", min_value=1, max_value=MAX_PAGES, value=1, disabled=uses_tavily,
        help="Result pages per job board. Only used with Serper; Tavily returns up to 20 results per title.",
    )
    refresh_all = st.checkbox(
        "Also re-read every company found by earlier searches",
        help="Slower. Without it, only the companies this search finds are read.",
    )

    titles = [t.strip() for t in titles_text.splitlines() if t.strip()]
    keywords = [k.strip() for k in keywords_text.split(",") if k.strip()]
    if not titles:
        st.caption("Add at least one role title to run ingestion.")
    if st.button("Run ingestion…", disabled=not titles):
        _confirm_ingestion(SearchSpec(titles=titles, keywords=keywords, location=location, pages=int(pages)), refresh_all, provider)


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
    st.subheader("Extract requirements (Claude)")
    st.caption("One Claude call per job. Archived jobs are skipped.")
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
    st.subheader("Rebuild skill links")
    st.caption(
        "Loads the curated skills list (reference/skills_seed.csv), re-links every requirement to it, "
        "rebuilds co-occurrence suggestions and clears stored scores so they're recomputed. "
        "Run it after editing the seed CSV."
    )
    if st.button("Rebuild skill links"):
        with st.spinner("Rebuilding..."):
            result = rebuild_taxonomy_links()
        flash(
            f"{result['relinked']} requirement link(s) changed; {result['cooccurring']} co-occurring hint(s) "
            f"across {result['jobs']} job(s). Rescore jobs on the Apply queue or Gap insights (local, free)."
        )
        st.rerun()


def _archive_section() -> None:
    st.subheader("Archive jobs you won't apply to")
    st.caption(
        "Archived jobs leave the Apply queue and are skipped by extraction, but stay in the "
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


def _job_bank_section() -> None:
    st.subheader("Load the job bank")
    st.caption(
        "Adds the public job descriptions that come with this project (job_bank/), requirements included. "
        "Jobs you already have are left alone. Some postings may have closed since they were collected."
    )
    try:
        count = count_unloaded()
    except (OSError, ValueError, KeyError) as exc:
        st.error(md_escape(f"The job bank can't be read: {exc}"))
        return
    if st.button(f"Load {count} job(s)", disabled=count == 0, width="stretch"):
        with st.spinner("Loading..."):
            added = load_bank()["added"]
        clear_report_cache()
        flash(f"Added {added} job(s) from the job bank.")
        st.rerun()


def _html_cleanup_section() -> None:
    st.subheader("Clean HTML from stored postings")
    count = count_html_postings()
    st.caption(
        "Some postings stored before an ingestion fix still contain HTML tags. This strips them in place; "
        "their requirements and scores are kept."
    )
    if st.button(f"Clean {count} posting(s)", disabled=count == 0, width="stretch"):
        cleaned = clean_stored_html()
        clear_report_cache()
        flash(f"Cleaned HTML from {cleaned} posting(s).")
        st.rerun()


def render() -> None:
    st.caption(
        'Free actions run on this computer. Paid actions use API credit and ask you to confirm the cost first. '
        'To add one job by hand, use "Add a job" in the sidebar.'
    )
    free_col, paid_col = st.columns(2, gap="large")
    with free_col:
        with st.container(border=True):
            st.header("Free, local")
            st.markdown(":green-badge[:material/home: No API cost]")
            _job_bank_section()
            st.divider()
            _archive_section()
            st.divider()
            _html_cleanup_section()
            st.divider()
            _taxonomy_section()
    with paid_col:
        with st.container(border=True):
            st.header("Paid API")
            st.markdown(":orange-badge[:material/payments: Uses API credit · asks first]")
            _ingestion_section()
            st.divider()
            _extraction_section()
