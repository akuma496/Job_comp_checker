# 02 · Architecture

> **Snapshot of commit `cb26259`.** Much of this has changed since: see the fix logs
> [17](17-fixes-2026-12-11.md), [19](19-ui-accessibility-and-corpus-2026-12-11.md) and
> [20](20-second-adversarial-review-2026-12-11.md), which win where they differ.

## System context

Everything runs on the user's PC. The outside services are Serper.dev (web search),
the Anthropic API (LLM), the five ATS public job APIs, O*NET (a one-time reference
download) and Hugging Face (a one-time embedding-model download).

```mermaid
flowchart LR
    user([User])
    subgraph local["User's Windows PC"]
        dash["Streamlit dashboard<br/>dashboard/app.py :8501"]
        cli["CLI scripts<br/>scripts/*.py"]
        watcher["Tab watcher<br/>scripts/watch_tabs.py"]
        db[("SQLite<br/>data/job_comp_checker.db")]
        files[/"data/resumes/*<br/>data/reference/*"/]
        model["all-MiniLM-L6-v2<br/>(local embeddings)"]
        firefox[/"Firefox session file<br/>recovery.jsonlz4"/]
        toast["Windows toast<br/>notifications"]
    end
    serper["Serper.dev<br/>Google Search API"]
    claude["Anthropic API<br/>(Claude)"]
    ats["ATS public job APIs<br/>Greenhouse, Lever, Ashby,<br/>Workable, SmartRecruiters"]
    onet["O*NET Center<br/>(reference zip)"]
    hf["Hugging Face Hub<br/>(model download, first run)"]

    user --> dash
    user --> cli
    user --> firefox
    dash --> db
    cli --> db
    watcher --> db
    dash --> files
    watcher --> firefox
    watcher --> toast
    dash --> model
    model -.first run.-> hf
    dash -- "board discovery" --> serper
    cli -- "board discovery" --> serper
    dash -- "extraction, resume structuring" --> claude
    cli -- "extraction" --> claude
    dash -- "fetch postings" --> ats
    cli -- "fetch postings" --> ats
    watcher -- "fetch postings" --> ats
    cli -- "fetch_reference_data.py" --> onet
```
<sub>Source: [diagrams/system-context.mmd](diagrams/system-context.mmd)</sub>

## Internal components

The code is a layered set of plain Python packages with no service boundaries:

- **Entry points:** `dashboard/` (Streamlit) and `scripts/` (CLI).
- **Domain packages:** `ingestion/`, `requirements_extraction/`, `resume/` and
  `matching/` hold the logic.
- **Persistence:** `db/` holds the schema and connection helpers. Every package talks
  to SQLite directly through `get_conn()`. There is no repository or ORM layer.

```mermaid
flowchart TB
    subgraph ui["Entry points"]
        app["dashboard/app.py"]
        views["dashboard/views/*"]
        scripts["scripts/*"]
        watch["scripts/watch_tabs.py"]
    end
    subgraph ing["ingestion/"]
        pipe["pipeline.py<br/>run_pipeline"]
        disc["discovery.py<br/>SearchSpec, build_query,<br/>SerperSearchProvider"]
        reg["registry.py<br/>ATS_REGISTRY"]
        adapters["greenhouse / lever / ashby /<br/>workable / smartrecruiters"]
        base["base.py<br/>RawPosting, AtsIngestor"]
        http["http.py<br/>polite_get"]
        manual["manual.py"]
        ff["firefox_tabs.py"]
    end
    subgraph rx["requirements_extraction/"]
        rxpipe["pipeline.py<br/>process_job"]
        comb["combined.py<br/>extract_requirements"]
        cc["claude_client.py<br/>call_claude_tool"]
        cooc["cooccurrence.py"]
        models["models.py<br/>coerce_items"]
    end
    subgraph res["resume/"]
        parser["parser.py"]
        tax["taxonomy.py"]
        cred["credibility.py"]
    end
    subgraph m["matching/"]
        eng["engine.py<br/>compute_match(_batch)"]
        emb["embeddings.py"]
    end
    subgraph dbp["db/"]
        conn["connection.py<br/>init_db, get_conn, get_or_create"]
        schema["schema.sql"]
        q["queries.py"]
    end
    cfg["config.py<br/>settings"]

    app --> views
    views --> pipe
    views --> rxpipe
    views --> eng
    views --> parser
    views --> tax
    scripts --> pipe
    scripts --> rxpipe
    scripts --> tax
    scripts --> manual
    watch --> ff
    watch --> reg
    watch --> tax
    watch --> cred
    pipe --> disc
    pipe --> reg
    reg --> adapters
    adapters --> base
    adapters --> http
    rxpipe --> comb
    rxpipe --> cooc
    comb --> cc
    comb --> models
    parser --> cc
    parser --> models
    eng --> emb
    eng --> tax
    eng --> cred
    eng --> parser
    cred --> parser
    disc --> conn
    pipe --> conn
    rxpipe --> conn
    cooc --> conn
    tax --> conn
    eng --> conn
    emb --> conn
    conn --> schema
    conn --> cfg
    cc --> cfg
    emb --> cfg
    disc --> cfg
```
<sub>Source: [diagrams/components.mmd](diagrams/components.mmd)</sub>

