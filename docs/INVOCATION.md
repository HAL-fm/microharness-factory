# Invocation: the coordinated hot potato

An agent owns **an intent**. It does not own a schedule, a retry policy, or a lease.

Something else invokes it, and that something else is one of two shapes:

- **a process** — deterministic automation, no inference: a timer, an alert rule, a probe that
  found a condition, a control-plane worker draining a queue;
- **a decision model** — an agent that concluded this intent is the next thing needed.

Either way the invocation is *conditional*: nobody calls `matrix-bridge` because it is 03:20, they
call it because a condition is true and a capability would answer it.

## What the agent does with the potato

It runs one bounded attempt inside its budget and returns a verdict. It never polls, never sleeps
and waits, never retries, and never renews its own lease — it cannot, and it should not be able to.

```
status   meaning                                 what the caller usually does
answered the intent was satisfied                record it, close the ticket
stopped  a budget limit (steps/tool_calls/       renew the budget as a *new* decision, or enqueue
         tokens/wall_seconds) hit first          for a later run, or escalate to a human
failed   the harness could not run at all        enqueue; this is an infrastructure fault, not a
         (endpoint refused, adapter raised)      judgement, so a retry may be right
empty    the loop ended without an answer        enqueue; treat as failed-with-contempt
```

The verdict appears twice, in the same shape:

- in the reply, as a final line — `--- outcome: {"status": "failed", "reason": ..., ...} ---`
- in the queue file at `HARNESS_HANDOFF`, appended as one JSON object per line, unless the run
  answered. **A failure is never dropped**; if no queue path is configured the reply line is still
  there, so the caller that invoked it has what it needs.

## Who decides renewal

The **process**, not the agent. Renewal is a new invocation with a fresh budget — or a refused one.
Two rules follow:

1. The agent's budget is a lease it cannot extend. When it stops, it says which limit it stopped
   at, and that is the whole of its input to the renewal decision.
2. Re-invocation is a policy decision, so it belongs where policy lives (the control plane), not in
   the loop. This is the same split as `docs/PURVIEW.md`: the repo enforces what it can prove.

## Why this is a hot potato, and not a chain of calls

Control alternates: deterministic process → model agent → deterministic process → model agent. Each
handoff carries a **record**, so nothing important lives in a conversation's memory. A run that
fails hands back a record a process can act on; a process that decides to continue hands in a prompt
and a budget. Neither side can accumulate hidden state the other cannot see, which is what makes it
safe to have many small agents instead of one large one.

It also settles what mutations look like. A read-only agent gathers evidence; a mutating procedure
executes with an approval receipt; a planner produces a plan and executes nothing, and the executor
consumes the plan. The model never sits in the write path, and no agent is both the witness and the
hand that moves.

## The surface that makes this honest

Tools are **denied by default**. An agent gets its declared intents and nothing else — no shell, no
file reads, no writes — unless its `agent.json` opts in explicitly:

```json
{"tools": {"shell": true}}
```

`capabilities_only: true` remains as the loud way to say "intents and nothing else". Both are
**build-time** properties, and the direction is one-way: the environment may tighten
(`HARNESS_CAPABILITIES_ONLY=1`, `HARNESS_POLICY=read_only`) and may never widen. `mutate` requires
the field in the build, so an operator who needs writes changes the definition and leaves a diff to
review. A boundary an environment variable can relax is not a boundary — which is why a
capabilities-only agent can touch a live homeserver without being able to `cat` a config holding an
appservice token, and why a prompt that produces a shell call anyway gets refused rather than
served.
