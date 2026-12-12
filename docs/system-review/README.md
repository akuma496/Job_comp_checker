# Job Comp Checker: System Review Pack

This folder describes the whole Job Comp Checker system for an outside reviewer
(human or LLM). It covers what the system does, how each part works, the exact
formulas and constants, the data model, external calls, and the problems already
known. The code is the source of truth: every claim here cites a file so it can be
checked.

## Snapshot

| Item | Value |
|---|---|
| Commit described | `cb26259` on `main` (2026-12-11) |
| Code size | ~3,900 lines across ~50 tracked files (Python, SQL schema, README) |
| Runtime | Python 3.14.6 on Windows 11, SQLite 3.50.4 |
| Key libraries (installed) | streamlit 1.58.0, anthropic 0.116.0, sentence-transformers 5.6.0, rapidfuzz 3.14.5, pandas 3.0.3, plotly 6.8.0 |
| Automated tests | None at the snapshot; a pytest suite since ([17](17-fixes-2026-12-11.md)) |
| Live database at snapshot | 35 companies, 123 jobs, 4,134 requirements, 1,601 skills, 2 resume versions, 225 matches |

Docs 01–14 describe that snapshot and carry a note saying so. For the code as it is now,
read the logs 17, 19 and 20 alongside them.

Personal data (`data/`) and the public job descriptions (`job_bank/`) are kept apart since
2026-12-11: see "Two sets of data" in the [main README](../../README.md).

## Reading order

| # | File | What it covers |
|---|---|---|
| 01 | [01-overview.md](01-overview.md) | Purpose, scope, non-goals, tech stack, repository map |
| 02 | [02-architecture.md](02-architecture.md) | Components, module dependencies, processes, external services |
| 03 | [03-data-flows.md](03-data-flows.md) | Step-by-step sequences for every workflow |
| 04 | [04-data-model.md](04-data-model.md) | Every table, column, constraint, and the migration |
| 05 | [05-ingestion.md](05-ingestion.md) | Board discovery (search), the five ATS adapters, job upsert and removal |
| 06 | [06-requirement-extraction.md](06-requirement-extraction.md) | Claude extraction, output repair, co-occurrence statistics |
| 07 | [07-resume-taxonomy-credibility.md](07-resume-taxonomy-credibility.md) | Resume parsing, skills taxonomy, credibility checks |
| 08 | [08-matching-and-scoring.md](08-matching-and-scoring.md) | The match score, gap list, embeddings and cache |
| 09 | [09-dashboard-and-cli.md](09-dashboard-and-cli.md) | Every dashboard page and command, and what each costs |
| 10 | [10-tab-watcher.md](10-tab-watcher.md) | Firefox tab watcher and desktop notifications |
| 11 | [11-config-security-privacy.md](11-config-security-privacy.md) | Settings, secrets, every outbound call, threat model |
| 12 | [12-constants-and-tunables.md](12-constants-and-tunables.md) | Every threshold and magic number, with location |
| 13 | [13-known-issues.md](13-known-issues.md) | Problems found while writing this pack, ranked |
| 14 | [14-review-checklist.md](14-review-checklist.md) | What the reviewer should verify, and how |
| 15 | [15-history-and-decisions.md](15-history-and-decisions.md) | Timeline, the user's original requirements, design decisions and their reasons, plan vs. reality |
| 16 | [16-roadmap-jobhub.md](16-roadmap-jobhub.md) | The planned (unbuilt) MCP "jobhub" server and its agreed guardrails |
| 17 | [17-fixes-2026-12-11.md](17-fixes-2026-12-11.md) | **Read first if reviewing current code:** status of every finding after the external reviews, and the new behavior. Overrides 04–13 where they differ. |
| 18 | *Not published* | The first adversarial review (Antigravity). It quotes the owner's resume and database, so it stays private. Its findings and their status are in 17. |
| 19 | [19-ui-accessibility-and-corpus-2026-12-11.md](19-ui-accessibility-and-corpus-2026-12-11.md) | Dashboard WCAG 2.2 AA pass, job archiving and the Keyword Scanner. Overrides 09 where they differ. |
| 20 | [20-second-adversarial-review-2026-12-11.md](20-second-adversarial-review-2026-12-11.md) | **Newest.** Second adversarial review: eligibility, degree parsing, ingestion and dashboard bugs found and fixed, and what is still open. |
| — | [diagrams/](diagrams/) | Every diagram as a standalone Mermaid `.mmd` file |

Docs 13, 15 and 16 also draw on the project's earlier Claude Code sessions: the
original design and build (July 2026, including a full security and correctness
review), the Firefox tab-watcher session, and the jobhub MCP design review
(December 2026).

## How to use this pack as a reviewer

1. Read 01–03 for the overall shape.
2. Read the subsystem docs (04–10) side by side with the source files they cite.
   Read 15 to see why things were built the way they were.
3. Check each item in [13-known-issues.md](13-known-issues.md): confirm it, reject it,
   or adjust its severity, and add anything it misses.
4. Work through [14-review-checklist.md](14-review-checklist.md).

Where this pack and the code disagree, the code wins. Report the disagreement as a
documentation bug.

## Diagrams

The diagrams are Mermaid. They render on GitHub, in VS Code with a Mermaid extension,
and at <https://mermaid.live>. Each one appears inline in the doc that discusses it,
and also as a standalone file in [diagrams/](diagrams/):

| File | Shows |
|---|---|
| `diagrams/system-context.mmd` | The system and the external services it talks to |
| `diagrams/components.mmd` | Internal packages and how they depend on each other |
| `diagrams/ingestion-sequence.mmd` | One ingestion run, from search to database |
| `diagrams/extraction-sequence.mmd` | Requirement extraction for one job and for a batch |
| `diagrams/resume-sequence.mmd` | Resume upload and structuring |
| `diagrams/matching-sequence.mmd` | Scoring one resume against one or many jobs |
| `diagrams/tab-watcher-sequence.mmd` | The Firefox tab watcher loop |
| `diagrams/er-diagram.mmd` | Database tables and relationships |
| `diagrams/job-lifecycle.mmd` | Job status changes |
| `diagrams/match-decision.mmd` | How each requirement is judged covered or not |
| `diagrams/jobhub-architecture.mmd` | The planned MCP server (not built) |
