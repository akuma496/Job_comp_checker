# 07 · Resumes, skills taxonomy, credibility

> **Snapshot of commit `cb26259`.** Much of this has changed since: see the fix logs
> [17](17-fixes-2026-12-11.md), [19](19-ui-accessibility-and-corpus-2026-12-11.md) and
> [20](20-second-adversarial-review-2026-12-11.md), which win where they differ.

Files: `resume/parser.py`, `resume/taxonomy.py`, `resume/credibility.py`,
`dashboard/views/resumes.py`, `scripts/build_reference_stats.py`.

## 7.1 Resume ingestion

### File to text (`extract_raw_text`)
| Extension | Method |
|---|---|
| `.pdf` | `pdfplumber`: `page.extract_text()` for each page, joined with newlines |
| `.docx` | `python-docx`: paragraph texts joined with newlines. Tables, headers and text boxes are **not** read. |
| `.txt` | UTF-8 read |
| other | `ValueError` |

### Upload (dashboard)
- **Path safety:** display name, version label and uploaded filename each go through
  `_safe_path_component` (`[^A-Za-z0-9._-]+` becomes `_`, leading dots are stripped,
  empty becomes `"file"`). The file is saved as
  `data/resumes/{name}_{label}_{filename}`. This was the fix for a path-traversal
  bug found in the July review.
- **Version labels:** with several files, each label is the file stem, with `_2`,
  `_3`… added for duplicates within one upload. Duplicates across uploads are allowed.
- **Order of operations:** the file is written **before** text extraction. If
  extraction fails, the file stays on disk and no DB row is written.

### Structuring (`structure_resume`), 1 Claude call
- **Call:** tool `record_resume_structure`, `max_tokens=4096`. User prompt:
  `Resume text:\n{raw_text}`.
- **Output:** experience `{title, company, start_date, end_date, bullets[]}`,
  education `{degree, institution, field_of_study, graduation_date}`, and a flat
  `skills_claimed[]`.
- **Date rules:** `YYYY-MM` or `YYYY`; `null` end date means current. The prompt says
  not to guess dates. `_parse_partial_date` turns `YYYY` into January 1 of that year
  and `YYYY-MM` into the 1st of the month; anything else becomes `None` with a warning.
- **Storage:** `parsed_resume_to_json` (dates as ISO strings).
  `parsed_resume_from_json` uses `.get()` throughout so older JSON shapes don't crash
  matching.

## 7.2 Skills taxonomy

### Seed data
`data/reference/skills_seed.csv`: columns `canonical_name, category, aliases`
(aliases split on `|`). 137 rows. **The file is git-ignored** (`data/reference/` is
in `.gitignore`), so it isn't in the repository (known issue K-03).

### Candidates (`_load_candidates`)
`(term_lowercase, skill_id)` for every canonical name and alias in the CSV whose
canonical name exists in `skills`, **sorted longest term first**. It is built only
from the curated CSV, never from naive skills, so a requirement can't match itself.

### `normalize_skill(text)`: one requirement phrase to one skill
1. Whole-word containment, longest term first:
   `re.search(r"(?<!\w)" + escape(term) + r"(?!\w)", text.lower())`, skipping terms
   shorter than 2 characters. The first hit wins ("JavaScript" before "Java").
2. Otherwise a fuzzy fallback: `rapidfuzz.process.extractOne(text, terms_len≥3,
   scorer=fuzz.token_set_ratio, score_cutoff=90)`.
3. Otherwise `None`.

Note: `token_set_ratio` scores 100 when one string's tokens are a subset of the
other's, so a long phrase that contains any 3+ character term as a token can match
through the fuzzy step even when step 1 missed it because of punctuation. That is
intended, but it can over-match.

### `find_all_skills(text)`: every skill in a longer text
Same whole-word test, collecting **all** matching skill IDs (no fuzzy step). Used for
resume phrases and, in the tab watcher, posting text.

### `backfill_normalized_skills()`
Runs `normalize_skill` on every requirement and updates `normalized_skill_id` when the
result is non-null and different. It never clears a link.

## 7.3 Credibility checks (`check_internal_consistency`)

Pure Python, no LLM. Input is `ParsedResume`; `today` defaults to `date.today()`.
Only experience entries **with a start date** are used, sorted by start date.

| Flag `kind` | Rule | Severity |
|---|---|---|
| `timeline_overlap` | For consecutive entries (by start date), `curr.start < prev.end` (`prev.end` = today if ongoing) | medium |
| `timeline_gap` | Otherwise, if `months(prev.end → curr.start) > 3` | low |
| `seniority_mismatch` | Title contains a whole-word senior keyword (`senior, staff, principal, lead, director, head of, vp, chief`; "lead generation" excluded) **and** prior experience before this role is under the Job Zone 4 minimum (4 years from `onet_job_zones`, fallback 4.0) | medium |
| `buzzword_heavy` | At least 3 bullets, ≥ 2 bullets containing any of 15 buzzwords, and buzzword-bullet ratio > metric-bullet ratio | low |
| `unsupported_skill_claims` | A claimed skill whose lowercase text is not a **substring** of the joined lowercase bullets | low |

Definitions:
- `months(a, b) = (b.year − a.year) × 12 + (b.month − a.month)` (day of month ignored).
- **Total experience:** merge overlapping or touching date ranges, then sum the
  months of each merged range, divide by 12, round to 1 decimal. Concurrent roles are
  not double-counted.
- **Prior experience** for the seniority rule: the sum over earlier entries of
  `months(prior.start, min(prior.end or entry.start, entry.start))`. These ranges are
  **not** merged, so concurrent earlier roles are double-counted (known issue K-15).
- **Metric pattern:**
  `\$\s*\d+(\.\d+)?|\d+(\.\d+)?\s*(%|percent|x\b|million|billion|thousand|\bk\b|\$)`
  (case-insensitive).

**Score** (`matching/engine.py`): `credibility = max(0, 100 − Σ penalty)`, with
penalties low 5, medium 10, high 20 (no check produces `high` today). Shown with
the flags and total years. `None` when the resume hasn't been structured.

The original plan described a second sub-score, "statistical plausibility vs O*NET",
using O*NET Skills/Knowledge files. Only the Job Zone baseline was built. There is
no per-occupation mapping: every senior title is compared with Zone 4.
