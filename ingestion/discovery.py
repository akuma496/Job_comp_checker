import re
from dataclasses import dataclass, field
from typing import Protocol
from urllib.parse import unquote

import requests

from config import settings
from db.connection import get_conn, get_or_create_company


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
    name: str

    def searches_per_ats(self, spec: SearchSpec) -> int:
        """Most search credits one ATS can cost for this spec."""
        ...

    def example_query(self, spec: SearchSpec, ats_type: str) -> str:
        ...

    def find_links(self, spec: SearchSpec, ats_type: str) -> list[str]:
        """URLs of postings on one ATS that match the spec."""
        ...


class TavilySearchProvider:
    """https://tavily.com. A basic search is one credit and returns up to 20 results.
    Tavily has no OR operator and no result pages, so each title is its own search
    and spec.pages is ignored."""

    name = "Tavily"
    ENDPOINT = "https://api.tavily.com/search"
    MAX_RESULTS = 20

    def __init__(self, api_key: str | None = None):
        self.api_key = api_key or settings.tavily_api_key
        if not self.api_key:
            raise RuntimeError("TAVILY_API_KEY is not set (see .env.example)")

    def searches_per_ats(self, spec: SearchSpec) -> int:
        return len(spec.titles)

    @staticmethod
    def _query(spec: SearchSpec, title: str) -> str:
        parts = [_quote(title), "job", *(_quote(k) for k in spec.keywords)]
        if spec.location:
            parts.append(_quote(spec.location))
        return " ".join(parts)

    def example_query(self, spec: SearchSpec, ats_type: str) -> str:
        return f"{self._query(spec, spec.titles[0])} on {', '.join(ATS_SITES[ats_type].search_hosts)}"

    def find_links(self, spec: SearchSpec, ats_type: str) -> list[str]:
        links: list[str] = []
        for title in spec.titles:
            response = requests.post(
                self.ENDPOINT,
                headers={"Authorization": f"Bearer {self.api_key}"},
                json={
                    "query": self._query(spec, title),
                    "include_domains": list(ATS_SITES[ats_type].search_hosts),
                    "search_depth": "basic",
                    "max_results": self.MAX_RESULTS,
                },
                timeout=30,
            )
            response.raise_for_status()
            links.extend(r.get("url", "") for r in response.json().get("results", []))
        return links


class SerperSearchProvider:
    """https://serper.dev — free tier, simple API-key auth, JSON in/out.
    Every page requested is one search credit."""

    name = "Serper.dev"
    ENDPOINT = "https://google.serper.dev/search"

    def __init__(self, api_key: str | None = None):
        self.api_key = api_key or settings.serper_api_key
        if not self.api_key:
            raise RuntimeError("SERPER_API_KEY is not set (see .env.example)")

    def searches_per_ats(self, spec: SearchSpec) -> int:
        return spec.pages

    def example_query(self, spec: SearchSpec, ats_type: str) -> str:
        return build_query(spec, ats_type)

    def find_links(self, spec: SearchSpec, ats_type: str) -> list[str]:
        links: list[str] = []
        for page in range(1, spec.pages + 1):
            results = self.search(build_query(spec, ats_type), page=page)
            if not results:
                break
            links.extend(r.link for r in results)
        return links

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


def default_provider() -> SearchProvider:
    """Tavily when its key is set, otherwise Serper."""
    if settings.tavily_api_key:
        return TavilySearchProvider()
    if settings.serper_api_key:
        return SerperSearchProvider()
    raise RuntimeError("Set TAVILY_API_KEY or SERPER_API_KEY in .env (see .env.example)")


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

    provider = provider or default_provider()
    tokens = extract_tokens(provider.find_links(spec, ats_type), ats_type)
    discovered_via = f"search:{provider.name}:{build_query(spec, ats_type)}"

    company_ids, new_tokens = [], []
    with get_conn() as conn:
        for token in sorted(tokens):
            company_id, created = get_or_create_company(
                conn, ats_type, token, {"name": unquote(token), "discovered_via": discovered_via}
            )
            if company_id not in company_ids:
                company_ids.append(company_id)
            if created:
                new_tokens.append(token)

    return DiscoveryResult(company_ids=company_ids, new_tokens=new_tokens)
