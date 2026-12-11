# 16 · Roadmap: "jobhub" MCP server (designed, not built)

Designed on 2026-12-07 together with a Gemini review. **None of it is implemented.**
It's included because it changes the scope (this repo becomes the hub for the whole
job search, including application tracking) and because several of its prerequisites
are open issues today. Reviewers should judge whether the current code is a sound
base for it.

## Goal
One local system of record for the job search that two AI agents (Claude
Desktop/Code and Gemini CLI, later the web apps) can read and write through MCP.
Hard constraint: **free**. The server makes no LLM calls itself; the agents do the
thinking.

```mermaid
flowchart LR
    U([User<br/>orchestrator]) --> C[Claude Desktop / Code]
    U --> G[Gemini CLI]
    C -- stdio --> S1["jobhub server process #1"]
    G -- stdio --> S2["jobhub server process #2"]
    S1 --> Q["db/queries.py<br/>(shared data layer)"]
    S2 --> Q
    ST[Streamlit dashboard] --> Q
    Q --> DB[("SQLite (WAL)")]
    N["With stdio each app starts its own server process,<br/>so conflict checks must live in the database, not in memory."]
    S1 -.- N
    S2 -.- N
```
<sub>Source: [diagrams/jobhub-architecture.mmd](diagrams/jobhub-architecture.mmd)</sub>

## Phases
1. **Phase 1 (local, stdio):** Python MCP SDK (FastMCP) package in this repo, reusing
   `db/`, `resume/` and `matching/`. About 10 tools: `search_jobs`, `add_job`,
   `match_resume_to_job`, `get_resume`, `update_resume_section`, `add_application`,
   `update_status`, `list_applications`, `recent_activity`, `add_note`. Every write
   logs to `activity_log` automatically.
2. **Phase 2 (only if remote access is needed):** Streamable HTTP, OAuth, Cloudflare
   Tunnel. A $5/month host was evaluated: only the lightweight server fits that
   budget. Embeddings need about 0.5–1 GB of RAM, so matching stays on the laptop.

## Proposed schema additions
- `resume_versions`: `version_no`, `parent_version_id`, `author`
  (user/claude/gemini), `content_md`, with `UNIQUE (resume_id, version_no)`.
  Versions are **write-once**: every edit inserts a new row, so old matches keep
  pointing at the version they scored.
- `applications(job_id UNIQUE, resume_version_id, status, source, applied_at, …)`
- `notes(target_type, target_id, reply_to, author, body, status)`
- `activity_log(at, author, client_raw, tool, target_type, target_id, summary)`
- Later: `profile_facts` (agreed work-authorization answer, years, verified claims),
  `contacts`, `interviews`, `tasks`, sponsorship flags.

## Guardrails agreed in the review
1. Load `.env` from the repo folder and print which database is in use (**K-09, open**).
2. Numbered migrations tracked with `PRAGMA user_version`, run under `BEGIN IMMEDIATE`.
   Tools refuse to run if the database is newer than their code. (No migration system
   exists today; see 04.)
3. One `create_resume_version()` for every resume write, uploads included:
   `BEGIN IMMEDIATE`, confirm the base is the latest version, insert, and log.
4. Free validation: check the Markdown sections and the agent-supplied `parsed_json`.
   Set `raw_text = content_md` so matching works without a paid structuring call.
5. The user's approved version is the baseline; a `diff_against_baseline` tool
   catches drift or inflation.
6. No delete tools. Posting text is returned in a field marked untrusted (prompt
   injection). Job-application tools from other connectors must always ask first.
7. Pin a recent MCP SDK version and never reassign `sys.stdout` (stdio framing).
8. WAL mode and a backup job (**K-16, open**).

## Open questions for the reviewer
- Is `db/queries.py` the right place for one shared data layer, given that most SQL
  is currently spread across views and modules?
- Can the current matching engine score agent-written versions that have only
  `content_md`? (Today it needs `parsed_json` or `raw_text`.)
- Should application tracking reverse the "diagnosis only" non-goal in the README?
