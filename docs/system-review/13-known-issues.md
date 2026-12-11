# 13 · Known issues

> **Update 2026-12-11:** most of these are now fixed. See
> [17-fixes-2026-12-11.md](17-fixes-2026-12-11.md) for the status of each item.
> This file is kept as written for the review record.

Found while writing this pack (2026-12-11) by reading all the code and querying the
live database, plus open items carried over from earlier project sessions
(see [15-history-and-decisions.md](15-history-and-decisions.md)).

**How each item was checked:**
- *Code:* follows from reading the cited lines.
- *Data:* confirmed against the live database.
- *Verify:* not confirmed. The reviewer should check it.

Severity: **High** means wrong results, data loss, or exposure. **Medium** means
fragile or costly. **Low** means minor or cosmetic.

## High

### K-01 · A search for one role marks every other role's jobs "removed"
- **Where:** `ingestion/pipeline.py:83` (selects **all** companies) and `:122–131`
  (removal).
- **What happens:** each run fetches every known company and marks any `ats` job that
  doesn't match **this run's** titles as `removed`. Run "AI Engineer", then
  "Software Engineer", and every AI Engineer job at a company that was fetched becomes
  `removed`. Every dashboard view filters to `active`, so those jobs disappear from
  matching and the portfolio.
- **Checked:** code. The live DB shows no removals yet, probably because earlier runs
  hit mostly disjoint companies or ran before the removal fix.
- **Suggested fix:** decide removal by "posting gone from the board", not "title
  didn't match this search". Keep a job's search membership separately, for example a
  job-to-query link table.

### K-02 · New extractions aren't linked to the curated taxonomy until a manual backfill
- **Where:** `requirements_extraction/pipeline.py:63` inserts with
  `normalized_skill_id = NULL`. `cooccurrence.py:33–38` then assigns *naive* skills.
  The curated link only happens in `backfill_normalized_skills()`, which runs only
  from "Load taxonomy & backfill" or `scripts/load_taxonomy.py`.
- **What happens:** for every job extracted after the last backfill, keyword matching
  can never succeed (`matching/engine.py:110–113` compares with curated IDs only).
  Every requirement falls through to embeddings, and the co-occurrence matrix stays
  fragmented by phrasing.
- **Checked:** code.
- **Suggested fix:** call `normalize_skill` with the cached candidates inside
  `process_job`, before inserting.

### K-03 · Seed taxonomy is git-ignored, so a fresh clone can't be set up
- **Where:** `.gitignore:8` ignores `data/reference/`, which holds
  `skills_seed.csv`. The README's setup step 3 runs `load_taxonomy.py`, which then
  fails with `FileNotFoundError`.
- **Checked:** code and `git check-ignore`.
- **Suggested fix:** move the seed CSV out of `data/reference/` (for example
  `reference/skills_seed.csv`) and commit it. Keep O*NET downloads ignored.

### K-04 · Co-occurrence suggestions have no minimum evidence and dominate the requirement set
- **Where:** `requirements_extraction/cooccurrence.py:55–113` (`threshold=0.4`, no
  minimum support).
- **What happens:** P(partner | skill) = count / total(skill). A skill seen in only 2
  jobs makes every skill of the other job a co-occurring requirement at P = 0.5.
- **Checked:** data. 1,583 co-occurring rows against 1,826 explicit. 1,348 of them
  have confidence ≈ 0.5. About 30 per job on average, 139 at most. 821 of the roughly
  1,000 skills used by explicit requirements appear in only one job. At weight 0.3,
  these rows are a large share of every job's denominator and pull match scores down
  (mean score 0.20).
- **Suggested fix:** require `total(skill) ≥ N` (for example 5) and
  `count ≥ M`. Consider lift instead of raw conditional probability. Only use curated
  skills. Cap suggestions per job.

### K-05 · Dashboard is reachable from the local network
- **Where:** `.claude/launch.json`, no `server.address`, no `.streamlit/config.toml`.
- **What happens:** Streamlit listens on all interfaces. Its startup log lists Network
  and External URLs. Anyone on the same network (campus Wi-Fi, a café) can open the
  dashboard, read resumes, and press buttons that spend Anthropic and Serper credit.
  There is no authentication.
