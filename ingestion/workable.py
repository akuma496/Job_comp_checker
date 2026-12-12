from ingestion.base import AtsIngestor, RawPosting, strip_html
from ingestion.http import polite_get


class WorkableIngestor(AtsIngestor):
    """Board token is the account name in apply.workable.com/<account>/.
    The public widget API returns full descriptions in one request."""

    ats_type = "workable"

    def fetch_postings(self, board_token: str, wanted=None) -> list[RawPosting]:
        url = f"https://apply.workable.com/api/v1/widget/accounts/{board_token}?details=true"
        response = polite_get(url)
        if response.status_code != 200:
            return []

        postings = []
        for job in response.json().get("jobs") or []:
            shortcode = job.get("shortcode")
            if not shortcode:
                continue
            location = ", ".join(p for p in (job.get("city"), job.get("state"), job.get("country")) if p) or None
            postings.append(
                RawPosting(
                    external_id=str(shortcode),
                    title=job.get("title") or "",
                    raw_text=strip_html(job.get("description")),
                    posting_url=job.get("url") or job.get("shortlink"),
                    location=location,
                    remote_flag=str(job.get("telecommuting")).lower() == "true",
                    department=job.get("department") or None,
                    seniority_raw=job.get("experience") or job.get("employment_type") or None,
                )
            )
        return postings
