"""Check that nothing personal is tracked by git. Run it before pushing; the test suite
runs it too.

python scripts/check_private.py

Looks at every tracked or staged file for: anything under data/, .env files, databases and
documents, and job bank records with fields that aren't on the public list. It also looks
for your own words (name, email, school...) listed one per line in data/private/terms.txt.
That list is private itself, so it only exists on your computer.
"""

import json
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config import BASE_DIR  # noqa: E402

TERMS_PATH = BASE_DIR / "data" / "private" / "terms.txt"
_PRIVATE_PATH_RE = re.compile(r"^data/|(^|/)\.env(?!\.example$)|\.(db|db-wal|db-shm|sqlite\w*|pdf|docx|tex)$", re.IGNORECASE)
_BANK_COMPANY_KEYS = {"company", "ats_type", "board_token", "jobs"}
_BANK_JOB_KEYS = {
    "external_id", "title", "location", "remote", "department", "seniority", "url", "collected", "description", "requirements",
}
_BANK_REQUIREMENT_KEYS = {"type", "category", "text", "confidence", "why"}


def tracked_files() -> list[str]:
    result = subprocess.run(["git", "ls-files", "-z"], cwd=BASE_DIR, capture_output=True, check=True)
    return [name for name in result.stdout.decode("utf-8").split("\0") if name]


def private_terms() -> list[str]:
    if not TERMS_PATH.exists():
        return []
    lines = TERMS_PATH.read_text(encoding="utf-8").splitlines()
    return [line.strip() for line in lines if line.strip() and not line.startswith("#")]


def bank_problems(name: str, data: dict) -> list[str]:
    extra = set(data) - _BANK_COMPANY_KEYS
    for job in data.get("jobs", []):
        extra |= set(job) - _BANK_JOB_KEYS
        for requirement in job.get("requirements", []):
            extra |= set(requirement) - _BANK_REQUIREMENT_KEYS
    return [f"{name}: field not on the public list: {key}" for key in sorted(extra)]


def find_problems(files: list[str], terms: list[str]) -> list[str]:
    problems = [f"{name}: private file is tracked" for name in files if _PRIVATE_PATH_RE.search(name)]
    term_re = re.compile(r"(?<!\w)(?:" + "|".join(map(re.escape, terms)) + r")(?!\w)") if terms else None
    for name in files:
        path = BASE_DIR / name
        if not path.is_file() or _PRIVATE_PATH_RE.search(name):
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        if name.startswith("job_bank/") and name.endswith(".json"):
            problems += bank_problems(name, json.loads(text))
        if term_re:
            for number, line in enumerate(text.splitlines(), start=1):
                if term_re.search(line):
                    problems.append(f"{name}:{number}: contains one of your private terms")
    return problems


def main() -> None:
    terms = private_terms()
    problems = find_problems(tracked_files(), terms)
    for problem in problems:
        print(problem)
    if not terms:
        print(f"Note: no private terms to look for. Add some to {TERMS_PATH} (one per line).")
    print(f"{len(problems)} problem(s) found." if problems else "Nothing private is tracked.")
    raise SystemExit(1 if problems else 0)


if __name__ == "__main__":
    main()
