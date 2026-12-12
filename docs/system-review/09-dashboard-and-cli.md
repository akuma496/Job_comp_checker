# 09 · Dashboard and CLI

> **Snapshot of commit `cb26259`.** Much of this has changed since: see the fix logs
> [17](17-fixes-2026-12-11.md), [19](19-ui-accessibility-and-corpus-2026-12-11.md) and
> [20](20-second-adversarial-review-2026-12-11.md), which win where they differ.

## 9.1 Dashboard (`streamlit run dashboard/app.py`, port 8501)

`app.py` sets the page config, runs `init_db()` (on **every** rerun), and routes
through a sidebar radio (`key="nav_view"`) to five pages.

| Page | File | Shows | Actions (cost) |
|---|---|---|---|
| **Single Job Match** | `views/single_job.py` | Search box (title or company substring), job and resume pickers, overall score, radar chart (job vs resume per category, normalized by the largest category's job weight), credibility score and flags, gap list with type badges, closest phrase and similarity, and the reason for each requirement | Computes the match **automatically** when none is stored (local). "Compute / Recompute Match" (local). |
| **Portfolio** | `views/portfolio.py` | For one resume version: "Best Matches" table (rank, job, company, match %, posting link) with row select, coverage heatmap (jobs × categories, worst first), top-15 most frequent **missing** requirements (counted by exact `raw_text`) | "Compute matches for N missing" and "Recompute ALL" (local). Row select, then "View full match", jumps to Single Job Match through `session_state`. |
| **Jobs Browser** | `views/jobs_browser.py` | Filterable jobs table (company, status, default active); for a selected job: metadata, posting link, requirement counts chart, requirements by type with confidence and reason | "Re-extract this job" (**1 Claude call**) |
| **Resumes** | `views/resumes.py` | Upload form (new or existing resume, version label, several files), list of versions with structured view or a raw text preview (first 2,000 characters) | Upload (local). "Parse structure" (**1 Claude call** per version). |
| **Pipeline Controls** | `views/pipeline.py` | 1) Pull jobs: titles (one per line), required keywords, location, result pages 1–5, with the example query shown. 2) Count of jobs needing extraction. 3) Taxonomy load. | Run Ingestion (**5 × pages Serper searches** plus ATS requests). "Re-extract all N incomplete" (**N Claude calls**). "Load taxonomy & backfill" (local). |

### Rendering safety
- Requirement text and categories are passed through `html.escape` wherever they're
  rendered with `unsafe_allow_html=True` (badge lines on Single Job Match and Jobs
  Browser). This was the fix for the stored-XSS finding in July.
- `st.caption` and `st.markdown` calls without `unsafe_allow_html` render Markdown
  (not HTML) from posting-derived text: matched phrase, reason, posting URL. Markdown
  links in scraped text would render as links (known issue K-18).
- The Best Matches table uses `LinkColumn` for `posting_url`.

### Charts (`dashboard/charts.py`)
| Function | Chart |
|---|---|
| `render_req_type_badge` | HTML span: explicit green solid, inferred orange dashed, co-occurring grey dotted |
| `build_requirement_count_bar` | Bar of counts by type |
| `build_radar_figure` | Two `Scatterpolar` traces: job (orange dashed, no fill), resume (green filled, opacity 0.6) |
| `build_heatmap_figure` | `RdYlGn` heatmap, 0–1, height 24 px per row |
| `build_gap_bar_figure` | Horizontal red bar of the most frequent gaps |

### Run configuration
`.claude/launch.json` starts `python -m streamlit run dashboard/app.py --server.port 8501 --server.headless true`.
No `server.address` is set and there is no `.streamlit/config.toml`, so Streamlit
listens on **all network interfaces**. Its startup log prints LAN and external URLs
(known issue K-05).

## 9.2 CLI (`scripts/`)

| Command | Does | Cost |
|---|---|---|
| `run_ingestion.py --role T [--role T2 ...] [--keyword K ...] [--location L] [--pages N]` | `run_pipeline(SearchSpec)` | 5 × N Serper searches, plus ATS requests for every known company |
| `run_extraction.py --all [--force]` / `--job-id N` | `process_all_jobs` / `process_job` | 1 Claude call per job |
| `paste_job.py --company C --title T --file F [--role-query Q]` | Manual posting | none |
| `list_jobs.py [--status S]` | Prints jobs | none |
| `show_requirements.py --job-id N` | Prints requirements by type | none |
| `load_taxonomy.py` | Seed, backfill, rebuild co-occurrence | none |
| `fetch_reference_data.py [--force]` | Downloads O*NET 30.3 text zip, extracts 2 files | network |
| `build_reference_stats.py` | Loads `onet_job_zones` | none |
| `watch_tabs.py [--once] [--dry-run] [--reset] [--resume-id N] [--test-notification]` | Tab watcher ([10](10-tab-watcher.md)) | ATS requests |

The original plan had `scripts/add_resume.py` and `scripts/match.py`. They were never
built because the dashboard replaced them, at the user's request in July. There is no
CLI way to upload a resume or compute a match.
