"""Watch open Firefox tabs and send a Windows notification when a job fits your resume.

python scripts/watch_tabs.py              # keep watching (Ctrl+C to stop)
python scripts/watch_tabs.py --once       # check the current tabs and exit
python scripts/watch_tabs.py --dry-run    # print only: no notifications, nothing saved

Runs locally with no Anthropic or Serper calls. Fit is a quick screen (title,
eligibility, required years, taxonomy skill overlap), not the dashboard's full match score.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config import BASE_DIR  # noqa: E402
from db.connection import get_conn, get_or_create, init_db  # noqa: E402
from db.queries import load_profile  # noqa: E402
from ingestion.firefox_tabs import JobTab, classify, find_session_file, read_open_tabs  # noqa: E402
from ingestion.job_bank import WATCHER_ROLE_QUERY  # noqa: E402
from ingestion.pipeline import upsert_job  # noqa: E402
from ingestion.registry import ATS_REGISTRY  # noqa: E402
from matching.eligibility import assess_job  # noqa: E402
from matching.experience import years_asked  # noqa: E402
from matching.engine import resume_phrases  # noqa: E402
from resume.credibility import check_internal_consistency  # noqa: E402
from resume.parser import parsed_resume_from_json  # noqa: E402
from resume.taxonomy import _load_candidates, find_all_skills  # noqa: E402

# --- What counts as a fit. Edit these to taste. --------------------------------
TITLE_WANTED = re.compile(
    r"\b(ai|ml|llm|genai|machine learning|software|backend|back[- ]end|full[- ]?stack|forward deployed)\b"
    r".*\b(engineer|developer)\b",
    re.IGNORECASE,
)
# Research-lab and applied-science titles that don't say "engineer".
TITLE_WANTED_EXTRA = re.compile(
    r"\b(member of technical staff|applied scientist|research scientist|research engineer|"
    r"ml scientist|machine learning scientist|ai architect|ai/ml engineer)\b",
    re.IGNORECASE,
)
TITLE_UNWANTED = re.compile(r"\b(intern|staff|principal|director|manager|head of|vp)\b", re.IGNORECASE)
MIN_SKILL_OVERLAP = 0.70  # share of the posting's recognised skills found in your resume
MIN_SKILLS_IN_POSTING = 4  # below this the share means little
MAX_EXTRA_YEARS = 2  # skip postings asking for more than your years + this

# -------------------------------------------------------------------------------
SEEN_PATH = BASE_DIR / "data" / "tab_watch_seen.json"
MATCHES_PATH = BASE_DIR / "data" / "tab_watch_matches.log"
BOARD_CACHE_SECONDS = 600
MAX_TOASTS_PER_PASS = 3

_board_cache: dict[tuple[str, str], tuple[float, bool, dict]] = {}
NOTIFY_TIMEOUT_SECONDS = 30


def title_wanted(title: str) -> bool:
    if not (TITLE_WANTED.search(title) or TITLE_WANTED_EXTRA.search(title)):
        return False
    # "Member of Technical Staff" is an IC title at AI labs, not a Staff-level role.
    return not TITLE_UNWANTED.search(re.sub(r"member of technical staff", "", title, flags=re.IGNORECASE))


_TOAST_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$null = [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime]
$null = [Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime]
function Protect-Xml($s) { [System.Security.SecurityElement]::Escape($s) }
$xml = New-Object Windows.Data.Xml.Dom.XmlDocument
$xml.LoadXml("<toast activationType='protocol' launch='$(Protect-Xml $env:TOAST_URL)'><visual><binding template='ToastGeneric'><text>$(Protect-Xml $env:TOAST_TITLE)</text><text>$(Protect-Xml $env:TOAST_BODY)</text></binding></visual></toast>")
$app = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe'
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($app).Show([Windows.UI.Notifications.ToastNotification]::new($xml))
"""


def _clean(text: str) -> str:
    return "".join(ch for ch in text if ch.isprintable())[:200]


def notify(title: str, body: str, url: str) -> None:
    # Page titles are untrusted, so they travel as environment variables, never as script text.
    env = {**os.environ, "TOAST_TITLE": _clean(title), "TOAST_BODY": _clean(body), "TOAST_URL": url}
    try:
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", _TOAST_SCRIPT],
            env=env,
            capture_output=True,
            text=True,
            timeout=NOTIFY_TIMEOUT_SECONDS,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired:
        print("  notification timed out")
        return
    if result.returncode != 0:
        print(f"  notification failed: {result.stderr.strip()[:300]}")


