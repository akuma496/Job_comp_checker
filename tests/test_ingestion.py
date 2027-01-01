import requests

from db.connection import get_conn
from ingestion import discovery, lever, pipeline
from ingestion.base import AtsIngestor, RawPosting, strip_html
from ingestion.discovery import SearchResult, SearchSpec, build_query, extract_tokens
from ingestion.manual import ingest_manual_posting


def test_strip_html_decodes_entity_encoded_markup():
    greenhouse = "&lt;div class=&quot;x&quot;&gt;&lt;h2&gt;&lt;strong&gt;About&lt;/strong&gt;&lt;/h2&gt;&lt;p&gt;Build R&amp;amp;D tools&lt;/p&gt;&lt;/div&gt;"
    text = strip_html(greenhouse)
    assert "<" not in text and "&lt;" not in text
    assert "About" in text and "Build R&D tools" in text


def test_strip_html_drops_scripts_and_keeps_line_breaks():
    text = strip_html("<p>One</p><script>alert(1)</script><ul><li>Two</li><li>Three</li></ul>")
    assert "alert" not in text
    assert text.splitlines() == ["One", "Two", "Three"]


def test_build_query_or_titles_and_keywords():
    spec = SearchSpec(titles=["founding engineer", "first engineer"], keywords=["remote"], location="SF", pages=9)
    assert spec.pages == 5
    query = build_query(spec, "greenhouse")
    assert query.startswith("(site:boards.greenhouse.io OR site:job-boards.greenhouse.io)")
    assert '("founding engineer" OR "first engineer") "remote" "SF"' in query


def test_extract_tokens_handles_dots_and_reserved_segments():
    links = [
        "https://jobs.ashbyhq.com/mistral.ai/b7384773-a966-48ef-a92c-b64b6f70fd90",
        "https://apply.workable.com/j/81B46579FE",
        "https://apply.workable.com/huggingface/j/81B46579FE",
        "https://boards.greenhouse.io/embed/job_app?for=x",
    ]
    assert extract_tokens(links, "ashby") == {"mistral.ai"}
    assert extract_tokens(links, "workable") == {"huggingface"}
    assert extract_tokens(links, "greenhouse") == set()


def test_title_matching_uses_whole_words():
    assert pipeline._title_matches_role("Senior ML Engineer", "ML engineer")
    assert not pipeline._title_matches_role("HTML Engineer", "ML engineer")
    assert pipeline._title_matches_role("C++ Engineer", "c++ engineer")


def test_keywords_and_location_filter_postings():
    spec = SearchSpec(titles=["engineer"], keywords=["LLM"], location="Phoenix")
    llm = RawPosting("1", "AI Engineer", "Work on LLM apps", location="Phoenix, AZ")
    plain = RawPosting("2", "AI Engineer", "Work on web apps", location="Phoenix, AZ")
    remote = RawPosting("3", "AI Engineer", "LLM", location="Remote")
    elsewhere = RawPosting("4", "AI Engineer", "LLM", location="Boston")
    unknown = RawPosting("5", "AI Engineer", "LLM", location=None)
    assert pipeline._keywords_match(llm, spec) and not pipeline._keywords_match(plain, spec)
    assert pipeline._location_matches(remote, spec)
    assert not pipeline._location_matches(elsewhere, spec)
    assert pipeline._location_matches(unknown, spec)


class _FakeBoard(AtsIngestor):
    ats_type = "lever"
    boards: dict = {}

    def fetch_postings(self, board_token, wanted=None):
        board = self.boards[board_token]
        if isinstance(board, Exception):
            raise board
        return list(board)


class _FakeSearch:
    def __init__(self, links):
        self.links = links

    name = "fake"

    def searches_per_ats(self, spec):
        return 1

    def find_links(self, spec, ats_type):
        return self.links if ats_type == "lever" else []


def test_tavily_searches_each_title_on_the_ats_hosts(monkeypatch):
    calls = []

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"results": [{"url": "https://jobs.lever.co/acme/1"}]}

    monkeypatch.setattr(discovery.requests, "post", lambda url, **kw: calls.append(kw) or Response())
    provider = discovery.TavilySearchProvider(api_key="k")
    spec = SearchSpec(titles=["AI Engineer", "Founding Engineer"], keywords=["LLM"], pages=3)

    assert extract_tokens(provider.find_links(spec, "lever"), "lever") == {"acme"}
    assert len(calls) == provider.searches_per_ats(spec) == 2
    assert calls[0]["json"]["query"] == '"AI Engineer" job "LLM"'
    assert calls[0]["json"]["include_domains"] == ["jobs.lever.co"]


def test_default_provider_prefers_tavily_and_falls_back_to_serper(monkeypatch):
    monkeypatch.setattr(discovery.settings, "tavily_api_key", "")
    assert discovery.default_provider().name == "Serper.dev"
    monkeypatch.setattr(discovery.settings, "tavily_api_key", "k")
    assert discovery.default_provider().name == "Tavily"


def test_serper_stops_at_the_first_empty_page(monkeypatch):
    provider = discovery.SerperSearchProvider(api_key="k")
    pages = []

    def search(query, page=1):
        pages.append(page)
        return [SearchResult("", "https://jobs.lever.co/acme/1", "")] if page == 1 else []

    monkeypatch.setattr(provider, "search", search)
    assert provider.find_links(SearchSpec(titles=["AI Engineer"], pages=5), "lever") == ["https://jobs.lever.co/acme/1"]
    assert pages == [1, 2]


