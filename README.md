# microharness-factory

Microharnesses: agent behaviour expressed as one small, auditable script that owns the
procedural loop, with a clean adapter layer per provider. Distribution security comes from
what the script is *made of*, not from trusting a vendor bundle.

Status: v0 — the loop, the adapter interface, the bundle gate and the packager work; one
adapter (Linux IAM) is enabled end to end. Everything else is declared and disabled until
its binary is pinned.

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
