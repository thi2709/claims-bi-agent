"""Brief section 7.1: every figure reported goes in `tables`. A number in the answer text must appear in one of the
answer's tables (main or supporting), at the precision written, or inside one of their labels (e.g. 'Clinic 1').

Not figures: dates and years, list numbering, the N of "top N", window lengths ("12 months"), and numbers that are
already in the question.
"""
import re

from core.compare import num

_DATE = re.compile(r"\d{4}-\d{2}(?:-\d{2})?(?:[T ][\d:]+)?")
_SKIP = [re.compile(p, re.I) for p in (
    r"(?m)^\s*\d+[.)]\s",
    r"\btop\s+\d+\b",
    r"\b\d+\s+(?:complete\s+)?(?:calendar\s+)?(?:months?|days?|weeks?|years?|quarters?)\b",
    r"\b(?:19|20|21)\d{2}\b",
    r"\bT-\d\b",
    r"\bQ[1-4]\b",
)]
_NUM = re.compile(r"(?<![\w.])-?\d{1,3}(?:,\d{3})+(?:\.\d+)?(?!\w)|(?<![\w.,])-?\d+(?:\.\d+)?(?!\w)")


def text_figures(text: str, question: str = "") -> list:
    t = _DATE.sub(" ", text or "")
    for p in _SKIP:
        t = p.sub(" ", t)
    asked = {m.group().replace(",", "") for m in _NUM.finditer(question or "")}
    return [m.group() for m in _NUM.finditer(t) if m.group().replace(",", "") not in asked]


def _in_tables(figure: str, tables: list) -> bool:
    x = float(figure.replace(",", ""))
    d = len(figure.split(".")[1]) if "." in figure else 0
    token = re.compile(r"(?<![\w.])" + re.escape(figure) + r"(?!\w)")
    for t in tables:
        for row in t.get("rows") or []:
            for v in row:
                f = num(v)
                if f is not None and abs(round(f, d) - x) < 10 ** -d / 2 + 1e-9:
                    return True
                if isinstance(v, str) and token.search(v):
                    return True
    return False


def unreported(text: str, tables: list, question: str = "") -> list:
    return list(dict.fromkeys(f for f in text_figures(text, question) if not _in_tables(f, tables)))