- **Checked:** code and server log.
- **Suggested fix:** `--server.address 127.0.0.1` in `launch.json` and a committed
  `.streamlit/config.toml` with `[server] address = "127.0.0.1"`.

## Medium

### K-06 · A changed posting keeps its old requirements; some job fields never update
- **Where:** `ingestion/pipeline.py:44` upsert.
- **What happens:** `raw_text` and `title` update on each sighting, but requirements
  extracted from the old text stay, and the dashboard counts the job as complete.
  `location`, `remote_flag`, `posting_url`, `department` and `role_query` are never
  updated after the first insert.
- **Suggested fix:** store a hash of the text. When it changes, delete the job's
  requirements (or flag them stale) so it is re-extracted.

### K-07 · One network error stops the whole ingestion run
- **Where:** `ingestion/http.py:21,24` (`requests.get`) and the adapters. No `try`
  around `fetch_postings` in `pipeline.py`.
- **What happens:** a connection reset, timeout, or invalid JSON from one board raises
  through `run_pipeline`. Boards not yet processed are skipped, and the dashboard shows
  a traceback.
- **Suggested fix:** catch `requests.RequestException` and `ValueError` per company,
  log it, treat it as a failed fetch (no removals), and continue.

### K-08 · Embedding cache isn't tied to a model
- **Where:** `matching/embeddings.py`, key `sha256(text)`.
- **What happens:** changing `EMBEDDING_MODEL` mixes cached vectors from the old model
  with new ones. That gives wrong similarities, or a shape error if the dimension
  differs.
- **Suggested fix:** hash `model_name + text`, or add a `model` column to the key.

### K-09 · `.env` is found relative to the working directory
- **Where:** `config.py:9` `env_file=".env"`.
- **What happens:** running a script or a future MCP server from another folder
  silently drops the API keys and `DB_PATH`, possibly using a different database.
  Raised in the jobhub design review (2026-12-07). Still open.
- **Suggested fix:** `env_file=BASE_DIR / ".env"`.

### K-10 · Owner's email address is hard-coded and published
- **Where:** `config.py:14` (`user_email` default) and `ingestion/http.py:5`
  (User-Agent). Both are tracked and pushed to GitHub.
- **What happens:** personal data in a public or shared repo. The email is also sent
  to every ATS API on each request (the tab watcher overrides this).
- **Suggested fix:** default to empty and build the User-Agent from settings. Send
  the contact address only when the user has set one.

### K-11 · No automated tests and no evaluation set
- **What happens:** the `tests/` folder in the original plan was never created. Every
  threshold (embedding 0.50, fuzzy 90, co-occurrence 0.4, weights 1.0/0.6/0.3, watcher
  0.70) was set from one or a few examples. Match quality and extraction quality have
  never been measured against labeled pairs.
- **Suggested fix:** unit tests for the pure functions (`coerce_items`, `build_query`,
  `extract_tokens`, `_title_matches_role`, `normalize_skill`,
  `check_internal_consistency`, `_lz4_block_decompress`, the scoring formula),
  adapter tests with recorded JSON fixtures, and a small hand-labeled set of
  resume-to-job pairs to tune thresholds.

### K-14 · Ingestion cost and time grow with every company ever found
- **Where:** `ingestion/pipeline.py:83`.
- **What happens:** each run re-fetches every company, at 1 s per request per host.
  SmartRecruiters adds one request per wanted posting. 35 companies is fine; a few
  hundred makes runs slow and blocks the Streamlit page for the whole run.
- **Suggested fix:** fetch only companies found by this run's search, or add a
  "refresh all" option. Run ingestion outside the Streamlit script.

### K-16 · Single copy of the data, no WAL mode
- **Where:** `db/connection.py` (no `journal_mode=WAL`). There's no backup job.
- **What happens:** the database is the whole job-search record and exists only on
  this laptop. The dashboard, the CLI and the watcher (plus the planned MCP servers)
  can block each other's writes.
