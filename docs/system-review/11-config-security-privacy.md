# 11 · Configuration, security, privacy

> **Snapshot of commit `cb26259`.** Much of this has changed since: see the fix logs
> [17](17-fixes-2026-12-11.md), [19](19-ui-accessibility-and-corpus-2026-12-11.md) and
> [20](20-second-adversarial-review-2026-12-11.md), which win where they differ.

## 11.1 Settings (`config.py`, pydantic-settings)

| Setting | Env var | Default | Used by |
|---|---|---|---|
| `anthropic_api_key` | `ANTHROPIC_API_KEY` | `""` | `claude_client.py` |
| `tavily_api_key` | `TAVILY_API_KEY` | `""` (falls back to Serper) | `discovery.py` |
| `serper_api_key` | `SERPER_API_KEY` | `""` (raises when discovery runs) | `discovery.py` |
| `db_path` | `DB_PATH` | `data/job_comp_checker.db` (relative paths resolve against the repo root) | `db/connection.py` |
| `user_email` | `USER_EMAIL` | **the owner's real email address, hard-coded** | `users` row 1 |
| `claude_model` | `CLAUDE_MODEL` | `claude-sonnet-5` | extraction, resume structuring |
| `embedding_model` | `EMBEDDING_MODEL` | `all-MiniLM-L6-v2` | `embeddings.py` |

`model_config = SettingsConfigDict(env_file=".env")`. That path is **relative to the
current working directory**, not the repo, so running a script from another folder
quietly skips `.env` (known issue K-09). `db_full_path` creates the parent folder if
it's missing.

Files: `.env` (ignored, holds keys), `.env.example` (tracked, empty keys),
`.env copy.example` (tracked, empty keys, a stray duplicate).

## 11.2 Secrets handling
- **API keys** come only from the environment or `.env`. They're never logged:
  `claude_client` logs only token counts.
- **Git:** `.env` is ignored and verified **not tracked** (2026-12-11). Both tracked
  example files have empty key values.
- **Tavily:** the key is sent as a Bearer token over HTTPS.
- **Serper:** the key is sent as the `X-API-KEY` header over HTTPS.

## 11.3 Every outbound network call

| Destination | When | Data sent | Code |
|---|---|---|---|
| `api.tavily.com/search` | Discovery, when the Tavily key is set | Role title, keywords, location and API key | `discovery.py` |
| `google.serper.dev/search` | Discovery | Search query (role titles, keywords, location) and API key | `discovery.py` |
| Greenhouse / Lever / Ashby / Workable / SmartRecruiters public APIs | Ingestion, tab watcher | Board token, posting ID. **User-Agent contains the owner's email** (except in the tab watcher, which overrides it). | `http.py`, adapters |
| `api.anthropic.com` | Extraction, resume structuring | **Full job posting text and full resume text** (personal data) | `claude_client.py` |
| `huggingface.co` | First embedding use | Model download request | sentence-transformers |
| `www.onetcenter.org` | `fetch_reference_data.py` | Plain download (no custom User-Agent) | script |

Nothing else leaves the machine. Embeddings, matching and credibility are local.

## 11.4 Threat model (single user, local)

| Threat | Exposure | Current control | Gap |
|---|---|---|---|
| Hostile content in scraped postings (HTML/JS) | Posting text flows into the DB, into Claude, and into the dashboard | `strip_html` on ingest; `html.escape` wherever `unsafe_allow_html=True` | Markdown rendering of the reason, matched phrase and URL (K-18) |
| Prompt injection inside a posting | Posting text goes into the extraction prompt | Output is forced into a fixed tool schema and only stored as requirement rows. The model has no tools that act. | Injected text can still plant fake requirements or reasons. Low impact. |
| Path traversal on resume upload | Filename, label, display name | `_safe_path_component` (fixed in July) | — |
| Dashboard exposed on the network | Streamlit listens on all interfaces | none | Anyone on the same network can open resumes and trigger paid API calls (K-05) |
| Personal data in the repo | Email in `config.py` default and `http.py` User-Agent, both pushed to GitHub | none | K-10 |
| Personal data at rest | DB, resumes and watcher log under `data/` | Git-ignored | Unencrypted, no backup (K-16) |
| Command injection through notifications | Page titles reach PowerShell | Passed only as env vars, XML-escaped | — |
| Firefox session file holds cookies and form data | Parsed in memory | Only URL and title kept | — |
| SQL injection | `get_or_create` uses f-strings for identifiers | Identifiers are hard-coded at every call site. Values are always parameters. | — |
| Supply chain | Dependencies have only lower bounds (`>=`), no lock file | none | Builds aren't reproducible (K-17) |
| Cost runaway | Buttons can trigger N Claude calls or many searches | Button captions state the cost; extraction only targets incomplete jobs by default | No budget cap |

## 11.5 Privacy notes for reviewers
- The resume, the job texts and the owner's email are personal data. The resume text
  goes to Anthropic for structuring. Postings are public.
- The SQLite database is the only copy of the user's data. It isn't backed up.
