# 12 · Constants and tunables

> **Snapshot of commit `cb26259`.** Much of this has changed since: see the fix logs
> [17](17-fixes-2026-12-11.md), [19](19-ui-accessibility-and-corpus-2026-12-11.md) and
> [20](20-second-adversarial-review-2026-12-11.md), which win where they differ.

Every number or list that changes behavior, with where it lives. "Origin" says where
the value came from, as far as the code and project history show.

## Ingestion
| Constant | Value | Location | Origin |
|---|---|---|---|
| `MAX_PAGES` | 5 | `ingestion/discovery.py` | Design choice to cap search spend |
| Serper results per page | ~10 (API default) | Serper | Not set explicitly |
| `_MIN_DELAY_SECONDS` | 1.0 s per host | `ingestion/http.py` | Original plan ("~1s delay") |
| HTTP timeout | 15 s | `http.py`, `discovery.py` | — |
| 5xx retries | 1 (after 1 s) | `http.py` | — |
| SmartRecruiters `_PAGE_SIZE` | 100 | `ingestion/smartrecruiters.py` | API maximum |
| SmartRecruiters `_MAX_LIST_PAGES` | 20 (2,000 postings) | same | Design choice |
| Title match | whole-word, all words of any title | `ingestion/pipeline.py` | Whole-word since 2026-12-11 (was substring) |

## Extraction
| Constant | Value | Location | Origin |
|---|---|---|---|
| `max_tokens` (extraction) | 8192 | `combined.py` | Raised after truncation bugs |
| `max_tokens` (resume structuring) | 4096 | `resume/parser.py` | — |
| `max_tokens` default | 2048 | `claude_client.py` | — |
| `max_retries` | 2 (= 1 retry) | `claude_client.py` | Lowered from 3 to cut cost (2026-07-09) |
| Backoff | `2**attempt` s | same | — |
| Default inferred confidence | 0.5 | `combined.py` | — |
| Co-occurrence `threshold` | 0.4 | `cooccurrence.py` | Not tuned; no minimum support |
| `CATEGORIES` | core_skill, tool, domain_knowledge, seniority_leadership | `models.py`, schema CHECK | Original plan |

## Taxonomy
| Constant | Value | Location |
|---|---|---|
| `FUZZY_SCORE_CUTOFF` | 90 (`token_set_ratio`) | `resume/taxonomy.py` |
| Min term length (exact) | 2 | same |
| Min term length (fuzzy) | 3 | same |
| Seed size | 137 skills, 90 aliases | `data/reference/skills_seed.csv` (git-ignored) |

## Matching
| Constant | Value | Location | Origin |
|---|---|---|---|
| `REQ_TYPE_WEIGHTS` | explicit 1.0, context_inferred 0.6, cooccurring 0.3 | `matching/engine.py` | Original plan |
| `REQ_TYPE_PRIORITY` | 0 / 1 / 2 | same | Original plan |
| `EMBEDDING_MATCH_THRESHOLD` | 0.50 | same | Lowered from 0.55 after one measured example (2026-07-09); plan said "0.55–0.65, tune empirically" |
| Embedding dimension | 384 (hard-coded for empty input) | `matching/embeddings.py` | Model property |
| `SEVERITY_PENALTY` | low 5, medium 10, high 20 | `matching/engine.py` | — |

## Credibility
| Constant | Value | Location |
|---|---|---|
| `GAP_MONTHS_THRESHOLD` | 3 | `resume/credibility.py` |
| `DEFAULT_SENIOR_ZONE` | 4 | same |
| Zone minimum years | 2→0, 3→2, 4→4, 5→7 (fallback 4.0) | `scripts/build_reference_stats.py` |
| `SENIOR_TITLE_KEYWORDS` | senior, staff, principal, lead, director, head of, vp, chief | `credibility.py` |
| `BUZZWORDS` | 15 phrases | same |
| `METRIC_PATTERN` | see 07 §7.3 | same |
| Buzzword rule | ≥ 3 bullets, ≥ 2 buzzword bullets, buzzword ratio > metric ratio | same |

## Dashboard
| Constant | Value | Location |
|---|---|---|
| `TOP_N_GAPS` | 15 | `dashboard/views/portfolio.py` |
| Raw text preview | 2,000 characters | `views/resumes.py` |
| Port | 8501 | `.claude/launch.json` |

## Tab watcher
| Constant | Value |
|---|---|
| `MIN_SKILL_OVERLAP` | 0.70 |
| `MIN_SKILLS_IN_POSTING` | 4 |
| `MAX_EXTRA_YEARS` | 2 |
| `BOARD_CACHE_SECONDS` | 600 |
| `MAX_TOASTS_PER_PASS` | 3 |
| Poll interval | 5 s |
| Max years parsed | 20 |

None of the matching thresholds has been checked against a labeled set of
resume-to-job pairs. Each was set from one or a few examples (known issue K-11).
