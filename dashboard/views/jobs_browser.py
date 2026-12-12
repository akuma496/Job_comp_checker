import pandas as pd
import streamlit as st

from dashboard.charts import REQ_TYPE_LABELS, category_label, req_type_badge
from dashboard.ui import flash, md_escape, render_eligibility, web_url
from db.connection import get_conn
from db.queries import load_profile
from matching.eligibility import assess_job
from requirements_extraction.pipeline import process_job

REQ_TYPE_ORDER = ["explicit", "context_inferred", "cooccurring"]


def _load_jobs_df() -> pd.DataFrame:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT jobs.id, companies.name AS company, jobs.title, jobs.location,
                   jobs.source_type, jobs.status, COALESCE(job_status.status, 'new') AS triage,
                   jobs.last_seen_at
            FROM jobs JOIN companies ON companies.id = jobs.company_id
            LEFT JOIN job_status ON job_status.job_id = jobs.id
            ORDER BY jobs.last_seen_at DESC
            """
        ).fetchall()
    return pd.DataFrame([dict(r) for r in rows])


def _load_job_detail(job_id: int) -> dict:
    with get_conn() as conn:
        job = conn.execute(
            """
            SELECT jobs.*, companies.name AS company_name FROM jobs
            JOIN companies ON companies.id = jobs.company_id
            WHERE jobs.id = ?
            """,
            (job_id,),
        ).fetchone()
        reqs = conn.execute(
            "SELECT req_type, category, raw_text, confidence, source_detail FROM requirements WHERE job_id = ? ORDER BY confidence DESC",
            (job_id,),
        ).fetchall()
    return {"job": dict(job), "requirements": [dict(r) for r in reqs]}


def render() -> None:
    st.caption(
        "Browse ingested jobs and their explicit, context-inferred and co-occurring requirements. "
        "Fit scores and triage are on the Apply queue page."
    )

    df = _load_jobs_df()
    if df.empty:
        st.info("No jobs yet. Pull some on the Pipeline Controls page, or use \"Add a job\" in the sidebar.")
        return

    col1, col2, col3 = st.columns(3)
    with col1:
        company_filter = st.multiselect("Company", sorted(df["company"].unique()))
    with col2:
        status_filter = st.multiselect(
            "Posting status", sorted(df["status"].unique()), default=["active"],
            help="active: still on the company's board · closed or removed: taken down",
        )
    with col3:
        triage_filter = st.multiselect("Your status", sorted(df["triage"].unique()), help="archived: kept as reference only")

    filtered = df
    if company_filter:
        filtered = filtered[filtered["company"].isin(company_filter)]
    if status_filter:
        filtered = filtered[filtered["status"].isin(status_filter)]
    if triage_filter:
        filtered = filtered[filtered["triage"].isin(triage_filter)]

    st.write(f"{len(filtered)} job(s)")

    selection = st.dataframe(
        filtered,
        hide_index=True,
        on_select="rerun",
        selection_mode="single-row",
        width="stretch",
        column_order=["id", "company", "title", "location", "source_type", "status", "triage", "last_seen_at"],
        column_config={"status": "posting status", "triage": "your status", "source_type": "source"},
    )

    selected_rows = selection.selection.rows if selection and selection.selection else []
    if not selected_rows:
        st.info("Select a row above to see its extracted requirements.")
        return

    job_id = int(filtered.iloc[selected_rows[0]]["id"])
    detail = _load_job_detail(job_id)
    job = detail["job"]

    st.header(md_escape(f"{job['title']} — {job['company_name']}"))
    meta_cols = st.columns(4)
    meta_cols[0].metric("Location", md_escape(job["location"]) or "—")
    meta_cols[1].metric("Department", md_escape(job["department"]) or "—")
    meta_cols[2].metric("Source", job["source_type"])
    meta_cols[3].metric("Status", job["status"])
    url = web_url(job["posting_url"])
    if url:
        st.link_button("Open posting", url, icon=":material/open_in_new:")
    _, gate_results = assess_job(job["raw_text"], job["location"], job["remote_flag"], load_profile())
    render_eligibility(gate_results)
    with st.expander("Posting text"):
        st.text(job["raw_text"])

    if st.button("Extract / re-extract this job", key=f"reextract_{job_id}", help="Costs 1 Claude API call"):
        with st.spinner("Extracting requirements..."):
            try:
                stats = process_job(job_id)
            except Exception as exc:
                st.error(md_escape(f"Extraction failed: {exc}"))
            else:
                flash(f"Extracted {stats['explicit']} explicit and {stats['context_inferred']} implied requirement(s).")
                st.rerun()

    reqs_by_type: dict[str, list[dict]] = {t: [] for t in REQ_TYPE_ORDER}
    for r in detail["requirements"]:
        reqs_by_type.setdefault(r["req_type"], []).append(r)

    counts = {t: len(reqs_by_type.get(t, [])) for t in REQ_TYPE_ORDER}
    if sum(counts.values()) == 0:
        st.warning("This job hasn't been through requirement extraction yet.")
        return

    st.subheader("Requirements found")
    for col, req_type in zip(st.columns(len(REQ_TYPE_ORDER)), REQ_TYPE_ORDER):
        col.metric(REQ_TYPE_LABELS[req_type], counts[req_type])

    for req_type in REQ_TYPE_ORDER:
        items = reqs_by_type.get(req_type, [])
        with st.expander(f"{REQ_TYPE_LABELS[req_type]} ({len(items)})", expanded=(req_type == "explicit")):
            if not items:
                st.write("None.")
                continue
            lines = []
            for item in items:
                line = (
                    f"- {req_type_badge(req_type)} **{md_escape(category_label(item['category']))}** · "
                    f"{md_escape(item['raw_text'])} · confidence {item['confidence']:.2f}"
                )
                if item["source_detail"]:
                    line += "  \n  :small[" + md_escape(f"why: {item['source_detail']}") + "]"
                lines.append(line)
            st.markdown("\n".join(lines))