def _job_status(external_id):
    with get_conn() as conn:
        row = conn.execute("SELECT status FROM jobs WHERE external_id = ?", (external_id,)).fetchone()
    return row["status"] if row else None


def test_pipeline_keeps_other_roles_and_survives_a_failing_board(db, monkeypatch):
    monkeypatch.setattr(pipeline, "ATS_REGISTRY", {"lever": _FakeBoard})
    _FakeBoard.boards = {
        "acme": [
            RawPosting("a1", "AI Engineer", "Build LLM agents"),
            RawPosting("a2", "Backend Engineer", "Build APIs"),
        ],
        "broken": requests.ConnectionError("reset"),
    }
    search = _FakeSearch(["https://jobs.lever.co/acme/x", "https://jobs.lever.co/broken/y"])

    stats = pipeline.run_pipeline(SearchSpec(titles=["AI Engineer"]), provider=search)
    assert _job_status("a1") == "active"
    assert any("broken" in e for e in stats["errors"])

    # A second search for another role must not remove the AI Engineer job.
    pipeline.run_pipeline(SearchSpec(titles=["Backend Engineer"]), provider=search)
    assert _job_status("a1") == "active" and _job_status("a2") == "active"

    # Gone from the board: removed. Still listed: kept.
    _FakeBoard.boards["acme"] = [RawPosting("a2", "Backend Engineer", "Build APIs")]
    pipeline.run_pipeline(SearchSpec(titles=["Backend Engineer"]), provider=search)
    assert _job_status("a1") == "removed" and _job_status("a2") == "active"


def test_changed_posting_text_clears_its_requirements(db):
    with get_conn() as conn:
        conn.execute("INSERT INTO companies (name, ats_type, ats_board_token) VALUES ('acme', 'lever', 'acme')")
        job_id = pipeline.upsert_job(conn, 1, RawPosting("x", "AI Engineer", "Python"), "q")
        conn.execute(
            "INSERT INTO requirements (job_id, req_type, category, raw_text) VALUES (?, 'explicit', 'tool', 'Python')",
            (job_id,),
        )
        pipeline.upsert_job(conn, 1, RawPosting("x", "AI Engineer", "Python   "), "q")  # spacing only
        assert conn.execute("SELECT COUNT(*) FROM requirements").fetchone()[0] == 1
        pipeline.upsert_job(conn, 1, RawPosting("x", "AI Engineer", "Rust"), "q")
        assert conn.execute("SELECT COUNT(*) FROM requirements").fetchone()[0] == 0


def test_manual_postings_dedupe_by_url_and_whitespace(db):
    first = ingest_manual_posting("Build  agents", "AI Engineer", "Acme", posting_url="https://x/1")
    assert ingest_manual_posting("Build agents", "AI Engineer", "Acme") == first
    assert ingest_manual_posting("New text", "AI Engineer", "Acme", posting_url="https://x/1") == first


def test_clean_stored_html_keeps_requirements_and_matches_next_ingest(db):
    from db.queries import text_hash
    from ingestion.cleanup import clean_stored_html, count_html_postings

    job_id = ingest_manual_posting("placeholder", "AI Engineer", "Acme")
    html_text = '<div class="section"><h2>About</h2><p>Build <strong>RAG</strong> systems.</p></div>'
    with get_conn() as conn:
        conn.execute("UPDATE jobs SET raw_text = ?, raw_text_hash = ? WHERE id = ?", (html_text, text_hash(html_text), job_id))
        conn.execute(
            "INSERT INTO requirements (job_id, req_type, category, raw_text, confidence) VALUES (?, 'explicit', 'core_skill', 'RAG', 1.0)",
            (job_id,),
        )

    assert count_html_postings() == 1
    assert clean_stored_html() == 1
    assert count_html_postings() == 0
    with get_conn() as conn:
        row = conn.execute("SELECT raw_text, raw_text_hash FROM jobs WHERE id = ?", (job_id,)).fetchone()
        reqs = conn.execute("SELECT COUNT(*) FROM requirements WHERE job_id = ?", (job_id,)).fetchone()[0]
    assert "<" not in row["raw_text"] and "Build RAG systems." in row["raw_text"]
    # The next ingestion strips the same HTML the same way, so the posting won't look changed.
    assert row["raw_text_hash"] == text_hash(strip_html(html_text))
    assert reqs == 1


def test_lever_keeps_the_closing_section(monkeypatch):
    """Companies often put "we can't sponsor visas" after the requirement lists."""
    job = {
        "id": "1", "text": "AI Engineer", "descriptionPlain": "Build agents.",
        "lists": [{"text": "You have", "content": "<li>Python</li>"}],
        "additionalPlain": "Sponsorship will not be provided for this role.",
    }

    class Response:
        status_code = 200

        def json(self):
            return [job, {"id": "2", "text": "Designer", "additional": "<p>Apply &amp; say hi</p>"}]

    monkeypatch.setattr(lever, "polite_get", lambda url: Response())
    first, second = lever.LeverIngestor().fetch_postings("acme")
    assert first.raw_text == "Build agents.\n\nYou have\nPython\n\nSponsorship will not be provided for this role."
    assert second.raw_text == "Apply & say hi"
