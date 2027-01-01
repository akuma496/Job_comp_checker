# Job bank MCP server

A read-only [MCP](https://modelcontextprotocol.io) server built with [mcp-use](https://github.com/mcp-use/mcp-use).
It lets an assistant such as Gemini search the public job bank and check postings for visa,
citizenship, clearance and location rules. The owner can also read their own resumes after signing in.

| Tool | Who can use it | What it does |
|---|---|---|
| `search_jobs` | Anyone | Filter by title words, skills, location, remote, years of experience |
| `get_job` | Anyone | One posting with its requirements, source link and collected date |
| `read_company_board` | Anyone | Jobs open right now on a company's Greenhouse, Lever, Ashby, Workable or SmartRecruiters board |
| `check_eligibility` | Anyone | Rules that could rule someone out, each with a quote from the posting |
| `list_resumes`, `get_resume` | The owner only | Resume text without phone, email or street address |

There are no write tools, and no application statuses, scores, pasted jobs or saved eligibility facts.
Anything typed into `check_eligibility` is used for that one answer and not stored by this server.

`get_job` and `check_eligibility` also take a live posting: pass `live: true`, or a job from `read_company_board`.
Live reads only go to those five job board APIs, never to a link someone pastes. They are cached for 10 minutes and
capped at 60 requests a minute for the whole server. No AI model or paid search is used.

## Run it locally

Needs Node 22.22.2 or newer.

```powershell
npm install
npm test
npm run typecheck
npm run dev
```

With no settings you get the public tools at `http://localhost:3000/mcp`. In a second terminal:

```powershell
npx mcp-use client connect jobs http://localhost:3000/mcp
npx mcp-use client jobs tools call search_jobs role="AI engineer" limit:=3
```

### When the data or rules change

| Changed | Run |
|---|---|
| `../job_bank` | `npm run bundle-bank`, then the row below |
| `../matching/eligibility.py` | From the repo root: `python mcp_server/scripts/export_eligibility.py` |

`src/*.generated.ts` comes from those commands. The tests compare every eligibility answer with Python's.

## Deploy to Manufact

Start with the public tools only, then add resumes.

### 1. Public tools

Commit and push first: this deploys from GitHub.

```powershell
npx mcp-use login
```

```powershell
npx mcp-use deploy --name job-bank --root-dir mcp_server --env HOST=0.0.0.0
```

`HOST=0.0.0.0` is there because `mcp-use start` only listens on the machine itself by default.

**Don't use `--no-github`.** It uploads local files, and
[mcp-use issue 3094](https://github.com/mcp-use/mcp-use/issues/3094) reports that it can ignore
`.gitignore` files and upload private ones.

### 2. Google sign-in

1. In [Google Cloud](https://console.cloud.google.com/), create a project and set up the OAuth consent
   screen as **External**. While it is in Testing, add your own account as a test user.
2. Create an OAuth client of type **Web application** with this redirect URI:
   `https://<your server>/mcp/oauth/callback`
3. Create a free [Upstash](https://upstash.com/) Redis database. It keeps sign-ins between restarts.
   Without it a deployed server refuses to start.

### 3. Resumes

Make the resume file. PDFs give cleaner text than `.tex` files.

```powershell
npm run prepare-resumes -- "AI Engineer=../data/resumes/<file>.pdf"
```

It writes `data/private/mcp_resumes.json`, which git ignores. **Read it before uploading.** Phone, email and
street address are removed; name, city, employers, schools and profile links stay.

In the server's **Environment Variables** tab, add these and select **Sensitive** for all but the first two:

| Variable | Value |
|---|---|
| `OWNER_EMAIL` | The one Google account allowed to read resumes. Unset means nobody. |
| `GOOGLE_CLIENT_ID` | From step 2 |
| `GOOGLE_CLIENT_SECRET` | From step 2 |
| `MCP_USE_OAUTH_SECRET` | At least 32 random characters |
| `UPSTASH_REDIS_REST_URL`, `UPSTASH_REDIS_REST_TOKEN` | From Upstash |
| `RESUMES_JSON` | The whole contents of `mcp_resumes.json` |

Redeploy, because variables only apply to the next deployment.

### 4. Before you use resumes

In **Settings → Analytics**, check that **Capture payloads** is **off**. When it is on, Manufact stores full
requests and responses, which would include resume text. It is off by default. This server's own request
logging is turned off in the code.

Then check that a stranger is refused: sign in with a second Google account (add it as a test user first) and
ask for the resumes. The answer should be "This account can't read resumes on this server."

## Connect Gemini

Custom apps in Gemini need a personal Google account (not work or school), age 18+, the US, and History
turned on ([Google's help page](https://support.google.com/gemini/answer/17209137)).

1. In the Gemini web app, open **Settings → Connected Apps** and add a custom app.
2. Enter `https://<your server>/mcp`. Leave **Advanced features** empty: the server registers Gemini itself.
3. Sign in with the `OWNER_EMAIL` account when asked.
4. Try "Find AI engineer jobs in New York and check which ones refuse visa sponsorship", then "List my resumes".

**If Gmail is connected too:** Gemini may send this server details from your chat or email as tool inputs. Job
postings are written by strangers, so read any email Gemini drafts from one before sending it.

## How access works

- Job tools are marked `noauth`. Resume tools need a sign-in, which anyone with a Google account can complete,
  so each one also checks for the owner's verified address.
- Only `@gmail.com` and Google Workspace addresses count, because Google can't vouch for who controls others.
- Without Google settings the resume tools don't exist. With half of them, the server won't start.
