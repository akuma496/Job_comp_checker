# 04 · Data model

> **Snapshot of commit `cb26259`.** Much of this has changed since: see the fix logs
> [17](17-fixes-2026-12-11.md), [19](19-ui-accessibility-and-corpus-2026-12-11.md) and
> [20](20-second-adversarial-review-2026-12-11.md), which win where they differ.

Source of truth: `db/schema.sql`. Connection and migration: `db/connection.py`.
Storage: one SQLite file, `data/job_comp_checker.db` (git-ignored). Times are stored
as UTC text from `datetime('now')`.

```mermaid
erDiagram
    users ||--o{ resumes : "user_id (default 1)"
    users ||--o{ matches : "user_id (default 1)"
    companies ||--o{ jobs : company_id
    jobs ||--o{ requirements : job_id
    skills ||--o{ requirements : normalized_skill_id
    skills ||--o{ skill_aliases : skill_id
    skills ||--o{ skill_cooccurrence : "skill_a_id / skill_b_id"
    resumes ||--o{ resume_versions : resume_id
    resume_versions ||--o{ matches : resume_version_id
    jobs ||--o{ matches : job_id

    users {
        int id PK
        text email UK
        text created_at
    }
    companies {
        int id PK
        text name
        text ats_type "greenhouse|lever|ashby|workable|smartrecruiters|manual"
        text ats_board_token "UNIQUE with ats_type"
        text discovered_via
        text created_at
    }
    jobs {
        int id PK
        int company_id FK
        text external_id "UNIQUE with company_id"
        text title
        text role_query
        text location
        int remote_flag
        text seniority_raw
        text department
        text posting_url
        text raw_text
        text source_type "ats|manual"
        text first_seen_at
        text last_seen_at
        text status "active|closed|removed"
    }
    requirements {
        int id PK
        int job_id FK
        text req_type "explicit|context_inferred|cooccurring"
        text category "core_skill|tool|domain_knowledge|seniority_leadership"
        text raw_text
        int normalized_skill_id FK
        real confidence
        text source_detail
        text created_at
    }
    skills {
        int id PK
        text canonical_name UK
        text category
    }
    skill_aliases {
        int id PK
        text alias_text UK
        int skill_id FK
    }
    skill_cooccurrence {
        int skill_a_id PK
        int skill_b_id PK
        int cooccurrence_count
    }
    resumes {
        int id PK
        int user_id FK
        text display_name
        text created_at
    }
    resume_versions {
        int id PK
        int resume_id FK
        text version_label
        text file_path
        text raw_text
        text parsed_json
        text parsed_at
    }
    matches {
        int id PK
        int user_id FK
        int resume_version_id FK "UNIQUE with job_id"
        int job_id FK
        text computed_at
        real overall_score
        text category_scores_json
        text gap_list_json
        real credibility_score
        text credibility_detail_json
    }
    onet_job_zones {
        int zone PK
        text name
        text typical_experience_text
        text typical_education_text
        real min_years_estimate
    }
    embedding_cache {
        text text_hash PK
        text text
        blob embedding
        text created_at
    }
```
<sub>Source: [diagrams/er-diagram.mmd](diagrams/er-diagram.mmd)</sub>

## Tables

### `users`
Single row `id = 1` with `email = settings.user_email`, inserted by `init_db()`.
Exists only so that `resumes.user_id` and `matches.user_id` (default 1) have a
target. Nothing reads it.

### `companies`
| Column | Notes |
|---|---|
| `ats_type` | CHECK in `greenhouse, lever, ashby, workable, smartrecruiters, manual` |
| `ats_board_token` | Board slug from the search result URL. For manual companies: `manual-<sha256(name)[:12]>`. |
| `name` | The token for discovered companies (no friendly name), or the name the user typed for manual ones |
| `discovered_via` | `search:<full query>` or `manual_paste` |
| Unique | `(ats_type, ats_board_token)`, ignoring case except for Lever, whose board names are case-sensitive |

### `jobs`
| Column | Notes |
|---|---|
| `external_id` | The ATS's posting ID (Workable uses `shortcode`), or `sha256(raw_text)[:16]` for manual postings |
| `role_query` | `SearchSpec.label` of the run that **first** inserted the row. Never updated. |
| `location`, `remote_flag`, `seniority_raw`, `department`, `posting_url` | Set on first insert only |
| `raw_text` | Plain-text description. Updated on every re-sighting. |
| `source_type` | `ats` or `manual` |
| `status` | `active`, `closed` or `removed`. Nothing in the code sets `closed`. |
| Unique | `(company_id, external_id)` |

