"""The procedure: normalise the request, run the loop inside the budget, report the spend."""

import json
import os

from adapters.registry import select
from harness.budget import Budget
from harness.llm import Model
from harness.protocol import normalize, reply
from harness.tools import build, execute

DEFAULT_SYSTEM = (
    "You are a read-only IAM analyst running inside a container. Use the adapter capabilities "
    "first; use the shell only for what no capability covers. Never claim a fact you did not "
    "observe: every statement must come from a tool result in this conversation. If a capability "
    "is unavailable, say so plainly and name what would be needed. Finish with a short answer, "
    "no preamble."
)


def _agent():
    try:
        return AGENT  # injected by the packager
    except NameError:
        return {}


def _limits(agent):
    limits = dict(agent.get("budget") or {})
    for key in ("steps", "tool_calls", "tokens", "wall_seconds"):
        override = os.environ.get("HARNESS_" + key.upper())
        if override:
            limits[key] = int(override)
    return limits


def main(items):
    agent = _agent()
    budget = Budget(**_limits(agent))
    # The environment wins over the baked definition: an operator must be able to point an
    # already-packed agent at a different endpoint without repacking it, and a test must be
    # able to make it unreachable without editing the agent. Getting this backwards made a
    # hermetic test quietly reach the real model — it passed locally and timed out in CI.
    model = Model(base=os.environ.get("HARNESS_LLM_URL") or agent.get("llm_url") or None,
                  model=os.environ.get("HARNESS_MODEL") or agent.get("model") or None,
                  style=os.environ.get("HARNESS_LLM_STYLE") or agent.get("llm_style") or None)
    adapter, note = select(agent.get("permutation"))
    policy = agent.get("policy") or os.environ.get("HARNESS_POLICY") or "read_only"

    usable, reason = adapter.probe()
    banner = "[%s | permutation=%s (%s) | policy=%s | %s]" % (
        agent.get("name", "microharness"), adapter.name, "usable" if usable else reason,
        policy, note)

    messages = [{"role": "system", "content": (agent.get("system") or DEFAULT_SYSTEM) +
                                             "\n\n" + banner}]
    messages.extend(normalize(items))

    answer = ""
    error = ""
    while budget.take_step():
        try:
            message, usage = model.chat(messages, build(adapter, policy))
        except Exception as failure:
            error = "%s" % failure
            break
        budget.add_tokens(usage.get("tokens"))
        messages.append(message)
        calls = message.get("tool_calls") or []
        if not calls:
            answer = (message.get("content") or "").strip()
            break
        if budget.exhausted:
            answer = ""
            break
        for call in calls:
            if not budget.take_tool_call():
                break
            result = execute(call["name"], call["arguments"], adapter, policy)
            messages.append({"role": "tool", "tool_call_id": call["id"],
                             "content": result[:6000]})
        if budget.exhausted:
            break

    if error:
        body = "the harness could not complete this task: %s" % error
    elif answer:
        body = answer
    elif budget.exhausted:
        limit = budget.exhausted
        used = {"steps": budget.steps, "tool_calls": budget.tool_calls,
                "tokens": budget.tokens, "wall_seconds": budget.elapsed()}.get(limit)
        body = ("I stopped at the %s limit (%s of %s) before finishing: %d steps, %d tool calls."
                % (limit, used, budget.limits.get(limit), budget.steps, budget.tool_calls))
    else:
        body = "the loop ended without an answer"

    return reply(body + "\n\n--- usage: " + json.dumps(budget.usage()) + " ---")
