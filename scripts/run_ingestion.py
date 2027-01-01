"""python scripts/run_ingestion.py --role "AI Engineer"

More titles, keywords, a location and extra result pages widen the search:

    python scripts/run_ingestion.py --role "founding engineer" --role "first engineer" \
        --keyword remote --location "San Francisco" --pages 2

With TAVILY_API_KEY set, a run costs one search per title for each of the 5 ATSs, and
--pages has no effect. Otherwise it uses Serper: one search per page for each ATS.
"""

import argparse
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ingestion.discovery import MAX_PAGES, SearchSpec  # noqa: E402
from ingestion.pipeline import run_pipeline  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--role", required=True, action="append",
        help='Role title, e.g. "AI Engineer". Repeat to OR several titles together.',
    )
    parser.add_argument(
        "--keyword", action="append", default=[],
        help='Term every search result and kept posting must contain, e.g. "LLM". Repeatable.',
    )
    parser.add_argument("--location", help="Location added to the search and used to filter postings (remote ones pass)")
    parser.add_argument("--pages", type=int, default=1, help=f"Search result pages per ATS, Serper only (1-{MAX_PAGES})")
    parser.add_argument(
        "--refresh-all", action="store_true",
        help="Also re-read every company board found by earlier searches (slower)",
    )
    args = parser.parse_args()

    spec = SearchSpec(titles=args.role, keywords=args.keyword, location=args.location, pages=args.pages)
    stats = run_pipeline(spec, refresh_all=args.refresh_all)
    print(f"Searches used (at most): {stats['search_queries']}")
    print(f"New companies discovered: {stats['new_companies']}")
    print(f"Postings seen across boards: {stats['jobs_seen']}")
    print(f"Postings matching '{spec.label}': {stats['jobs_matched']}")
    for error in stats["errors"]:
        print(f"Skipped: {error}")


if __name__ == "__main__":
    main()
