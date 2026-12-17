# Purview: what this repo enforces, and what it hands to another layer

The rule: **this repo only enforces what it can prove from inside the repo.** Anything else is
named here and owned elsewhere — pretending to gate it would be worse than saying so, because a
half-enforced policy reads like a guarantee.

| Concern | Enforceable here? | Where it actually lives |
| --- | --- | --- |
| Third-party code at run time (`requirements`, pip at registration) | **Yes** | `factory/package.py` refuses the field; `tests/test_requirements_gate.py` |
| Only the standard library in shipped code | **Yes** | `tests/test_supply_chain.py` (AST import audit) |
| An external binary is the one we vetted | **Yes** | `bundles/manifest.json` + `bundles/verify.py`; no pin, no capability |
| Which runtime image an agent uses | **Yes** | digest pinned in `agent.json`; `factory/build_image.py --pin` |
| Nothing installable in the runtime image | **Yes** | `deploy/agent-t0.Containerfile`; proven by `packages: 0` |
| Image contents / known CVEs | **Yes, by report** | `factory/scan.py` → `sbom/` (+ CI drift check) |
| Non-root execution | **No** | provider: a `USER` line stops the container from starting (control test in `docs/BASE-IMAGE.md`) |
| Promoting a rebuilt digest into production | **No** | control plane: the rebuild re-pins and emits a receipt; who accepts the receipt is ERPNext's call |
| Which agent may act on which resource | **No** | Hyperdex / Matrix room state (later) |
| Retrieving a secret | **No** | OpenBao (bao) or AWS Secrets Manager (later) |
| Public exposure, quiet hours, publication | **No** | operational rule, not code |

## Why re-pinning is mechanical

An earlier draft proposed a human gate on digest promotion. That is unenforceable from here: the
same commit that builds the image also writes the pin, so a "gate" would be a comment. So the
rebuild **re-pins mechanically and writes a receipt** (digest, scan result, commit). If the
control plane wants promotion to require approval, it consumes the receipt and decides — the
repo stops pretending it can withhold its own output.

Same shape as running as root: the fix is a provider feature (a user setting that its proxy and
mounts honour), not a Dockerfile line, and not something a script here can assert.
