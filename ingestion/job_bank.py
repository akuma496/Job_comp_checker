"""The public job description bank: postings from company job boards, kept in job_bank/
and tracked in git, so a clone starts with data to explore.

Only the fields written out in _job_record() are exported. Nothing about you goes in: no
resumes, scores, eligibility facts, statuses or notes, and no job you picked yourself
(pasted by hand or saved by the tab watcher), since those show where you are applying."""

import json
import re
from pathlib import Path
from urllib.parse import unquote

from config import BASE_DIR
from db.connection import board_key, get_conn, get_or_create_company, init_db
from db.queries import text_hash
from ingestion.base import strip_html
from ingestion.registry import ATS_REGISTRY

BANK_DIR = BASE_DIR / "job_bank"
WATCHER_ROLE_QUERY = "tab watcher"  # jobs.role_query of postings saved by scripts/watch_tabs.py
_EXPORTED_REQ_TYPES = ("explicit", "context_inferred")  # co-occurring ones are rebuilt on load

_EMAIL_RE = re.compile(r"\b([\w.+-]+)@[\w-]+(?:\.[\w-]+)+")
_PHONE_RE = re.compile(r"(?<!\d)(?:\+?1[-. ]?)?(?:\(\d{3}\) ?|\d{3}[-. ])\d{3}[-. ]\d{4}(?!\d)")
_SHARED_MAILBOX_RE = re.compile(
    r"accommodat|accessib|career|jobs?\b|recruit|talent|people|hr\b|privacy|info\b|support|hello|contact", re.IGNORECASE
)
_SAFE_TOKEN_RE = re.compile(r"(?!\.+$)(?:[\w.-]|%20)+")


def redact_contacts(text: str) -> str:
    """Remove a recruiter's own email address or phone number. Shared mailboxes
    (accommodations@, careers@) stay: they aren't a person's."""
    text = _EMAIL_RE.sub(lambda m: m.group() if _SHARED_MAILBOX_RE.match(m.group(1)) else "[email removed]", text)
    return _PHONE_RE.sub("[phone removed]", text)


def _job_record(job, requirements) -> dict:
    return {
        "external_id": job["external_id"],
        "title": job["title"],
        "location": job["location"],
        "remote": bool(job["remote_flag"]),
        "department": job["department"],
        "seniority": job["seniority_raw"],
        "url": job["posting_url"],
        "collected": job["first_seen_at"][:10],
        "description": redact_contacts(strip_html(job["raw_text"])),
        "requirements": [
            {"type": r["req_type"], "category": r["category"], "text": r["raw_text"],
             "confidence": r["confidence"], "why": r["source_detail"]}
            for r in requirements
        ],
    }


def _company_path(bank_dir: Path, ats_type: str, token: str) -> Path:
    return bank_dir / ats_type / (re.sub(r"[^A-Za-z0-9._-]+", "-", unquote(token)) + ".json")


def export_bank(bank_dir: Path = BANK_DIR) -> dict:
    """Write every board posting to job_bank/<ats>/<company>.json. Jobs already in a file
    but not in this database are kept. Returns counts."""
    init_db()
    with get_conn() as conn:
        jobs = conn.execute(
            """
            SELECT jobs.*, companies.name AS company, companies.ats_type, companies.ats_board_token
            FROM jobs JOIN companies ON companies.id = jobs.company_id
            WHERE jobs.source_type = 'ats' AND companies.ats_type != 'manual' AND COALESCE(jobs.role_query, '') != ?
            """,
            (WATCHER_ROLE_QUERY,),
        ).fetchall()
        companies: dict[tuple[str, str], dict] = {}
        for job in jobs:
            requirements = conn.execute(
                f"SELECT * FROM requirements WHERE job_id = ? AND req_type IN ({','.join('?' * len(_EXPORTED_REQ_TYPES))}) ORDER BY id",
                (job["id"], *_EXPORTED_REQ_TYPES),
            ).fetchall()
            company = companies.setdefault((job["ats_type"], job["ats_board_token"]), {"name": job["company"], "jobs": {}})
            company["jobs"][job["external_id"]] = _job_record(job, requirements)

    for (ats_type, token), company in companies.items():
        path = _company_path(bank_dir, ats_type, token)
        records = {}
        if path.exists():
            records = {j["external_id"]: j for j in json.loads(path.read_text(encoding="utf-8"))["jobs"]}
        records.update(company["jobs"])
        data = {
            "company": company["name"],
            "ats_type": ats_type,
            "board_token": token,
            "jobs": [records[key] for key in sorted(records)],
        }
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    return {"companies": len(companies), "jobs": len(jobs)}


