"""The dashboard's pages. Each has its own URL and browser-tab title, so Back and
Forward work, pages can be bookmarked, and screen readers announce which page is
open. Other pages import these objects to link to a page with st.switch_page."""

import streamlit as st

from dashboard.views import apply_queue, gap_insights, jobs_browser, keywords, pipeline, resumes

APPLY_QUEUE = st.Page(apply_queue.render, title="Apply queue", icon=":material/checklist:", url_path="queue", default=True)
GAP_INSIGHTS = st.Page(gap_insights.render, title="Gap insights", icon=":material/bar_chart:", url_path="gaps")
JOBS_BROWSER = st.Page(jobs_browser.render, title="Jobs Browser", icon=":material/search:", url_path="jobs")
KEYWORDS = st.Page(keywords.render, title="Keyword Scanner", icon=":material/insights:", url_path="keywords")
RESUMES = st.Page(resumes.render, title="Resumes", icon=":material/description:", url_path="resumes")
PIPELINE = st.Page(pipeline.render, title="Pipeline Controls", icon=":material/settings:", url_path="pipeline")

SECTIONS = {
    "Apply": [APPLY_QUEUE],
    "Research": [GAP_INSIGHTS, JOBS_BROWSER, KEYWORDS],
    "Set up": [RESUMES, PIPELINE],
}
