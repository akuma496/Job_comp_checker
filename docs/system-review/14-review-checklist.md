# 14 · Reviewer checklist

> **Snapshot of commit `cb26259`.** Much of this has changed since: see the fix logs
> [17](17-fixes-2026-12-11.md), [19](19-ui-accessibility-and-corpus-2026-12-11.md) and
> [20](20-second-adversarial-review-2026-12-11.md), which win where they differ.

Work through these and report each as **confirmed / refuted / partly**, with evidence
(file:line, a query result, or a command's output). Then add anything this pack
missed.

## A. Check the known issues
For each item in [13-known-issues.md](13-known-issues.md):
- Confirm or refute it from the cited code.
- Re-rate the severity if you disagree, and say why.
- Propose the smallest fix and any test that would catch a regression.

Priority: K-01, K-02, K-03, K-04, K-05, then K-06 to K-16.

## B. Correctness questions
1. **Ingestion removal (K-01):** trace `run_pipeline` with two runs and different
   titles over the same company. Which jobs end up `removed`?
2. **Discovery:** does `build_query` produce valid Google syntax for every ATS? Do the
   regexes in `ATS_SITES` pull the right token from real result URLs, including
   Greenhouse embed URLs, Workable `/j/` links, and SmartRecruiters
   `careers.` vs `jobs.` hosts?
3. **Adapters:** does each one map fields correctly, and does it handle missing
   fields, pagination (only SmartRecruiters paginates), and non-200 responses without
   wrongly removing jobs?
4. **Extraction:** can malformed tool output still reach the database
   (`coerce_items` gaps)? What happens when the category is outside the enum (K-27)?
5. **Co-occurrence math:** is `P(partner | s) = count(s, partner) / total(s)`
   computed over the same population in the numerator and the denominator? (The
   numerator counts pairs among *explicit* skills. `total` counts jobs with *explicit*
   `s`. The trigger set includes skills from *any* requirement type on this job.)
6. **Scoring:** does `overall_score` equal the formula in 08 §8.2? Are weak matches
   meant to count fully?
7. **Credibility:** check the month arithmetic, the interval-merging total, and the
   prior-experience double count (K-15). Try edge cases: entries with no start date,
   end before start, future dates.
8. **Migration:** is `_migrate_companies_ats_check` safe if interrupted? Is it a no-op
   on a fresh DB? Does `executescript`'s implicit COMMIT interact correctly with the
   explicit `BEGIN … COMMIT`?
9. **LZ4 decoder:** compare `_lz4_block_decompress` with the LZ4 block spec,
   including the last-literals rule and overlapping copies.

## C. Security and privacy
1. Confirm no secret is tracked: `git ls-files -z | xargs -0 grep -nE "sk-ant|X-API-KEY\s*[:=]\s*\w"`.
2. Every `unsafe_allow_html=True` call: is every interpolated value escaped?
3. Every place untrusted text is rendered as Markdown (K-18).
4. Network exposure of Streamlit (K-05).
5. Personal data in tracked files (K-10).
6. Prompt-injection surface: posting text in the extraction prompt. Can it cause
   anything beyond bad requirement rows?
7. Tab watcher: confirm nothing except URL and title leaves `read_open_tabs`, and that
   PowerShell receives untrusted text only through environment variables.

## D. Design questions
1. Is a 3-type requirement model with fixed weights the right abstraction, or should
   co-occurring rows be shown but left out of the score?
2. Embedding fallback: would a stronger local model or a cross-encoder re-ranker
   change results enough to matter? (A measured case is in 08 §8.4.)
3. Should requirement confidence affect the score?
4. Is SQLite with per-call connections enough for the planned multi-process jobhub
   use ([16](16-roadmap-jobhub.md))?
5. What is the smallest test suite and evaluation set that would make threshold
   tuning evidence-based (K-11)?

## E. How to run things (Windows, PowerShell, from the repo root)

Set up:
```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e .
```

Run the dashboard **on localhost only**:
```powershell
python -m streamlit run dashboard/app.py --server.address 127.0.0.1
```

Read-only database inspection:
```powershell
python -c "import sqlite3; c=sqlite3.connect('data/job_comp_checker.db'); print(c.execute('select req_type, count(*) from requirements group by 1').fetchall())"
```

Commands that cost money (ask the owner first):
- `scripts/run_ingestion.py`: Serper searches.
- `scripts/run_extraction.py`: Claude calls.
- "Parse structure" and "Re-extract" in the dashboard: Claude calls.

Free commands: `list_jobs.py`, `show_requirements.py`, `load_taxonomy.py`,
`watch_tabs.py --dry-run --once`.

To test the pipeline without spending credits, pass a fake `SearchProvider` (see
`ingestion/discovery.py`) and point `DB_PATH` at a copy of the database. This is how
the 2026-12-11 changes were tested.

## F. Output format requested from the reviewer
1. A table: `ID | verdict | severity | evidence | fix`.
2. New findings in the same format, numbered R-01, R-02, ….
3. The top 5 changes you'd make first, in order, with an effort estimate each.
