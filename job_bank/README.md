# Job description bank

Public job postings collected from company job boards (Greenhouse, Lever, Ashby, Workable,
SmartRecruiters), with the requirements extracted from each one. One file per company:
`<job board>/<company>.json`.

Add them to your local database:

```powershell
python scripts/job_bank.py load
```

or use **Pipeline Controls → Load the job bank** in the dashboard.

| Field | Meaning |
|---|---|
| `title`, `location`, `remote`, `department`, `seniority`, `url` | As given by the job board |
| `collected` | When the posting was first collected. It may have closed since: check the link. |
| `description` | The posting's text, without HTML or personal contact details |
| `requirements` | Extracted by Claude. `explicit` ones are stated in the text; `context_inferred` ones are guesses, with a confidence and a reason |

The bank never contains resumes, match scores, application status, notes or eligibility
facts, or any job someone pasted in by hand. The descriptions were written by the companies
named, and belong to them; each record links to its source. To have one removed, open an
issue.
