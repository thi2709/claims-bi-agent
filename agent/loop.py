"""The agent: one Anthropic tool-calling loop over the tools, ending with an accepted submit_answer or submit_no_answer.

Environment: ANTHROPIC_API_KEY, ANTHROPIC_MODEL (default claude-haiku-5-5), optional ANTHROPIC_BASE_URL,
AGENT_MAX_STEPS (25), AGENT_TIME_BUDGET_S (105). No sampling settings: current models accept only the defaults.
"""
import json
import os
import time

from agent.prompt import system_prompt, user_message
from contract import log
from core.tools import TOOL_SPECS, Toolbox

MODEL = os.environ.get("ANTHROPIC_MODEL", "claude-haiku-5-5")
MAX_STEPS = int(os.environ.get("AGENT_MAX_STEPS", "25"))
TIME_BUDGET_S = float(os.environ.get("AGENT_TIME_BUDGET_S", "105"))
MAX_TOKENS = 16000


def _client():
    import anthropic
    return anthropic.Anthropic(max_retries=2)


def _tools():
    tools = [dict(t) for t in TOOL_SPECS]
    tools[-1]["cache_control"] = {"type": "ephemeral"}
    return tools


def answer_question(question: str, as_of: str, client=None) -> dict:
    t0 = time.time()
    tb = Toolbox(as_of, question)
    client = client or _client()
    system = [{"type": "text", "text": system_prompt(), "cache_control": {"type": "ephemeral"}}]
    messages = [{"role": "user", "content": user_message(question, tb.as_of)}]
    steps = 0

    for step in range(MAX_STEPS):
        remaining = TIME_BUDGET_S - (time.time() - t0)
        if remaining < 8:
            log("time budget exhausted")
            break
        steps = step + 1
        # tool_choice stays at its default (auto): a forced tool call skips the model's thinking, and some current
        # models reject forced tool use. Thinking counts against max_tokens, hence the headroom.
        resp = client.messages.create(model=MODEL, max_tokens=MAX_TOKENS, system=system, tools=_tools(),
                                      messages=messages, timeout=max(5, remaining - 3))
        messages.append({"role": "assistant", "content": resp.content})
        results = []
        for block in resp.content:
            if getattr(block, "type", None) != "tool_use":
                continue
            out = tb.call(block.name, dict(block.input or {}))
            results.append({"type": "tool_result", "tool_use_id": block.id, "content": json.dumps(out)[:40000]})
        if tb.final:
            break
        if not results:
            messages.append({"role": "user", "content": "Use the tools and finish with submit_answer or submit_no_answer."})
            continue
        if step >= MAX_STEPS - 3:
            results.append({"type": "text", "text": f"{MAX_STEPS - step - 1} step(s) left: finish with submit_answer or submit_no_answer now."})
        messages.append({"role": "user", "content": results})

    if not tb.final:
        return {"status": "unanswerable",
                "answer": "I could not complete a verified analysis within the step and time limits, so I am not giving a number.",
                "tables": [], "sql": [], "assumptions": [f"Stopped after {steps} steps."]}
    return dict(tb.final)
