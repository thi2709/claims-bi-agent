"""The agent: one Anthropic tool-calling loop over the tools, ending with an accepted write_answer (after submit_analysis) or submit_no_answer.

Environment: ANTHROPIC_API_KEY, ANTHROPIC_MODEL (default claude-haiku-5-5), optional ANTHROPIC_BASE_URL,
AGENT_MAX_STEPS (25), AGENT_TIME_BUDGET_S (110). No sampling settings: current models accept only the defaults.

Time: one deadline, AGENT_TIME_BUDGET_S after run_agent.py starts (the brief allows 2 minutes; the rest is margin for
startup and output). Only the code watches the clock: each model call may use the time left, the API client does not
retry on its own, the loop retries a failed call while time is left, and no new step starts in the last STOP_S
seconds. The agent sees one plain line, "finish now", when time or steps are nearly used up.
"""
import json
import os
import time

from agent.prompt import system_prompt, user_message
from contract import log
from core.tools import TOOL_SPECS, Toolbox

MODEL = os.environ.get("ANTHROPIC_MODEL", "claude-haiku-5-5")
MAX_STEPS = int(os.environ.get("AGENT_MAX_STEPS", "25"))
TIME_BUDGET_S = float(os.environ.get("AGENT_TIME_BUDGET_S", "110"))
STOP_S = 10                 # no new step with less time left than this (a step takes about 3-5 s)
FINISH_NOW_S = 25           # say "finish now" with this much time left ...
FINISH_NOW_STEPS = 3        # ... or this many steps left
MAX_TOKENS = 16000
FINISH_NOW = "Finish now: submit_analysis then write_answer, or submit_no_answer."


def _client():
    import anthropic
    return anthropic.Anthropic(max_retries=0)          # retries are the loop's decision, inside the deadline


def _retryable(e) -> bool:
    """Network trouble, timeouts, rate limits and server errors are worth another try; a bad request is not."""
    import anthropic
    if isinstance(e, (anthropic.APIConnectionError, anthropic.RateLimitError, anthropic.InternalServerError)):
        return True
    return isinstance(e, anthropic.APIStatusError) and e.status_code >= 500


def _tools():
    tools = [dict(t) for t in TOOL_SPECS]
    tools[-1]["cache_control"] = {"type": "ephemeral"}
    return tools


def answer_question(question: str, as_of: str, client=None, started_at: float = None) -> dict:
    deadline = (started_at or time.time()) + TIME_BUDGET_S
    left = lambda: deadline - time.time()
    tb = Toolbox(as_of, question)
    client = client or _client()
    system = [{"type": "text", "text": system_prompt(), "cache_control": {"type": "ephemeral"}}]
    messages = [{"role": "user", "content": user_message(question, tb.as_of)}]
    steps = 0

    for step in range(MAX_STEPS):
        if left() < STOP_S:
            log("time budget exhausted")
            break
        steps = step + 1
        # tool_choice stays at its default (auto): a forced tool call skips the model's thinking, and some current
        # models reject forced tool use. Thinking counts against max_tokens, hence the headroom.
        try:
            resp = client.messages.create(model=MODEL, max_tokens=MAX_TOKENS, system=system, tools=_tools(),
                                          messages=messages, timeout=max(1.0, left()))
        except Exception as e:
            if not _retryable(e):
                raise
            log(f"model call failed ({type(e).__name__}); retrying while time is left")
            time.sleep(min(1.0, max(0.0, left() - STOP_S)))
            continue
        messages.append({"role": "assistant", "content": resp.content})
        results = []
        for block in resp.content:
            if getattr(block, "type", None) != "tool_use":
                continue
            out = tb.call(block.name, dict(block.input or {}))
            results.append({"type": "tool_result", "tool_use_id": block.id, "content": json.dumps(out)[:40000]})
        if tb.final:
            break
        finish_now = left() < FINISH_NOW_S or step >= MAX_STEPS - FINISH_NOW_STEPS
        if not results:
            messages.append({"role": "user", "content": FINISH_NOW if finish_now else
                             "Use the tools and finish: submit_analysis then write_answer, or submit_no_answer."})
            continue
        if finish_now:
            results.append({"type": "text", "text": FINISH_NOW})
        messages.append({"role": "user", "content": results})

    if not tb.final:
        return {"status": "unanswerable",
                "answer": "I could not complete a verified analysis within the step and time limits, so I am not giving a number.",
                "tables": [], "sql": [], "assumptions": [f"Stopped after {steps} steps."]}
    return dict(tb.final)
