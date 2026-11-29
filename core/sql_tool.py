"""The one SQL entry point. The agent's run_sql tool and run_sql.py both call execute_sql."""
import threading

from core import db, guard

QUERY_TIMEOUT_S = 30
MAX_ROWS = 10000          # hard cap on what is fetched; the tool shows the model at most 200


class Session:
    """One connection per agent call (or per run_sql.py call)."""

    def __init__(self):
        self.con = db.connect()
        self.tables = db.object_names(self.con)

    def execute(self, sql: str) -> dict:
        stmt = guard.check(sql, self.tables)
        timer = threading.Timer(QUERY_TIMEOUT_S, self.con.interrupt)
        timer.start()
        try:
            cur = self.con.execute(stmt)
            columns = [d[0] for d in cur.description]
            rows = cur.fetchmany(MAX_ROWS + 1)
        except Exception as e:
            if "interrupt" in str(e).lower():
                raise RuntimeError(f"query cancelled after {QUERY_TIMEOUT_S}s")
            raise
        finally:
            timer.cancel()
        truncated = len(rows) > MAX_ROWS
        return {"columns": columns, "rows": [list(r) for r in rows[:MAX_ROWS]], "truncated": truncated}


_default = None


def execute_sql(sql: str, session: Session = None) -> dict:
    global _default
    if session is None:
        if _default is None:
            _default = Session()
        session = _default
    return session.execute(sql)
