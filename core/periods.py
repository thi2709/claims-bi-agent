"""Turn a period phrase into exact dates, relative to the as-of date (never the system clock).

All windows are on visit_date, half-open: start <= visit_date < end. The data is complete up to the day before the
as-of date (T-1), so no window extends past it.
"""
import datetime as dt
import re

KINDS = ["last_month", "last_n_months", "last_quarter", "last_year", "last_n_days", "month", "quarter", "year",
         "month_to_date", "quarter_to_date", "year_to_date", "all_time"]


def _add_months(d: dt.date, n: int) -> dt.date:
    m = d.month - 1 + n
    return dt.date(d.year + m // 12, m % 12 + 1, 1)


def _months(start: dt.date, end: dt.date) -> list:
    out, d = [], dt.date(start.year, start.month, 1)
    while d < end:
        out.append(d.strftime("%Y-%m"))
        d = _add_months(d, 1)
    return out


def resolve_period(as_of: str, kind: str, n: int = None, value: str = None) -> dict:
    today = dt.date.fromisoformat(str(as_of)[:10])
    data_end = today                      # exclusive end of the data: complete up to yesterday (T-1)
    this_month = today.replace(day=1)
    this_quarter = dt.date(today.year, 3 * ((today.month - 1) // 3) + 1, 1)
    notes = []
    if kind == "last_month":
        start, end, label = _add_months(this_month, -1), this_month, "previous complete calendar month"
    elif kind == "last_n_months":
        if not n or n < 1 or n > 240:
            raise ValueError("last_n_months needs n between 1 and 240")
        start, end = _add_months(this_month, -n), this_month
        label = f"the {n} complete calendar months before the current month (current month excluded)"
    elif kind == "last_quarter":
        start, end, label = _add_months(this_quarter, -3), this_quarter, "previous complete calendar quarter"
    elif kind == "last_year":
        start, end, label = dt.date(today.year - 1, 1, 1), dt.date(today.year, 1, 1), "previous complete calendar year"
    elif kind == "last_n_days":
        if not n or n < 1 or n > 3660:
            raise ValueError("last_n_days needs n between 1 and 3660")
        start, end = data_end - dt.timedelta(days=n), data_end
        label = f"the {n} days ending the day before the as-of date"
    elif kind == "month":
        m = re.fullmatch(r"(\d{4})-(\d{2})", value or "")
        if not m:
            raise ValueError("month needs value YYYY-MM")
        start = dt.date(int(m.group(1)), int(m.group(2)), 1)
        end, label = _add_months(start, 1), f"calendar month {value}"
    elif kind == "quarter":
        m = re.fullmatch(r"(\d{4})-?Q([1-4])", (value or "").upper())
        if not m:
            raise ValueError("quarter needs value YYYY-Qn")
        start = dt.date(int(m.group(1)), 3 * (int(m.group(2)) - 1) + 1, 1)
        end, label = _add_months(start, 3), f"calendar quarter {value.upper()}"
    elif kind == "year":
        if not re.fullmatch(r"\d{4}", value or ""):
            raise ValueError("year needs value YYYY")
        start, end, label = dt.date(int(value), 1, 1), dt.date(int(value) + 1, 1, 1), f"calendar year {value}"
    elif kind == "month_to_date":
        start, end, label = this_month, data_end, "current month up to the day before the as-of date (incomplete)"
    elif kind == "quarter_to_date":
        start, end, label = this_quarter, data_end, "current quarter up to the day before the as-of date (incomplete)"
    elif kind == "year_to_date":
        start, end, label = dt.date(today.year, 1, 1), data_end, "current year up to the day before the as-of date (incomplete)"
    elif kind == "all_time":
        return {"kind": kind, "start": None, "end_exclusive": data_end.isoformat(),
                "label": "all visits before the as-of date", "months": None,
                "sql_filter": f"visit_date < DATE '{data_end.isoformat()}'", "notes": []}
    else:
        raise ValueError(f"unknown kind {kind!r}; use one of {KINDS}")
    if start >= data_end:
        notes.append("This window starts on or after the as-of date: there is no data for it yet, so the data cannot answer it.")
    elif end > data_end:
        notes.append("This window extends past the data (complete up to the day before the as-of date): it is incomplete.")
    return {"kind": kind, "start": start.isoformat(), "end_exclusive": end.isoformat(),
            "end_inclusive": (end - dt.timedelta(days=1)).isoformat(), "label": label,
            "months": _months(start, end),
            "sql_filter": f"visit_date >= DATE '{start.isoformat()}' AND visit_date < DATE '{end.isoformat()}'",
            "notes": notes}
