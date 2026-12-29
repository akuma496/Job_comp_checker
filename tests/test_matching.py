from datetime import date

import pytest

from matching.degrees import degree_satisfied, parse_degree_requirement, resume_education
from matching.eligibility import assess_job, is_gate_text
from matching.engine import embedding_credit, requirement_weight
from resume.credibility import METRIC_PATTERN, check_internal_consistency
from resume.parser import EducationEntry, ExperienceEntry, ParsedResume, ProjectEntry

MS_AND_BE = [
    EducationEntry("Master of Science", "State University", "Software Engineering"),
    EducationEntry("Bachelor of Engineering", "Example University", "Computer Science"),
]


@pytest.mark.parametrize(
    "text, satisfied",
    [
        ("Bachelor's, Master's, or Doctorate in Computer Science", True),
        ("BS in Computer Science or related field", True),
        ("Master's degree must be in CS", True),
        ("PhD in Machine Learning", False),
    ],
)
def test_degree_requirements(text, satisfied):
    requirement = parse_degree_requirement(text)
    assert requirement is not None
    assert degree_satisfied(requirement, resume_education(MS_AND_BE))[0] is satisfied


def test_non_degree_text_is_not_a_degree_requirement():
    assert parse_degree_requirement("5+ years of Python") is None


US_PROFILE = {"us_citizen": False, "has_clearance": False, "needs_sponsorship": True,
              "onsite_ok": True, "work_countries": ["United States"]}


@pytest.mark.parametrize(
    "text, location, expected",
    [
        ("U.S. Citizenship is required.", "Pittsburgh, PA", "blocker"),
        ("Current possession of a U.S. security clearance, or the ability to obtain one.", "Austin, TX", "blocker"),
        ("We are unable to sponsor visas for this role.", "New York", "blocker"),
        ("We will sponsor visas.", "Seattle, WA", "ok"),
        ("Build agents.", "London, UK", "blocker"),
        ("Build agents.", "India - Remote", "blocker"),
        ("Build agents.", "NAMER", "ok"),
        ("Build agents.", None, "ok"),
    ],
)
def test_eligibility_gates(text, location, expected):
    assert assess_job(text, location, False, US_PROFILE)[0] == expected


def test_unset_profile_never_blocks():
    assert assess_job("U.S. Citizenship is required.", "London, UK", False, {})[0] == "unknown"


def test_gate_requirements_are_recognized():
    assert is_gate_text("Must be authorized to work in the US")
    assert is_gate_text("Active TS/SCI clearance required")
    assert not is_gate_text("Python")


def test_embedding_credit_is_gradual():
    assert embedding_credit(0.40) == 0.0
    assert 0 < embedding_credit(0.50) < embedding_credit(0.60) < 1
    assert embedding_credit(0.80) == 1.0


def test_requirement_weights():
    assert requirement_weight({"req_type": "explicit", "confidence": 0.2}) == 1.0
    assert requirement_weight({"req_type": "context_inferred", "confidence": 0.5}) == pytest.approx(0.3)
    assert requirement_weight({"req_type": "cooccurring", "confidence": 0.9}) == 0.0


@pytest.mark.parametrize("text", ["grew revenue to 200k", "50K users", "10,000 requests", "$2.5M", "cut latency 40%", "3x faster", "p99 120 ms"])
def test_metric_pattern_finds_numbers(text):
    assert METRIC_PATTERN.search(text)


def test_grad_school_gap_and_academic_titles_are_not_flagged():
    parsed = ParsedResume(
        experience=[
            ExperienceEntry("Software Engineer", "Acme", date(2021, 1, 1), date(2024, 7, 1), ["Shipped Python services"]),
            ExperienceEntry("Lead AI Engineer", "State University", date(2026, 1, 1), None, ["Led a team"]),
        ],
        education=[EducationEntry("Master of Science", "State University", "SE",
                                  graduation_date=date(2026, 5, 1), start_date=date(2024, 8, 1))],
        skills_claimed=["Python", "Postgres"],
        projects=[ProjectEntry("RAG bot", ["Stored embeddings in PostgreSQL"])],
    )
    kinds = {f.kind for f in check_internal_consistency(parsed, today=date(2026, 12, 1)).flags}
    assert "timeline_gap" not in kinds and "seniority_mismatch" not in kinds


def test_concurrent_roles_count_once_for_seniority():
    parsed = ParsedResume(
        experience=[
            ExperienceEntry("Engineer", "A", date(2020, 1, 1), date(2022, 1, 1)),
            ExperienceEntry("Consultant", "B", date(2020, 1, 1), date(2022, 1, 1)),
            ExperienceEntry("Senior Engineer", "C", date(2022, 1, 1), None),
        ],
        education=[], skills_claimed=[],
    )
    flags = check_internal_consistency(parsed, today=date(2026, 1, 1)).flags
    assert any(f.kind == "seniority_mismatch" and "2.0 year" in f.detail for f in flags)


def test_invalid_dates_are_flagged():
    parsed = ParsedResume(
        experience=[ExperienceEntry("Engineer", "A", date(2024, 1, 1), date(2023, 1, 1))],
        education=[], skills_claimed=[],
    )
    assert {f.kind for f in check_internal_consistency(parsed).flags} == {"invalid_dates"}


def test_skill_claims_supported_through_aliases(candidates):
    parsed = ParsedResume(
        experience=[ExperienceEntry("Engineer", "A", date(2022, 1, 1), None, ["Ran Postgres in production"])],
        education=[], skills_claimed=["PostgreSQL", "Go"],
    )
    flags = check_internal_consistency(parsed, candidates=candidates).flags
    unsupported = [f for f in flags if f.kind == "unsupported_skill_claims"]
    assert unsupported and "PostgreSQL" not in unsupported[0].detail and "Go" in unsupported[0].detail


def test_start_date_gates():
    from datetime import date as _date

    from matching.eligibility import detect_gates, evaluate_gates

    gates = detect_gates("Must be able to start full time prior to July 27, 2026.", "San Francisco, CA")
    assert [g.kind for g in gates] == ["start_date"]
    assert evaluate_gates(gates, {}, today=_date(2026, 12, 11))[0].status == "blocker"
    assert evaluate_gates(gates, {}, today=_date(2026, 1, 1))[0].status == "warning"
    assert is_gate_text("Must be able to start full time prior to July 27, 2026")


@pytest.mark.parametrize("text, expected", [
    ("This position requires an active U.S. government clearance (TS/SCI preferred).", "blocker"),
    ("Clearance Level: Secret, Must Have Clearance to Start", "blocker"),
    ("This role requires active UK Security Check (SC) clearance at the start date.", "blocker"),
    ("Active clearance (or immediate eligibility).", "blocker"),
    ("This role will require the individual to hold a clearance.", "blocker"),
    ("Active Top Secret clearance strongly preferred", "ok"),
    ("Active, recent, or eligibility for a U.S. security clearance (TS preferred)", "ok"),
    ("Existing clearance would count in your favour.", "ok"),
    ("You must understand customs clearance and mechanical fits and clearances.", "ok"),
])
def test_clearance_wordings(text, expected):
    assert assess_job(text, "Austin, TX", False, US_PROFILE)[0] == expected
