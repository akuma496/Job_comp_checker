# 01 · Overview

> **Snapshot of commit `2886ff4`.** Much of this has changed since: see the fix logs
> [17](17-fixes-2026-12-11.md), [19](19-ui-accessibility-and-corpus-2026-12-11.md) and
> [20](20-second-adversarial-review-2026-12-11.md), which win where they differ.

## Purpose

Job Comp Checker is a single-user, local tool for one job seeker. It:

1. **Finds job postings.** It searches Google (through the Serper.dev API) for postings
   on five applicant tracking systems (ATSs): Greenhouse, Lever, Ashby, Workable and
   SmartRecruiters. From each result it learns the company's job board, then pulls
   every posting from that board's public API. Postings can also be pasted in by hand.
2. **Works out what each posting requires.** It sorts requirements into three kinds:
   - **Explicit:** stated in the posting text. Extracted by Claude.
   - **Context-inferred:** implied by seniority, department, location or industry but
     never written down. Also from Claude, with a confidence score and a stated reason.
   - **Co-occurring:** skills that tend to appear alongside this posting's skills in
     other postings collected so far. Computed from the local data, with no LLM call.
3. **Compares the postings with the user's resumes.** It gives a weighted coverage
   score, per-category coverage, and a ranked list of gaps. Matching uses exact
   taxonomy keywords first, then local sentence embeddings for paraphrases.
4. **Checks the resume's credibility.** It flags timeline overlaps and gaps, senior
   titles held with too little prior experience (using O*NET Job Zone baselines),
   buzzword-heavy bullets, and claimed skills that no bullet backs up.
5. **Shows it all** in a Streamlit dashboard with five pages. A separate background
   script watches open Firefox tabs and sends a Windows notification when a job tab
   looks like a fit.

## Explicit non-goals (from the README and code comments)

- It diagnoses only. It never rewrites the resume automatically.
- It does not track applications (applied, interviewing, rejected).
- Single user. `user_id` columns exist only so multi-user could be added later
  without a schema rewrite.
- Runs locally on Windows. There is no server deployment.

## Technology stack

| Concern | Choice | Where |
|---|---|---|
| Language | Python ≥ 3.11 (running 3.14.6) | `pyproject.toml` |
| Storage | SQLite file at `data/job_comp_checker.db` | `db/` |
| UI | Streamlit | `dashboard/` |
| Charts | Plotly | `dashboard/charts.py` |
| LLM | Anthropic Messages API with forced tool use; model from `CLAUDE_MODEL` setting, default `claude-sonnet-5` | `requirements_extraction/claude_client.py`, `config.py` |
| Embeddings | `sentence-transformers` model `all-MiniLM-L6-v2` (384-dimensional, runs locally) | `matching/embeddings.py` |
| Fuzzy matching | `rapidfuzz` `token_set_ratio` | `resume/taxonomy.py` |
| Resume file parsing | `pdfplumber` (PDF), `python-docx` (DOCX), plain text | `resume/parser.py` |
| Web search | Serper.dev Google Search API | `ingestion/discovery.py` |
| Settings | `pydantic-settings` reading `.env` | `config.py` |
| Reference data | O*NET 30.3 database (Job Zone files) | `scripts/fetch_reference_data.py` |

## Repository map

```
config.py                       Settings (API keys, DB path, model names)
db/
  schema.sql                    The whole schema (CREATE TABLE IF NOT EXISTS)
  connection.py                 init_db (+ one migration), get_conn, get_or_create
  queries.py                    Shared read query for resume versions
ingestion/
  discovery.py                  SearchSpec, query builder, Serper client, board-token extraction
  base.py                       RawPosting, AtsIngestor interface, strip_html
  http.py                       polite_get: User-Agent, 1 s per-host delay, one retry on 5xx
  greenhouse.py lever.py ashby.py workable.py smartrecruiters.py   One adapter per ATS
  registry.py                   ATS_REGISTRY: ats_type -> adapter class
  pipeline.py                   run_pipeline: discover -> fetch -> filter -> upsert -> mark removed
  manual.py                     Pasted postings
  firefox_tabs.py               Reads Firefox session file, classifies job-posting URLs
requirements_extraction/
  claude_client.py              call_claude_tool: forced tool call, retry on 429/5xx
  combined.py                   One Claude call -> explicit + context-inferred requirements
  models.py                     RequirementDraft, CATEGORIES, coerce_items (repairs bad LLM JSON)
  cooccurrence.py               Co-occurrence matrix and conditional-probability suggestions
  pipeline.py                   process_job / process_all_jobs / finalize_cooccurrence_for_batch
resume/
  parser.py                     File -> raw text; Claude -> ParsedResume (experience/education/skills)
  taxonomy.py                   Seed taxonomy load, skill normalization, skill finding, backfill
  credibility.py                Rule-based consistency checks
matching/
  embeddings.py                 Embedding with a SQLite cache, cosine similarity
  engine.py                     compute_match / compute_match_batch
dashboard/
  app.py                        Entry point and page router
  charts.py                     Radar, heatmap, bar charts, requirement-type badge
  views/                        single_job, portfolio, jobs_browser, resumes, pipeline
scripts/                        CLI entry points (see 09-dashboard-and-cli.md)
data/                           Git-ignored: database, resumes, reference data, watcher state
```

## Lifecycle of one job, end to end

1. **Discovery** finds a company's board token (e.g. `jobs.ashbyhq.com/acme` → `acme`)
   and stores it in `companies`.
2. **Ingestion** pulls the board's postings, keeps those whose title matches the
   search, and upserts them into `jobs` with status `active`.
3. **Extraction** sends the posting to Claude once and stores explicit and
   context-inferred rows in `requirements`.
4. **Co-occurrence** rebuilds the skill pair counts from every explicit requirement,
   then adds `cooccurring` rows to the job.
5. **Taxonomy backfill** (manual step) links requirement text to curated skill IDs.
6. **Matching** scores a resume version against the job's requirements and caches the
   result in `matches`.
7. **Dashboard** reads `matches` to rank jobs and show gaps.
