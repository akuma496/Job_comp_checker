import os
import tempfile
from pathlib import Path

# Point settings at a throwaway database before any project module reads them,
# so tests can never touch data/job_comp_checker.db.
_TMP = Path(tempfile.mkdtemp(prefix="jcc-tests-"))
os.environ["DB_PATH"] = str(_TMP / "bootstrap.db")
os.environ["ANTHROPIC_API_KEY"] = ""
os.environ["TAVILY_API_KEY"] = ""
os.environ["SERPER_API_KEY"] = "test-key"

import pytest  # noqa: E402

from config import settings  # noqa: E402


@pytest.fixture
def db(tmp_path):
    """A fresh, fully migrated database with the seed taxonomy loaded."""
    from db.connection import init_db
    from resume.taxonomy import load_seed_taxonomy

    settings.db_path = str(tmp_path / "test.db")
    init_db(force=True)
    load_seed_taxonomy()
    yield settings.db_full_path
    settings.db_path = os.environ["DB_PATH"]


@pytest.fixture
def candidates(db):
    from db.connection import get_conn
    from resume.taxonomy import _load_candidates

    with get_conn() as conn:
        return _load_candidates(conn)
