import re
from dataclasses import dataclass, field
from typing import Protocol
from urllib.parse import unquote

import requests

from config import settings
from db.connection import get_conn, get_or_create


@dataclass(frozen=True)
class AtsSite:
    # Hosts to search with site:. Greenhouse serves boards from two hosts, and
    # site:boards.greenhouse.io does not cover job-boards.greenhouse.io.
    search_hosts: tuple[str, ...]
    token_pattern: re.Pattern
    # Path segments that sit where a company token would but aren't one
    # (e.g. apply.workable.com/j/<shortcode> has no account name in it).
    reserved_tokens: frozenset[str] = frozenset()


ATS_SITES: dict[str, AtsSite] = {
    "greenhouse": AtsSite(
        ("boards.greenhouse.io", "job-boards.greenhouse.io"),
        re.compile(r"boards\.greenhouse\.io/(?:embed/job_board\?for=)?([\w-]+)"),
        frozenset({"embed"}),
    ),
    "lever": AtsSite(("jobs.lever.co",), re.compile(r"jobs\.lever\.co/([\w.-]+)")),
    # Ashby board names can contain dots and spaces (/mistral.ai/..., /Acme%20Labs/...).
    # Tokens stay percent-encoded, because that's how they go into the API URL.
    "ashby": AtsSite(("jobs.ashbyhq.com",), re.compile(r"jobs\.ashbyhq\.com/((?:[\w.-]|%20)+)")),
    "workable": AtsSite(
        ("apply.workable.com",),
        re.compile(r"apply\.workable\.com/([\w-]+)"),
        frozenset({"j", "api"}),
    ),
    "smartrecruiters": AtsSite(
        ("jobs.smartrecruiters.com", "careers.smartrecruiters.com"),
        re.compile(r"(?:jobs|careers)\.smartrecruiters\.com/([\w-]+)"),
    ),
}

MAX_PAGES = 5


@dataclass
class SearchSpec:
    """What to look for. Titles are OR'd together; keywords and location are
    AND'd onto the search query. Keywords and location also filter the postings
    fetched from each board (see ingestion/pipeline.py)."""

    titles: list[str]
    keywords: list[str] = field(default_factory=list)
    location: str | None = None
    pages: int = 1

    def __post_init__(self):
        self.titles = [t.strip() for t in self.titles if t and t.strip()]
        self.keywords = [k.strip() for k in self.keywords if k and k.strip()]
        self.location = (self.location or "").strip() or None
        self.pages = max(1, min(int(self.pages), MAX_PAGES))
        if not self.titles:
            raise ValueError("SearchSpec needs at least one title")

    @property
    def label(self) -> str:
        return " | ".join(self.titles)


def _quote(term: str) -> str:
    return '"' + term.replace('"', "") + '"'


def _any_of(terms: list[str]) -> str:
    return terms[0] if len(terms) == 1 else "(" + " OR ".join(terms) + ")"


def build_query(spec: SearchSpec, ats_type: str) -> str:
    """e.g. (site:jobs.lever.co) ("founding engineer" OR "first engineer") "remote" """
    site = ATS_SITES[ats_type]
    parts = [_any_of([f"site:{h}" for h in site.search_hosts])]
    parts.append(_any_of([_quote(t) for t in spec.titles]))
    parts.extend(_quote(k) for k in spec.keywords)
    if spec.location:
        parts.append(_quote(spec.location))
    return " ".join(parts)


@dataclass
class SearchResult:
    title: str
    link: str
    snippet: str


class SearchProvider(Protocol):
    def search(self, query: str, page: int = 1) -> list[SearchResult]:
        ...


class SerperSearchProvider:
    """https://serper.dev — free tier, simple API-key auth, JSON in/out.
    Every page requested is one search credit."""

    ENDPOINT = "https://google.serper.dev/search"

    def __init__(self, api_key: str | None = None):
        self.api_key = api_key or settings.serper_api_key
        if not self.api_key:
            raise RuntimeError("SERPER_API_KEY is not set (see .env.example)")

    def search(self, query: str, page: int = 1) -> list[SearchResult]:
        response = requests.post(
            self.ENDPOINT,
            headers={"X-API-KEY": self.api_key, "Content-Type": "application/json"},
            json={"q": query, "page": page},
            timeout=15,
        )
        response.raise_for_status()
        results = response.json().get("organic", [])
        return [
            SearchResult(title=r.get("title", ""), link=r.get("link", ""), snippet=r.get("snippet", ""))
            for r in results
        ]


def extract_tokens(links: list[str], ats_type: str) -> set[str]:
    site = ATS_SITES[ats_type]
    tokens = set()
    for link in links:
        match = site.token_pattern.search(link)
        if not match:
            continue
        token = match.group(1).strip(".")
        if token and token.lower() not in site.reserved_tokens:
            tokens.add(token)
    return tokens


@dataclass
class DiscoveryResult:
    company_ids: list[int]  # every company the search found, new or already known
    new_tokens: list[str]


def discover_boards(spec: SearchSpec, ats_type: str, provider: SearchProvider | None = None) -> DiscoveryResult:
    """Search for live postings matching spec on one ATS, extract each company's
    board token from the result URLs, and upsert them into companies."""
    if ats_type not in ATS_SITES:
        raise ValueError(f"Unknown ats_type: {ats_type}")

    provider = provider or SerperSearchProvider()
    query = build_query(spec, ats_type)

    links: list[str] = []
    for page in range(1, spec.pages + 1):
        results = provider.search(query, page=page)
        if not results:
            break
        links.extend(r.link for r in results)
    tokens = extract_tokens(links, ats_type)

    company_ids, new_tokens = [], []
    with get_conn() as conn:
        for token in sorted(tokens):
            company_id, created = get_or_create(
                conn,
                "companies",
                {"ats_type": ats_type, "ats_board_token": token},
                {"name": unquote(token), "discovered_via": f"search:{query}"},
            )
            company_ids.append(company_id)
            if created:
                new_tokens.append(token)

    return DiscoveryResult(company_ids=company_ids, new_tokens=new_tokens)
