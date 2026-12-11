import html
import re
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass

_TAG_RE = re.compile(r"<[^>]+>")


def strip_html(text: str | None) -> str:
    if not text:
        return ""
    return html.unescape(_TAG_RE.sub(" ", text)).strip()


@dataclass
class RawPosting:
    external_id: str
    title: str
    raw_text: str
    posting_url: str | None = None
    location: str | None = None
    remote_flag: bool = False
    department: str | None = None
    seniority_raw: str | None = None


class AtsIngestor(ABC):
    """One implementation per ATS type. Each knows only how to turn a board
    token into a list of RawPosting — upserting into the DB is the pipeline's job."""

    ats_type: str

    @abstractmethod
    def fetch_postings(
        self, board_token: str, wanted: Callable[[str], bool] | None = None
    ) -> list[RawPosting]:
        """Return every posting on the board. `wanted` is a hint taking a job
        title: an ATS that needs a separate request per description may skip
        that request (leaving raw_text empty) when wanted(title) is False.
        Boards that return descriptions in bulk can ignore it."""
        ...
