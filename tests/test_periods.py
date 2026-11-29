import pytest
from core.periods import resolve_period as rp


def test_last_month():
    r = rp("2026-11-30", "last_month")
    assert (r["start"], r["end_exclusive"], r["months"]) == ("2026-10-01", "2026-11-01", ["2026-10"])


def test_last_month_crosses_year():
    assert rp("2026-01-03", "last_month")["months"] == ["2025-12"]


def test_last_12_months_excludes_current():
    r = rp("2026-11-30", "last_n_months", n=12)
    assert r["months"][0] == "2025-11" and r["months"][-1] == "2026-10" and len(r["months"]) == 12


def test_last_6_months_on_first_day():
    r = rp("2026-07-01", "last_n_months", n=6)
    assert r["months"] == ["2026-01", "2026-02", "2026-03", "2026-04", "2026-05", "2026-06"]


@pytest.mark.parametrize("as_of,start,end", [("2026-11-30", "2026-07-01", "2026-10-01"),
                                              ("2026-02-15", "2025-10-01", "2026-01-01"),
                                              ("2026-04-01", "2026-01-01", "2026-04-01")])
def test_last_quarter(as_of, start, end):
    r = rp(as_of, "last_quarter")
    assert (r["start"], r["end_exclusive"]) == (start, end)


def test_future_month_flagged():
    assert "no data" in rp("2026-11-30", "month", value="2026-12")["notes"][0]
    assert "no data" in rp("2026-11-30", "month", value="2026-11")["notes"][0] or rp("2026-11-30", "month", value="2026-11")["notes"]


def test_data_ends_the_day_before_the_as_of_date():
    assert rp("2026-11-30", "month_to_date")["end_exclusive"] == "2026-11-30"
    assert rp("2026-11-30", "all_time")["end_exclusive"] == "2026-11-30"
    assert rp("2026-11-30", "last_n_days", n=7)["start"] == "2026-11-23"


def test_leap_and_quarter_value():
    assert rp("2028-03-01", "last_month")["end_inclusive"] == "2028-02-29"
    assert rp("2026-11-30", "quarter", value="2026-q2")["start"] == "2026-04-01"


def test_bad_input():
    with pytest.raises(ValueError):
        rp("2026-11-30", "last_n_months")
    with pytest.raises(ValueError):
        rp("2026-11-30", "fortnight")
