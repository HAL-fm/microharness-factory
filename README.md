# microharness-factory

Microharnesses: agent behaviour expressed as one small, auditable script that owns the
procedural loop, with a clean adapter layer per provider. Distribution security comes from
what the script is *made of*, not from trusting a vendor bundle.

Status: v0 — the loop, the adapter interface, the bundle gate, the packager and deterministic
procedures work; one adapter (Linux IAM) is enabled end to end.

Two kinds of agent, two languages ([docs/PROCEDURES.md](docs/PROCEDURES.md)):

| Kind | Model? | Language | Example |
| --- | --- | --- | --- |
| procedure | no | bash (`sh -eu`) | `agents/host-inventory` — exit code is the verdict, tokens 0 |
| microharness | yes | Python, stdlib only | `agents/iam-service` — adapter capabilities, budgeted loop |

The base image is the attestation unit and is currently too large to trust
([docs/BASE-IMAGE.md](docs/BASE-IMAGE.md): 138 MB, 97 packages, runs as root, ships apt/dpkg/pip).

## Why this exists

The supply chain is the vulnerable part of every agent distribution: a vendor image drags a
package manager, a transitive tree, and a version you cannot audit. A microharness inverts
that. It is:

- **one file** — the whole procedure, readable in a sitting, sha256 recorded in the agent
  template that runs it;
- **stdlib-only** — no `pip`, no `npm`, nothing resolved at run time; CI fails the build if
  an import leaves the standard library allowlist;
- **adapter-shaped** — a capability like `iam.list_principals` has one meaning and many
  implementations (AWS, GCP, Keycloak, Linux). The procedure never learns a provider's
  CLI quirks; the adapter does;
- **bundle-gated** — any external binary it may call must be named in
  `bundles/manifest.json` with a sha256. No pin, no capability: `verify.py` refuses to
  enable the adapter rather than run an unpinned tool.

## The service: factoryd

`factory/factoryd.py` is a loopback service over those same scripts, so a UI can
forge an agent without blocking on a build. Each action becomes a *job*: the
request is accepted at once with an id, the script runs in a thread, and its
output is kept as lines the caller reads back.

```bash
python3 factory/factoryd.py --port 8790          # 127.0.0.1 only
python3 factory/factoryd.py --port 8790 --verbose # and log every request
```

| endpoint | what it does |
| --- | --- |
| `GET /api/health` | version, repository root, the session, job count, queue path, and each agent's last template |
| `GET /api/pointers` | where each agent's forge last landed, and what it replaced |
| `GET /api/agents` | each agent: kind, permutation, policy, bundle digest, packed, template |
| `GET /api/jobs` | every job, newest first, without its lines |
| `POST /api/jobs` | `{"kind": "pack", "params": {"name": "iam-service"}}` → `{"id": "…"}` |
| `GET /api/jobs/<id>` | state, exit code, argv, and the last lines |
| `POST /api/jobs/<id>/cancel` | terminate the script |
| `GET /api/handoff` | the `HARNESS_HANDOFF` JSONL queue |
| `GET /api/receipts` | attestation receipts on disk |

The kinds are `pack`, `test`, `pull`, `scan`, `publish`, `attest` and `deploy`, and each
builds the same argv a person would type. **It is not a shell**: an unknown kind
is refused by name, an agent name is checked against `agents/` and refused if it
is not a plain name, and nothing lets a request choose a script of its own.

`deploy` reads `agents/<name>/dist/template.json`, drops the `type` member the
CLI does not take, and runs `diverge run agents templates create` with it, so a
deploy is the same request a person would paste.

It runs loopback-only because it executes the factory's scripts; if it ever
leaves `127.0.0.1`, it needs a token and an operator, not just a firewall rule.

**The session.** A job runs in one repository, on one branch. `/api/health`
reports that session — repo, branch, head, and how many files differ — and a
submission that names a different `branch`, `head` or `repo` is refused with
`409`, so a job never lands on a tree the caller is not looking at.

