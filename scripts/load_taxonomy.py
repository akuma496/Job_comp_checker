"""Seeds the skills taxonomy from reference/skills_seed.csv, re-links every
requirement to curated skills, rebuilds co-occurrence, regenerates co-occurring
requirements, and clears stored matches so they are recomputed.

Local only, no API calls. Safe to re-run any time (idempotent) — e.g. after
editing skills_seed.csv, or on a fresh clone before running any matching.

python scripts/load_taxonomy.py
"""

import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from db.connection import init_db  # noqa: E402
from requirements_extraction.pipeline import rebuild_taxonomy_links  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")


def main() -> None:
    init_db()
    result = rebuild_taxonomy_links()
    print(
        f"Taxonomy loaded. {result['relinked']} requirement link(s) changed, "
        f"{result['cooccurring']} co-occurring requirement(s) across {result['jobs']} job(s). "
        "Stored matches cleared; recompute them from the dashboard."
    )


if __name__ == "__main__":
    main()
