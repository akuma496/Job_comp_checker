import sqlite3

from config import settings
from db.connection import MIGRATIONS, _m5_merge_companies_differing_by_case, get_conn, get_or_create_company, init_db
from ingestion.firefox_tabs import _lz4_block_decompress, classify
from resume.parser import latex_to_text, parsed_resume_from_json, resume_evidence_phrases
from matching.experience import years_asked
from scripts.watch_tabs import title_wanted


def test_migrations_upgrade_an_old_database(tmp_path):
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE companies (
            id INTEGER PRIMARY KEY, name TEXT NOT NULL,
            ats_type TEXT NOT NULL CHECK (ats_type IN ('greenhouse', 'lever', 'ashby', 'manual')),
            ats_board_token TEXT NOT NULL, discovered_via TEXT,
            created_at TEXT NOT NULL DEFAULT (datetime('now')), UNIQUE (ats_type, ats_board_token));
        INSERT INTO companies (name, ats_type, ats_board_token) VALUES ('acme', 'lever', 'acme');
        CREATE TABLE jobs (id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies (id),
            external_id TEXT NOT NULL, title TEXT NOT NULL, role_query TEXT, location TEXT,
            remote_flag INTEGER NOT NULL DEFAULT 0, seniority_raw TEXT, department TEXT, posting_url TEXT,
            raw_text TEXT NOT NULL, source_type TEXT NOT NULL, first_seen_at TEXT, last_seen_at TEXT,
            status TEXT NOT NULL DEFAULT 'active', UNIQUE (company_id, external_id));
        INSERT INTO jobs (company_id, external_id, title, raw_text, source_type) VALUES (1, 'x', 'AI Engineer', 't', 'ats');
        CREATE TABLE job_status (job_id INTEGER PRIMARY KEY REFERENCES jobs (id),
            status TEXT NOT NULL CHECK (status IN ('new', 'shortlisted', 'applied', 'skipped', 'rejected')),
            resume_version_id INTEGER, note TEXT, updated_at TEXT NOT NULL DEFAULT (datetime('now')));
        INSERT INTO job_status (job_id, status, note) VALUES (1, 'applied', 'kept');
        """
    )
    conn.close()

    original = settings.db_path
    settings.db_path = str(path)
    try:
        init_db(force=True)
        init_db(force=True)  # second run is a no-op
    finally:
        settings.db_path = original

    conn = sqlite3.connect(path)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == len(MIGRATIONS)
    assert "workable" in conn.execute("SELECT sql FROM sqlite_master WHERE name = 'companies'").fetchone()[0]
    assert "raw_text_hash" in [r[1] for r in conn.execute("PRAGMA table_info(jobs)")]
    assert conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 1
    conn.execute("INSERT INTO companies (name, ats_type, ats_board_token) VALUES ('w', 'workable', 'w')")
    assert conn.execute("SELECT status, note FROM job_status").fetchone() == ("applied", "kept")
    conn.execute("UPDATE job_status SET status = 'archived' WHERE job_id = 1")  # allowed after the rebuild
    assert not conn.execute("PRAGMA foreign_key_check").fetchall()


def test_companies_differing_only_by_case_are_merged(db):
    with get_conn() as conn:
        conn.execute("DROP INDEX idx_companies_board_nocase")  # as before the migration
        conn.executescript(
            """
            INSERT INTO companies (id, name, ats_type, ats_board_token) VALUES
                (1, 'Clera', 'ashby', 'Clera'), (2, 'clera', 'ashby', 'clera'),
                (3, 'acme', 'lever', 'acme'), (4, 'ACME', 'lever', 'ACME'), (5, 'clera', 'greenhouse', 'clera');
            INSERT INTO jobs (id, company_id, external_id, title, raw_text, source_type) VALUES
                (10, 1, 'both', 'AI Engineer', 't', 'ats'), (20, 2, 'both', 'AI Engineer', 't', 'ats'),
                (21, 2, 'only-extra', 'FDE', 't', 'ats'),
                (11, 1, 'two-statuses', 'FDE', 't', 'ats'), (22, 2, 'two-statuses', 'FDE', 't', 'ats');
            INSERT INTO requirements (job_id, req_type, category, raw_text) VALUES (20, 'explicit', 'tool', 'Python');
            INSERT INTO job_status (job_id, status, note, updated_at) VALUES
                (20, 'applied', 'mine', '2026-01-02'),
                (11, 'new', 'old', '2026-01-01'), (22, 'applied', 'newer', '2026-01-02');
            """
        )
        _m5_merge_companies_differing_by_case(conn)

        assert [r["id"] for r in conn.execute("SELECT id FROM companies ORDER BY id")] == [1, 3, 4, 5]
        assert [tuple(r) for r in conn.execute("SELECT id, company_id FROM jobs ORDER BY id")] == [(10, 1), (11, 1), (21, 1)]
        assert conn.execute("SELECT job_id FROM requirements").fetchone()[0] == 10
        notes = conn.execute("SELECT job_id, status, note FROM job_status ORDER BY job_id").fetchall()
        assert [tuple(r) for r in notes] == [(10, "applied", "mine"), (11, "applied", "newer")]
        assert not conn.execute("PRAGMA foreign_key_check").fetchall()

        assert get_or_create_company(conn, "ashby", "CLERA", {"name": "x"}) == (1, False)
        assert get_or_create_company(conn, "lever", "Acme", {"name": "x"})[1]  # Lever tokens are case-sensitive


def test_lz4_literal_block():
    data = b"hello firefox"
    assert _lz4_block_decompress(bytes([len(data) << 4]) + data, len(data)) == data


def test_classify_tab_urls():
    assert classify("https://apply.workable.com/huggingface/j/81B46579FE/", "t").key == "workable:huggingface:81b46579fe"
    assert classify("https://jobs.smartrecruiters.com/Visa/744000164793960-ai-engineer", "t").key == "smartrecruiters:Visa:744000164793960"
    assert classify("https://www.linkedin.com/jobs/search/?currentJobId=4012345678&keywords=ai", "t").key == "linkedin:4012345678"
    assert classify("https://jobs.lever.co/../00000000-0000-0000-0000-000000000000", "t") is None


def test_watcher_years_and_titles():
    assert years_asked("3+ years of Python experience. We have 15 years of experience in healthcare.") == 3
    assert years_asked("No requirement listed") is None
    assert title_wanted("Member of Technical Staff, Applied AI")
    assert title_wanted("Applied Scientist")
    assert not title_wanted("Staff Software Engineer")
    assert title_wanted("Senior AI Engineer")


def test_latex_resume_to_text():
    text = latex_to_text(r"\documentclass{article}\begin{document}\section{Skills}\textbf{Python} \& SQL"
                         r"\begin{itemize}\item Cut latency 40\%\end{itemize}\end{document}")
    assert "Python" in text and "& SQL" in text and "- Cut latency 40%" in text and "\\" not in text


def test_old_parsed_json_still_loads_and_education_is_evidence():
    parsed = parsed_resume_from_json(
        '{"experience": [{"title": "AI Engineer", "company": "Acme", "start_date": "2024-01-01", "bullets": ["Built RAG"]}],'
        ' "education": [{"degree": "Master of Science", "institution": "State University", "field_of_study": "SE"}],'
        ' "skills_claimed": ["Python"]}'
    )
    phrases = resume_evidence_phrases(parsed)
    assert "AI Engineer at Acme" in phrases and "Master of Science in SE, State University" in phrases and "Built RAG" in phrases
    assert parsed.projects == []
