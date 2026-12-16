# Design

## Language

**Python 3.13, standard library only, for the harness and the adapters.** The reasons are
supply chain, not taste:

| Option | Run-time surface in the container | Distribution story |
| --- | --- | --- |
| Python (stdlib only) | the interpreter already present in the attested image | one file, sha256-pinned, no resolver |
| TypeScript/Node | node + a module tree | npm is the largest transitive surface available |
| Go | none (static binary) | excellent — but needs the image's agent protocol |
| Rust | none | excellent — slowest to iterate |

Python wins *for the procedural layer* because the python-agent image we already attest
(`ghcr.io/hal-fm/python-agent`, digest `sha256:b2c67bd0…`) ships the interpreter and runs a
script. Nothing is installed at run time, so the distribution is exactly one text file whose
hash goes into the agent template. The usual Python risk is `pip` and dynamic imports; the
first is absent by construction and the second is closed by the CI import audit
(`tests/test_supply_chain.py`), which parses every module's AST and fails on any import
outside an allowlist of stdlib modules.

Go becomes the right answer the day we need a **protocol-native image** (our own harness
implementing Diverge's agent handshake, so the image is `scratch` + one static binary). That
is a separate piece of work and it does not change the adapters, which are ordinary code.

Rule of thumb: **scripts for procedure, binaries only when we must own the protocol, and
never a package manager at run time.**

## The adapter pattern

An agent's procedure is written against *intents*, never against a vendor CLI.

```
capability                 linux                    aws                        keycloak
iam.whoami                 id                        sts get-caller-identity    token introspection
iam.list_principals        getent passwd             iam list-users             GET /users
iam.list_groups            getent group              iam list-groups            GET /groups
iam.list_privileged        sudo/wheel membership     attached policies          realm roles
iam.describe_access        sudoers + group chain     policy documents           role mappings
```

`Adapter` exposes `capabilities()` (JSON-schema tool definitions shown to the model),
`probe()` (is this permutation usable here?) and `call(capability, args)` (structured JSON
out). The registry picks a permutation from the agent definition or the environment and
validates it at start-up, so a misconfigured agent fails immediately with a clear message
instead of half-way through a task.

This is what makes "IAM as a Service" one agent with four permutations rather than four
agents that drift apart.

## The bundle gate

`bundles/manifest.json` names every external binary a capability may invoke:

```json
{"id": "aws-cli", "path": "aws", "sha256": null, "enabled": false,
 "provenance": "https://github.com/aws/aws-cli/releases", "license": "Apache-2.0",
 "reason": "binary not pinned; run factory/pin.py against a release asset and commit the hash"}
```

`bundles/verify.py` refuses to enable an adapter whose bundles are not pinned and present.
An unpinned binary is not an error to be logged later — it is a capability that does not
exist. Pinning is a deliberate act: fetch the release artifact, hash it, record the hash and
the URL it came from, re-verify on every run.

## How the container executes the bundle (verified, not documented)

These four facts came out of running it, and they shape the packager:

1. `input` is `[[{"type": "text", "text": "..."}], ...]` — messages, each a list of content blocks.
2. The **value of the last expression** is the reply, deserialized as a sequence. Returning a
   string fails with `invalid type: string, expected a sequence`.
3. The bundle is executed as `__main__`. Any `if __name__ == "__main__":` block therefore
   *runs*, and a `raise SystemExit` in it kills the turn before the entry point — the caller
   sees `EOF while parsing a value at line 1 column 0`. The packager strips those blocks.
4. Module-level code runs on every message, so modules must not open files, read credentials or
   do work at import time. `bundles/verify.py` reads nothing until asked, for this reason.

`tests/test_bundle_runtime.py` reproduces all four locally: it executes the packed bundle with
`__main__` set, a dead model endpoint, and asserts the process reaches its entry point.

## Budget

The budget is the unit of spend control:

- `steps` — model turns
- `tool_calls` — side effects attempted
- `tokens` — taken from the provider's `usage` block, not estimated
- `wall_seconds` — must sit under the caller's timeout

When a limit is hit the loop stops cleanly, says which limit, and still emits the usage line.
That is the shape a lease needs: the caller reads usage, decides to renew, and the harness
never silently exceeds what it was granted.

## What the loop deliberately does not do

- No streaming API surface yet (the container's reply is one text item).
- No cross-turn memory: each message is a fresh container unless a workspace volume is
  mounted. Persistence belongs to volumes, not to the harness.
- No vendor SDKs, ever. HTTP and subprocess are enough.
