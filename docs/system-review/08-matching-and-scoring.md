# 08 · Matching and scoring

> **Snapshot of commit `cb26259`.** Much of this has changed since: see the fix logs
> [17](17-fixes-2026-12-11.md), [19](19-ui-accessibility-and-corpus-2026-12-11.md) and
> [20](20-second-adversarial-review-2026-12-11.md), which win where they differ.

Files: `matching/engine.py`, `matching/embeddings.py`.

## 8.1 Resume-side context (`_load_resume_context`), computed once per batch

| Field | How |
|---|---|
| `phrases` | If structured: `skills_claimed` + every experience bullet (non-empty). Otherwise: every non-empty line of `raw_text`. Education is **not** included. |
| `resume_skill_ids` | `find_all_skills("\n".join(phrases))` against curated candidates |
| `phrase_embeddings` | `embed_texts(phrases)`, an (n × 384) array, normalized |
| `credibility_score`, `credibility_detail` | See [07 §7.3](07-resume-taxonomy-credibility.md) |

## 8.2 Scoring one job (`_score_job`)

```mermaid
flowchart TD
    start([Requirement r of job]) --> w["weight = 1.0 explicit / 0.6 context_inferred / 0.3 cooccurring<br/>job_weighted[category] += weight"]
    w --> kw{"r.normalized_skill_id is set<br/>AND in resume_skill_ids?"}
    kw -- yes --> keyword["covered, match_type = keyword<br/>not listed in gap list"]
    kw -- no --> hasp{"resume has any phrases?"}
    hasp -- no --> missing["not covered, status = missing"]
    hasp -- yes --> emb["cosine = max over phrases of<br/>embed(r.raw_text) · embed(phrase)"]
    emb --> th{"cosine >= 0.50?"}
    th -- yes --> weak["covered, status = weak_match<br/>(counts fully toward the score)"]
    th -- no --> missing
    keyword --> add["resume_weighted[category] += weight"]
    weak --> add
    add --> gap["weak and missing rows go to the gap list,<br/>sorted by req type, then requirement confidence (high first)"]
    missing --> gap
    gap --> score(["overall = Σ resume_weighted / Σ job_weighted"])
```
<sub>Source: [diagrams/match-decision.mmd](diagrams/match-decision.mmd)</sub>

Formally, for a job with requirements R, a resume with phrases Φ, weights
`w(explicit)=1.0, w(context_inferred)=0.6, w(cooccurring)=0.3` and threshold τ = 0.50:

```
keyword(r)   = r.normalized_skill_id ≠ NULL  ∧  r.normalized_skill_id ∈ resume_skill_ids
sim(r)       = max_{φ ∈ Φ} ⟨e(r.raw_text), e(φ)⟩          (cosine; embeddings are unit-norm)
covered(r)   = keyword(r) ∨ (Φ ≠ ∅ ∧ sim(r) ≥ τ)

job_weighted[c]    = Σ_{r ∈ R, cat(r)=c} w(r)
resume_weighted[c] = Σ_{r ∈ R, cat(r)=c, covered(r)} w(r)
overall            = Σ_c resume_weighted[c] / Σ_c job_weighted[c]     (None if R = ∅)
```

Properties a reviewer should note:
- **A weak (embedding-only) match counts as fully covered.** Its similarity is
  recorded but doesn't change the weight.
- **Keyword matching only works for requirements linked to a curated skill.** A
  requirement linked to a naive skill can never keyword-match, because
  `resume_skill_ids` holds only curated IDs. Those requirements always go to the
  embedding step.
- **Each requirement is judged independently.** Duplicate or near-duplicate
  requirements (for example the same skill in both the explicit and the
  context-inferred list) are each counted. Co-occurring suggestions do skip skills
  the job already has, but only when the skill IDs are equal.
- **Co-occurring rows can make up the bulk of the denominator:** with about 30 per
  job at weight 0.3, roughly 9 weight units against about 15 explicit at 1.0. See
  known issue K-04.
- **Requirement confidence doesn't affect the score.** It only orders the gap list.

### Gap list
Every requirement that was **not** keyword-matched:
```json
{ "requirement_id", "req_type", "category", "raw_text",
  "status": "weak_match" | "missing",
  "requirement_confidence", "match_confidence" (rounded 2 dp),
  "matched_phrase" (weak matches only), "source_detail" }
```
Sorted by `(explicit=0, context_inferred=1, cooccurring=2)`, then
`requirement_confidence` from high to low.

### Saving
`INSERT ... ON CONFLICT (resume_version_id, job_id) DO UPDATE` with the category
scores, gap list, credibility score and detail as JSON, and `computed_at = now`.

## 8.3 Embeddings (`matching/embeddings.py`)

- **Model:** `SentenceTransformer(settings.embedding_model)`, default
  `all-MiniLM-L6-v2`, loaded lazily once per process. It is downloaded from Hugging
  Face on first use (about 80 MB).
- **`embed_texts(texts)`:**
  1. SHA-256 of each text.
  2. One `SELECT ... WHERE text_hash IN (...)` for cached rows.
  3. One `model.encode(missing, normalize_embeddings=True)` call for the rest, cast
     to float32.
  4. `INSERT OR IGNORE` into the cache.
  5. Returns embeddings in input order.
- **Empty input:** returns `np.empty((0, 384))`. The dimension is hard-coded.
- **`max_cosine_similarity(q, C)`:** `argmax(C @ q)`, or `(0.0, -1)` for an empty `C`.
- **Cache keys** don't include the model, so changing `EMBEDDING_MODEL` silently
  mixes vectors from different models (known issue K-08).

## 8.4 Threshold history
`EMBEDDING_MATCH_THRESHOLD` was lowered from 0.55 to 0.50 on 2026-07-09 after a
measured case: a clean "Led a 6-person engineering team" scored about 0.50 against
"ability to guide and inspire a team". The real resume bullet, full of clinical
jargon, scored 0.18–0.22, so the lower threshold didn't fix that case. A generic
"Leadership" seed skill with aliases was added at the same time.

## 8.5 Batch and progress
`compute_match_batch(resume_version_id, job_ids, progress_callback)` builds the
context once, then scores each job, catching exceptions per job and returning them
as values. The Portfolio page uses it for "missing" and "recompute all".
`compute_match` is the single-job version.