### Package responsibilities

| Package | Responsibility | Talks to |
|---|---|---|
| `ingestion` | Find company boards, fetch postings, normalize them to `RawPosting`, upsert jobs, mark vanished jobs removed | Serper, ATS APIs, SQLite |
| `requirements_extraction` | Turn a posting into typed requirement rows; maintain co-occurrence statistics | Anthropic API, SQLite |
| `resume` | Resume file → text → structured data; skills taxonomy; credibility rules | Anthropic API, SQLite, seed CSV |
| `matching` | Score resume versions against jobs; embeddings with a cache | local model, SQLite |
| `dashboard` | UI, triggers every pipeline | all of the above |
| `db` | Schema, connections, generic `get_or_create`, migration | SQLite |

### Main abstractions

| Abstraction | File | Contract |
|---|---|---|
| `AtsIngestor` | `ingestion/base.py` | `fetch_postings(board_token, wanted=None) -> list[RawPosting]`. Returns `[]` on any non-200 response. `wanted(title)` is an optional hint that lets adapters which need one request per posting skip unwanted ones. |
| `RawPosting` | `ingestion/base.py` | `external_id, title, raw_text, posting_url, location, remote_flag, department, seniority_raw` |
| `SearchProvider` | `ingestion/discovery.py` | `search(query, page=1) -> list[SearchResult]`. Only implementation: `SerperSearchProvider`. Can be swapped for tests. |
| `SearchSpec` | `ingestion/discovery.py` | `titles` (OR'd), `keywords` (AND'd), `location`, `pages` (clamped to 1–5) |
| `RequirementDraft` | `requirements_extraction/models.py` | `raw_text, category, confidence, source_detail` |
| `call_claude_tool` | `requirements_extraction/claude_client.py` | Forces one named tool call and returns its `input` dict. Used by both LLM features. |
| `ParsedResume` | `resume/parser.py` | `experience[ExperienceEntry], education[EducationEntry], skills_claimed[str]` |
| `ATS_REGISTRY` | `ingestion/registry.py` | `ats_type -> AtsIngestor class`. Adding an ATS means an adapter, a registry entry, an `ATS_SITES` entry, and the schema CHECK list. |

## Processes and concurrency

| Process | Started by | Lifetime | Writes to DB |
|---|---|---|---|
| Streamlit server (`dashboard/app.py`) | `streamlit run` / `.claude/launch.json` | Long-running. The whole script re-runs on every UI interaction. | Yes |
| CLI scripts | User | One-shot | Yes |
| Tab watcher (`scripts/watch_tabs.py`) | User | Long-running, polls every 5 s | Only via `init_db()`. Its state goes to JSON and log files. |

- Every helper opens a new SQLite connection through `get_conn()` (commit on success,
  rollback on error). The journal mode is the default (not WAL), there is no busy
  timeout beyond Python's default 5 s, and nothing pools connections.
- Everything is synchronous and single-threaded. Long tasks (ingestion, bulk
  extraction, batch matching) block the Streamlit script while they run.
- `init_db()` runs at the top of `dashboard/app.py`, so it runs on every Streamlit
  rerun. It runs the idempotent schema script and the `companies` migration check.

## Cross-cutting design decisions

| Decision | Rationale given in code | Where |
|---|---|---|
| Forced tool use for every LLM call | Reliable JSON instead of parsing free text | `claude_client.py` |
| Repair malformed tool output (`coerce_items`) | Seen in practice: arrays as strings, dicts keyed by index, extra nesting | `models.py` |
| One combined Claude call per job (explicit + inferred) | Sends the posting once instead of twice | `combined.py` |
| Co-occurrence uses explicit requirements only | Avoids feedback loops from earlier inferences | `cooccurrence.py` |
| Batch extraction rebuilds the matrix once at the end | The rebuild costs O(n²) per job | `requirements_extraction/pipeline.py` |
| Resume-side work done once per batch | Same embeddings and credibility for every job | `matching/engine.py` (`_ResumeContext`) |
| Embedding cache keyed by SHA-256 of text | Re-matching doesn't re-embed | `matching/embeddings.py` |
| Taxonomy candidates only from the curated seed CSV | Naive auto-created skills would "self-match" | `resume/taxonomy.py` (`_load_candidates`) |
| Remove jobs only after a non-empty fetch | A failed fetch also returns `[]` | `ingestion/pipeline.py` |
| SmartRecruiters treats a failed list page as a failed fetch | A partial list would wrongly remove jobs | `ingestion/smartrecruiters.py` |
| Polite HTTP: 1 s per host, User-Agent with contact | Courtesy to public APIs | `ingestion/http.py` |
