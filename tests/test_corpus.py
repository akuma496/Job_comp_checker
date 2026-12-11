from db.connection import get_conn
from db.queries import archive_jobs_first_seen_before, count_archivable, job_statuses, set_job_status, unarchive_all
from ingestion.manual import ingest_manual_posting
from matching.corpus import Posting, build_report, phrases_in
from requirements_extraction.pipeline import incomplete_job_ids


def test_phrases_skip_stopword_edges_and_boilerplate():
    found = phrases_in("You will build evaluation pipelines. Equal opportunity employer regardless of gender identity.")
    assert "evaluation pipelines" in found
    assert "build evaluation pipelines" in found
    assert "you will" not in found  # stopword at both ends
    assert not any("gender" in p or "opportunity" in p for p in found)


def test_report_counts_companies_not_postings(candidates):
    names = {sid: term for term, sid in candidates}
    postings = [
        Posting(1, "Acme", "AI Engineer", "Build evaluation pipelines in Python. 3+ years of experience."),
        Posting(2, "Acme", "AI Engineer II", "Build evaluation pipelines in Python. 5 years of experience."),
        Posting(3, "Beta", "ML Engineer", "Own evaluation pipelines, Python and Kubernetes deploys. Pay: $150k-$200k."),
    ]
    report = build_report(postings, "Shipped Python services", candidates, names, min_companies=2)

    assert (report.postings, report.companies) == (3, 2)
    phrase = next(t for t in report.phrases if t.term == "evaluation pipelines")
    assert (phrase.companies, phrase.postings, phrase.in_resume) == (2, 3, False)

    python = next(t for t in report.skills if t.term.lower() == "python")
    assert python.companies == 2 and python.in_resume
    assert not any(t.term.lower() == "kubernetes" for t in report.skills)  # only 1 company

    build = next(t for t in report.verbs if t.term == "build")
    assert build.companies == 1 and not build.in_resume
    assert dict(report.sections)["Pay range given"] == 1
    assert report.years == {3: 1, 5: 1, None: 1}


def test_longer_phrase_replaces_shorter_with_same_reach(candidates):
    postings = [
        Posting(1, "A", "t", "design retrieval augmented generation systems"),
        Posting(2, "B", "t", "design retrieval augmented generation systems"),
    ]
    terms = [t.term for t in build_report(postings, "", candidates, {}, min_companies=2).phrases]
    assert "retrieval augmented generation" in terms
    assert "retrieval augmented" not in terms


def test_archive_keeps_triaged_jobs_and_skips_extraction(db):
    old = ingest_manual_posting("Old posting text one", "AI Engineer", "Acme")
    applied = ingest_manual_posting("Old posting text two", "ML Engineer", "Acme")
    fresh = ingest_manual_posting("Fresh posting text", "AI Engineer", "Beta")
    with get_conn() as conn:
        conn.execute("UPDATE jobs SET first_seen_at = '2026-07-06 10:00:00' WHERE id IN (?, ?)", (old, applied))
    set_job_status(applied, "applied")

    assert count_archivable("2026-12-01") == 1
    assert archive_jobs_first_seen_before("2026-12-01") == 1
    statuses = {job_id: row["status"] for job_id, row in job_statuses().items()}
    assert statuses == {old: "archived", applied: "applied"}
    assert old not in incomplete_job_ids() and fresh in incomplete_job_ids()

    assert unarchive_all() == 1
    assert job_statuses()[old]["status"] == "new"