### `requirements`
| Column | Notes |
|---|---|
| `req_type` | `explicit`, `context_inferred` or `cooccurring` |
| `category` | `core_skill`, `tool`, `domain_knowledge` or `seniority_leadership` (CHECK) |
| `raw_text` | Short requirement phrase from Claude, or the skill's canonical name for co-occurring rows |
| `normalized_skill_id` | NULL at insert. Then either a **naive** skill (lowercased text, created by the co-occurrence rebuild) or a **curated** seed skill (set by the backfill). |
| `confidence` | ~1.0 for explicit; Claude's 0–1 self-rating for inferred (default 0.5); `P(partner \| trigger)` rounded to 2 places for co-occurring |
| `source_detail` | Claude's reason for inferred rows; `co-occurs with "X" in N% of postings requiring it` for co-occurring rows |

### `skills`, `skill_aliases`
`skills.canonical_name` is unique. It holds two kinds of rows:
- **Curated:** about 137 from `data/reference/skills_seed.csv` (44 core_skill,
  56 tool, 22 domain_knowledge, 15 seniority_leadership), with 90 alias rows.
- **Naive:** one per distinct lowercased explicit-requirement phrase that matched no
  curated skill. These made up most of the 1,601 skills at the snapshot.

Only curated skills are used as matching candidates (`_load_candidates` reads the CSV
and looks up IDs by canonical name).

### `skill_cooccurrence`
`(skill_a_id, skill_b_id)` primary key with `skill_a_id < skill_b_id` (CHECK). The
count is the number of jobs whose **explicit** requirements contain both skills.
Rebuilt from scratch (DELETE, then INSERT) every time. 15,480 pairs at the snapshot.

### `resumes`, `resume_versions`
A resume is a named group ("backend-focused") and versions are uploads under it.
`version_label` is free text and not unique. `parsed_json` is `ParsedResume` as JSON,
with dates as ISO strings.

### `matches`
One row per `(resume_version_id, job_id)`, overwritten on recompute.
`category_scores_json` is `{category: {job_weighted, resume_weighted}}`. `gap_list_json`
is a list of gap objects (see [08](08-matching-and-scoring.md)).
`credibility_detail_json` is `{flags: [...], total_experience_years}`.

### `onet_job_zones`
Zones 2–5 loaded from O*NET `Job Zone Reference.txt`. `min_years_estimate` is
hand-set: 2→0, 3→2, 4→4, 5→7. Only zone 4 is read, as the "senior" baseline.

### `embedding_cache`
`text_hash = sha256(text)`. The embedding is stored as raw float32 bytes (384 × 4 =
1,536 bytes). The key does **not** include the model name (known issue K-08).

## Indexes
`idx_jobs_company`, `idx_requirements_job`, `idx_requirements_skill`, `idx_matches_job`,
plus the implicit unique indexes.

## Integrity
- `PRAGMA foreign_keys = ON` on every connection.
- Nothing deletes from `jobs` or `companies`. `requirements` rows are deleted and
  re-inserted per job on extraction.
- `get_or_create(conn, table, lookup, defaults)` builds SQL with f-strings from
  table and column names. Every call site passes hard-coded literals, which the
  docstring states.

## Schema evolution
- `schema.sql` uses `CREATE TABLE IF NOT EXISTS`, so new tables appear automatically
  but **column or constraint changes do not**.
- One migration exists: `_migrate_companies_ats_check` (added 2026-12-11). If the
  stored `companies` DDL lacks any of the six allowed `ats_type` values, it rebuilds
  the table with SQLite's documented procedure: foreign keys off, `BEGIN`, create
  `companies_new`, copy with IDs kept, drop, rename, `COMMIT`, run
  `PRAGMA foreign_key_check`, foreign keys on. It rolls back on error. Tested on a
  copy of the live DB (35 companies and 123 jobs kept, no FK violations) and then
  applied to the live DB.
- There is no migration framework or schema version (`PRAGMA user_version` isn't
  used). The original plan called for `db/migrations/` and it was never built.

## Snapshot counts (2026-12-11)

| Table | Rows |
|---|---|
| companies | 35 (ashby 10, greenhouse 10, lever 10, manual 5) |
| jobs | 123 (112 ats + 11 manual, all active) |
| requirements | 4,134 (explicit 1,826 · context_inferred 725 · cooccurring 1,583) |
| skills | 1,601 |
| skill_aliases | 90 |
| skill_cooccurrence | 15,480 |
| resumes / resume_versions | 2 / 2 (both structured) |
| matches | 225 (overall score min 0.00, mean 0.20, max 0.76) |
| onet_job_zones | 4 |
| embedding_cache | 2,901 |
