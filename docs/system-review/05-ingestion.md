# 05 · Ingestion

> **Snapshot of commit `cb26259`.** Much of this has changed since: see the fix logs
> [17](17-fixes-2026-12-11.md), [19](19-ui-accessibility-and-corpus-2026-12-11.md) and
> [20](20-second-adversarial-review-2026-12-11.md), which win where they differ.

Files: `ingestion/discovery.py`, `ingestion/pipeline.py`, `ingestion/base.py`,
`ingestion/http.py`, the five adapters, `ingestion/registry.py`, `ingestion/manual.py`.

## 5.1 Technique: discovering companies through search engine `site:` queries

Most ATSs host each company's board at a predictable URL
(`jobs.ashbyhq.com/<company>`). Searching Google for `site:<ats host>` plus role
terms returns individual posting pages, and the company's board token can be pulled
out of each result URL. The pipeline then calls the board's **public JSON API** to get
every current posting, which is more complete and up to date than the search results.

### Search specification (`SearchSpec`)

| Field | Meaning | Normalization |
|---|---|---|
| `titles: list[str]` | Role titles, OR'd in the query and in post-filtering | Trimmed; blank ones dropped; at least one required (`ValueError` otherwise) |
| `keywords: list[str]` | Terms every search result must contain (AND) | Trimmed; blank ones dropped. Used **only** in the search query, not to filter postings. |
| `location: str \| None` | Added to the query as a quoted term, and used to filter postings | Trimmed; empty becomes `None` |
| `pages: int` | Serper result pages per ATS | Clamped to `[1, MAX_PAGES=5]` |
| `label` (property) | `" \| ".join(titles)`, stored in `jobs.role_query` | |

### Query grammar (`build_query`)

```
query    := sites " " titles (" " keyword)* (" " location)?
sites    := "site:H"                       if one host
          | "(site:H1 OR site:H2 ...)"     if several hosts
titles   := "\"T\""                        if one title
          | "(\"T1\" OR \"T2\" ...)"       if several
keyword  := "\"K\""
location := "\"L\""
```

Double quotes inside user terms are removed before quoting. Google treats spaces
between terms as AND.

Example:
`(site:boards.greenhouse.io OR site:job-boards.greenhouse.io) ("founding engineer" OR "first engineer") "remote" "San Francisco"`

### Per-ATS search hosts and token extraction (`ATS_SITES`)

| ATS | Search hosts | Token regex (group 1 is the token) | Reserved (ignored) tokens |
|---|---|---|---|
| greenhouse | `boards.greenhouse.io`, `job-boards.greenhouse.io` | `boards\.greenhouse\.io/(?:embed/job_board\?for=)?([\w-]+)` | `embed` |
| lever | `jobs.lever.co` | `jobs\.lever\.co/([\w-]+)` | — |
| ashby | `jobs.ashbyhq.com` | `jobs\.ashbyhq\.com/([\w-]+)` | — |
| workable | `apply.workable.com` | `apply\.workable\.com/([\w-]+)` | `j`, `api` |
| smartrecruiters | `jobs.smartrecruiters.com`, `careers.smartrecruiters.com` | `(?:jobs\|careers)\.smartrecruiters\.com/([\w-]+)` | — |

- The Greenhouse regex matches both hosts because `job-boards.greenhouse.io` contains
  `boards.greenhouse.io`. The search needs both `site:` clauses, because
  `site:boards.greenhouse.io` does not match the `job-boards` subdomain.
- Workable short links (`apply.workable.com/j/<shortcode>`) carry no company name, so
  those results are dropped.
- Tokens can only contain `[A-Za-z0-9_-]`, so they are safe to put in API URL paths.
- Tokens are stored as found. Uniqueness is `(ats_type, ats_board_token)` and is
  case-sensitive.

### Paging and cost

Discovery uses Tavily when `TAVILY_API_KEY` is set: one search per title per ATS, up to
20 results each, and `spec.pages` is ignored. Otherwise it uses Serper, as described next.
`stats["search_queries"]` comes from the provider's `searches_per_ats`.

With Serper, `find_links` asks for pages `1..spec.pages` and stops early when a page returns
no results. Each page is one Serper credit. The count is
`spec.pages` per ATS, so it is an upper bound.

### Persisting companies

`get_or_create(companies, {ats_type, ats_board_token}, {name: token, discovered_via: "search:<query>"})`.
The company name is set to the token. Nothing fills in a human-readable name later.

## 5.2 ATS adapters

All adapters use `polite_get` and return `[]` on any non-200 response. Network
exceptions (`requests.ConnectionError`, `Timeout`) and JSON decode errors are **not**
caught (known issue K-07). HTML descriptions become text through `strip_html`, which
replaces tags with spaces and unescapes entities.

