"""Regression tests for the bugs found in the second 2026-12-11 review (see
docs/system-review/20-second-adversarial-review-2026-12-11.md), plus guard cases that keep
each fix from overreaching."""

from datetime import date

import pytest

from db.connection import get_conn
from ingestion.base import strip_html
from ingestion.discovery import ATS_SITES, extract_tokens
from ingestion.firefox_tabs import JobTab, classify
from matching.degrees import degree_satisfied, parse_degree_requirement, resume_education
from matching.eligibility import assess_job
from requirements_extraction.models import is_negated
from resume.parser import EducationEntry, _parse_partial_date, parsed_resume_from_json

PROFILE = {"us_citizen": False, "has_clearance": False, "needs_sponsorship": True,
           "onsite_ok": True, "work_countries": ["United States"]}


def _status(text, location="Austin, TX", profile=PROFILE):
    return assess_job(text, location, False, profile)[0]


# --- Eligibility ----------------------------------------------------------------------


@pytest.mark.parametrize("text", [
    "Visa sponsorship is not offered for this role.",
    "Must be authorized to work in the U.S. without requiring sponsorship.",
    "Candidates must not now or in the future require sponsorship.",
    "This position is not eligible for visa sponsorship.",
    "We are unable to provide H-1B sponsorship.",
    "Sponsorship will not be provided.",
    "We can’t sponsor visas.",
    "Visa sponsorship: not available",
    "Only U.S. citizens are eligible for this role.",
    "Must hold U.S. citizenship",
    "Active TS/SCI clearance required, polygraph preferred",
    "An active clearance is not required to start, but you must be able to obtain a security clearance.",
])
def test_dealbreaker_wordings_are_caught(text):
    assert _status(text) == "blocker"


@pytest.mark.parametrize("text", [
    "U.S. citizenship is not required.",
    "No security clearance required.",
    "We do not require U.S. citizenship.",
    "Security clearance is a plus.",
    "We hire regardless of U.S. citizenship, as required by law.",
    "If you do not have work authorization, we will sponsor your visa.",
    "You cannot succeed here without executive sponsorship.",
])
def test_harmless_wordings_are_not_dealbreakers(text):
    assert _status(text) == "ok"


@pytest.mark.parametrize("text", [
    "The Company may not be able to support future H-1B sponsorship at this time.",
    "We do sponsor visas! However, we aren't able to sponsor visas for every role.",
])
def test_hedged_sponsorship_is_a_warning(text):
    assert _status(text) == "warning"


def test_a_flat_refusal_beats_a_hedge():
    assert _status("We may not be able to sponsor. Visa sponsorship is not available.") == "blocker"


@pytest.mark.parametrize("location, countries, expected", [
    ("Berlin, DE", ["United States"], "blocker"),  # not Delaware
    ("Bengaluru, IN", ["United States"], "blocker"),  # not Indiana
    ("Milan, Italy", ["United States"], "blocker"),
    ("Seoul", ["United States"], "blocker"),
    ("Sydney, Australia", ["US"], "blocker"),  # "us" is inside "australia"
    ("Dublin, CA", ["US"], "ok"),
    ("Paris, TX", ["United States"], "ok"),
    ("Remote - Europe", ["Germany"], "ok"),
    ("London", ["UK"], "ok"),
])
def test_location_gate(location, countries, expected):
    assert _status("Build agents.", location, {"work_countries": countries}) == expected


# --- Requirement parsing --------------------------------------------------------------


@pytest.mark.parametrize("text", [
    "High degree of autonomy", "360-degree feedback", "Sub-200 ms latency", "Experience with MS SQL Server",
    "Scrum Master certification", "Ability to master new tools quickly",
])
def test_not_degree_requirements(text):
    assert parse_degree_requirement(text) is None


@pytest.mark.parametrize("text, level", [
    ("Master’s degree in CS", 2), ("MS in Statistics", 2), ("Advanced degree in ML", 2),
    ("BS/MS in Computer Science", 1), ("BA/BS", 1), ("M.S. or Ph.D.", 2), ("CS degree", 1),
])
def test_degree_levels(text, level):
    assert parse_degree_requirement(text).min_level == level


def test_resume_degree_names_are_recognized():
    for name in ("Master of Science", "M.S.", "MS", "Masters"):
        assert resume_education([EducationEntry(name, "U", "Computer Science")]).max_level == 2
    for name in ("Bachelor of Engineering", "B.E.", "B.Tech", "BS"):
        assert resume_education([EducationEntry(name, "U", "Computer Science")]).max_level == 1


def test_equivalent_experience_is_mentioned():
    requirement = parse_degree_requirement("BS in Computer Science or equivalent experience")
    assert "equivalent experience" in degree_satisfied(requirement, resume_education([]))[1]


def test_need_is_only_negated_with_a_not():
    assert not is_negated("You do need strong Python skills")
    assert is_negated("You don’t need a degree")


def test_english_words_are_not_skills(candidates):
    from resume.taxonomy import find_all_skills

    for text in ("react quickly to incidents", "the Confluence of AI and design", "job security", "security clearance"):
        with get_conn() as conn:
            names = {r["id"]: r["canonical_name"] for r in conn.execute("SELECT id, canonical_name FROM skills")}
        assert {names[s] for s in find_all_skills(text, candidates)} <= {"Security Clearance"}, text
    assert find_all_skills("react and application security", candidates)


