import pytest

from db.connection import get_conn
from requirements_extraction.combined import _drafts_from_items
from requirements_extraction.models import coerce_items, is_negated
from resume.taxonomy import find_all_skills, normalize_skill


def _name(skill_id):
    if skill_id is None:
        return None
    with get_conn() as conn:
        return conn.execute("SELECT canonical_name FROM skills WHERE id = ?", (skill_id,)).fetchone()[0]


@pytest.mark.parametrize(
    "text, expected",
    [
        ("Current possession of a U.S. security clearance", "Security Clearance"),
        ("Application security experience", "Security"),
        ("Excel in technical communication", None),
        ("Advanced Excel and SQL", "Excel"),  # one skill per phrase: the longest term wins
        ("APIs", None),
        ("Design RESTful APIs", "REST APIs"),
        ("the rest of the team", None),
        ("Go above and beyond", None),
        ("Backend services in Go", "Go"),
        ("Statistical modeling in R", "R"),
        ("R&D background", None),
        ("A bachelor's degree is not required", None),
        ("Leadership is not required here", None),
        ("Kubernets", "Kubernetes"),  # typo, short phrase
        ("Model Context Protocol servers", "Model Context Protocol"),
    ],
)
def test_normalize_skill(candidates, text, expected):
    assert _name(normalize_skill(text, candidates=candidates)) == expected


def test_find_all_skills_finds_every_skill(candidates):
    found = {_name(s) for s in find_all_skills("Built Python microservices on AWS with Docker", candidates=candidates)}
    assert {"Python", "Microservices", "AWS", "Docker"} <= found
    assert {"Excel", "SQL"} <= {_name(s) for s in find_all_skills("Advanced Excel and SQL", candidates=candidates)}


@pytest.mark.parametrize(
    "text, negated",
    [
        ("A degree is not required", True),
        ("No prior experience necessary", True),
        ("You don't need to know Rust", True),
        ("No less than 5 years required", False),
        ("Python required", False),
        ("Experience is a plus", False),
    ],
)
def test_is_negated(text, negated):
    assert is_negated(text) is negated


def test_coerce_items_repairs_known_shapes():
    assert coerce_items('[{"raw_text": "a"}]') == [{"raw_text": "a"}]
    assert coerce_items({"raw_text": "a"}) == [{"raw_text": "a"}]
    assert coerce_items({"0": {"raw_text": "a"}}) == [{"raw_text": "a"}]
    assert coerce_items([[{"raw_text": "a"}, {"raw_text": "b"}]]) == [{"raw_text": "a"}, {"raw_text": "b"}]
    assert coerce_items("not json") == []


def test_drafts_are_validated():
    drafts = _drafts_from_items(
        [
            {"raw_text": "Python", "category": "core_skill", "confidence": 7},
            {"raw_text": "Docker", "category": "made_up"},
            {"raw_text": "  ", "category": "tool"},
            {"raw_text": "A degree is not required", "category": "domain_knowledge"},
            {"raw_text": "Kubernetes", "category": "tool", "confidence": "high"},
        ],
        default_confidence=0.5,
    )
    assert [(d.raw_text, d.confidence) for d in drafts] == [("Python", 1.0), ("Kubernetes", 0.5)]
