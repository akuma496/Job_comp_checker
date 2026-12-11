import sys
from pathlib import Path

import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dashboard.navigation import SECTIONS  # noqa: E402
from dashboard.ui import render_profile_sidebar, show_flashes  # noqa: E402
from db.connection import init_db  # noqa: E402

# No page_title here: each page's own title becomes the browser-tab title.
st.set_page_config(layout="wide")
init_db()  # runs once per server process; later reruns return immediately

page = st.navigation(SECTIONS, position="sidebar")
render_profile_sidebar()
st.title(page.title)  # the page's one h1; the pages start at h2
show_flashes()
page.run()
