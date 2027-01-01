# 15 · History and design decisions

Assembled from the project's Claude Code session transcripts (July–December 2026)
and git history. It records **why** things are the way they are, so a reviewer
doesn't re-litigate settled choices without cause, and can spot where the reasons no
longer hold.

## Timeline

| Date | Event | Source |
|---|---|---|
| 2026-07-06 | Design interview (no code), then the approved 4-milestone plan | design session |
| 2026-07-06 | M1 ingestion built and verified on live boards (GitLab Greenhouse 143 postings, Lever demo 388, Ashby 64). First full run: 30 companies, 1,457 postings scanned, 112 "AI Engineer" jobs stored. | design session |
| 2026-07-06 | M2 extraction built. Two real bugs hit mid-batch: malformed Claude output crashed the batch, and a requirements list returned as a JSON **string** was iterated character by character. Led to `coerce_items`. Matrix reached 16,917 pairs. | design session |
| 2026-07-06 | GUI pulled forward at the user's request: Jobs Browser and Resumes pages | design session |
| 2026-07-09 | M3: taxonomy (fixed a self-matching bug), matching engine (fixed multi-skill phrases matching only their longest term), credibility checks, structured parsing | design session |
| 2026-07-09 | M4: Single Job Match (radar and gaps) and Portfolio (heatmap and gap bars) | design session |
| 2026-07-09 | Cost cut: explicit and inferred extraction merged into one Claude call (input tokens −46%); retries 3→2 | design session |
| 2026-07-09 | Embedding threshold 0.55→0.50 and a "Leadership" seed skill, after the "Led a team" vs "guide and inspire" investigation | design session |
| 2026-07-09 | Full review (security, correctness with 7 finder agents, spec check), then a 14-task fix pass | design session |
| 2026-12-05 | Firefox tab watcher built (`firefox_tabs.py`, `watch_tabs.py`) | tab-watcher session |
| 2026-12-07 | "jobhub" MCP server designed and adversarially reviewed (Claude and Gemini). Not built. See [16](16-roadmap-jobhub.md). | jobhub session |
| 2026-12-11 | Discovery extended (boolean queries, paging, Workable, SmartRecruiters, Greenhouse host fix, whole-word titles, location filter), `companies` migration, tab watcher committed. Commits `6ddbc25`, `cb26259`. | this session |

## Requirements the user set (design interview, 2026-07-06)
- Pull jobs from ATS boards **and** accept pasted postings. Both go through the same
  pipeline.
- Measure match **and gap** between the resume and each job.
- Consider that **another person's resume could lie**, so a negative or skeptical
  view (credibility) is in scope and should be general enough to apply to any resume.
- The gap must be **visualized**.
- Single user for now.
- It must be a **GUI** application.
- The user commits manually at each milestone (later relaxed).
- Budget-conscious: API cost shaped several decisions.

## Key decisions and their reasons

| Decision | Reason given | Still holds? |
|---|---|---|
| ATS public JSON APIs, not scraping LinkedIn or Indeed | Structured data, no anti-bot fight, legally cleaner | Yes |
| Serper.dev for discovery | 2,500 free queries, simplest signup | Now the fallback. Tavily is used when its key is set (2026-12-25): one search per title per ATS, and it found more boards in a side-by-side test. |
| Three separate requirement types with separate weights | Explicit vs inferred is the product's core idea. It shapes the schema and the visuals. | Yes. Co-occurring quality is weak (K-04). |
| Claude (Sonnet) with forced tool use | Quality matters more than cost at low volume; reliable JSON | Yes |
| One combined extraction call instead of two | Cost. Accepted risk: categories blending, guarded by the prompt. | Should be checked with an eval (K-11) |
| Co-occurrence from the user's own corpus, explicit rows only | No external skills API; avoids feedback loops | Corpus too small for P(·) without minimum support |
| Local `all-MiniLM-L6-v2` | Free, CPU, about 80 MB | Weak at "accomplishment vs capability" paraphrases (measured 0.18–0.50) |
| Curated seed taxonomy (~137 skills) plus naive bootstrap | Synonym normalization; plan said 200–400 entries | Smaller than planned; the seed isn't in git (K-03) |
| O*NET Job Zones for seniority plausibility | Real occupational data instead of a magic number | Partly. Only Zone 4 is used. The planned Skills/Knowledge plausibility sub-score wasn't built. |
| Streamlit over Dash | Less boilerplate for a single-user picker UI | Yes. Long jobs block the UI (K-30). |
| Multi-user-ready columns (`user_id DEFAULT 1`) | Future multi-user is a data migration, not a rewrite | Unused |
| No application tracking, diagnosis only | Explicit scope choice in July | **Being reversed:** the jobhub plan adds `applications`, `notes` and `activity_log` |
| `CREATE TABLE IF NOT EXISTS` instead of the planned `db/migrations/` | Simplicity | Not enough: needed a hand-written migration on 2026-12-11; jobhub needs real migrations |
| No `tests/` | Never built; verification was manual and live | Biggest gap (K-11) |
| Tab watcher: local, no LLM, no cookies | Free; Firefox has no Claude extension; privacy | Yes |

## Plan vs. reality (spec check)

Built as planned: the schema; pluggable ATS adapters and registry; `SearchProvider`
protocol; the three requirement types; tool-use extraction; co-occurrence from
explicit rows only; keyword-then-embedding matching; the gap list ordering; the radar,
heatmap and gap bar charts; the credibility internal-consistency checks.

Changed or missing:
- `db/migrations/` and `tests/` were never built.
- `scripts/add_resume.py` and `scripts/match.py` were replaced by GUI pages.
- `explicit.py` and `inferred.py` were merged into `combined.py`.
- `st.cache_resource` DB connection and `st.cache_data` match caching were not used;
  matches are cached in the `matches` table instead.
- The O*NET Skills/Knowledge plausibility sub-score wasn't built; credibility is one
  score built from flag penalties.
- The radar uses the "weighted blend" option (single polygon, weights 1.0/0.6/0.3)
  without the per-axis req-type mini-bar the plan suggested.
- The gap bar chart is a single color, not colored by the main requirement type.
- Added beyond the plan: Pipeline Controls page, Best Matches table with jump-to
  navigation, job search box, taxonomy button, tab watcher, Workable and
  SmartRecruiters, boolean multi-title search.
