"""End-to-end loop test against the scripted fake Messages API (no API key, no model intelligence)."""
import json, os, socket, subprocess, sys, time
from pathlib import Path
import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def fake_api():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    p = subprocess.Popen([sys.executable, str(ROOT / "tests" / "fake_anthropic.py"), str(port)])
    time.sleep(0.8)
    yield f"http://127.0.0.1:{port}"
    p.terminate()


def run(question, base_url, tmp_path, **env):
    e = dict(os.environ, ANTHROPIC_BASE_URL=base_url, ANTHROPIC_API_KEY="fake", TRACE_FILE=str(tmp_path / "t.jsonl"), **env)
    p = subprocess.run([sys.executable, "run_agent.py", "--question", question, "--as-of", "2026-11-30"],
                       capture_output=True, text=True, cwd=ROOT, env=e, timeout=60)
    return json.loads(p.stdout), tmp_path / "t.jsonl"


def test_answer_contract_and_trace(fake_api, tmp_path):
    r, trace = run("How many drugs are in the drug table?", fake_api, tmp_path)
    assert r["status"] == "answered" and r["tables"][0]["rows"] == [[200]] and r["sql"]
    assert set(r) == {"status", "answer", "tables", "sql", "assumptions"}          # exactly the brief's fields
    kinds = [json.loads(l)["type"] for l in open(trace)]
    assert kinds.count("tool_call") == kinds.count("tool_result") >= 3


def test_invalid_submit_is_bounced_then_fixed(fake_api, tmp_path):
    r, _ = run("bad submit test", fake_api, tmp_path)
    assert r["status"] == "answered" and r["tables"][0]["rows"] == [[200]]


def test_step_limit_gives_honest_status(fake_api, tmp_path):
    r, _ = run("loop forever", fake_api, tmp_path, AGENT_MAX_STEPS="3")
    assert r["status"] == "unanswerable" and r["tables"] == []
