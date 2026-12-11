import streamlit as st

from dashboard.ui import flash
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


def _ingestion_section() -> None:
    st.subheader("1. Pull jobs (Serper.dev search + ATS boards)")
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
    if st.button("Run Ingestion", disabled=not titles):
        spec = SearchSpec(titles=titles, keywords=keywords, location=location, pages=int(pages))
        st.caption(f"Example query: `{build_query(spec, 'ashby')}`")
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


def _manual_section() -> None:
    st.subheader("2. Add a job by hand")
    st.caption("For postings from LinkedIn, Workday or a company site. Extract it afterwards (1 Claude call).")
    with st.form("manual_job_form", clear_on_submit=True):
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
        if not (company.strip() and title.strip() and text.strip()):
            st.error("Company, job title and posting text are required.")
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
        st.rerun()


def _extraction_section() -> None:
    st.subheader("3. Extract requirements")
    st.caption("Costs Anthropic API credit — one Claude call per job processed.")
    incomplete_ids = incomplete_job_ids()
    st.write(
        f"Jobs needing extraction (never processed, posting changed, or failed before): **{len(incomplete_ids)}**"
    )

    if incomplete_ids and st.button(f"Extract all {len(incomplete_ids)} job(s) (about {len(incomplete_ids)} Claude calls)"):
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
    st.subheader("4. Rebuild skill links")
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


def render() -> None:
    st.header("Pipeline Controls")
    st.caption("Trigger ingestion and requirement extraction without leaving the browser.")
    _ingestion_section()
    st.divider()
    _manual_section()
    st.divider()
    _extraction_section()
    st.divider()
    _taxonomy_section()
