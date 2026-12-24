"""The procedure: normalise the request, run the loop inside the budget, report the spend."""

import json
import os

from adapters.registry import select
from harness.budget import Budget
from harness.decode import cut_repetition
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


def _surface(agent):
    """Non-capability tools this agent was built with -- denied unless the build opted in.

    Deny is the default because the alternative, a permissive default, means an agent nobody
    reviewed gets a shell on a live homeserver. `capabilities_only` stays as the explicit way to
    say "nothing but intents", and the environment may only ever *tighten* this: a boundary an
    environment variable can widen is not a boundary.
    """
    if os.environ.get("HARNESS_CAPABILITIES_ONLY") or agent.get("capabilities_only"):
        return {"shell": False, "read_file": False, "write_file": False}
    return agent.get("tools") or {}


def _policy(agent):
    """Mutate is a build-time decision, never a runtime one.

    The environment may tighten to read_only (an operator wants a dry run) but never widen to
    mutate: whoever needs writes changes the agent definition, which leaves a diff to review.
    """
    policy = agent.get("policy") or "read_only"
    if os.environ.get("HARNESS_POLICY") == "read_only":
        return "read_only"
    return policy


def _hand_off(record):
    """A failed run is never dropped: if a queue path is configured, the record is appended to it.

    The harness does not retry, renew or reschedule -- that decision belongs to the process that
    invoked it. This is only the durable note that says "come back to me".
    """
    path = os.environ.get("HARNESS_HANDOFF")
    if not path or record["status"] == "answered":
        return
    try:
        with open(path, "a") as handle:
            handle.write(json.dumps(record) + "\n")
    except OSError:
        pass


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
    policy = _policy(agent)
    allow = _surface(agent)

    usable, reason = adapter.probe()
    banner = "[%s | permutation=%s (%s) | policy=%s | %s]" % (
        agent.get("name", "microharness"), adapter.name, "usable" if usable else reason,
        policy, note)

    messages = [{"role": "system", "content": (agent.get("system") or DEFAULT_SYSTEM) +
                                             "\n\n" + banner}]
    messages.extend(normalize(items))

    answer = ""
    error = ""
    seen = {}
    while budget.take_step():
        try:
            message, usage = model.chat(messages, build(adapter, policy, allow))
        except Exception as failure:
            error = "%s" % failure
            break
        budget.add_tokens(usage.get("tokens"))
        messages.append(message)
        calls = message.get("tool_calls") or []
        if not calls:
            answer = cut_repetition((message.get("content") or "").strip())
            break
        if budget.exhausted:
            answer = ""
            break
        for call in calls:
            if not budget.take_tool_call():
                break
            # A small model that repeats a call it has already made is not gathering information;
            # it has lost the thread. Re-running the same call spends the budget to learn what the
            # conversation already says, so the second one is answered with a steering message and
            # the third ends the run with a reason instead of a timeout.
            signature = json.dumps([call.get("name"), call.get("arguments")],
                                   sort_keys=True, default=str)
            seen[signature] = seen.get(signature, 0) + 1
            if seen[signature] >= 3:
                error = ("the same tool call was repeated %d times without new information: %s"
                         % (seen[signature], call.get("name")))
                break
            if seen[signature] == 2:
                messages.append({"role": "user", "content": (
                    "You already called %s with exactly these arguments, and the result is above. "
                    "Do not call it again: use what it returned, call something different, or "
                    "answer the question." % call.get("name"))})
                continue
            result = execute(call["name"], call["arguments"], adapter, policy, allow)
            messages.append({"role": "tool", "tool_call_id": call["id"],
                             "content": cut_repetition(result)[:6000]})
        if error or budget.exhausted:
            break

    if error:
        status, reason = "failed", error
        body = "the harness could not complete this task: %s" % error
    elif answer:
        status, reason = "answered", ""
        body = answer
    elif budget.exhausted:
        status, reason = "stopped", budget.exhausted
        limit = budget.exhausted
        used = {"steps": budget.steps, "tool_calls": budget.tool_calls,
                "tokens": budget.tokens, "wall_seconds": budget.elapsed()}.get(limit)
        body = ("I stopped at the %s limit (%s of %s) before finishing: %d steps, %d tool calls."
                % (limit, used, budget.limits.get(limit), budget.steps, budget.tool_calls))
    else:
        status, reason = "empty", "the loop ended without an answer"
        body = "the loop ended without an answer"

    # The caller is a process with no inference in it, and it decides what happens next: renew
    # the lease, enqueue for another run, or escalate to a human. It needs a verdict in a fixed
    # shape rather than prose to parse, so the outcome is a machine-readable line of its own.
    record = {"status": status, "reason": reason, "agent": agent.get("name", "microharness"),
              "steps": budget.steps, "tool_calls": budget.tool_calls}
    _hand_off(record)
    return reply(body + "\n\n--- usage: " + json.dumps(budget.usage())
                 + " ---\n--- outcome: " + json.dumps(record) + " ---")
