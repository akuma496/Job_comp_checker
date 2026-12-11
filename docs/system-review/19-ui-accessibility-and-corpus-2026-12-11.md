# 19 · Dashboard accessibility pass, archiving and Keyword Scanner (2026-12-11)

Follows the UI/UX and WCAG 2.2 AA review in [18](18-adversarial-review-2026-12-11.md)
and the chat audit that came with it. Overrides [09](09-dashboard-and-cli.md) where they differ.

## Accessibility (WCAG 2.2 AA)

| Finding | Fix | Where |
|---|---|---|
| Hand-made HTML badges failed contrast (orange 3.1:1 on white, green 3.7:1 on dark) | Streamlit's theme-aware `:color-badge[...]`, with label text ("Stated", "Implied", "Often paired"); no `unsafe_allow_html` left in the dashboard | `charts.py`, views |
| Captions and placeholders 3.7:1 in light theme (Streamlit fades them to 60%) | `[theme.light] textColor = "#111318"`: now 4.85:1 | `.streamlit/config.toml` |
| Orange badge text 3.2:1 on its tint in light theme | Darker `*TextColor` for every badge/alert colour: now 6.9:1 | `.streamlit/config.toml` |
| White text on the default red primary button 3.3:1 | Blue primary in both themes: 5.7:1 (light) | `.streamlit/config.toml` |
| Red-yellow-green heatmap with no numbers | Cividis scale, percentage printed in every cell, table version | `charts.py`, `portfolio.py` |
| Radar chart (orange vs green, no text) | Replaced by a table with progress bars per category | `single_job.py` |
| Requirement-count bar chart | Replaced by three numbers (`st.metric`) | `jobs_browser.py` |
| Charts had no text alternative | Every chart has a "Show as a table" expander; long labels shortened with the full text on hover | `portfolio.py`, `charts.py` |
| No per-page title or URL, no h1 | `st.navigation` + `st.Page`: each page has a URL (`/job`, `/jobs`, `/keywords`, `/resumes`, `/pipeline`; Portfolio is `/`), a browser-tab title and one h1; sections are h2/h3 | `navigation.py`, `app.py` |
| Gap, proof and resume lists were loose paragraphs (fake bullets, bold-as-heading) | One markdown list per group, nested lists for resume bullets, real headings | views |
| 113 identical "Open" links in Best Matches | Column removed; the selected row gets "Open match details: <job>" and "Open posting: <job>" | `portfolio.py` |
| Eligibility shown as emoji only in the table | Words: "⛔ Dealbreaker", "✅ OK" … | `portfolio.py` |
| "New resume name" `disabled=` never updated inside the form | Resume picker moved outside the form | `resumes.py` |
| `clear_on_submit=True` wiped input on a validation error | The form clears only after success (its key changes); errors name the empty field | `resumes.py`, `pipeline.py` |
| Paid bulk actions ran on one click | Confirmation dialogs stating the cost: ingestion (Serper searches) and bulk extraction (Claude calls). Escape or Cancel closes them | `pipeline.py` |
| `use_container_width` (deprecated) | `width="stretch"` | views |

Checked in the running dashboard (light and dark): page titles and headings, list
structure, contrast of badges, captions, placeholders, alerts, primary buttons and
sidebar links, keyboard use of filters, dialogs and the resume picker. Not checked with
an actual screen reader. `st.dataframe` draws on a canvas, so its cells are less
accessible than plain text; every table that matters also has the same data elsewhere
in text or is optional.

## Archiving

- New triage status `archived` (migration 4 rebuilds `job_status` to allow it).
- Pipeline Controls → "5. Archive jobs you won't apply to": archives untriaged jobs
  first seen before a date; jobs you shortlisted, applied to, skipped or were rejected
  from keep their status. "Move all archived jobs back to new" undoes it.
- Archived jobs are skipped by extraction (`incomplete_job_ids`, `process_all_jobs`),
  hidden from Portfolio's default filter and from Single Job Match unless "Include
  archived jobs" is ticked, and not scored by Portfolio's bulk scoring buttons.
- On 2026-12-11 the 112 jobs first seen on 2026-07-06 were archived (backup:
  `data/backups/job_comp_checker-2026-12-11-before-archive.db`). Jobs needing
  extraction went from 44 to 11.

## Keyword Scanner (`/keywords`, `matching/corpus.py`)

Local only. For archived jobs or all jobs, optionally filtered by title words, compared
with one resume:

- **Skills** from the curated list, **phrases** (2–3 words, stopword edges and hiring
  boilerplate removed, shorter phrase dropped when a longer one has the same reach),
  and **action verbs**, each counted **per company** so one company's template can't
  dominate, with "in your resume" (plural-insensitive).
- **Format**: share of postings with each section or detail (responsibilities, nice to
  have, pay range, interview process, sponsorship, degree…) and the spread of years
  asked (`matching/experience.py`, shared with the tab watcher).
- Posting text is passed through `strip_html` first, since some older Greenhouse rows
  still hold HTML. Results are cached for 10 minutes and cleared when jobs are archived.