def _read_bank(bank_dir: Path) -> list[dict]:
    """Company files, checked: the token ends up in job board URLs."""
    companies = []
    for path in sorted(bank_dir.glob("*/*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("ats_type") not in ATS_REGISTRY or not _SAFE_TOKEN_RE.fullmatch(data.get("board_token") or ""):
            raise ValueError(f"{path} has an unknown ats_type or an unsafe board_token")
        companies.append(data)
    return companies


def _known_jobs(conn) -> set[tuple[tuple[str, str], str]]:
    rows = conn.execute(
        "SELECT ats_type, ats_board_token, external_id FROM jobs JOIN companies ON companies.id = jobs.company_id"
    )
    return {(board_key(r["ats_type"], r["ats_board_token"]), r["external_id"]) for r in rows}


def count_unloaded(bank_dir: Path = BANK_DIR) -> int:
    """Bank jobs this database doesn't have yet."""
    with get_conn() as conn:
        known = _known_jobs(conn)
    return sum(
        (board_key(c["ats_type"], c["board_token"]), j["external_id"]) not in known
        for c in _read_bank(bank_dir) for j in c["jobs"]
    )


def load_bank(bank_dir: Path = BANK_DIR) -> dict:
    """Add the bank's jobs and their requirements to the local database. Jobs you already
    have are left alone. Local only, no API calls. Returns counts."""
    from requirements_extraction.models import CATEGORIES
    from requirements_extraction.pipeline import finalize_cooccurrence_for_batch
    from resume.taxonomy import _load_candidates, load_seed_taxonomy, normalize_skill

    init_db()
    load_seed_taxonomy()
    added: list[int] = []
    with get_conn() as conn:
        known = _known_jobs(conn)
        candidates = _load_candidates(conn)
        for company in _read_bank(bank_dir):
            ats_type, token = company["ats_type"], company["board_token"]
            for job in company["jobs"]:
                if (board_key(ats_type, token), job["external_id"]) in known:
                    continue
                company_id, _ = get_or_create_company(
                    conn, ats_type, token,
                    {"name": company["company"], "discovered_via": "job bank"},
                )
                job_id = conn.execute(
                    """
                    INSERT INTO jobs (company_id, external_id, title, role_query, location, remote_flag, seniority_raw,
                                      department, posting_url, raw_text, raw_text_hash, source_type, first_seen_at, last_seen_at)
                    VALUES (?, ?, ?, 'job bank', ?, ?, ?, ?, ?, ?, ?, 'ats', ?, ?)
                    """,
                    (company_id, job["external_id"], job["title"], job["location"], int(job["remote"]), job["seniority"],
                     job["department"], job["url"], job["description"], text_hash(job["description"]),
                     job["collected"], job["collected"]),
                ).lastrowid
                conn.executemany(
                    """
                    INSERT INTO requirements (job_id, req_type, category, raw_text, normalized_skill_id, confidence, source_detail)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (job_id, r["type"], r["category"], r["text"], normalize_skill(r["text"], candidates=candidates),
                         r["confidence"], r["why"])
                        for r in job["requirements"]
                        if r["type"] in _EXPORTED_REQ_TYPES and r["category"] in CATEGORIES
                    ],
                )
                added.append(job_id)
    finalize_cooccurrence_for_batch(added)
    return {"added": len(added), "already_there": len(known)}
