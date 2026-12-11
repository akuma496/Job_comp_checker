"""Small UI pieces shared by several dashboard pages."""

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


def flash(message: str, kind: str = "success") -> None:
    """Show a message after the next st.rerun(). Messages written right before a
    rerun are otherwise wiped before anyone can read them."""
    st.session_state.setdefault(_FLASH_KEY, []).append((kind, message))


def show_flashes() -> None:
    for kind, message in st.session_state.pop(_FLASH_KEY, []):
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


def render_profile_sidebar() -> None:
    """Eligibility facts used to flag dealbreaker jobs. Unset facts never block a job."""
    with st.sidebar.expander("My eligibility", expanded=False):
        profile = load_profile()
        st.caption("Used to flag jobs you can't take. Stored only in your local database.")
        with st.form("profile_form"):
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
                    items = [c.strip() for c in text.split(",") if c.strip()]
                    values[key] = items or None
            if st.form_submit_button("Save"):
                save_profile(values)
                flash("Eligibility saved.")
                st.rerun()
