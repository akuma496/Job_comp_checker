# Job Comp Checker

A personal tool that pulls real job postings, figures out what each one actually
requires — including the parts nobody wrote down — and compares that against your
resume(s) to show match/gap visually.

For any job posting it tracks, it splits requirements into three signal types:

- **Explicit** — literally stated in the posting text
- **Context-inferred** — implied by seniority/team size/industry/location signals but
  never written (e.g. a "Senior" role on an 8-person healthcare team implies HIPAA
  awareness even if compliance is never mentioned)
- **Co-occurring** — skills that statistically travel together across the corpus of
  postings ingested so far (e.g. Kubernetes implying Docker/CI-CD)

Matching is a hybrid of exact keyword/taxonomy hits and local sentence-embedding
similarity for paraphrases, plus a resume credibility check (timeline consistency,
seniority-vs-experience plausibility backed by O*NET occupational data, buzzword
density, unsupported skill claims). It diagnoses and keeps a simple status per job; it
never rewrites your resume or applies for you.

Runs on your own computer (Windows), Python end-to-end, SQLite for storage. Scoring,
eligibility checks and the Keyword Scanner are fully local. Three things go out: searches
to Tavily (or Serper.dev), reads of public job boards, and, when you ask for extraction or "Parse
structure", the posting or resume text to the Anthropic API.

## Two sets of data

| | Where | On GitHub? |
|---|---|---|
| **Your data**: resumes, eligibility facts, scores, job statuses, jobs you paste in, API keys | `data/` and `.env` | **Never** (git-ignored) |
| **Job description bank**: public postings from company job boards and their requirements | `job_bank/` | Yes, every clone gets it |

Cloning this repo gives you the bank and an empty database of your own. To add postings you
have pulled to the bank:

```powershell
python scripts/job_bank.py export       # writes board postings only, nothing about you
python scripts/check_private.py         # confirms nothing personal is tracked
```

Jobs you pasted in, or that the tab watcher saved, are never exported: they show where you
are applying.

## Setup

1. Create and activate a virtual environment, then install dependencies:
   ```powershell
   python -m venv .venv
   .venv\Scripts\Activate.ps1
   pip install -e ".[dev]"
   ```
2. Copy `.env.example` to `.env` and fill in:
   - `ANTHROPIC_API_KEY` — used for requirement extraction and resume structuring
   - `TAVILY_API_KEY` (or `SERPER_API_KEY`; Tavily is used when both are set) — used to discover company ATS boards (Greenhouse/Lever/Ashby/Workable/SmartRecruiters)
   The keys are optional to start with: scoring the job bank against an uploaded resume
   is free and local.
3. One-time: load the job bank, seed the skills taxonomy (from `reference/skills_seed.csv`)
   and download the O*NET reference data:
   ```powershell
   python scripts/job_bank.py load
   python scripts/load_taxonomy.py
   python scripts/fetch_reference_data.py
   python scripts/build_reference_stats.py
   ```

## Running

```powershell
streamlit run dashboard/app.py
```

Opens at `http://localhost:8501` (this computer only; see `.streamlit/config.toml`)
with six pages. The sidebar has an **Add a job** button (paste a posting from LinkedIn,
Workday or a company site) and a **My eligibility** summary (citizenship, clearance,
sponsorship, on-site, countries) used to flag jobs you can't take. **Fill it in first**:
until you do, nothing counts as a dealbreaker.

- **Apply queue** (home) — jobs ranked by fit for one resume, filterable by status,
  fit, search, dealbreakers and jobs that still need extraction, with a summary line
  (ready to apply, dealbreakers hidden, applied). Selecting a job shows its card next
  to the list: open-posting link and status (new / shortlisted / applied / skipped /
  rejected / archived), 1) eligibility, 2) which of your resumes fits best, 3) coverage
  by category, 4) tabs for stated gaps, what matched (proof points), implied and
  often-paired requirements, resume credibility and the posting text
- **Gap insights** — most frequent gaps (grouped by skill) and a coverage heatmap
  across many jobs, archived ones included; bulk scoring (local, free)
- **Jobs Browser** — browse/filter ingested jobs, inspect their stated / implied /
  often-paired requirements, extract individually
- **Keyword Scanner** — skills, recruiter phrases, action verbs and posting format
  across archived or all postings, next to what one resume says (local, free)
- **Resumes** — upload PDF/DOCX/TXT/MD/TEX (multiple at once), parse into structured
  data (experience, education, projects, skills), re-parse or delete versions
- **Pipeline Controls** — free, local actions (load the job bank, archive old jobs, clean HTML left in
  older postings, rebuild skill links) next to paid ones (pull new jobs, extract
  requirements), which confirm their cost first

Everything is idempotent and safe to re-run.

### CLI equivalents

```powershell
python scripts/run_ingestion.py --role "AI Engineer"      # pull jobs (costs search credits)
python scripts/run_extraction.py --all                    # extract requirements (costs Anthropic credit)
python scripts/paste_job.py --company "Acme" --title "AI Engineer" --file posting.txt
python scripts/list_jobs.py
python scripts/show_requirements.py --job-id 49
python scripts/load_taxonomy.py                            # local only, no API cost
python scripts/watch_tabs.py                               # Firefox tab watcher: notifies on fits, skips dealbreakers
python -m pytest                                           # tests
```

### How matching works (short version)

Each requirement earns credit 0–1: keyword matches against the curated skills
taxonomy (partial credit when a requirement names several skills), degree
requirements compared by level (a Master's covers "Bachelor's required"), and local
embedding similarity for paraphrases (credit grows from 0 at 0.45 to 1 at 0.70).
Explicit requirements weigh 1.0, implied ones 0.6 × Claude's confidence;
co-occurring suggestions are shown but not scored. Eligibility rules (citizenship,
clearance, sponsorship, start-by dates) are left out of the score and judged against
your profile instead. Jobs with no extracted requirements get no score.

## Project structure

```
ingestion/               ATS scrapers (Greenhouse/Lever/Ashby/Workable/SmartRecruiters), board discovery via Tavily or Serper.dev, manual paste
requirements_extraction/ Claude-based requirement extraction (explicit + context-inferred in one call), co-occurrence matrix
resume/                  Resume parsing (Claude), skills taxonomy/normalization, credibility scoring
matching/                Local embedding model + hybrid keyword/embedding matching engine
dashboard/               Streamlit app and views
db/                      SQLite schema, connection helper, shared queries
scripts/                 CLI entry points
reference/               Curated skills taxonomy seed CSV (tracked)
tests/                   pytest suite (python -m pytest)
job_bank/                Public job descriptions and their requirements (tracked)
data/                    Your database, resumes, notes, backups, O*NET data (gitignored, never pushed)
```
