# Job sites, startup boards and talent agencies

Compiled December 2026 for AI and software engineering roles in the U.S.
"Add-on" says how the planned Firefox add-on could read jobs from each one:

- **API**: the posting can be fetched from a public endpoint (no page scraping). The repo already supports Greenhouse, Lever, Ashby, Workable and SmartRecruiters.
- **Page**: read only the page you are viewing (a content script).
- **Page, careful**: the site's terms ban scraping or automation. Annotate only what you view; no auto-scrolling, auto-clicking or bulk fetching.
- **n/a**: no job listing to read (you get matched or contacted instead).

Gone, so skip them: **Hired** (shut down 2024), **Triplebyte** (wound down; Karat bought only its assessment tech), **Vettery** (merged into Hired), **Stack Overflow Jobs** (closed 2022), **AngelList Talent** (now Wellfound), **Otta** (now part of Welcome to the Jungle).

---

## 1. Big general boards and aggregators

| Site | Notes | Add-on |
|---|---|---|
| LinkedIn Jobs | Largest volume; Easy Apply; recruiter outreach | Page, careful |
| Indeed | Huge volume, many reposts and staffing ads | Page, careful |
| Glassdoor | Jobs plus salaries and reviews (same owner as Indeed) | Page, careful |
| ZipRecruiter | Heavy on mid-market and staffing firms | Page |
| Google Jobs (search "jobs near me") | Aggregates most boards; good for dedupe | Page |
| Dice | Tech only; lots of contract and staffing roles | Page |
| Built In (+ city sites: NYC, SF, Austin, Chicago, Seattle...) | Tech and startup employers with company profiles | Page |
| Monster / CareerBuilder | Sold out of Chapter 11 in 2025; low tech value | Page |
| SimplyHired, Adzuna, Jooble, Talent.com, Jobrapido | Pure aggregators; mostly duplicates | Page |
| Levels.fyi Jobs | Tech jobs with pay bands from its salary data | Page |
| Blind (Jobs) | Tech jobs plus anonymous employee chatter | Page |
| Jobright.ai | AI-ranked feed; has an H-1B sponsor filter | Page |
| Simplify (simplify.jobs) | Feed plus autofill extension; good for new grads | Page |
| Teal | Tracker plus job feed | Page |
| hiring.cafe | Aggregates straight from company career pages | Page |

## 2. Startup boards

| Site | Notes | Add-on |
|---|---|---|
| Wellfound (ex AngelList Talent) | The main startup board; salary and equity shown | Page, careful |
| Y Combinator - Work at a Startup | YC companies only; one profile, founders message you | Page |
| Welcome to the Jungle (incl. Otta) | Curated startup and tech roles; sponsorship info on many listings | Page |
| Underdog.io | Apply once; curated startups reach out | n/a |
| startup.jobs | Large startup aggregator | Page |
| topstartups.io | Funded startups, filter by stage and investor | Page |
| Hacker News "Who is hiring?" (1st weekday each month) | Founders post directly; many AI startups | Page |
| Hacker News jobs (YC posts) | Small but high signal | Page |
| Work In Startups | UK and Europe focus | Page |
| Built In | See above; strong startup coverage | Page |

### VC portfolio job boards (one search covers hundreds of startups)

Most run on Getro or Consider, so they look and work alike. Postings usually link out to Greenhouse, Lever or Ashby, which means **API**.

- a16z (jobs.a16z.com), Sequoia, Greylock, Accel, Lightspeed, General Catalyst, Index Ventures, Kleiner Perkins, Khosla, Bessemer, Insight Partners, Founders Fund, NEA, Benchmark-backed startups (via their sites), Felicis, Redpoint, Menlo Ventures, Thrive (via portfolio pages)
- AI-focused funds and programs: Conviction, AI Grant, South Park Commons, Pear VC, Contrary, Neo, Lux Capital, Radical Ventures
- Tip: search "<fund name> jobs" or "<fund name> talent network". Many funds also run a talent network you can join once and get matched to their portfolio.

## 3. AI / ML specific

| Site | Notes | Add-on |
|---|---|---|
| ai-jobs.net | AI, ML and data roles worldwide | Page |
| AIJobs.com | AI-only board | Page |
| Hugging Face (company careers + community postings) | ML and open-source heavy | Page |
| Company career pages of AI labs and tools (Anthropic, OpenAI, Cohere, Scale, Databricks, Perplexity, Mistral, etc.) | Usually Greenhouse or Ashby | API |
| MLOps Community Slack, Latent Space Discord and similar communities | Jobs channels; founders post directly | n/a |

## 4. Talent marketplaces (companies come to you)

| Site | Notes |
|---|---|
| Fonzi | Curated AI and software engineers; "Match Day" interview requests. |
| Jack & Jill | AI recruiter agent that finds and applies to roles. |
| Wellfound | Recruiters message you once your profile is set |
| YC Work at a Startup | Founders message you |
| Underdog.io | Apply once, startups reach out |
| Arc.dev | Remote full-time and contract; vetted |
| Toptal | Freelance; hard screen |
| Turing | Remote contract work for US companies |
| Gun.io, A.Team, Braintrust, Contra | Freelance and contract engineering |
| Mercor, micro1, Outlier, Alignerr, DataAnnotation | AI training and evaluation contract work. On a student work permit, check that the work is allowed first. |

