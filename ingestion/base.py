import html
import re
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass

_SCRIPT_STYLE_RE = re.compile(r"<(script|style)\b[^>]*>.*?</\1\s*>", re.IGNORECASE | re.DOTALL)
_BLOCK_END_RE = re.compile(r"<\s*(br|/p|/div|/li|/h[1-6]|/tr|/ul|/ol|/section)\b[^>]*>", re.IGNORECASE)
# A tag starts with a letter, "/" or "!": "<100ms and throughput >1k" is text, not markup.
_TAG_RE = re.compile(r"</?[a-zA-Z][^>]*>|<!--.*?-->|<![a-zA-Z][^>]*>", re.DOTALL)
_SPACES_RE = re.compile(r"[ \t\r\f\v ]+")
_BLANK_LINES_RE = re.compile(r"\n\s*\n+")


def strip_html(text: str | None) -> str:
    """HTML to plain text. Entities are decoded *before* tags are removed, because
    some ATS APIs (Greenhouse) return markup that is itself entity-encoded
    (`&lt;p&gt;`); removing tags first would leave every tag in place. Decoding
    repeats until stable to handle double encoding."""
    if not text:
        return ""
    for _ in range(3):
        decoded = html.unescape(text)
        if decoded == text:
            break
        text = decoded
    text = _SCRIPT_STYLE_RE.sub(" ", text)
    text = _BLOCK_END_RE.sub("\n", text)
    text = _TAG_RE.sub(" ", text)
    text = html.unescape(text)  # entities that sat inside the markup, e.g. &amp;
    text = _SPACES_RE.sub(" ", text)
    text = "\n".join(line.strip() for line in text.split("\n"))
    return _BLANK_LINES_RE.sub("\n\n", text).strip()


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
    # False when the last fetch_postings() call returned only part of the board, so a
    # posting missing from it can't be taken as closed.
    complete: bool = True

    @abstractmethod
    def fetch_postings(
        self, board_token: str, wanted: Callable[[str], bool] | None = None
    ) -> list[RawPosting]:
        """Return every posting on the board. When a board is too long to read in
        full, set self.complete to False. `wanted` is a hint taking a job
        title: an ATS that needs a separate request per description may skip
        that request (leaving raw_text empty) when wanted(title) is False.
        Boards that return descriptions in bulk can ignore it.

        Returns [] when the board can't be read (non-200). Network errors raise
        requests.RequestException; invalid JSON raises ValueError."""
        ...

    def fetch_posting(self, board_token: str, external_id: str) -> tuple[bool, RawPosting | None]:
        """One posting by id: (board_was_read, posting or None). A posting that is
        missing from a board that was read has been closed or unlisted."""
        postings = self.fetch_postings(board_token)
        wanted_id = external_id.lower()
        for posting in postings:
            if posting.external_id.lower() == wanted_id:
                return True, posting
        return bool(postings), None
