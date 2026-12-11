"""The dashboard's pages. Each has its own URL and browser-tab title, so Back and
Forward work, pages can be bookmarked, and screen readers announce which page is
open. Other pages import these objects to link to a page with st.switch_page."""

import streamlit as st

from dashboard.views import jobs_browser, keywords, pipeline, portfolio, resumes, single_job

PORTFOLIO = st.Page(portfolio.render, title="Portfolio", icon=":material/view_list:", url_path="portfolio", default=True)
SINGLE_JOB = st.Page(single_job.render, title="Single Job Match", icon=":material/work:", url_path="job")
JOBS_BROWSER = st.Page(jobs_browser.render, title="Jobs Browser", icon=":material/search:", url_path="jobs")
KEYWORDS = st.Page(keywords.render, title="Keyword Scanner", icon=":material/insights:", url_path="keywords")
RESUMES = st.Page(resumes.render, title="Resumes", icon=":material/description:", url_path="resumes")
PIPELINE = st.Page(pipeline.render, title="Pipeline Controls", icon=":material/settings:", url_path="pipeline")

SECTIONS = {
    "Apply": [PORTFOLIO, SINGLE_JOB],
    "Research": [JOBS_BROWSER, KEYWORDS],
    "Set up": [RESUMES, PIPELINE],
}
