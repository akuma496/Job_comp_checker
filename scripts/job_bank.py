"""The public job description bank (job_bank/, tracked in git). Local only, no API calls.

python scripts/job_bank.py load      # add the bank's jobs to your local database
python scripts/job_bank.py export    # update job_bank/ from your database, then review the diff and commit

Export writes postings from company job boards and nothing about you. Jobs you pasted
yourself or that the tab watcher saved are left out.
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ingestion.job_bank import export_bank, load_bank  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=["load", "export"])
    if parser.parse_args().action == "load":
        result = load_bank()
        print(f"Added {result['added']} job(s) from the job bank.")
    else:
        result = export_bank()
        print(f"Wrote {result['jobs']} job(s) from {result['companies']} companies to job_bank/.")


if __name__ == "__main__":
    main()
