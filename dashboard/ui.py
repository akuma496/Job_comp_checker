"""Small UI pieces shared by several dashboard pages."""

from urllib.parse import urlsplit

import streamlit as st

from db.queries import load_profile, save_profile
from matching.eligibility import PROFILE_FIELDS, GateResult

_FLASH_KEY = "_flash_messages"
STATUS_ICONS = {"blocker": "⛔", "warning": "⚠️", "unknown": "❔", "ok": "✅"}
STATUS_LABELS = {"blocker": "Dealbreaker", "warning": "Check", "unknown": "Unknown", "ok": "OK"}


_MD_SPECIAL = str.maketrans({c: "\\" + c for c in "\\`*_{}[]()<>#+-.!|~$"})


def md_escape(text: str | None) -> str:
    """Show scraped or model-written text literally in st.markdown/st.caption:
    no links, images, HTML or formatting from the source."""
    return (text or "").translate(_MD_SPECIAL)


def web_url(url: str | None) -> str | None:
    """The URL when it is a plain http(s) link, else None. Posting links come from job
    boards and pasted text, so a "javascript:" or "file:" one must not become a button."""
    try:
        parts = urlsplit((url or "").strip())
    except ValueError:
        return None
    return url.strip() if parts.scheme in ("http", "https") and parts.netloc else None


def flash(message: str, kind: str = "success") -> None:
    """Show a plain-text message after the next st.rerun(). Messages written right
    before a rerun are otherwise wiped before anyone can read them."""
    st.session_state.setdefault(_FLASH_KEY, []).append((kind, message))


def show_flashes() -> None:
    """Successes show as a toast, which doesn't push the page down under your cursor.
    Warnings and errors stay on the page as alerts until the next action."""
    for kind, message in st.session_state.pop(_FLASH_KEY, []):
        message = md_escape(message)  # may quote job titles, file names or error text
        if kind == "success":
            st.toast(message, icon=":material/check_circle:")
        else:
            getattr(st, kind, st.info)(message)


def eligibility_label(status: str) -> str:
    return f"{STATUS_ICONS[status]} {STATUS_LABELS[status]}"


def render_eligibility(results: list[GateResult]) -> None:
    if not results:
        st.caption("✅ No citizenship, clearance, sponsorship, location or on-site rules found in this posting.")
        return
    for r in results:
        line = f"{STATUS_ICONS[r.status]} **{STATUS_LABELS[r.status]}** · {md_escape(r.message)}"
        if r.status == "blocker":
            st.error(line)
        elif r.status in ("warning", "unknown"):
            st.warning(line)
        else:
            st.success(line)


def _bool_choice(label: str, value) -> bool | None:
    options = ["Not set", "Yes", "No"]
    index = 0 if value is None else (1 if value else 2)
    choice = st.selectbox(label, options, index=index)
    return None if choice == "Not set" else choice == "Yes"


def _fact_text(kind: str, value) -> str:
    if value is None:
        return "not set"
    if kind == "bool":
        return "yes" if value else "no"
    return ", ".join(value)


@st.dialog("My eligibility")
def _edit_profile() -> None:
    profile = load_profile()
    st.caption("Used to flag jobs you can't take. Unset facts never block a job. Stored only in your local database.")
    with st.form("profile_form", border=False):
        values = {}
        for key, (label, kind) in PROFILE_FIELDS.items():
            if kind == "bool":
                values[key] = _bool_choice(label, profile.get(key))
            else:
                text = st.text_input(
                    label + " (comma-separated)",
                    value=", ".join(profile.get(key) or []),
                    placeholder="United States",
                )
                values[key] = [c.strip() for c in text.split(",") if c.strip()] or None
        if st.form_submit_button("Save", type="primary"):
            save_profile(values)
            flash("Eligibility saved.")
            st.rerun()


@st.dialog("Add a job", width="large")
def _add_job() -> None:
    # Imported here: ingestion and extraction are only needed when the dialog opens.
    from ingestion.manual import ingest_manual_posting
    from requirements_extraction.pipeline import process_job

    st.caption("For postings from LinkedIn, Workday or a company site.")
    with st.form("add_job_form", border=False):
        c1, c2 = st.columns(2)
        company = c1.text_input("Company (required)")
        title = c2.text_input("Job title (required)")
        c3, c4 = st.columns(2)
        url = c3.text_input("Link to the posting", help="Used for the Open posting button and to spot duplicates.")
        location = c4.text_input("Location")
        text = st.text_area("Posting text (required, paste the whole description)", height=220)
        extract_now = st.checkbox("Extract requirements now (1 Claude call, paid)")
        submitted = st.form_submit_button("Add job", type="primary")
    if not submitted:
        return
    empty = [name for name, value in (("Company", company), ("Job title", title), ("Posting text", text)) if not value.strip()]
    if empty:
        st.error(f"Required but empty: {', '.join(empty)}. Fill them in and add the job again.")
        return
    job_id = ingest_manual_posting(text, title.strip(), company.strip(), posting_url=url, location=location)
    message = f'Added "{title.strip()}" at {company.strip()} (job #{job_id}).'
    if extract_now:
        with st.spinner("Extracting requirements (1 Claude call)..."):
            try:
                stats = process_job(job_id)
                message += f" Extracted {stats['explicit']} stated requirement(s)."
            except Exception as exc:
                flash(f"Job added, but extraction failed: {exc}", "error")
    else:
        message += " Extract it on Jobs Browser or Pipeline Controls to score it."
    flash(message)
    st.rerun()


def render_sidebar() -> None:
    """Add-a-job button and a summary of your eligibility facts, on every page."""
    with st.sidebar:
        if st.button("Add a job", icon=":material/add:", width="stretch", type="primary"):
            _add_job()
        with st.container(border=True):
            st.markdown("**My eligibility**")
            profile = load_profile()
            st.markdown("\n".join(
                f"- {label}: **{md_escape(_fact_text(kind, profile.get(key)))}**"
                for key, (label, kind) in PROFILE_FIELDS.items()
            ))
            if st.button("Edit eligibility", icon=":material/edit:", width="stretch"):
                _edit_profile()
