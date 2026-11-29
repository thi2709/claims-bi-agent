import os, sys
from pathlib import Path
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("CLAIMS_DB", str(ROOT.parent / "ai_engineer_requirements" / "claims.duckdb"))
AS_OF = "2026-11-30"


@pytest.fixture(scope="session")
def session():
    from core.sql_tool import Session
    return Session()


@pytest.fixture(scope="session")
def raw():
    import duckdb
    con = duckdb.connect(os.environ["CLAIMS_DB"], read_only=True)
    yield con
    con.close()
