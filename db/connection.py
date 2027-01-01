import sqlite3
from contextlib import contextmanager
from pathlib import Path

from config import settings

SCHEMA_PATH = Path(__file__).resolve().parent / "schema.sql"

# Lever serves /palantir but not /PALANTIR, so its tokens are compared exactly. The
# others answer to any casing, so "Clera" and "clera" are the same company.
_CASE_SENSITIVE_ATS = "lever"

_COMPANIES_ATS_TYPES = ("greenhouse", "lever", "ashby", "workable", "smartrecruiters", "manual")

# Databases already brought up to date by init_db() in this process. Streamlit
# re-runs dashboard/app.py on every click, so without this the schema script and
# migration check would run (and take a write lock) on every interaction.
_initialized: set[str] = set()


def _configure(conn: sqlite3.Connection) -> None:
    conn.execute("PRAGMA foreign_keys = ON")
    # Wait up to 5 s for another process's write lock instead of failing at once.
    conn.execute("PRAGMA busy_timeout = 5000")
    conn.row_factory = sqlite3.Row


def board_key(ats_type: str, token: str) -> tuple[str, str]:
    """Identifies a board: two tokens with the same key are the same company."""
    return ats_type, token if ats_type == _CASE_SENSITIVE_ATS else token.lower()


def _column_exists(conn: sqlite3.Connection, table: str, column: str) -> bool:
    return any(row["name"] == column for row in conn.execute(f"PRAGMA table_info({table})"))


# --- Migrations -------------------------------------------------------------------
# Each step is idempotent (it checks before changing anything) and runs inside one
# BEGIN IMMEDIATE transaction with foreign keys off. PRAGMA user_version records how
# many steps have run, so later starts skip them. Append new steps; never reorder.


def _m1_companies_ats_check(conn: sqlite3.Connection) -> None:
    """SQLite can't alter a CHECK constraint, so a companies table created before an
    ATS type was added is rebuilt (create-copy-drop-rename; ids are kept, so
    jobs.company_id stays valid)."""
    row = conn.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'companies'").fetchone()
    if row is None or all(f"'{t}'" in row["sql"] for t in _COMPANIES_ATS_TYPES):
        return
    allowed = ", ".join(f"'{t}'" for t in _COMPANIES_ATS_TYPES)
    conn.execute(
        f"""
        CREATE TABLE companies_new (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            ats_type TEXT NOT NULL CHECK (ats_type IN ({allowed})),
            ats_board_token TEXT NOT NULL,
            discovered_via TEXT,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            UNIQUE (ats_type, ats_board_token)
        )
        """
    )
    conn.execute(
        "INSERT INTO companies_new (id, name, ats_type, ats_board_token, discovered_via, created_at) "
        "SELECT id, name, ats_type, ats_board_token, discovered_via, created_at FROM companies"
    )
    conn.execute("DROP TABLE companies")
    conn.execute("ALTER TABLE companies_new RENAME TO companies")


def _m2_jobs_raw_text_hash(conn: sqlite3.Connection) -> None:
    """Lets ingestion notice when a posting's text changes (its requirements and
    matches are then stale)."""
    if not _column_exists(conn, "jobs", "raw_text_hash"):
        conn.execute("ALTER TABLE jobs ADD COLUMN raw_text_hash TEXT")


def _m3_matches_matched_json(conn: sqlite3.Connection) -> None:
    """The requirements a resume covers, so the dashboard can show proof points."""
    if not _column_exists(conn, "matches", "matched_json"):
        conn.execute("ALTER TABLE matches ADD COLUMN matched_json TEXT")


def _m4_job_status_archived(conn: sqlite3.Connection) -> None:
    """Adds 'archived' to the job_status CHECK (rebuilt the same way as companies)."""
    row = conn.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'job_status'").fetchone()
    if row is None or "'archived'" in row["sql"]:
        return
    conn.execute(
        """
        CREATE TABLE job_status_new (
            job_id INTEGER PRIMARY KEY REFERENCES jobs (id),
            status TEXT NOT NULL CHECK (status IN ('new', 'shortlisted', 'applied', 'skipped', 'rejected', 'archived')),
            resume_version_id INTEGER REFERENCES resume_versions (id),
            note TEXT,
            updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        )
        """
    )
    conn.execute(
        "INSERT INTO job_status_new (job_id, status, resume_version_id, note, updated_at) "
        "SELECT job_id, status, resume_version_id, note, updated_at FROM job_status"
    )
    conn.execute("DROP TABLE job_status")
    conn.execute("ALTER TABLE job_status_new RENAME TO job_status")


def _merge_job(conn: sqlite3.Connection, keep_id: int, drop_id: int) -> None:
    """Fold a duplicate posting into the one being kept, without losing the user's status,
    matches or extracted requirements. Where both have one, the kept job's stays, except
    that the most recently updated status wins."""
    if not conn.execute("SELECT 1 FROM requirements WHERE job_id = ?", (keep_id,)).fetchone():
        conn.execute("UPDATE requirements SET job_id = ? WHERE job_id = ?", (keep_id, drop_id))
    conn.execute("DELETE FROM requirements WHERE job_id = ?", (drop_id,))
    conn.execute("UPDATE OR IGNORE matches SET job_id = ? WHERE job_id = ?", (keep_id, drop_id))
    conn.execute("DELETE FROM matches WHERE job_id = ?", (drop_id,))
    conn.execute(
        "DELETE FROM job_status WHERE job_id = ? AND updated_at < (SELECT updated_at FROM job_status WHERE job_id = ?)",
        (keep_id, drop_id),
    )
    conn.execute("UPDATE OR IGNORE job_status SET job_id = ? WHERE job_id = ?", (keep_id, drop_id))
    conn.execute("DELETE FROM job_status WHERE job_id = ?", (drop_id,))
    conn.execute("DELETE FROM jobs WHERE id = ?", (drop_id,))