**The watchdog.** Each kind has a wall limit (`pack` 600s, `test` 900s, `scan`
and `publish` 1800s, `attest` 900s, `deploy` 600s) and every job has an idle
limit: a script that has printed nothing for 300s is not working. A job stopped
either way reports `timed_out` with `wall` or `idle`, and its last line says so.
`FACTORYD_WALL_SECONDS`, `FACTORYD_IDLE_SECONDS` and `FACTORYD_GRACE_SECONDS`
override them, which is how the limits are tested without waiting.

**The pointers.** A template's id is a hash of its image and arguments, so a
changed bundle already deploys as a new template — an unchanged one answers
`{"exists": id}` and a new one `{"created": id}`. What the forge could not say
was *which template came before*, so `deploy` records a pointer in
`~/.local/state/microharness/templates.jsonl` (`agent`, `template`, `branch`,
`supersedes`) and tags the previous template `superseded`. Deploying an old
bundle again clears that tag from the template that returns, because a template
can be current twice.

**Scanning needs a local image.** `scan.py` reads a local image; a published
digest that podman does not hold fails with `no local image … build it first`.
So scanning a remote image is a *pull*, then a scan — and `pull` takes a full
reference, `ghcr.io/hal-fm/agent-t0@sha256:…`, because a bare digest is not
something podman can resolve. After pulling, the job reads the digest back out
of the store (`local: true, digest: sha256:…`) rather than trusting the pull's
own report. Attest needs the image local for the same reason, so one pull makes
scan *and* attest possible.

**The store is pinned.** Jobs run with `XDG_DATA_HOME=~/.local/share` and
`XDG_CONFIG_HOME=~/.config` unless `FACTORYD_PODMAN_DATA_HOME` says otherwise,
because a service inherits its parent's XDG dirs — and a shell with a different
`XDG_DATA_HOME` gives podman a different, usually empty, store where a pull
lands somewhere no scan will look.

## Layout

```
harness/      the runtime: protocol, model clients, tools, budget, loop
adapters/     base interface + registry + one module per provider permutation
bundles/      manifest.json (pinned binaries) + verify.py (the gate)
factory/      package.py (single-file bundle + sha256 + template JSON), scaffold.py (new agent)
agents/       one directory per agent: prompt, definition, packed artifact
tests/        stdlib unittest; CI runs these plus the import audit
```

## Build and run

```bash
python3 factory/package.py agents/iam-service          # → agents/iam-service/dist/*.py + template.json
python3 -m unittest discover -s tests -v               # 0 dependencies
python3 bundles/verify.py                              # every enabled adapter's bundles must be pinned
```

Pack a template into Diverge (the image is the attested python-agent bundle):

```bash
diverge run agents templates create "$(cat agents/iam-service/dist/template.json)"
diverge run agents create '{"template":"<id>","name":"iam-service"}'
diverge run agents message --watch '{"agent":{"name":"iam-service"},"type":"chat","content":[{"type":"text","text":"Who are the privileged users on this host?"}]}'
```

## The contract the harness speaks

Inside the agent container the runtime hands the script a variable `input`:

```
[[{"type": "text", "text": "..."}], ...]        # messages, each a list of content blocks
```

The script's last expression is the reply:

```
[{"type": "assistant_text_content", "text": "..."}]
```

A reply always ends with a machine-readable usage line so the caller can account for the
work and decide whether to renew the budget:

```
--- usage: {"steps":3,"tool_calls":4,"tokens":1180,"elapsed_s":9.4,"budget":{"steps":8,...},"exhausted":false} ---
```

## Policy

`POLICY=read_only` (default) blocks mutating verbs before they reach the shell; `mutate`
allows them. This is a guardrail for the model, not a security boundary — the container is
the boundary. Adapters are read-only in v0 by construction.