class Resume:
    def __init__(self, resume_id: int | None):
        init_db()
        with get_conn() as conn:
            if resume_id is None:
                row = conn.execute(
                    "SELECT * FROM resume_versions WHERE parsed_json IS NOT NULL ORDER BY id DESC LIMIT 1"
                ).fetchone()
            else:
                row = conn.execute("SELECT * FROM resume_versions WHERE id = ?", (resume_id,)).fetchone()
            if row is None:
                raise SystemExit("No resume found. Upload one on the dashboard's Resumes page first.")
            self.candidates = _load_candidates(conn)
        self.id = row["id"]
        self.profile = load_profile()  # your eligibility facts; unset ones never rule a job out
        # Same evidence the dashboard's matching uses (structured phrases when parsed).
        self.skills = find_all_skills("\n".join(resume_phrases(dict(row))), candidates=self.candidates)
        self.years = None
        if row["parsed_json"]:
            self.years = check_internal_consistency(parsed_resume_from_json(row["parsed_json"])).total_experience_years


def fetch_posting(tab: JobTab):
    """(board_was_read, posting or None). A posting missing from a board that was
    read has been closed."""
    ingestor = ATS_REGISTRY[tab.ats_type]()
    if tab.ats_type == "smartrecruiters":  # one request instead of the whole board
        return ingestor.fetch_posting(tab.board_token, tab.external_id)
    cache_key = (tab.ats_type, tab.board_token)
    fetched_at, board_read, postings = _board_cache.get(cache_key, (0.0, False, {}))
    if not fetched_at or time.monotonic() - fetched_at > BOARD_CACHE_SECONDS:
        found = ingestor.fetch_postings(tab.board_token)
        board_read, postings = bool(found), {p.external_id.lower(): p for p in found}
        _board_cache[cache_key] = (time.monotonic(), board_read, postings)
    return board_read, postings.get(tab.external_id.lower())


def save_job(tab: JobTab, posting) -> int:
    """Put a fitting posting in the database so it appears on the dashboard."""
    with get_conn() as conn:
        company_id, _ = get_or_create(
            conn, "companies",
            {"ats_type": tab.ats_type, "ats_board_token": tab.board_token},
            {"name": tab.board_token, "discovered_via": "tab watcher"},
        )
        return upsert_job(conn, company_id, posting, WATCHER_ROLE_QUERY)


def evaluate(tab: JobTab, resume: Resume) -> dict | None:
    """None means the board could not be read, so try again later. A posting that
    is gone from a board that was read comes back with "closed": True."""
    if tab.ats_type is None:
        title = re.sub(r"^\(\d+\)\s*", "", tab.tab_title)
        title = re.sub(r"\s*[|\-]\s*(LinkedIn|Indeed(\.com)?)\s*$", "", title)
        fits = title_wanted(title)
        reason = "title match only, open it to check" if fits else "title not wanted"
        return {"fits": fits, "score": 0.0, "title": title, "reason": reason, "posting": None}

    board_read, posting = fetch_posting(tab)
    if posting is None:
        if board_read:
            return {"fits": False, "score": 0.0, "title": tab.tab_title, "reason": "closed or unlisted",
                    "posting": None, "closed": True}
        return None

    wanted_skills = find_all_skills(posting.raw_text, candidates=resume.candidates)
    overlap = len(wanted_skills & resume.skills) / len(wanted_skills) if wanted_skills else 0.0
    asked = years_asked(posting.raw_text)
    _, gates = assess_job(posting.raw_text, posting.location, posting.remote_flag, resume.profile)
    dealbreakers = [g.kind.replace("_", " ") for g in gates if g.status == "blocker"]
    to_check = [g.kind.replace("_", " ") for g in gates if g.status in ("warning", "unknown")]

    problem = None
    if not title_wanted(posting.title):
        problem = "title not wanted"
    elif dealbreakers:
        problem = f"dealbreaker: {', '.join(dealbreakers)}"
    elif asked and resume.years is not None and asked > resume.years + MAX_EXTRA_YEARS:
        problem = f"asks {asked}+ years"
    elif len(wanted_skills) < MIN_SKILLS_IN_POSTING:
        problem = "too few recognised skills to judge"
    elif overlap < MIN_SKILL_OVERLAP:
        problem = "low skill overlap"

    detail = f"{len(wanted_skills & resume.skills)}/{len(wanted_skills)} skills"
    if posting.location:
        detail += f", {posting.location}"
    if to_check:
        detail += f", check: {', '.join(to_check)}"
    return {
        "fits": problem is None,
        "score": overlap,
        "title": f"{posting.title} ({tab.board_token})",
        "reason": detail if problem is None else f"{problem}; {detail}",
        "posting": posting,
    }