## 5. New-grad and student focused

| Site | Notes | Add-on |
|---|---|---|
| Handshake (via your university) | Employers that recruit at your school | Page |
| SimplifyJobs "New-Grad-Positions" GitHub repo | Community-updated list of new-grad roles, with a sponsorship column | Page (plain GitHub markdown) |
| Other "new grad 2026/2027" GitHub lists (speedyapply and similar) | Same idea, different maintainers | Page |
| RippleMatch, WayUp, College Recruiter | Entry-level matching | Page |
| Untapped (Welcome to the Jungle) | Early career, diversity focus | Page |
| Big Tech university and new-grad programs (Google, Microsoft, Amazon, Meta, Apple, Nvidia, etc.) | Apply on their own career sites (Workday or in-house) | Page |

## 6. Visa sponsorship research (for international candidates)

Use these to check a company before applying. None of them promise sponsorship.

| Site | Notes |
|---|---|
| USCIS H-1B Employer Data Hub | Official approvals by employer; free |
| MyVisaJobs | H-1B and green card filings by employer and title |
| H1BGrader, H1Bdata.info | Salary and filing history from DOL data |
| hire.page | Jobs combined with sponsorship history from DOL and USCIS data |
| F1jobs.io | Board and blog for F-1 and H-1B seekers (commercial) |
| Interstride, GoinGlobal (often free via a university career center) | International student job tools |
| Welcome to the Jungle extension | Shows H-1B sponsorship data on LinkedIn, Indeed, Glassdoor and Google Jobs listings |

**Cap-exempt employers:** universities, university-affiliated nonprofits and nonprofit research orgs can file H-1B any time without the lottery. Look at university research and engineering staff jobs, national labs and nonprofit research institutes. Boards: HigherEdJobs, each university's careers site (often Workday).

## 7. Remote-first boards

| Site | Add-on |
|---|---|
| We Work Remotely | Page |
| Remote OK | Page (also has a public JSON feed) |
| Remotive | Page (public API) |
| Himalayas | Page |
| Working Nomads, JustRemote, Remote.co | Page |
| FlexJobs (paid) | Page |

Many "remote" roles are US-only. Some require citizenship or a green card, so check eligibility.

## 8. Tech staffing and recruiting agencies

These place engineers into contract, contract-to-hire and full-time roles. Many will take OPT candidates for contract roles (you are on their payroll as a W-2 employee). Rankings online are mostly agency marketing, so this list is alphabetical by tier, not ranked.

**Large national IT staffing firms**
- Actalent (formerly Aerotek's engineering side), Akkodis (formerly Modis), Apex Systems, Beacon Hill, Collabera, Experis (ManpowerGroup), Hays, Insight Global, Kelly, Kforce, LHH / Adecco, Randstad Digital, Robert Half (Technology), TEKsystems

**Tech and data specialist recruiters**
- Burtch Works (data science and analytics), CyberCoders, Harnham (data and AI), Hirewell, INSPYR Solutions, Jobot, Motion Recruitment, 4 Corner Resources, Genesis10, Horizontal Talent

**IT consulting companies that hire OPT and sponsor H-1B at volume**
- Accenture, Cognizant, Infosys, Tata Consultancy Services, Wipro, HCLTech, Capgemini, LTIMindtree, Deloitte (consulting side)

**How to use agencies**
- Recruiters from these firms mostly find you on LinkedIn and Dice. Keep both profiles current, with "open to contract" turned on.
- A real agency never charges you. Walk away from any "OPT consulting" or "bench marketing" firm that asks for a fee, training payment, deposit or resume-faking. These are common and target F-1 students.
- Be careful with train-then-place programs that bind you to a multi-year contract with a buyout penalty. Read the contract before signing.

## 9. Direct to company (ATS) systems

Most postings on every board above end at one of these. Knowing the system tells the add-on how to get the full posting.

| System | Typical URL | Add-on |
|---|---|---|
| Greenhouse | boards.greenhouse.io / job-boards.greenhouse.io | API (supported) |
| Lever | jobs.lever.co | API (supported) |
| Ashby | jobs.ashbyhq.com | API (supported) |
| Workable | apply.workable.com | API (supported) |
| SmartRecruiters | jobs.smartrecruiters.com | API (supported) |
| Workday | *.myworkdayjobs.com | Page (has an internal JSON endpoint, but it is unofficial) |
| iCIMS, Oracle Taleo / Recruiting Cloud, SAP SuccessFactors | various | Page |
| BambooHR, Rippling, JazzHR, Jobvite, Teamtailor, Recruitee, Breezy, Pinpoint, Personio, Gem | various | Page (some have public JSON) |

## Suggested order for the add-on

1. Greenhouse, Lever, Ashby, Workable, SmartRecruiters: already supported, highest payoff.
2. LinkedIn job detail pane: largest volume.
3. Wellfound, YC Work at a Startup, Welcome to the Jungle: startup coverage.
4. Indeed, Built In, Dice, Handshake.
5. Workday: very common at large companies and universities.
