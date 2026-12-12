# 10 · Firefox tab watcher

> **Snapshot of commit `cb26259`.** Much of this has changed since: see the fix logs
> [17](17-fixes-2026-12-11.md), [19](19-ui-accessibility-and-corpus-2026-12-11.md) and
> [20](20-second-adversarial-review-2026-12-11.md), which win where they differ.

Files: `ingestion/firefox_tabs.py`, `scripts/watch_tabs.py`. Built 2026-12-05 so the
user gets a desktop notification when a job tab they have open looks like a fit.
Committed 2026-12-11 (`cb26259`).

```mermaid
sequenceDiagram
    autonumber
    participant W as scripts/watch_tabs.py
    participant FF as ingestion/firefox_tabs.py
    participant FX as Firefox recovery.jsonlz4
    participant A as ATS adapter
    participant API as ATS public API
    participant PS as powershell.exe (toast)
    participant FS as data/tab_watch_*

    W->>W: Resume(): newest parsed resume -> skills, total years
    loop every 5 s
        W->>FF: find_session_file() (newest across profiles)
        alt file changed OR 600 s since last pass
            W->>FF: read_open_tabs(path)
            FF->>FX: read bytes, check magic, LZ4-decompress, parse JSON
            FF-->>W: (url, title) of each tab's current page
            W->>FF: classify(url, title)
            Note over W,FF: Greenhouse / Lever / Ashby -> fetchable<br/>LinkedIn / Indeed / Workday -> title only
            loop each unseen job tab
                alt fetchable ATS tab
                    W->>A: fetch_postings(board) (10 min cache per board)
                    A->>API: GET board
                    W->>W: skills overlap, years asked, title rules
                else title-only tab
                    W->>W: title regex only
                end
            end
            W->>PS: up to 3 toasts (untrusted text passed as env vars)
            W->>FS: append matches log, save seen keys
        end
    end
```
<sub>Source: [diagrams/tab-watcher-sequence.mmd](diagrams/tab-watcher-sequence.mmd)</sub>

## 10.1 Reading tabs (`firefox_tabs.py`)

- **Source:** the most recently modified
  `%APPDATA%\Mozilla\Firefox\Profiles\*\sessionstore-backups\recovery.jsonlz4`.
  Firefox writes it about every 15 s while running. Private windows aren't in it.
- **Format:** 8-byte magic `mozLz40\0`, 4-byte little-endian decompressed size, then
  an LZ4 **block**. Decompressed by a small pure-Python LZ4 block decoder
  (`_lz4_block_decompress`) that handles extended lengths, overlapping matches, and
  rejects offset 0 or out-of-range offsets. The output length must equal the header
  size.
- **Extraction:** for each tab, the entry at `tab.index` (1-based, clamped) gives the
  current page's `(url, title)`. **Everything else in the session file (cookies, form
  data, history) is parsed but then discarded**, never stored or printed.

### URL classification (`classify`)
| Host | Becomes | Key |
|---|---|---|
| `boards.greenhouse.io`, `job-boards.greenhouse.io`, path `/{token}/jobs/{digits}` | fetchable greenhouse | `greenhouse:token:id` |
| `jobs.lever.co`, `jobs.ashbyhq.com`, path `/{token}/{uuid}` | fetchable lever/ashby | `ats:token:uuid(lower)` |
| `*.linkedin.com/jobs/view/...{digits}` | title only | `linkedin:id` |
| `*.indeed.com/viewjob?jk=` | title only | `indeed:jk` |
| `*.myworkdayjobs.com` with a `job` path segment | title only | `workday:host+path` |
| anything else, or non-https | ignored | — |

Tokens must match `[\w.\-]+` because they go into API URLs. Workable and
SmartRecruiters URLs are **not** classified yet (known issue K-19).

## 10.2 Judging fit (`watch_tabs.py`)

Resume: the newest structured `resume_versions` row (or `--resume-id`).
- Its skills are `find_all_skills(raw_text)`. This uses the **raw text**, not the
  structured phrases the matching engine uses.
- Its years are total experience from the credibility check.

| Rule (constants at the top of the file) | Value |
|---|---|
| `TITLE_WANTED` | `(ai\|ml\|llm\|genai\|machine learning\|software\|backend\|back-end\|full-stack\|forward deployed) … (engineer\|developer)` |
| `TITLE_UNWANTED` | `intern\|staff\|principal\|director\|manager\|head of\|vp` |
| `MIN_SKILL_OVERLAP` | 0.70: share of the posting's recognized skills that are in the resume |
| `MIN_SKILLS_IN_POSTING` | 4 |
| `MAX_EXTRA_YEARS` | 2: reject when years asked > resume years + 2 |
| Years asked | Largest number ≤ 20 matched by `_YEARS_RE` ("3+ years … experience", "3-5 years of … experience") |

Fetchable tabs get the full check (the board is fetched through the normal adapter
and cached for 10 minutes per board). Title-only tabs are judged on the title regex
alone.

## 10.3 Loop, state, notifications
- Polls every 5 s, and re-checks when the session file's modification time changes
  or 600 s have passed.
- `data/tab_watch_seen.json` holds keys already judged, so each posting is reported
  once. Postings that couldn't be fetched aren't marked seen and are retried.
- `data/tab_watch_matches.log` holds tab-separated time, title, reason, URL.
- At most 3 toasts per pass, plus one "N more" toast.
- **Toast mechanism:** `powershell.exe -NoProfile -NonInteractive -Command <fixed script>`
  using the WinRT `ToastNotificationManager`. Untrusted page titles are passed only
  through the environment variables `TOAST_TITLE`, `TOAST_BODY` and `TOAST_URL`, then
  XML-escaped inside PowerShell. They are never put into the script text, so a
  hostile page title can't inject commands.
- **Privacy:** this script overrides `ingestion.http.USER_AGENT` with a generic value
  so the owner's email address isn't sent while watching.
- Exits cleanly on Ctrl+C. It isn't installed as a service and doesn't restart after
  a reboot.