def load_seen() -> set[str]:
    try:
        return set(json.loads(SEEN_PATH.read_text(encoding="utf-8")))
    except (FileNotFoundError, ValueError):
        return set()


def check_tabs(session_file: Path, resume: Resume, seen: set[str], dry_run: bool) -> None:
    job_tabs = {}
    for url, title in read_open_tabs(session_file):
        tab = classify(url, title)
        if tab and tab.key not in seen:
            job_tabs.setdefault(tab.key, tab)
    if not job_tabs:
        return

    matches = []
    for key, tab in job_tabs.items():
        try:
            result = evaluate(tab, resume)
        except (requests.RequestException, ValueError) as exc:
            print(f"  could not fetch {tab.url}: {exc}")
            continue
        if result is None:
            continue  # board couldn't be read; retried after the cache expires
        seen.add(key)
        print(f"{'FIT ' if result['fits'] else 'skip'} {_clean(result['title'])} - {result['reason']}\n     {tab.url}")
        if result["fits"]:
            matches.append((result, tab))

    if dry_run:
        return

    for result, tab in matches:
        if result.get("posting") is not None:
            try:
                job_id = save_job(tab, result["posting"])
                result["reason"] += f" (job #{job_id} on the dashboard)"
            except Exception as exc:  # saving is a convenience; never stop the watcher
                print(f"  could not save {tab.url}: {exc}")

    matches.sort(key=lambda m: m[0]["score"], reverse=True)
    for result, tab in matches[:MAX_TOASTS_PER_PASS]:
        notify(f"Job fit: {result['title']}", result["reason"], tab.url)
    if len(matches) > MAX_TOASTS_PER_PASS:
        notify(f"{len(matches) - MAX_TOASTS_PER_PASS} more job fits", f"See {MATCHES_PATH.name}", MATCHES_PATH.as_uri())

    SEEN_PATH.parent.mkdir(parents=True, exist_ok=True)
    with MATCHES_PATH.open("a", encoding="utf-8") as log:
        for result, tab in matches:
            stamp = time.strftime("%Y-%m-%d %H:%M")
            log.write(f"{stamp}\t{_clean(result['title'])}\t{result['reason']}\t{tab.url}\n")
    SEEN_PATH.write_text(json.dumps(sorted(seen)), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--once", action="store_true", help="check current tabs and exit")
    parser.add_argument("--dry-run", action="store_true", help="print only; no notifications or saved state")
    parser.add_argument("--reset", action="store_true", help="forget which jobs were already checked")
    parser.add_argument("--resume-id", type=int, help="resume_versions id (default: newest parsed resume)")
    parser.add_argument("--test-notification", action="store_true", help="send one sample notification and exit")
    args = parser.parse_args()

    for stream in (sys.stdout, sys.stderr):
        if stream is not None:  # None under pythonw
            stream.reconfigure(errors="replace", line_buffering=True)

    if args.test_notification:
        notify("Job fit: test", "Notifications are working.", "https://example.com")
        return

    resume = Resume(args.resume_id)
    seen = set() if args.reset else load_seen()
    print(f"Using resume {resume.id}: {len(resume.skills)} skills, {resume.years} years.")

    last_mtime = None
    last_run = 0.0
    while True:
        try:
            session_file = find_session_file()
            mtime = session_file.stat().st_mtime
            # Also re-run on a timer so postings whose fetch failed get retried.
            if mtime != last_mtime or time.monotonic() - last_run > BOARD_CACHE_SECONDS:
                check_tabs(session_file, resume, seen, args.dry_run)
                last_mtime, last_run = mtime, time.monotonic()
        except (OSError, ValueError, IndexError) as exc:  # Firefox closed, or file mid-write
            if args.once:
                raise SystemExit(str(exc))
            print(f"  waiting: {exc}")
        if args.once:
            return
        time.sleep(5)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
