"""A scripted stand-in for the Anthropic Messages API, to test the loop end to end without an API key.

    python tests/fake_anthropic.py 8765 &
    ANTHROPIC_BASE_URL=http://127.0.0.1:8765 ANTHROPIC_API_KEY=fake python run_agent.py --question ... --as-of ...

The script picks a scenario from the question text and answers by turn number. It tests plumbing, not intelligence.
"""
import json, sys
from http.server import BaseHTTPRequestHandler, HTTPServer


def tool(name, inp, n):
    return {"type": "tool_use", "id": f"toolu_{n}", "name": name, "input": inp}


SUB = {"base_key": ["drug_id"], "shape": {"kind": "scalar"},
       "parts": [{"part": "population", "value": "every row of the drug table", "source": "assumed"}]}
SQL = "WITH base AS (SELECT drug_id FROM drug) SELECT count(*) AS drugs FROM base"


def script(question, turn):
    q = question.lower()
    if "delete" in q:
        return [tool("submit_no_answer", {"status": "declined", "answer": "Read-only: I can't delete data."}, turn)]
    if "loop forever" in q:
        return [tool("resolve_period", {"kind": "last_month"}, turn)]
    steps = [tool("get_schema", {}, turn),
             tool("audit", {"tables": ["drug"]}, turn),
             tool("run_sql", {"sql": SQL, "purpose": "count drugs"}, turn)]
    if "bad submit" in q:
        steps.append(tool("submit_answer", {"status": "answered", "answer": "200", "main_table": {"query_id": "q1"}, "dq_log": []}, turn))
    steps.append(tool("submit_answer", {"status": "answered", "answer": "There are 200 drugs in the drug table.",
                                          "main_table": {"query_id": "q1"}, "dq_log": [], **SUB}, turn))
    return [steps[min(turn, len(steps) - 1)]]


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        msgs = body["messages"]
        first = msgs[0]["content"] if isinstance(msgs[0]["content"], str) else json.dumps(msgs[0]["content"])
        turn = sum(1 for m in msgs if m["role"] == "assistant")
        question = first.split("Question:", 1)[-1]
        content, stop = script(question, turn), "tool_use"
        out = {"id": "msg_fake", "type": "message", "role": "assistant", "model": body["model"], "content": content,
               "stop_reason": stop, "stop_sequence": None, "usage": {"input_tokens": 10, "output_tokens": 10}}
        data = json.dumps(out).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


if __name__ == "__main__":
    HTTPServer(("127.0.0.1", int(sys.argv[1])), H).serve_forever()
