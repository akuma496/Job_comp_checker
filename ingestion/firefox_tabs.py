"""Read the URL and title of open Firefox tabs and pick out the job postings.

The session file also holds cookies and typed form data. Only each tab's current
URL and title leave this module; everything else is discarded after parsing.
Private windows are not written to the session file, so they are never seen.
"""

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

_MAGIC = b"mozLz40\0"


@dataclass(frozen=True)
class JobTab:
    key: str  # stable identity, so one posting is only reported once
    url: str
    tab_title: str
    ats_type: str | None = None  # set when the full posting can be fetched
    board_token: str | None = None
    external_id: str | None = None


def _lz4_block_decompress(src: bytes, size: int) -> bytes:
    out = bytearray()
    i, n = 0, len(src)

    def extended(length: int) -> int:
        nonlocal i
        if length == 15:
            while True:
                byte = src[i]
                i += 1
                length += byte
                if byte != 255:
                    break
        return length

    while i < n:
        token = src[i]
        i += 1
        literals = extended(token >> 4)
        out += src[i : i + literals]
        i += literals
        if i >= n:
            break
        offset = src[i] | (src[i + 1] << 8)
        i += 2
        if offset == 0 or offset > len(out):
            raise ValueError("corrupt LZ4 data")
        length = extended(token & 15) + 4
        start = len(out) - offset
        if offset >= length:
            out += out[start : start + length]
        else:  # overlapping match: the last `offset` bytes repeat
            out += (out[start:] * (length // offset + 1))[:length]

    if len(out) != size:
        raise ValueError("truncated session file")
    return bytes(out)


def find_session_file() -> Path:
    """Most recently written recovery.jsonlz4 across all profiles (it only exists
    while Firefox is running, or after a crash)."""
    profiles = Path(os.environ["APPDATA"]) / "Mozilla" / "Firefox" / "Profiles"
    candidates = list(profiles.glob("*/sessionstore-backups/recovery.jsonlz4"))
    if not candidates:
        raise FileNotFoundError("No Firefox session file found. Is Firefox running?")
    return max(candidates, key=lambda p: p.stat().st_mtime)


def read_open_tabs(path: Path) -> list[tuple[str, str]]:
    """(url, title) of the page each open tab is currently showing."""
    blob = path.read_bytes()
    if len(blob) < 12 or blob[:8] != _MAGIC:
        raise ValueError(f"{path} is not a Firefox session file")
    size = int.from_bytes(blob[8:12], "little")
    session = json.loads(_lz4_block_decompress(blob[12:], size))

    tabs = []
    for window in session.get("windows", []):
        for tab in window.get("tabs", []):
            entries = tab.get("entries") or []
            if not entries:
                continue
            index = min(max(tab.get("index", len(entries)), 1), len(entries))
            entry = entries[index - 1]
            tabs.append((entry.get("url", ""), entry.get("title", "")))
    return tabs


def classify(url: str, title: str) -> JobTab | None:
    """Return a JobTab if the URL is a single job posting, else None."""
    parts = urlsplit(url)
    if parts.scheme != "https":
        return None
    host = (parts.hostname or "").lower()
    segments = [s for s in parts.path.split("/") if s]

    def ats(ats_type: str, token: str, external_id: str) -> JobTab:
        return JobTab(f"{ats_type}:{token}:{external_id}", url, title, ats_type, token, external_id)

    def title_only(key: str) -> JobTab:
        return JobTab(key, url, title)

    # The token goes into an API URL path: word characters, dots, dashes and encoded
    # spaces, but not a dots-only segment like "..".
    safe = re.compile(r"(?!\.+$)(?:[\w.\-]|%20)+")
    query = parse_qs(parts.query)

    if host in ("boards.greenhouse.io", "job-boards.greenhouse.io"):
        if len(segments) >= 3 and segments[1] == "jobs" and safe.fullmatch(segments[0]) and segments[2].isdigit():
            return ats("greenhouse", segments[0], segments[2])
    elif host in ("jobs.lever.co", "jobs.ashbyhq.com"):
        ats_type = "lever" if host == "jobs.lever.co" else "ashby"
        if len(segments) >= 2 and safe.fullmatch(segments[0]) and re.fullmatch(r"[0-9a-fA-F\-]{36}", segments[1]):
            return ats(ats_type, segments[0], segments[1].lower())
    elif host == "apply.workable.com":
        # apply.workable.com/<account>/j/<SHORTCODE>/
        if len(segments) >= 3 and segments[1] == "j" and safe.fullmatch(segments[0]) and re.fullmatch(r"[0-9A-Za-z]{6,}", segments[2]):
            return ats("workable", segments[0], segments[2].lower())
    elif host == "jobs.smartrecruiters.com":
        # jobs.smartrecruiters.com/<Company>/<id>-<slug>
        if len(segments) >= 2 and safe.fullmatch(segments[0]):
            posting_id = re.match(r"(\d{6,})", segments[1])
            if posting_id:
                return ats("smartrecruiters", segments[0], posting_id.group(1))
    elif host == "linkedin.com" or host.endswith(".linkedin.com"):
        if len(segments) >= 3 and segments[:2] == ["jobs", "view"]:
            job_id = re.search(r"(\d+)$", segments[2])
            if job_id:
                return title_only(f"linkedin:{job_id.group(1)}")
        # Jobs opened from search results or collections: /jobs/search/?currentJobId=...
        current = query.get("currentJobId")
        if segments[:1] == ["jobs"] and current and current[0].isdigit():
            return title_only(f"linkedin:{current[0]}")
    elif host == "indeed.com" or host.endswith(".indeed.com"):
        job_id = query.get("jk")
        if parts.path == "/viewjob" and job_id:
            return title_only(f"indeed:{job_id[0]}")
    elif host.endswith(".myworkdayjobs.com") and "job" in segments:
        return title_only(f"workday:{host}{parts.path}")
    return None
