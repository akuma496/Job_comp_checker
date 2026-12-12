# 20 · Second adversarial review (2026-12-11)

A fresh pass over all the code at `697978b`, after the fixes in [17](17-fixes-2026-12-11.md)
and the dashboard work in [19](19-ui-accessibility-and-corpus-2026-12-11.md). Every finding
below was reproduced before it was fixed. Parser and eligibility changes were compared, old
against new, on every stored posting (123) and requirement (2,215 distinct), so their side
effects are known. This file wins where it differs from docs 01–19.

No API credit was spent, and the live database was only read. The dashboard was checked in
the browser on a copy of it.

## Fixed

| ID | Severity | Finding | Fix | Where |
|---|---|---|---|---|
| S-01 | High | **Common sponsorship refusals were missed**: "not offered for this role", "without requiring sponsorship", "not eligible for visa sponsorship", "unable to provide H-1B sponsorship". Nine stored postings refuse or hedge; none was flagged. | Text is read sentence by sentence, with refusal wording before or after "sponsor". Three are now dealbreakers and six that say "may not be able to" are "Check". | `matching/eligibility.py` |
| S-02 | High | **"Not required" was read as required**: "U.S. citizenship is not required" and "No security clearance required" were dealbreakers, hidden by default. | A negation cancels the rule in its own sentence only. Equal-opportunity text and "is a plus" don't count. | `matching/eligibility.py` |
| S-03 | High | Foreign locations passed as U.S. ones: "Berlin, DE" matched Delaware and "Bengaluru, IN" Indiana; Italy, South Korea, the UAE, Morocco and others weren't known. Eight stored jobs affected. | State codes are case-sensitive and checked against the country they can stand for; 20 countries added. | `matching/eligibility.py` |
| S-04 | Medium | Entering "US" as your country allowed Australia and Austria (substring match). Being able to work in Germany didn't cover "Europe". | Whole-name comparison with aliases; regions list their countries. | `matching/eligibility.py` |
| S-05 | Medium | Ordinary phrases were scored as degree requirements, and covered by any degree: "high degree of autonomy", "200 ms latency", "MS SQL Server", "Scrum Master". | Abbreviations need capitals and context; "degree of ..." is excluded. | `matching/degrees.py` |
| S-06 | Medium | One board with unexpected JSON (a missing id, a null field) stopped the whole ingestion run. | Such a board is listed in `errors` and skipped. | `ingestion/pipeline.py`, adapters |
| S-07 | Medium | On a SmartRecruiters board over 2,000 postings, stored jobs past the limit were marked removed. | A partly read board never removes anything (`AtsIngestor.complete`). | `ingestion/smartrecruiters.py` |
| S-08 | Medium | Adding a resume with a name and label already in use overwrote the first version's file. If the new file was unreadable, the old one was deleted. | File names are never reused; a duplicate label is refused. | `dashboard/views/resumes.py` |
| S-09 | Medium | Marking a job "applied" replaced its card with another job's, under the cursor. Doc 19 said this couldn't happen. | The card stays, with a note and a "Next job" button. | `dashboard/views/apply_queue.py` |
| S-10 | Medium | The tab watcher sent "Job fit" notifications for dealbreaker jobs. Its commit message claimed an eligibility check it didn't have. | It uses the same eligibility check as the dashboard. | `scripts/watch_tabs.py` |
| S-11 | Medium | Text between "<" and ">" was deleted as a tag: "latency <100ms and throughput >1k" became "latency 1k". | Only real tags are stripped. No stored posting changes. | `ingestion/base.py` |
| S-12 | Low | A resume end date like "May 2024" failed to parse and became "present", adding years of experience. | Month names and MM/YYYY are read. | `resume/parser.py` |
| S-13 | Low | "You do need Python" was dropped as a negated requirement; curly apostrophes ("don’t") weren't recognised. | Both fixed. | `requirements_extraction/models.py` |
| S-14 | Low | "React quickly", "the confluence of", "job security" and "security clearance" counted as the skills React, Confluence and Security. | Context rules for those words. | `resume/taxonomy.py` |
| S-15 | Low | Ashby boards with a space in their name (`/Acme%20Labs/`) were cut to "Acme", a different board. | The full encoded name is kept. | `ingestion/discovery.py`, `firefox_tabs.py` |
| S-16 | Low | Posting links weren't checked, so a `javascript:` or `file:` link could become a button; some scraped text still rendered as Markdown. | Only http(s) links become buttons; messages, metrics and button labels are escaped. | `dashboard/ui.py`, views |
| S-17 | Low | Three CLI scripts failed on a new or not yet migrated database. | They call `init_db()` first. | `scripts/` |
| S-18 | Low | `accepts_experience` was computed and never used. | Shown in the gap's explanation. It isn't scored: what counts as equivalent is the employer's call. | `matching/degrees.py` |

Also closed: **K-13**. `claude-sonnet-5` is a valid model ID. Don't just change it to a 5.5
model: those reject the forced tool call (`tool_choice: tool`) that extraction relies on.

Tests: `tests/test_review_regressions.py` covers these, with guard cases against
overcorrecting. Not covered by an automated test: S-09 (checked in the browser), the
duplicate-label message in S-08, S-17 and the Markdown escaping in S-16.

## Still open

| Item | Note |
|---|---|
| Eligibility is pattern matching | It reads common English wordings. Treat "OK" as "nothing found" and read the posting before applying. |
| Profile has no "permanent resident" fact | A posting open to citizens and permanent residents shows "Check" if you aren't a citizen and don't need sponsorship. |
| Thresholds are untuned | There is still no labelled set of resume-to-job pairs, so the score is useful for ranking, not as a measure of fit (K-11). |
| Years of experience | "5+ yrs", "five years" and "Experience: 3 years" aren't recognised. |
| Greenhouse EU boards | `job-boards.eu.greenhouse.io` isn't searched or recognised in tabs. |
| Boards answering with an error status | Logged as "returned no postings", not listed in `errors`: the adapters can't tell them from empty boards. |
| K-17, K-24, K-30, R-04, `get_or_create` race, unused O*NET file | Unchanged, see [17](17-fixes-2026-12-11.md). |
| Owner's old email address in git history | Still there (K-10). Removing it means rewriting published history. |

## What the live database needs

1. Sidebar → **Edit eligibility**. No facts are stored yet, so nothing counts as a
   dealbreaker.
2. Pipeline Controls → **Rebuild skill links**, then score from the Apply queue or Gap
   insights (both free). Stored scores predate the fixes in 17 and here.
3. The 11 jobs that aren't archived have no extracted requirements, so the Apply queue is
   empty until they are extracted (11 Claude calls, paid).