| ATS | Endpoint(s) | Requests per board | external_id | Field mapping |
|---|---|---|---|---|
| Greenhouse | `GET https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true` | 1 | `id` | title, `content`→text, `absolute_url`, `location.name`, departments joined. **No** remote flag or seniority. |
| Lever | `GET https://api.lever.co/v0/postings/{token}?mode=json` | 1 | `id` | `text`→title, `descriptionPlain` or `description`, plus each `lists[]` section (`text` + `content`); `hostedUrl`; `categories.location/team/commitment`; remote = `workplaceType == "remote"`. `seniority_raw` = commitment (employment type). |
| Ashby | `GET https://api.ashbyhq.com/posting-api/job-board/{token}` | 1 | `id` | `descriptionHtml`, `jobUrl`, `location`, `isRemote`, `departmentName`; `seniority_raw` = `employmentType`. |
| Workable | `GET https://apply.workable.com/api/v1/widget/accounts/{token}?details=true` | 1 | `shortcode` | `description` (HTML), `url` or `shortlink`, location = "city, state, country"; remote = `telecommuting == "true"`; `department`; `seniority_raw` = `experience` or `employment_type`. |
| SmartRecruiters | List: `GET https://api.smartrecruiters.com/v1/companies/{token}/postings?limit=100&offset=…` (up to 20 pages). Detail: `GET …/postings/{id}` | 1–20 list pages + 1 per **wanted** posting | `id` | Detail `jobAd.sections.{jobDescription, qualifications, additionalInformation}` joined; `postingUrl`; `location.fullLocation`; `location.remote`; `department.label`; `experienceLevel.label`. A failed list page means the whole fetch failed (`[]`). |

Endpoints and payload shapes for Workable and SmartRecruiters were checked against
live responses on 2026-12-11 (Hugging Face's Workable account, SmartRecruiters' own
company board). None of these APIs is versioned by contract for third parties: they
are the public endpoints that power the hosted job boards.

### `polite_get` (`ingestion/http.py`)

- Sets the `User-Agent` to a fixed string that contains the owner's email address
  (see [11-config-security-privacy.md](11-config-security-privacy.md)).
- Waits at least `1.0 s` between requests **to the same host** (tracked in memory
  per process).
- Retries **once** after 1 s if the status is ≥ 500. 429 is not retried. Timeout
  is 15 s.

## 5.3 Pipeline (`run_pipeline`)

```
run_pipeline(spec | str):
  spec = SearchSpec([spec]) if str
  init_db()
  for ats in ATS_REGISTRY: discover_boards(spec, ats)
  for company in SELECT * FROM companies WHERE ats_type != 'manual':
      postings = adapter.fetch_postings(token, wanted)
      title_matches = [p | wanted(p.title)]
      matching = [p in title_matches | location_ok(p) and p.raw_text]
      upsert matching
      if postings: UPDATE jobs SET status='removed'
                   WHERE company_id=? AND source_type='ats'
                     AND external_id NOT IN title_matches.ids
```

### Title matching (`_title_matches_role`)

Every whitespace-separated word of a search title must appear in the posting title
as a **whole word**, case-insensitive, using `(?<!\w)word(?!\w)` (so `c++` works).
A posting is wanted if any search title matches.

Consequences: "ML engineer" matches "Senior ML Platform Engineer", not "HTML Engineer".
"engineer" does not match "Engineering Manager" or "Engineers". "Sr" does not match
"Senior".

### Location matching (`_location_matches`)

- No location in the spec: every posting passes.
- `remote_flag` is set, or the location text contains "remote": passes.
- Otherwise the spec location must be a case-insensitive substring of the posting
  location. A posting with no location fails.

### Job upsert

`INSERT ... ON CONFLICT (company_id, external_id) DO UPDATE SET title, raw_text, last_seen_at = now, status = 'active'`.
`location`, `remote_flag`, `seniority_raw`, `department`, `posting_url` and
`role_query` are set only on first insert. Updating `raw_text` does not clear the
job's existing requirements (known issue K-06).

### Removal rules

- Only runs when the adapter returned a non-empty list, because `[]` can mean a
  failed fetch.
- Keeps every posting whose **title** matched, even ones dropped for location or
  an empty description, so a live posting isn't marked removed for those reasons.
- Applies to **every** company fetched in this run, which is every company in the
  table (known issue K-01).

## 5.4 Manual postings (`ingestion/manual.py`)

- Company: `get_or_create(companies, {ats_type: 'manual', name})` with token
  `manual-<sha256(name)[:12]>`.
- Job: `external_id = sha256(raw_text)[:16]`. The same text upserts the same row;
  edited text creates a new job.
- `source_type = 'manual'`, so the pipeline never marks these removed.
- Entry point: `scripts/paste_job.py --company --title --file [--role-query]`.
  There is no dashboard form.
