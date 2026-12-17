# Procedures: three languages, three jobs

Agents here are one of two things, and the language follows from which:

| Kind | Has a model? | Language | Why |
| --- | --- | --- | --- |
| **Procedure** | no | **bash** (`sh -eu`) | deterministic, auditable, cannot spend tokens or wander |
| **Microharness** | yes | **Python** (stdlib only) today, **Go** when we own the protocol | needs a tool loop, JSON, a budget |
| **Adapter** | n/a | the procedure's language, thin | wraps one provider's CLI or API |

The rule: **bash where there is no judgement, Python where there is a loop, Go where we must
own the runtime.**

## Why bash is a first-class agent language here

- It is already in every image, so a procedure adds **zero** new supply-chain surface.
- Exit code is the verdict and stdout is the report — no serializer, no schema, no budget
  accounting that could be wrong.
- A reviewer can read a 60-line procedure in a minute. That is the actual security control.
- It composes with the bundle gate: a procedure declares `requires: ["aws-cli"]` and the runner
  refuses to start it if the binary is unpinned.

What bash must not do: parse JSON (`jq` is not in the image and pinning it is a dependency),
hold a conversation, or decide anything. When a procedure starts needing `jq` and branching on
parsed fields, that is the signal to make it a small Python harness — the type system there is
the point.

## Shape of a procedure agent

```json
{
  "name": "host-inventory",
  "mode": "procedure",
  "requires": ["os-coreutils"],
  "wall_seconds": 60,
  "script_path": "procedures/host-inventory.sh",
  "image": {"digest": "sha256:…", "references": [{"registry": "ghcr.io", "name": "hal-fm/python-agent"}]}
}
```

`factory/package.py` embeds the script verbatim, appends `run_procedure(input)` as the entry
point, and hashes the result. The runner:

1. checks every declared bundle (refuse, don't warn);
2. runs `sh -eu` with a wall budget;
3. reports stdout, or the exit code plus the tail of stderr;
4. appends the usage line — for a procedure that is `steps: 0, tool_calls: 0, tokens: 0,
   elapsed_s, exit_code`.

Proving it (`agents/host-inventory`, in a Diverge container on the box):

```
== privileged_groups ==
  root(0):
  sudo(27):
== runtime ==
  python 3.13.15
  packages: 97
--- usage: {"steps":0,"tool_calls":0,"tokens":0,"elapsed_s":0.0,"exit_code":0,
            "budget":{"wall_seconds":60},"exhausted":null} ---
```

## Mutating procedures

Read-only is the default for both kinds. A mutating procedure needs, in order:

1. `"policy": "mutate"` in its definition (an explicit, reviewable line);
2. the control plane to require a human approval before dispatch — the HAL-fm pattern is
   ERPNext issuing the task and the receipt landing back in the ledger;
3. the procedure to be idempotent and to print what it changed, so the receipt is checkable.

Nothing in this repo dispatches a mutating procedure automatically, and it should stay that way
until the approval path exists end to end.