def _m5_merge_companies_differing_by_case(conn: sqlite3.Connection) -> None:
    """Search results spell the same board as "Clera" and "clera". Merge those companies
    into the oldest one, then let the database refuse new ones."""
    groups: dict[tuple[str, str], list[int]] = {}
    for row in conn.execute("SELECT id, ats_type, ats_board_token FROM companies ORDER BY id"):
        if row["ats_type"] != _CASE_SENSITIVE_ATS:
            groups.setdefault(board_key(row["ats_type"], row["ats_board_token"]), []).append(row["id"])
    for keep, *extras in groups.values():
        for extra in extras:
            for job in conn.execute("SELECT id, external_id FROM jobs WHERE company_id = ?", (extra,)).fetchall():
                kept = conn.execute(
                    "SELECT id FROM jobs WHERE company_id = ? AND external_id = ?", (keep, job["external_id"])
                ).fetchone()
                if kept:
                    _merge_job(conn, kept["id"], job["id"])
                else:
                    conn.execute("UPDATE jobs SET company_id = ? WHERE id = ?", (keep, job["id"]))
            conn.execute("DELETE FROM companies WHERE id = ?", (extra,))
    conn.execute(
        f"""
        CREATE UNIQUE INDEX IF NOT EXISTS idx_companies_board_nocase
        ON companies (ats_type, ats_board_token COLLATE NOCASE) WHERE ats_type != '{_CASE_SENSITIVE_ATS}'
        """
    )


MIGRATIONS = [
    _m1_companies_ats_check, _m2_jobs_raw_text_hash, _m3_matches_matched_json, _m4_job_status_archived,
    _m5_merge_companies_differing_by_case,
]


def _run_migrations(conn: sqlite3.Connection) -> None:
    """conn must be in autocommit mode (isolation_level=None)."""
    # foreign_keys can't change inside a transaction, so switch it off first.
    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            # Re-read inside the write lock: another process may have just migrated.
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            for number, step in enumerate(MIGRATIONS[version:], start=version + 1):
                step(conn)
                conn.execute(f"PRAGMA user_version = {number}")
            problems = conn.execute("PRAGMA foreign_key_check").fetchall()
            if problems:
                raise RuntimeError(f"migration would leave {len(problems)} broken foreign key(s)")
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
    finally:
        conn.execute("PRAGMA foreign_keys = ON")


def init_db(force: bool = False) -> None:
    path = str(settings.db_full_path)
    if path in _initialized and not force:
        return
    conn = sqlite3.connect(path, isolation_level=None)
    try:
        _configure(conn)
        # WAL lets the dashboard read while a script or the tab watcher writes.
        # It is stored in the database file, so setting it once is enough.
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
        _run_migrations(conn)
        conn.execute(
            "INSERT OR IGNORE INTO users (id, email) VALUES (1, ?)",
            (settings.user_email or "owner@localhost",),
        )
    finally:
        conn.close()
    _initialized.add(path)


@contextmanager
def get_conn():
    conn = sqlite3.connect(settings.db_full_path)
    _configure(conn)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def get_or_create(conn: sqlite3.Connection, table: str, lookup: dict, defaults: dict | None = None) -> tuple[int, bool]:
    """Generic lookup-or-insert: find the row in `table` matching every key/value in
    `lookup`; if none exists, insert one with lookup + defaults merged in. Returns
    (id, created) — `created` is True when a new row was inserted, for callers that
    need to know (e.g. discovery.py tracking which boards are newly found).

    `table`/column names are always trusted, hardcoded literals from call sites in
    this codebase — never derived from user input — so the f-string interpolation
    of identifiers below (which can't be parameterized in SQL) is safe.
    """
    where_clause = " AND ".join(f"{col} = ?" for col in lookup)
    row = conn.execute(f"SELECT id FROM {table} WHERE {where_clause}", tuple(lookup.values())).fetchone()
    if row:
        return row["id"], False

    all_cols = {**lookup, **(defaults or {})}
    columns = ", ".join(all_cols.keys())
    placeholders = ", ".join("?" * len(all_cols))
    cursor = conn.execute(f"INSERT INTO {table} ({columns}) VALUES ({placeholders})", tuple(all_cols.values()))
    return cursor.lastrowid, True


def get_or_create_company(conn: sqlite3.Connection, ats_type: str, token: str, defaults: dict) -> tuple[int, bool]:
    """get_or_create for a job board, matching the token the way that ATS does."""
    if ats_type != _CASE_SENSITIVE_ATS:
        row = conn.execute(
            "SELECT id FROM companies WHERE ats_type = ? AND ats_board_token = ? COLLATE NOCASE", (ats_type, token)
        ).fetchone()
        if row:
            return row["id"], False
    return get_or_create(conn, "companies", {"ats_type": ats_type, "ats_board_token": token}, defaults)
