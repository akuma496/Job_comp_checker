import json
import re
from pathlib import Path

import streamlit as st

from config import BASE_DIR
from dashboard.ui import flash, md_escape
from db.connection import get_conn, get_or_create
from resume.parser import SUPPORTED_RESUME_TYPES, extract_raw_text, parsed_resume_to_json, structure_resume

RESUME_DIR = BASE_DIR / "data" / "resumes"

_UNSAFE_CHARS = re.compile(r"[^A-Za-z0-9._-]+")


def _safe_path_component(value: str, fallback: str = "file") -> str:
    """Neutralize path separators and '..' so this can't escape RESUME_DIR when
    concatenated into a filename (value may come straight from user text_input
    or an uploaded file's client-supplied name)."""
    value = _UNSAFE_CHARS.sub("_", value).lstrip(".")
    return value or fallback


def _new_file_path(*parts: str) -> Path:
    """A path in RESUME_DIR that isn't taken. Reusing one would overwrite another
    version's file, or delete it when the new upload can't be read."""
    name = Path("_".join(_safe_path_component(p) for p in parts))
    path = RESUME_DIR / name
    number = 2
    while path.exists():
        path = RESUME_DIR / f"{name.stem}_{number}{name.suffix}"
        number += 1
    return path


def _load_resumes() -> list[dict]:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT resume_versions.id, resume_versions.resume_id, resumes.display_name,
                   resume_versions.version_label, resume_versions.file_path, resume_versions.raw_text,
                   resume_versions.parsed_json, resume_versions.parsed_at
            FROM resume_versions JOIN resumes ON resumes.id = resume_versions.resume_id
            ORDER BY resume_versions.id DESC
            """
        ).fetchall()
    return [dict(r) for r in rows]


def _delete_version(version: dict) -> None:
    """Remove a resume version, its match results and its uploaded file. The
    resume group goes too when this was its last version."""
    with get_conn() as conn:
        conn.execute("DELETE FROM matches WHERE resume_version_id = ?", (version["id"],))
        conn.execute("UPDATE job_status SET resume_version_id = NULL WHERE resume_version_id = ?", (version["id"],))
        conn.execute("DELETE FROM resume_versions WHERE id = ?", (version["id"],))
        remaining = conn.execute(
            "SELECT COUNT(*) FROM resume_versions WHERE resume_id = ?", (version["resume_id"],)
        ).fetchone()[0]
        if remaining == 0:
            conn.execute("DELETE FROM resumes WHERE id = ?", (version["resume_id"],))
    path = Path(version["file_path"] or "")
    try:
        if path.is_file() and path.resolve().is_relative_to(RESUME_DIR.resolve()):
            path.unlink()
    except OSError:
        pass


def _structure(version: dict) -> None:
    with st.spinner("Structuring resume..."):
        try:
            parsed = structure_resume(version["raw_text"])
            with get_conn() as conn:
                conn.execute(
                    "UPDATE resume_versions SET parsed_json = ?, parsed_at = datetime('now') WHERE id = ?",
                    (parsed_resume_to_json(parsed), version["id"]),
                )
                # Matches were computed from the old structure.
                conn.execute("DELETE FROM matches WHERE resume_version_id = ?", (version["id"],))
        except Exception as exc:
            st.error(md_escape(f"Structuring failed: {exc}"))
        else:
            flash(f'Structured "{version["display_name"]} / {version["version_label"]}". Rescore its jobs on Gap insights (local, free).')
            st.rerun()


def _nested_list(entries: list[tuple[str, list[str]]]) -> str:
    """Markdown for a list whose items have sub-bullets: real nested lists, not
    indented paragraphs, so screen readers announce the structure."""
    lines = []
    for heading, bullets in entries:
        lines.append(f"- {md_escape(heading)}")
        lines.extend(f"    - {md_escape(b)}" for b in bullets)
    return "\n".join(lines)


def _render_structured(data: dict) -> None:
    experience = data.get("experience") or []
    st.markdown(f"#### Experience ({len(experience)})")
    st.markdown(_nested_list([
        (
            f"{exp.get('title', '')} @ {exp.get('company', '')} "
            f"({exp.get('start_date')} → {exp.get('end_date') or 'present'})",
            exp.get("bullets") or [],
        )
        for exp in experience
    ]))
    projects = data.get("projects") or []
    if projects:
        st.markdown(f"#### Projects ({len(projects)})")
        st.markdown(_nested_list([(p.get("name", ""), p.get("bullets") or []) for p in projects]))
    education = data.get("education") or []
    st.markdown(f"#### Education ({len(education)})")
    st.markdown(_nested_list([
        (
            f"{edu.get('degree', '')}{' in ' + edu['field_of_study'] if edu.get('field_of_study') else ''}, "
            f"{edu.get('institution', '')}",
            [],
        )
        for edu in education
    ]))
    st.markdown("#### Skills claimed")
    st.markdown(md_escape(", ".join(data.get("skills_claimed") or [])) or "None listed.")
    if "projects" not in data:
        st.caption("Parsed before projects were supported. Re-parse to include them.")


def render() -> None:
    st.caption(
        "Upload a resume file per tailored version (e.g. \"backend-focused\", \"data-focused\"). "
        "Raw text is extracted on upload; \"Parse structure\" (1 Claude call) adds experience, "
        "dates, education, projects and skills, which matching and the credibility check use."
    )

    existing_names = sorted({r["display_name"] for r in _load_resumes()})

    st.header("Add a resume version")
    # Outside the form, so the "New resume name" box below enables and disables as
    # soon as the choice changes (widgets inside a form only update on submit).
    name_choice = st.selectbox(
        "Resume", options=["<new resume>"] + existing_names, help="Pick an existing resume to add version(s) to, or create a new one."
    )
    # The form's key changes after a successful upload, which empties it. After an
    # error it keeps what you typed, so you only fix the field the message names.
    form_round = st.session_state.setdefault("_resume_form_round", 0)
    with st.form(f"upload_resume_form_{form_round}"):
        new_name = st.text_input(
            "New resume name", disabled=name_choice != "<new resume>", placeholder='e.g. "backend-focused"',
            help="Only used when \"Resume\" is set to <new resume>.",
        )
        version_label = st.text_input(
            "Version label",
            placeholder='e.g. "v1"',
            help="Only used when uploading a single file. For multiple files, each version label is derived from its filename.",
        )
        uploaded_files = st.file_uploader("Resume file(s)", type=list(SUPPORTED_RESUME_TYPES), accept_multiple_files=True)
        submitted = st.form_submit_button("Add resume version(s)")

    if submitted:
        display_name = new_name.strip() if name_choice == "<new resume>" else name_choice
        existing_labels = {r["version_label"] for r in _load_resumes() if r["display_name"] == display_name}
        if not display_name:
            st.error('"New resume name" is empty. Type a name for the new resume, then submit again.')
        elif not uploaded_files:
            st.error('"Resume file(s)" is empty. Choose at least one file, then submit again.')
        elif len(uploaded_files) == 1 and not version_label.strip():
            st.error('"Version label" is empty. Give this version a label (e.g. "v2"), then submit again.')
        elif len(uploaded_files) == 1 and version_label.strip() in existing_labels:
            st.error(md_escape(
                f'"{display_name}" already has a version labelled "{version_label.strip()}". Pick another label, then submit again.'
            ))
        else:
            RESUME_DIR.mkdir(parents=True, exist_ok=True)
            used_labels = set(existing_labels)
            added = []
            for uploaded_file in uploaded_files:
                if len(uploaded_files) == 1:
                    label = version_label.strip()
                else:
                    label = Path(uploaded_file.name).stem
                    original_label = label
                    suffix = 2
                    while label in used_labels:
                        label = f"{original_label}_{suffix}"
                        suffix += 1
                used_labels.add(label)

                dest_path = _new_file_path(display_name, label, Path(uploaded_file.name).name)
                dest_path.write_bytes(uploaded_file.getvalue())

                try:
                    raw_text = extract_raw_text(dest_path)
                except Exception as exc:
                    dest_path.unlink(missing_ok=True)
                    flash(f"{uploaded_file.name}: could not read it ({exc})", "error")
                    continue
                if not raw_text.strip():
                    dest_path.unlink(missing_ok=True)
                    flash(f"{uploaded_file.name}: no text found (a scanned image PDF?)", "error")
                    continue

                with get_conn() as conn:
                    resume_id, _ = get_or_create(conn, "resumes", {"display_name": display_name})
                    conn.execute(
                        """
                        INSERT INTO resume_versions (resume_id, version_label, file_path, raw_text)
                        VALUES (?, ?, ?, ?)
                        """,
                        (resume_id, label, str(dest_path), raw_text),
                    )
                added.append((label, len(raw_text)))

            if added:
                summary = ", ".join(f'"{label}" ({chars} chars)' for label, chars in added)
                flash(f'Added to "{display_name}": {summary}')
                st.session_state["_resume_form_round"] = form_round + 1
            st.rerun()

    st.divider()
    st.header("Uploaded resume versions")
    versions = _load_resumes()
    if not versions:
        st.info("No resumes uploaded yet.")
        return

    for version in versions:
        with st.expander(f"{version['display_name']} — {version['version_label']}"):
            st.caption(md_escape(Path(version["file_path"] or "").name))

            actions = st.columns([2, 2, 3])
            parse_label = "Re-parse structure (1 Claude call)" if version["parsed_json"] else "Parse structure (1 Claude call)"
            if actions[0].button(parse_label, key=f"parse_{version['id']}"):
                _structure(version)
            confirm = actions[2].checkbox("Yes, delete this version", key=f"confirm_delete_{version['id']}")
            if actions[1].button("Delete version", key=f"delete_{version['id']}", disabled=not confirm):
                _delete_version(version)
                flash(f'Deleted "{version["display_name"]} / {version["version_label"]}" and its matches.')
                st.rerun()

            if version["parsed_json"]:
                st.success(f"Structured (parsed {version['parsed_at']})")
                _render_structured(json.loads(version["parsed_json"]))

            st.divider()
            raw_text = version["raw_text"] or ""
            st.text(raw_text[:2000] + ("..." if len(raw_text) > 2000 else ""))