- **Suggested fix:** `PRAGMA journal_mode=WAL` in `init_db()`, and a scheduled
  `.backup` to a synced folder. Both were recommended in the jobhub review.

## Low

| ID | Issue | Where | Note |
|---|---|---|---|
| K-12 | Claude retries cover only 429/5xx; connection errors and timeouts aren't retried; only 1 retry | `claude_client.py:27,67` | The SDK has its own retries (default 2) underneath, so the real retry count is higher than the code suggests. Verify. |
| K-13 | Default model ID `claude-sonnet-5` | `config.py:16` | **Verify** it resolves on the Anthropic API. Current IDs in this environment are of the form `claude-sonnet-5-5`. |
| K-15 | Prior experience for the seniority rule double-counts concurrent earlier roles | `resume/credibility.py:104–108` | Total experience merges overlapping ranges; this calculation doesn't |
| K-17 | Dependencies have only lower bounds; no lock file | `pyproject.toml` | Not reproducible (for example pandas 3.x and streamlit 1.58 were installed) |
| K-18 | Untrusted text rendered as Markdown (reason, matched phrase, posting URL link) | `single_job.py:140,142`, `jobs_browser.py:96` | Not HTML, so no script, but links and formatting from scraped text render |
| K-19 | Tab watcher doesn't recognize Workable or SmartRecruiters URLs | `ingestion/firefox_tabs.py:113–119` | Those tabs are ignored |
| K-20 | Weak (embedding-only) matches count as full coverage | `matching/engine.py:146` | Design question: maybe weight by similarity |
| K-21 | `unsupported_skill_claims` uses substring matching | `credibility.py:151` | "Go", "R", "C" match inside any word (missed flags); "PyTorch" vs "pytorch-lightning" phrasing gives false flags |
| K-22 | `init_db()` (schema script and migration check) runs on every Streamlit rerun | `dashboard/app.py:12` | Cheap, but unnecessary work |
| K-23 | Discovered companies are named after their token; manual jobs dedupe on an exact text hash | `discovery.py`, `manual.py` | Whitespace changes create duplicate manual jobs |
| K-24 | Board tokens are case-sensitive in the unique key | `schema.sql` | SmartRecruiters `Visa` and `visa` would be two companies |
| K-25 | Resume upload writes the file before parsing (orphan files on failure); the Resumes page indexes `parsed_json` directly (`data['experience']`) | `views/resumes.py:89,127` | Contradicts the "degrade gracefully" goal of `parsed_resume_from_json` |
| K-26 | Location filter drops postings with no location, and lets any "remote" posting through, including region-restricted ones ("Remote - EU") | `ingestion/pipeline.py` `_location_matches` | |
| K-27 | A category outside the allowed list from Claude fails the whole job's insert (CHECK constraint) | `requirements_extraction/pipeline.py` | Only the schema enum prevents it |
| K-28 | `seniority_raw` means different things per ATS (employment type for Lever/Ashby, experience level for SmartRecruiters) but is labeled "Seniority" in the prompt | adapters | Weakens context inference |
| K-29 | CLI batch extraction stops at the first failing job | `process_all_jobs` | The dashboard batch catches errors per job |
| K-30 | Long operations (ingestion, batch extraction, recompute-all) block the Streamlit session with no cancel or progress for ingestion | dashboard views | |

## Fixed earlier (for context, don't re-report)
From the July review (2026-07-09), verified fixed in the current code:
- path traversal in resume upload
- stored XSS through `unsafe_allow_html`
- jobs never marked removed when a board had zero matches
- `None` score shown as 0%
- crash on old `parsed_json`
- `$`-prefixed metrics missed
- whole-word senior-title matching
- overlapping roles double-counted in total experience
- metadata leaking into explicit requirements (prompt rule)
- taxonomy seeding unreachable (script and button added)
- per-job matrix rebuild (now per batch)
- one-at-a-time embedding calls (now batched)

From 2026-12-11:
- Greenhouse `job-boards` host not searched
- substring title matching ("ML" matched "HTML")