def test_strip_html_keeps_comparison_signs():
    assert strip_html("<p>latency &lt;100ms and throughput &gt;1k</p>") == "latency <100ms and throughput >1k"


@pytest.mark.parametrize("value, expected", [
    ("2024-05", date(2024, 5, 1)), ("May 2024", date(2024, 5, 1)), ("05/2024", date(2024, 5, 1)),
    ("2024", date(2024, 1, 1)), ("Present", None), (None, None),
])
def test_partial_dates(value, expected):
    assert _parse_partial_date(value) == expected


def test_parsed_json_with_nulls_loads():
    parsed = parsed_resume_from_json('{"experience": [{"title": null, "company": null}], "education": null, "projects": null}')
    assert parsed.experience[0].title == "" and parsed.education == []


# --- Ingestion ------------------------------------------------------------------------


class _Response:
    status_code = 200

    def __init__(self, data):
        self._data = data

    def json(self):
        return self._data


def _provider(*links):
    class Provider:
        name = "fake"

        def searches_per_ats(self, spec):
            return 1

        def find_links(self, spec, ats_type):
            return [link for link in links if link.split("/")[2] in ATS_SITES[ats_type].search_hosts]

    return Provider()


def test_one_malformed_board_does_not_stop_the_run(db, monkeypatch):
    import ingestion.lever
    from ingestion.pipeline import run_pipeline

    def fake_get(url, **kwargs):
        if "broken" in url:
            return _Response([{"no id": 1}])
        return _Response([{"id": "2", "text": "AI Engineer", "categories": None, "descriptionPlain": "Build agents"}])

    monkeypatch.setattr(ingestion.lever, "polite_get", fake_get)
    stats = run_pipeline("AI Engineer", provider=_provider("https://jobs.lever.co/broken/1", "https://jobs.lever.co/fine/1"))
    assert stats["jobs_matched"] == 1
    assert len(stats["errors"]) == 1 and "broken" in stats["errors"][0]


def test_a_partly_read_board_removes_nothing(db, monkeypatch):
    import ingestion.smartrecruiters as sr
    from ingestion.pipeline import run_pipeline

    total = sr._MAX_LIST_PAGES * sr._PAGE_SIZE + 500

    def fake_get(url, params=None):
        if params is None:
            return _Response({})
        start = params["offset"]
        return _Response({"totalFound": total, "content": [
            {"id": str(i), "name": "Cook"} for i in range(start, min(start + sr._PAGE_SIZE, total))]})

    monkeypatch.setattr(sr, "polite_get", fake_get)
    with get_conn() as conn:
        conn.execute("INSERT INTO companies (id, name, ats_type, ats_board_token) VALUES (1, 'Big', 'smartrecruiters', 'Big')")
        conn.execute("INSERT INTO jobs (company_id, external_id, title, raw_text, source_type) VALUES (1, ?, 'AI Engineer', 't', 'ats')",
                     (str(total - 1),))
    run_pipeline("AI Engineer", provider=_provider("https://jobs.smartrecruiters.com/Big/1"))
    with get_conn() as conn:
        assert conn.execute("SELECT status FROM jobs").fetchone()[0] == "active"


def test_ashby_names_with_spaces_are_not_cut_short():
    assert extract_tokens(["https://jobs.ashbyhq.com/Acme%20Labs/abc"], "ashby") == {"Acme%20Labs"}
    tab = classify("https://jobs.ashbyhq.com/Acme%20Labs/00000000-0000-0000-0000-000000000000", "t")
    assert tab.board_token == "Acme%20Labs"


# --- Dashboard and tab watcher --------------------------------------------------------


def test_only_web_links_become_buttons():
    from dashboard.ui import web_url

    assert web_url(" https://example.com/job ") == "https://example.com/job"
    for url in ("javascript:alert(1)", "file:///C:/x", "example.com", "", None):
        assert web_url(url) is None


def test_resume_files_are_never_overwritten(tmp_path, monkeypatch):
    from dashboard.views import resumes

    monkeypatch.setattr(resumes, "RESUME_DIR", tmp_path)
    first = resumes._new_file_path("ai", "v1", "resume.pdf")
    first.write_text("original")
    second = resumes._new_file_path("ai", "v1", "resume.pdf")
    assert second != first and second.suffix == ".pdf"
    assert resumes._new_file_path("../..", "v1", "x.pdf").parent == tmp_path


def test_watcher_does_not_notify_for_dealbreakers(candidates, monkeypatch):
    from ingestion.base import RawPosting
    from resume.taxonomy import find_all_skills
    from scripts import watch_tabs

    text = "Python, SQL, Docker and AWS. "

    class FakeResume:
        profile, years = PROFILE, 5.0
        skills = find_all_skills(text, candidates)

    FakeResume.candidates = candidates
    tab = JobTab("k", "https://x", "t", "lever", "acme", "1")

    def evaluate(extra):
        posting = RawPosting("1", "AI Engineer", text + extra, location="Austin, TX")
        monkeypatch.setattr(watch_tabs, "fetch_posting", lambda tab: (True, posting))
        return watch_tabs.evaluate(tab, FakeResume)

    assert evaluate("")["fits"]
    refused = evaluate("Visa sponsorship is not offered.")
    assert not refused["fits"] and "dealbreaker: sponsorship" in refused["reason"]
