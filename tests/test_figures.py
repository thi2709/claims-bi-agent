"""Brief 7.1: every figure reported goes in tables."""
from core.figures import unreported

T = [{"columns": ["specialty", "visits"], "rows": [["General Practice", 16169], ["Harbour Family Clinic 1", 273197.54]]}]


def test_figures_in_tables_pass():
    assert unreported("General Practice leads with 16,169 visits; Harbour Family Clinic 1 has SGD 273,197.54.", T) == []
    assert unreported("About 273,198 SGD.", T) == []                         # the table value at the precision written


def test_figures_missing_from_tables_fail():
    assert unreported("General Practice 16,169; Dermatology 5,372.", T) == ["5,372"]
    assert unreported("Unknown would be about 12,000.", T) == ["12,000"]     # an approximation is not the table value


def test_dates_years_windows_and_question_numbers_are_not_figures():
    text = ("1. In October 2026 (2026-10-01 to 2026-10-31), over the last 12 months and the top 10, "
            "data complete to T-1 in Q3.")
    assert unreported(text, [], question="Top 10 providers, last 12 months?") == []


def test_stray_trailing_quote_is_removed():
    from core.tools import Toolbox
    tb = Toolbox("2026-11-30", "q")
    r = tb.call("run_sql", {"sql": 'SELECT count(*) AS n FROM drug"'})
    assert r["rows"] == [[200]] and "stray double quote" in r["note"]
    r = tb.call("run_sql", {"sql": 'SELECT drug_id AS "id" FROM drug ORDER BY "id"'})      # balanced quotes untouched
    assert "error" not in r and "stray" not in r.get("note", "")
