# 03 · Data flows

> **Snapshot of commit `2886ff4`.** Much of this has changed since: see the fix logs
> [17](17-fixes-2026-12-11.md), [19](19-ui-accessibility-and-corpus-2026-12-11.md) and
> [20](20-second-adversarial-review-2026-12-11.md), which win where they differ.

The six workflows, in the order a new user runs them. Each is triggered from the
dashboard or the CLI (see [09-dashboard-and-cli.md](09-dashboard-and-cli.md)).

## Flow 0: One-time setup

1. `pip install -e .` (dependencies in `pyproject.toml`)
2. Copy `.env.example` to `.env` and set `ANTHROPIC_API_KEY` and `SERPER_API_KEY`.
3. `python scripts/load_taxonomy.py` loads `data/reference/skills_seed.csv` into
   `skills` and `skill_aliases`, backfills `normalized_skill_id`, and rebuilds
   co-occurrence. **This CSV is git-ignored, so a fresh clone doesn't have it.** See
   known issue K-03.
4. `python scripts/fetch_reference_data.py` downloads the O*NET 30.3 zip and extracts
   `Job Zone Reference.txt` and `Job Zones.txt`.
5. `python scripts/build_reference_stats.py` loads the job zones into `onet_job_zones`
   with hand-set minimum years per zone (2→0, 3→2, 4→4, 5→7).

## Flow 1: Ingestion (find and fetch postings)

```mermaid
sequenceDiagram
    autonumber
    actor U as User
    participant P as ingestion/pipeline.py<br/>run_pipeline(spec)
    participant D as discovery.py<br/>discover_boards
    participant S as Serper.dev
    participant DB as SQLite
    participant A as ATS adapter<br/>(per company)
    participant API as ATS public API

    U->>P: SearchSpec(titles, keywords, location, pages)
    P->>DB: init_db() (schema + migration)
    loop each ats_type in ATS_REGISTRY (5)
        P->>D: discover_boards(spec, ats_type)
        D->>D: build_query(spec, ats_type)
        loop page 1..spec.pages (stop on empty page)
            D->>S: POST /search {q, page}
            S-->>D: organic results (title, link, snippet)
        end
        D->>D: extract_tokens(links): regex + reserved-token filter
        D->>DB: get_or_create companies(ats_type, token)
        D-->>P: newly created tokens
    end
    P->>DB: SELECT every non-manual company (all runs, not just this one)
    loop each company
        P->>A: fetch_postings(token, wanted=title matcher)
        A->>API: GET board (1 s per-host delay, 1 retry on 5xx)
        opt SmartRecruiters only
            A->>API: GET each posting detail where wanted(title)
        end
        A-->>P: list[RawPosting] ([] on any non-200)
        P->>P: title_matches = wanted(title)
        P->>P: matching = title_matches AND location ok AND raw_text not empty
        P->>DB: UPSERT jobs (status = active)
        alt fetch returned postings
            P->>DB: mark this company's other ats jobs 'removed'
        else empty fetch (failure or empty board)
            P->>P: leave existing jobs alone
        end
    end
    P-->>U: stats (new_companies, jobs_seen, jobs_matched, search_queries)
```
<sub>Source: [diagrams/ingestion-sequence.mmd](diagrams/ingestion-sequence.mmd)</sub>

What to know:
- **Discovery spends Serper credits:** 5 ATSs × `pages` searches per run.
- **Fetching covers every known company,** not only the ones found this run. Run
  time and ATS traffic grow with the size of the `companies` table.
- **Filters run in order:** title match (whole words, any of the titles), then
  location (skipped if no location was given; remote postings always pass), then a
  non-empty description.
- **Removal applies to every company fetched.** Any `ats` job at a fetched company
  that the current search doesn't keep is marked `removed`, which matters when
  searches change between runs (known issue K-01).

```mermaid
stateDiagram-v2
    [*] --> active: first seen by run_pipeline (title, location and text checks pass)<br/>or pasted via manual.py
    active --> active: seen again (last_seen_at, title, raw_text updated)
    active --> removed: a later run fetched the company's board (non-empty) and the job is<br/>either gone from the board or its title doesn't match that run's search
    removed --> active: seen again in a later run
    note right of removed
        'closed' is allowed by the schema
        but nothing in the code sets it.
        Manual jobs are never marked removed.
    end note
```
<sub>Source: [diagrams/job-lifecycle.mmd](diagrams/job-lifecycle.mmd)</sub>

## Flow 2: Requirement extraction

