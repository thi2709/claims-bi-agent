"""The grader must fail wrong answers, not only pass right ones."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "eval"))
from run_eval import grade  # noqa: E402

FIG = {"expect_status": ["answered"], "compare": "figures"}


def ans(rows, status="answered"):
    return {"status": status, "tables": [{"columns": [], "rows": rows}]}


def test_scalar():
    assert grade(FIG, [[1766]], ans([[1766]]))[0]
    assert not grade(FIG, [[1766]], ans([[2404]]))[0]             # e.g. counting every version
    assert grade(FIG, [[100.004]], ans([[100.0]]))[0]             # within 0.01


def test_status():
    assert not grade(FIG, [[1]], ans([[1]], status="clarify"))[0]
    assert grade({"expect_status": ["declined"], "compare": "status_only"}, None, {"status": "declined"})[0]


def test_wrong_or_missing_figure_fails():
    gold = [["SG", 10.0], ["MY", 20.0]]
    assert not grade(FIG, gold, ans([["SG", 10.0], ["MY", 21.0]]))[0]
    assert not grade(FIG, gold, ans([["SG", 10.0]]))[0]                      # a group left out
    assert not grade(FIG, [[5.0], [5.0]], ans([[5.0]]))[0]                   # each figure needs its own cell


def test_only_first_table_counts():
    a = {"status": "answered", "tables": [{"rows": [[1]]}, {"rows": [[1766]]}]}
    assert not grade(FIG, [[1766]], a)[0]


def test_tolerance_matching_is_order_independent():
    gold = [["SG", 82.37972873223842], ["MY", 82.36846802515093], ["ID", 81.79921560069553]]
    got = [["ID", 81.8], ["MY", 82.37], ["SG", 82.38]]
    assert grade(FIG, gold, ans(got))[0]
    assert grade(FIG, list(reversed(gold)), ans(got))[0]


def test_labels_layout_and_extra_columns_are_free():
    gold = [["2026-05", "SG", 36440.36, 463], ["2026-05", "MY", 21337.64, 293]]
    long_names = [["2026-05", "Singapore", 463, 36440.36, 78.70], ["2026-05", "Malaysia", 293, 21337.64, 72.82]]
    wide = [["2026-05", 463, 293, 36440.36, 21337.64]]
    assert grade(FIG, gold, ans(long_names))[0]
    assert grade(FIG, gold, ans(wide))[0]
    assert not grade(FIG, gold, ans([["2026-05", 463, 293, 36440.36, 21000.00]]))[0]
