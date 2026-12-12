from ingestion.base import AtsIngestor, RawPosting, strip_html
from ingestion.http import polite_get

_API = "https://api.smartrecruiters.com/v1/companies"
_PAGE_SIZE = 100
_MAX_LIST_PAGES = 20  # 2,000 postings; past that it's a huge employer, not a lead
_SECTIONS = ("jobDescription", "qualifications", "additionalInformation")


class SmartRecruitersIngestor(AtsIngestor):
    """Board token is the company identifier in jobs.smartrecruiters.com/<Company>/.
    The list endpoint has no descriptions, so each description is one more
    request; `wanted` lets the pipeline skip those for titles it will drop."""

    ats_type = "smartrecruiters"

    def _list(self, board_token: str) -> list[dict] | None:
        jobs: list[dict] = []
        self.complete = False
        for page in range(_MAX_LIST_PAGES):
            response = polite_get(
                f"{_API}/{board_token}/postings",
                params={"limit": _PAGE_SIZE, "offset": page * _PAGE_SIZE},
            )
            if response.status_code != 200:
                # A partial list would make the pipeline mark the rest as
                # removed, so treat any failed page as a failed fetch.
                return None
            data = response.json()
            batch = data.get("content", [])
            jobs.extend(batch)
            if len(batch) < _PAGE_SIZE or len(jobs) >= data.get("totalFound", 0):
                self.complete = True
                break
        return jobs

    def _description(self, board_token: str, posting_id: str) -> tuple[str, str | None]:
        response = polite_get(f"{_API}/{board_token}/postings/{posting_id}")
        if response.status_code != 200:
            return "", None
        return self._description_from_detail(response.json())

    @staticmethod
    def _description_from_detail(detail: dict) -> tuple[str, str | None]:
        sections = (detail.get("jobAd") or {}).get("sections") or {}
        parts = []
        for key in _SECTIONS:
            section = sections.get(key) or {}
            text = strip_html(section.get("text"))
            if text:
                parts.append(f"{section.get('title', '')}\n{text}".strip())
        return "\n\n".join(parts), detail.get("postingUrl")

    def fetch_posting(self, board_token: str, external_id: str) -> tuple[bool, RawPosting | None]:
        """One request instead of listing the board and fetching every description."""
        response = polite_get(f"{_API}/{board_token}/postings/{external_id}")
        if response.status_code == 404:
            return True, None
        if response.status_code != 200:
            return False, None
        job = response.json()
        raw_text, posting_url = self._description_from_detail(job)
        location = job.get("location") or {}
        return True, RawPosting(
            external_id=str(job.get("id", external_id)),
            title=job.get("name") or "",
            raw_text=raw_text,
            posting_url=posting_url or f"https://jobs.smartrecruiters.com/{board_token}/{external_id}",
            location=location.get("fullLocation") or location.get("city"),
            remote_flag=bool(location.get("remote")),
            department=(job.get("department") or {}).get("label"),
            seniority_raw=(job.get("experienceLevel") or {}).get("label"),
        )

    def fetch_postings(self, board_token: str, wanted=None) -> list[RawPosting]:
        jobs = self._list(board_token)
        if not jobs:
            return []

        postings = []
        for job in jobs:
            posting_id = str(job.get("id", ""))
            if not posting_id:
                continue
            title = job.get("name") or ""
            raw_text, posting_url = "", None
            if wanted is None or wanted(title):
                raw_text, posting_url = self._description(board_token, posting_id)

            location = job.get("location") or {}
            postings.append(
                RawPosting(
                    external_id=posting_id,
                    title=title,
                    raw_text=raw_text,
                    posting_url=posting_url or f"https://jobs.smartrecruiters.com/{board_token}/{posting_id}",
                    location=location.get("fullLocation") or location.get("city"),
                    remote_flag=bool(location.get("remote")),
                    department=(job.get("department") or {}).get("label"),
                    seniority_raw=(job.get("experienceLevel") or {}).get("label"),
                )
            )
        return postings
