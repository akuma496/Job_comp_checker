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
density, unsupported skill claims). Everything is diagnosis-only — no auto-rewrites,
no application-lifecycle tracking.

Runs entirely local (Windows), Python end-to-end, SQLite for storage.

## Setup

1. Create and activate a virtual environment, then install dependencies:
   ```powershell
   python -m venv .venv
   .venv\Scripts\Activate.ps1
   pip install -e ".[dev]"
   ```
2. Copy `.env.example` to `.env` and fill in:
   - `ANTHROPIC_API_KEY` — used for requirement extraction and resume structuring
   - `SERPER_API_KEY` — used to discover company ATS boards (Greenhouse/Lever/Ashby/Workable/SmartRecruiters)
3. One-time: seed the skills taxonomy (from `reference/skills_seed.csv`) and download
   the O*NET reference data:
   ```powershell
   python scripts/load_taxonomy.py
   python scripts/fetch_reference_data.py
   python scripts/build_reference_stats.py
   ```

## Running

```powershell
streamlit run dashboard/app.py
```

Opens at `http://localhost:8501` (this computer only; see `.streamlit/config.toml`)
with five pages, plus a **My eligibility** panel in the sidebar (citizenship,
clearance, sponsorship, countries) used to flag jobs you can't take:

- **Single Job Match** — one job against one resume: open-posting link, Applied /
  Shortlist / Skip status, eligibility strip (dealbreakers), match score, which of
  your resumes fits best, gaps stated in the posting, what matched (proof points),
  and collapsed details (implied gaps, co-occurring hints, radar, credibility, posting text)
- **Portfolio** — every tracked job ranked by fit, filterable by status, match %,
  search, dealbreakers and jobs that still need extraction; most frequent gaps
  (grouped by skill) and a coverage heatmap
- **Jobs Browser** — browse/filter ingested jobs, inspect their explicit /
  context-inferred / co-occurring requirements, extract individually
- **Resumes** — upload PDF/DOCX/TXT/MD/TEX (multiple at once), parse into structured
  data (experience, education, projects, skills), re-parse or delete versions
- **Pipeline Controls** — pull new jobs, add a job by hand, extract incomplete jobs,
  rebuild skill links

Everything is idempotent and safe to re-run.

### CLI equivalents

```powershell
python scripts/run_ingestion.py --role "AI Engineer"      # pull jobs (costs Serper queries)
python scripts/run_extraction.py --all                    # extract requirements (costs Anthropic credit)
python scripts/paste_job.py --company "Acme" --title "AI Engineer" --file posting.txt
python scripts/list_jobs.py
python scripts/show_requirements.py --job-id 49
python scripts/load_taxonomy.py                            # local only, no API cost
python scripts/watch_tabs.py                               # Firefox tab watcher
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
ingestion/               ATS scrapers (Greenhouse/Lever/Ashby/Workable/SmartRecruiters), board discovery via Serper.dev, manual paste
requirements_extraction/ Claude-based requirement extraction (explicit + context-inferred in one call), co-occurrence matrix
resume/                  Resume parsing (Claude), skills taxonomy/normalization, credibility scoring
matching/                Local embedding model + hybrid keyword/embedding matching engine
dashboard/               Streamlit app and views
db/                      SQLite schema, connection helper, shared queries
scripts/                 CLI entry points
reference/               Curated skills taxonomy seed CSV (tracked)
tests/                   pytest suite (python -m pytest)
data/                    Database, resumes, O*NET data, backups (gitignored)
```