```mermaid
sequenceDiagram
    autonumber
    participant C as Caller<br/>(dashboard / CLI)
    participant RP as requirements_extraction/pipeline.py
    participant CB as combined.py
    participant CC as claude_client.py
    participant AN as Anthropic API
    participant CO as cooccurrence.py
    participant DB as SQLite

    C->>RP: process_job(job_id, recompute_cooccurrence)
    RP->>DB: SELECT * FROM jobs WHERE id = ?
    RP->>CB: extract_requirements(job)
    CB->>CC: call_claude_tool(system, user, tool "record_job_requirements", schema, max_tokens 8192)
    CC->>AN: messages.create(tool_choice = forced tool)
    alt 429 or 5xx
        AN-->>CC: error
        CC->>CC: sleep 2^attempt s, retry once
    end
    AN-->>CC: tool_use block (input JSON)
    CC-->>CB: dict
    CB->>CB: coerce_items() repairs malformed arrays
    CB-->>RP: explicit drafts, inferred drafts
    RP->>DB: DELETE this job's requirements (all 3 types)
    RP->>DB: INSERT explicit + context_inferred (normalized_skill_id NULL)
    alt recompute_cooccurrence = True (single job)
        RP->>CO: recompute_cooccurrence_matrix()
        CO->>DB: DELETE skill_cooccurrence
        CO->>DB: give every explicit requirement with no skill a naive skill (lowercased text)
        CO->>DB: INSERT pair counts over all jobs
        RP->>CO: generate_cooccurring_requirements(job_id, threshold 0.4)
        RP->>DB: replace this job's cooccurring rows
    else batch (recompute_cooccurrence = False)
        Note over C,RP: caller later runs finalize_cooccurrence_for_batch(job_ids):<br/>one matrix rebuild, then cooccurring rows for each job
    end
```
<sub>Source: [diagrams/extraction-sequence.mmd](diagrams/extraction-sequence.mmd)</sub>

What to know:
- **One Claude call per job,** with `max_tokens` 8192. The prompt has the title,
  seniority, department, location, and the full posting text.
- **New requirements start without a curated skill.** Explicit and context-inferred
  rows are inserted with `normalized_skill_id = NULL`. The matrix rebuild then gives
  every explicit row still missing a skill a *naive* skill: its lowercased text,
  created in `skills` on the fly. The curated (seed-taxonomy) link only happens when
  the user runs the taxonomy backfill (known issue K-02).
- **Triggered from:** the dashboard's "Re-extract all incomplete", the per-job
  "Re-extract this job", or `scripts/run_extraction.py`.

## Flow 3: Resume upload and structuring

```mermaid
sequenceDiagram
    autonumber
    actor U as User
    participant R as dashboard/views/resumes.py
    participant FS as data/resumes/
    participant P as resume/parser.py
    participant AN as Anthropic API
    participant DB as SQLite

    U->>R: upload PDF / DOCX / TXT (+ name, version label)
    R->>R: _safe_path_component() on name, label, filename
    R->>FS: write bytes to {name}_{label}_{file}
    R->>P: extract_raw_text(path)
    P-->>R: raw text (pdfplumber / python-docx / utf-8)
    R->>DB: get_or_create resumes(display_name)
    R->>DB: INSERT resume_versions(raw_text, file_path)
    U->>R: "Parse structure (uses 1 Claude call)"
    R->>P: structure_resume(raw_text)
    P->>AN: forced tool "record_resume_structure" (max_tokens 4096)
    AN-->>P: experience[], education[], skills_claimed[]
    P->>P: coerce_items + parse YYYY / YYYY-MM dates
    P-->>R: ParsedResume
    R->>DB: UPDATE resume_versions SET parsed_json, parsed_at
```
<sub>Source: [diagrams/resume-sequence.mmd](diagrams/resume-sequence.mmd)</sub>

What to know:
- **Upload is free;** structuring costs one Claude call per resume version, with
  `max_tokens` 4096.
- **Credibility needs structure:** the score only exists after structuring
  (`parsed_json` set).

## Flow 4: Taxonomy load and backfill

1. `load_seed_taxonomy()` reads the CSV (`canonical_name, category, aliases` split
   on `|`), upserts into `skills`, and does `INSERT OR IGNORE` into `skill_aliases`.
2. `backfill_normalized_skills()` checks every requirement's `raw_text` against the
   curated candidates with `normalize_skill()`: first whole-word containment with the
   longest term first, then fuzzy `token_set_ratio ≥ 90`. It updates
   `normalized_skill_id` when a curated skill matches. Requirements with no match keep
   their naive skill.
