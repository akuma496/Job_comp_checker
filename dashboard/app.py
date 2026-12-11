import sys
from pathlib import Path

import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dashboard.ui import render_profile_sidebar, show_flashes  # noqa: E402
from dashboard.views import jobs_browser, pipeline, portfolio, resumes, single_job  # noqa: E402
from db.connection import init_db  # noqa: E402

st.set_page_config(page_title="Job Comp Checker", layout="wide")
init_db()  # runs once per server process; later reruns return immediately

PAGES = {
    "Single Job Match": single_job.render,
    "Portfolio": portfolio.render,
    "Jobs Browser": jobs_browser.render,
    "Resumes": resumes.render,
    "Pipeline Controls": pipeline.render,
}

page = st.sidebar.radio("View", list(PAGES.keys()), key="nav_view")
render_profile_sidebar()
show_flashes()
PAGES[page]()
