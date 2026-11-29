"""Figure comparison used by the evaluation grader (eval/run_eval.py).

Only figures are graded. Labels, column names, layout (long or wide) and extra columns are free (brief section 7.1),
so every number of the expected table must appear in the answer table, each matched to a different cell, within
a rounding tolerance. Not graded: which label a figure sits under, extra rows, row order.
"""
import math

TOL_ABS, TOL_REL = 0.01, 1e-6


def num(v):
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return None if math.isnan(v) else float(v)
    try:
        return float(str(v).replace(",", ""))
    except (TypeError, ValueError):
        return None


def close(a, b):
    return math.isclose(a, b, rel_tol=TOL_REL, abs_tol=TOL_ABS)


def missing_figures(expected_rows, answer_rows):
    """Expected numbers with no matching answer cell. Both sides are sorted and paired in one pass, which finds a
    match for every expected number whenever one exists."""
    exp = sorted(x for r in expected_rows for x in map(num, r) if x is not None)
    got = sorted(x for r in answer_rows for x in map(num, r) if x is not None)
    missing, j = [], 0
    for e in exp:
        while j < len(got) and got[j] < e and not close(got[j], e):
            j += 1
        if j < len(got) and close(got[j], e):
            j += 1
        else:
            missing.append(e)
    return missing
