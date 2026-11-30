"""Contract command 1:  python run_agent.py --question "..." --as-of 2026-11-30   (prints one JSON object)"""
import time as _time
STARTED_AT = _time.time()                       # the agent's time budget counts from here, imports included
import sys as _sys
if _sys.version_info < (3, 10):
    _sys.exit("Python 3.10+ is required (found %d.%d). See README: Setup." % _sys.version_info[:2])

import argparse, traceback

from contract import log, to_json


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--question", required=True)
    ap.add_argument("--as-of", required=True)
    a = ap.parse_args()
    try:
        from agent.loop import answer_question
        result = answer_question(a.question, a.as_of, started_at=STARTED_AT)
    except Exception as e:                      # always emit valid JSON, but keep the traceback on stderr
        log(traceback.format_exc())
        result = {"status": "unanswerable", "answer": f"Internal error: {e}", "tables": [], "sql": [], "assumptions": []}
    print(to_json(result))


if __name__ == "__main__":
    main()
