"""Contract command 2:  python run_sql.py --sql "SELECT count(*) FROM claim"   (prints one JSON object)"""
import sys as _sys
if _sys.version_info < (3, 10):
    _sys.exit("Python 3.10+ is required (found %d.%d). See README: Setup." % _sys.version_info[:2])

import argparse

from contract import to_json
from core.sql_tool import Session


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sql", required=True)
    a = ap.parse_args()
    try:
        res = Session().execute(a.sql)
        out = {"ok": True, "columns": res["columns"], "rows": res["rows"]}
    except Exception as e:
        out = {"ok": False, "error": str(e)[:300]}
    print(to_json(out))


if __name__ == "__main__":
    main()