3. `recompute_cooccurrence_matrix()` rebuilds the pair counts using the new links.

Triggered from the dashboard's "Load taxonomy & backfill" or
`scripts/load_taxonomy.py`.

## Flow 5: Matching

```mermaid
sequenceDiagram
    autonumber
    participant V as Dashboard view
    participant E as matching/engine.py
    participant T as resume/taxonomy.py
    participant EM as matching/embeddings.py
    participant CR as resume/credibility.py
    participant DB as SQLite

    V->>E: compute_match_batch(resume_version_id, job_ids)
    E->>DB: SELECT resume_version
    E->>T: _load_candidates() (seed CSV terms -> skill ids, longest first)
    E->>E: phrases = skills_claimed + bullets (or raw text lines)
    E->>T: find_all_skills(phrases) -> resume_skill_ids
    E->>EM: embed_texts(phrases) (SQLite cache by SHA-256)
    E->>CR: check_internal_consistency(parsed) -> flags -> credibility score
    loop each job
        E->>DB: SELECT requirements for job
        E->>E: keyword pass: normalized_skill_id in resume_skill_ids
        E->>EM: embed_texts(uncovered requirement texts) (one batch)
        E->>E: max cosine vs phrases, >= 0.50 counts as covered (weak match)
        E->>E: weighted totals per category, gap list
        E->>DB: UPSERT matches
    end
    E-->>V: {job_id: result or Exception}
```
<sub>Source: [diagrams/matching-sequence.mmd](diagrams/matching-sequence.mmd)</sub>

The per-requirement decision:

```mermaid
flowchart TD
    start([Requirement r of job]) --> w["weight = 1.0 explicit / 0.6 context_inferred / 0.3 cooccurring<br/>job_weighted[category] += weight"]
    w --> kw{"r.normalized_skill_id is set<br/>AND in resume_skill_ids?"}
    kw -- yes --> keyword["covered, match_type = keyword<br/>not listed in gap list"]
    kw -- no --> hasp{"resume has any phrases?"}
    hasp -- no --> missing["not covered, status = missing"]
    hasp -- yes --> emb["cosine = max over phrases of<br/>embed(r.raw_text) · embed(phrase)"]
    emb --> th{"cosine >= 0.50?"}
    th -- yes --> weak["covered, status = weak_match<br/>(counts fully toward the score)"]
    th -- no --> missing
    keyword --> add["resume_weighted[category] += weight"]
    weak --> add
    add --> gap["weak and missing rows go to the gap list,<br/>sorted by req type, then requirement confidence (high first)"]
    missing --> gap
    gap --> score(["overall = Σ resume_weighted / Σ job_weighted"])
```
<sub>Source: [diagrams/match-decision.mmd](diagrams/match-decision.mmd)</sub>

What to know:
- **Local only:** no API cost.
- **Triggered from:** the Single Job Match page (automatically when no stored match
  exists, or on "Compute / Recompute") and the Portfolio page (batch for missing
  matches, or recompute all).
- **Saved:** results go into `matches` and are read back on later visits.

## Flow 6: Tab watcher

```mermaid
sequenceDiagram
    autonumber
    participant W as scripts/watch_tabs.py
    participant FF as ingestion/firefox_tabs.py
    participant FX as Firefox recovery.jsonlz4
    participant A as ATS adapter
    participant API as ATS public API
    participant PS as powershell.exe (toast)
    participant FS as data/tab_watch_*

    W->>W: Resume(): newest parsed resume -> skills, total years
    loop every 5 s
        W->>FF: find_session_file() (newest across profiles)
        alt file changed OR 600 s since last pass
            W->>FF: read_open_tabs(path)
            FF->>FX: read bytes, check magic, LZ4-decompress, parse JSON
            FF-->>W: (url, title) of each tab's current page
            W->>FF: classify(url, title)
            Note over W,FF: Greenhouse / Lever / Ashby -> fetchable<br/>LinkedIn / Indeed / Workday -> title only
            loop each unseen job tab
                alt fetchable ATS tab
                    W->>A: fetch_postings(board) (10 min cache per board)
                    A->>API: GET board
                    W->>W: skills overlap, years asked, title rules
                else title-only tab
                    W->>W: title regex only
                end
            end
            W->>PS: up to 3 toasts (untrusted text passed as env vars)
            W->>FS: append matches log, save seen keys
        end
    end
```
<sub>Source: [diagrams/tab-watcher-sequence.mmd](diagrams/tab-watcher-sequence.mmd)</sub>

See [10-tab-watcher.md](10-tab-watcher.md) for the fit rules.
