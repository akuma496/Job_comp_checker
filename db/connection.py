import sqlite3
from contextlib import contextmanager
from pathlib import Path

from config import settings

SCHEMA_PATH = Path(__file__).resolve().parent / "schema.sql"


def _configure(conn: sqlite3.Connection) -> None:
    conn.execute("PRAGMA foreign_keys = ON")
    conn.row_factory = sqlite3.Row


_COMPANIES_ATS_TYPES = ("greenhouse", "lever", "ashby", "workable", "smartrecruiters", "manual")


def _migrate_companies_ats_check(conn: sqlite3.Connection) -> None:
    """SQLite can't alter a CHECK constraint, so a database created before an ATS
    type was added gets its companies table rebuilt (SQLite's documented
    create-copy-drop-rename procedure; ids are kept, so jobs.company_id holds)."""
    row = conn.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'companies'").fetchone()
    if row is None or all(f"'{t}'" in row["sql"] for t in _COMPANIES_ATS_TYPES):
        return

    allowed = ", ".join(f"'{t}'" for t in _COMPANIES_ATS_TYPES)
    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        conn.executescript(
            f"""
            BEGIN;
            CREATE TABLE companies_new (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                ats_type TEXT NOT NULL CHECK (ats_type IN ({allowed})),
                ats_board_token TEXT NOT NULL,
                discovered_via TEXT,
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                UNIQUE (ats_type, ats_board_token)
            );
            INSERT INTO companies_new (id, name, ats_type, ats_board_token, discovered_via, created_at)
                SELECT id, name, ats_type, ats_board_token, discovered_via, created_at FROM companies;
            DROP TABLE companies;
            ALTER TABLE companies_new RENAME TO companies;
            COMMIT;
            """
        )
        problems = conn.execute("PRAGMA foreign_key_check").fetchall()
        if problems:
            raise RuntimeError(f"companies migration left {len(problems)} broken foreign keys")
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.execute("PRAGMA foreign_keys = ON")


def init_db() -> None:
    conn = sqlite3.connect(settings.db_full_path)
    try:
        _configure(conn)
        _migrate_companies_ats_check(conn)
        conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
        conn.execute(
            "INSERT OR IGNORE INTO users (id, email) VALUES (1, ?)",
            (settings.user_email,),
        )
        conn.commit()
    finally:
        conn.close()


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
