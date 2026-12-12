"""The split between private data (data/) and the public job bank (job_bank/)."""

import json

import pytest

from config import BASE_DIR, settings
from db.connection import get_conn, init_db
from db.queries import save_profile, set_job_status
from ingestion.job_bank import BANK_DIR, _read_bank, count_unloaded, export_bank, load_bank, redact_contacts
from ingestion.manual import ingest_manual_posting
from scripts import check_private

SECRET = "zzprivatezz"


def _fill_database():
    with get_conn() as conn:
        conn.execute("INSERT INTO companies (id, name, ats_type, ats_board_token, discovered_via) VALUES (1, 'Acme', 'lever', 'acme', ?)", (SECRET,))
        conn.execute("INSERT INTO resumes (id, display_name) VALUES (1, ?)", (SECRET,))
        conn.execute("INSERT INTO resume_versions (id, resume_id, version_label, raw_text) VALUES (1, 1, ?, ?)", (SECRET, SECRET))
        for job_id, external_id, query in ((1, "a", SECRET), (2, "b", "tab watcher")):
            conn.execute(
                "INSERT INTO jobs (id, company_id, external_id, title, role_query, raw_text, source_type) VALUES (?, 1, ?, 'AI Engineer', ?, ?, 'ats')",
                (job_id, external_id, query, "Use Python. Ask jane.doe@acme.com or (555) 123-4567." if job_id == 1 else SECRET),
            )
        for req_type in ("explicit", "context_inferred", "cooccurring"):
            conn.execute("INSERT INTO requirements (job_id, req_type, category, raw_text) VALUES (1, ?, 'core_skill', 'Python')", (req_type,))
        conn.execute("INSERT INTO matches (resume_version_id, job_id, gap_list_json) VALUES (1, 1, ?)", (SECRET,))
    set_job_status(1, "applied", resume_version_id=1, note=SECRET)
    save_profile({"work_countries": [SECRET]})
    ingest_manual_posting(SECRET, SECRET, SECRET)


def test_export_contains_only_public_postings(db, tmp_path):
    _fill_database()
    assert export_bank(tmp_path) == {"companies": 1, "jobs": 1}
    files = list(tmp_path.rglob("*.json"))
    assert [f.relative_to(tmp_path).as_posix() for f in files] == ["lever/acme.json"]
    text = files[0].read_text(encoding="utf-8")
    assert SECRET not in text and "applied" not in text and "jane.doe" not in text and "123-4567" not in text
    data = json.loads(text)
    assert [j["external_id"] for j in data["jobs"]] == ["a"]
    assert [r["type"] for r in data["jobs"][0]["requirements"]] == ["explicit", "context_inferred"]
    assert check_private.bank_problems("x", data) == []


def test_a_clone_can_load_the_bank(db, tmp_path):
    _fill_database()
    bank = tmp_path / "bank"
    export_bank(bank)

    settings.db_path = str(tmp_path / "clone.db")
    init_db(force=True)
    assert count_unloaded(bank) == 1
    assert load_bank(bank)["added"] == 1
    assert load_bank(bank)["added"] == 0 and count_unloaded(bank) == 0
    with get_conn() as conn:
        assert conn.execute("SELECT COUNT(*) FROM requirements WHERE normalized_skill_id IS NOT NULL").fetchone()[0] == 2
        for table in ("resumes", "matches", "job_status", "profile_facts"):
            assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0


def test_export_keeps_jobs_only_the_bank_has(db, tmp_path):
    _fill_database()
    export_bank(tmp_path)
    path = tmp_path / "lever" / "acme.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["jobs"].append({**data["jobs"][0], "external_id": "from-someone-else"})
    path.write_text(json.dumps(data), encoding="utf-8")
    export_bank(tmp_path)
    ids = [j["external_id"] for j in json.loads(path.read_text(encoding="utf-8"))["jobs"]]
    assert ids == ["a", "from-someone-else"]


def test_unsafe_board_tokens_are_refused(db, tmp_path):
    (tmp_path / "lever").mkdir()
    (tmp_path / "lever" / "x.json").write_text('{"company": "x", "ats_type": "lever", "board_token": "../../x", "jobs": []}')
    with pytest.raises(ValueError):
        load_bank(tmp_path)


def test_shared_mailboxes_stay():
    assert redact_contacts("accommodations@acme.com") == "accommodations@acme.com"


def test_nothing_private_is_tracked():
    if not (BASE_DIR / ".git").exists():
        pytest.skip("not a git checkout")
    files = check_private.tracked_files()
    assert check_private.find_problems(files, check_private.private_terms()) == []


def test_the_private_check_notices_problems():
    bad = check_private.find_problems(["data/x.json", ".env", "cv.pdf", ".env.example", "reference/skills_seed.csv"], [])
    assert len(bad) == 3
    assert check_private.bank_problems("f", {"jobs": [{"overall_score": 1}]})
    assert check_private.find_problems(["README.md"], ["Streamlit"])


def test_the_published_bank_is_readable():
    assert sum(len(company["jobs"]) for company in _read_bank(BANK_DIR)) > 0
