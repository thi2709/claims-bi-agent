"""Date rules in code: timestamps compared by their date, the load cutoff, never the system clock."""
import pytest

from core.timecheck import check_dates

AS_OF = "2026-11-30"
BASE = ("WITH v AS (SELECT * FROM claim WHERE {cut} "
        "QUALIFY ROW_NUMBER() OVER (PARTITION BY claim_id ORDER BY loaded_at DESC) = 1) "
        "SELECT count(*) FROM v WHERE visit_date >= DATE '2026-10-01' AND visit_date < DATE '2026-11-01' "
        "AND approved_on IS NOT NULL AND voided_on IS NULL")


def errs(session, cut, as_of=AS_OF):
    return check_dates(BASE.format(cut=cut), session.con, as_of)


@pytest.mark.parametrize("cut", [
    "CAST(loaded_at AS DATE) <= DATE '2026-11-30'",
    "loaded_at::DATE <= '2026-11-30'",
    "CAST(loaded_at AS DATE) < DATE '2026-11-30' + INTERVAL 1 DAY",
    "DATE '2026-11-30' >= CAST(loaded_at AS DATE)",
    "CAST(loaded_at AS DATE) BETWEEN DATE '2020-01-01' AND DATE '2026-11-30'",
])
def test_load_cutoff_by_date_passes(session, cut):
    assert errs(session, cut) == []


@pytest.mark.parametrize("cut", [
    "loaded_at <= '2026-11-30'::TIMESTAMP",            # the real failure: midnight drops the as-of day's load
    "loaded_at <= DATE '2026-11-30'",
    "loaded_at BETWEEN '2026-01-01' AND '2026-11-30'",
    "CAST(loaded_at AS DATE) < DATE '2026-11-30'",     # same mistake in date form
    "CAST(loaded_at AS DATE) <= DATE '2026-12-01'",    # a load not known yet
])
def test_wrong_load_cutoff_is_rejected(session, cut):
    e = errs(session, cut)
    assert e and "CAST(loaded_at AS DATE) <= DATE '2026-11-30'" in " ".join(e)


def test_missing_cutoff_required_only_when_later_loads_exist(session):
    sql = "SELECT count(*) FROM claim WHERE visit_date < DATE '{d}'"
    assert any("loaded after the as-of date" in e for e in check_dates(sql.format(d="2026-06-15"), session.con, "2026-06-15"))
    assert check_dates("SELECT count(*) FROM drug", session.con, AS_OF) == []


def test_other_timestamps_are_compared_by_date(session):
    ok = "CAST(loaded_at AS DATE) <= DATE '2026-11-30'"
    assert errs(session, ok + " AND approved_on <= DATE '2026-11-30'")                       # timestamp vs date
    assert errs(session, ok + " AND CAST(approved_on AS DATE) <= DATE '2026-11-30'") == []
    assert errs(session, ok + " AND approved_on <= loaded_at") == []                         # column vs column


def test_renamed_timestamp_is_still_checked(session):
    sql = "WITH c AS (SELECT claim_id, loaded_at AS lt FROM claim) SELECT count(*) FROM c WHERE lt <= '2026-11-30'"
    assert any("compared by their date" in e for e in check_dates(sql, session.con, AS_OF))


def test_system_clock_is_rejected(session):
    assert any("system clock" in e for e in errs(session, "CAST(loaded_at AS DATE) <= CURRENT_DATE"))
