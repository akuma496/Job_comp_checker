# 06 · Requirement extraction

> **Snapshot of commit `2886ff4`.** Much of this has changed since: see the fix logs
> [17](17-fixes-2026-12-11.md), [19](19-ui-accessibility-and-corpus-2026-12-11.md) and
> [20](20-second-adversarial-review-2026-12-11.md), which win where they differ.

Files: `requirements_extraction/claude_client.py`, `combined.py`, `models.py`,
`cooccurrence.py`, `pipeline.py`.

## 6.1 Technique: forced tool use for structured output

`call_claude_tool(system_prompt, user_prompt, tool_name, tool_description, input_schema, max_tokens=2048, max_retries=2)`:

- **Request:** `client.messages.create(model=settings.claude_model, max_tokens, system, messages=[user], tools=[tool], tool_choice={"type": "tool", "name": tool_name})`.
  The forced `tool_choice` means the response must be a single call to that tool,
  so the output is JSON shaped by `input_schema` instead of free text.
- **Returns** the `input` of the first `tool_use` block with that name. Raises
  `RuntimeError` if there is none.
- **Logs** input and output tokens and `stop_reason`, and warns when
  `stop_reason == "max_tokens"` (truncated output).
- **Retries** only `anthropic.APIStatusError` with status 429 or ≥ 500, waiting
  `2**attempt` seconds. With `max_retries=2` that is **one** retry after 1 s.
  Connection errors and timeouts (`APIConnectionError`, `APITimeoutError`) are not
  `APIStatusError` and are raised at once (known issue K-12).
- **Client:** a single `anthropic.Anthropic(api_key=settings.anthropic_api_key)`
  created lazily. The model is `settings.claude_model`, default `"claude-sonnet-5"`.
  The reviewer should confirm that ID resolves (K-13).

## 6.2 Combined extraction (`extract_requirements`)

One call per job, `max_tokens=8192`, tool `record_job_requirements`.

**User prompt:**
```
Job title: {title}
Seniority (raw): {seniority_raw or 'unknown'}
Department: {department or 'unknown'}
Location: {location or 'unknown'}

Posting text:
{raw_text}
```

**System prompt** (`SYSTEM_PROMPT` in `combined.py`, summarized):
1. *Explicit:* only things literally in the posting text. Each item must trace to a
   phrase in the text, **never** to the metadata fields. Short phrases. Confidence
   near 1.0.
2. *Context-inferred:* implied by metadata or context but never stated. Must not
   repeat explicit items; an empty list is fine. Each has a 0–1 confidence and a
   one-sentence reason naming the signal.
3. Every item gets exactly one category: `core_skill`, `tool`, `domain_knowledge`
   or `seniority_leadership`.

**Schema:** `explicit_requirements[]` items `{raw_text, category(enum), confidence?}`
(required: raw_text, category). `context_inferred_requirements[]` items
`{raw_text, category(enum), confidence, rationale}` (all required).

**Post-processing:** `coerce_items()` repairs the array, then `_drafts_from_items()`
drops items without `raw_text` or `category`. The default confidence is 1.0
(explicit) or 0.5 (inferred), and `rationale` goes to `source_detail`.

Note: the enum on `category` is enforced by the schema given to the model, and the
DB CHECK constraint rejects anything else. The code doesn't check the value itself,
so an off-enum category would raise `sqlite3.IntegrityError` during insert and fail
that job's extraction.

**History:** extraction used to be two calls (`explicit.py` and `inferred.py`). They
were merged on 2026-07-09 to cut input tokens (about 46% fewer measured). The known
risk is the two categories blending. The prompt's "never from metadata" rule is the
guard against that.

### `coerce_items(raw)` repair rules
| Input shape seen | Repair |
|---|---|
| JSON-encoded string | `json.loads`. Unparseable strings are dropped with a warning. |
| A single dict that has `raw_text` | Wrapped in a list |
| Dict keyed by index (`{"0": {...}}`) | Its values become the list |
| One extra level of nesting (`[[...]]`) | Flattened one level |
| Any other type | `[]` with a warning |

The same helper repairs the resume-structuring output.

## 6.3 Persistence (`process_job`)

1. Load the job row; raise `ValueError` if it is missing.
2. Call Claude (outside any DB transaction).
3. In one transaction: delete **all** requirement rows of this job (all three types),
   then insert explicit and context-inferred rows with `normalized_skill_id = NULL`.
4. If `recompute_cooccurrence` is set: rebuild the matrix, then replace this job's
   co-occurring rows.

`process_all_jobs(only_unprocessed=True)` picks active jobs with **no explicit rows**
(the same "incomplete" rule the dashboard uses), runs `process_job(...,
recompute_cooccurrence=False)` on each, then calls `finalize_cooccurrence_for_batch`
once. An exception in any job stops the CLI batch. The dashboard batch catches errors
per job.

## 6.4 Co-occurrence statistics

### Matrix rebuild (`recompute_cooccurrence_matrix`)
```
DELETE FROM skill_cooccurrence
for each explicit requirement r:
    if r.normalized_skill_id is NULL:
        r.normalized_skill_id = get_or_create(skills, canonical_name = lower(strip(r.raw_text)),
                                              category = r.category)        # "naive" skill
    job_skills[r.job_id].add(r.normalized_skill_id)
for each job: for each unordered pair (a < b) of its skills: count[a, b] += 1
INSERT every (a, b, count)
```
Cost: O(Σ k²) pairs, where k is the number of distinct skills per job, over every job
every time. Only explicit requirements count, to avoid feedback loops from inferred
or co-occurring rows.

### Suggestions (`generate_cooccurring_requirements(job_id, threshold=0.4)`)
For each skill `s` linked to this job (**any** requirement type with a non-null
skill):
```
total(s)    = number of distinct jobs with an explicit requirement linked to s
for each partner p with pair (s, p) in the matrix:
    skip if p is already one of this job's skills, or already suggested
    P(p | s) = count(s, p) / total(s)
    if P >= 0.4: suggest p with confidence = round(P, 2),
                 source_detail = 'co-occurs with "<s>" in <P%> of postings requiring it'
```
The first trigger to reach a partner wins (`drafts` is keyed by partner). There is
**no minimum support** for `total(s)`. A skill that appears in only 2 jobs gives
every skill of the other job P = 0.5. At the snapshot, 821 of the roughly 1,000
skills used by explicit requirements appear in exactly one job, and 1,348 of 1,583
co-occurring rows have confidence ≈ 0.5. That is about 30 co-occurring requirements
per job, and up to 139 (known issue K-04).

### Interaction with the taxonomy
- Naive skills are unique lowercased phrases, so "python 3" and "strong python" are
  different skills. Co-occurrence counts stay sparse until the backfill links phrases
  to curated skills.
- `backfill_normalized_skills()` re-links **every** requirement (all types) whose text
  matches a curated term, then the matrix is rebuilt.
- New extractions after a backfill get naive skills again until the backfill is
  re-run (known issue K-02).
