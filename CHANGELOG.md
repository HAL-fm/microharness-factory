# Changelog

## Unreleased — the factory gets a service

- **`factory/factoryd.py`**: a loopback service over the factory's own scripts.
  Each action is a job — accepted at once with an id, run in a thread, output kept as
  lines — because a build takes minutes and a UI cannot wait on it. Kinds are `pack`,
  `test`, `scan`, `publish`, `attest`, `deploy`; an unknown kind or an agent name that is
  not a plain name in `agents/` is refused by name. Endpoints in the README.
- **`deploy/factoryd.service`**: a user unit for it, loopback only.
- The console's `mesh://factory` surface now carries the Workbench: per-agent Pack and
  Deploy, the suite, scan and publish as jobs, a job list with live output, the
  `HARNESS_HANDOFF` queue and the receipts.

## 0.2.1 — bases pinned, builds reproducible, and a stated attestation shape

- **Both base images are pinned by digest** in `deploy/agent-t0.Containerfile`
  (`ghcr.io/hal-fm/python-agent@sha256:b2c67bd9…`, `docker.io/library/busybox@sha256:cbf412bc…`).
  A moving tag could previously give two builders two different trees.
- **Reproducibility proven, not assumed**: `factory/repro.py` builds the recipe twice with
  `--no-cache --timestamp 0 --rewrite-timestamp` and compares id, size and all 26 layer digests —
  identical. Given a builder that can pin timestamps, the recipe is deterministic.
- **What still blocks cross-builder equality**: the provider's build request takes no flags, so a
  provider build always carries a "now" timestamp. Upstream ask, same category as non-root.
- `docs/ATTESTATION.md` answers the identity question: GitHub OIDC (keyless via Fulcio/cosign)
  works for anything built in Actions and cannot identify a provider build; the Diverge ledger is
  a better transparency log than public Rekor for private infrastructure; and a cross-signature
  honestly means "two builds, agreed inputs" until digests can agree too.
- `ghcr.io/hal-fm/agent-t0:0.2.1` published (own CPython, gate green), private and linked.
- **Tools are denied by default.** An agent gets its declared intents and nothing else: shell, file
  reads and writes must each be opted into in `agent.json` (`"tools": {"shell": true}`), because a
  tool nobody asked for is a capability nobody reviewed. `capabilities_only: true` stays as the loud
  form. The environment may only *tighten*: `HARNESS_CAPABILITIES_ONLY=1` and `HARNESS_POLICY=read_only`
  are honoured, while widening the policy to `mutate` or the surface to include a shell is impossible
  from the environment — `mutate` requires the build field. Refusals fire at call time as well as
  being absent from the tool list (`tests/test_tool_surface.py`, `tests/test_boundaries.py`).
  Every run now ends with `--- outcome: {...} ---` (`answered` / `stopped` / `failed` / `empty`), and
  a non-answering run appends the same record to `HARNESS_HANDOFF` so a failure is never dropped.
  The agent never renews or retries; renewal is the invoking process's decision. See
  `docs/INVOCATION.md`.
- **Receipts are signed and tamper-evident.** `factory/attest.py` signs a statement over the content
  manifest with `ssh-keygen -Y sign` (namespace `hal-fm-attest`, key 0600), writes
  `receipts/<stamp>-<name>.json` plus `.sig` and the public key, and verifies before it reports
  success. Flipping one field fails verification; `--recheck` recomputes the manifest so a valid
  signature over a stale claim is caught too. OpenBao Transit replaces the key file without changing
  the statement.
- **Single identity reached.** `ghcr.io/hal-fm/agent-t0:0.2.1` is public, the provider fetches it by
  digest (`references: [ghcr.io/hal-fm/agent-t0]`) and runs it — verified: an agent on the published
  digest reports `python 3.13.18`. Both agents are pinned to the published digest, so `agent.json`
  names the same bytes ghcr serves and the cross-signature can claim identity rather than
  equivalence. Two untagged manifests still need `delete:packages` to remove.

## 0.2.0 — the runtime stops shipping a userland

**Runtime image (`deploy/agent-t0.Containerfile`)**

- New T0 image built on a Diverge provider into its Store: **20,384,455 B (19.4 MiB)** versus
  146,620,487 B for the vendor image, **0 packages** versus 97, no `apt`/`dpkg`/`pip`/`perl`/`bash`.
- Proven in the daemon with both agent kinds: a bash procedure (`host-inventory`, tokens 0) and a
  model microharness (`iam-service`, 2 steps, 1 tool call).
- Pearls found the hard way, now documented in `docs/BASE-IMAGE.md`: the runtime spawns a separate
  `python3` (interpreter, `libpython`, `libc`, `libm`, `libz`, `libssl`, `libcrypto`, all measured
  with `ldd`); it writes `/var/lib/diverge-python` and runs with `HOME=/root`; `/.diverge/DIVERGE.md`
  is a required contract file; `busybox:latest` needs GLIBC 2.38, `busybox:stable-musl` is static.

**Deterministic procedures**

- `harness/procedure.py`: an agent with no model — `sh -eu`, exit code as verdict, tokens 0, bundle
  requirements checked before a line runs. Shell resolved as `/bin/sh`, `/bin/dash`, `/bin/busybox`.
- `agents/host-inventory` + `procedures/host-inventory.sh` as the reference procedure.

**Supply chain**

- **Our own interpreter.** T0-C replaces the vendor's CPython 3.13.15 with **3.13.18** from a
  pinned python-build-standalone tarball (`ff74eb4c…`, PSF-2.0); the sha256 is asserted *inside*
  the build, so a swapped asset fails the build instead of becoming an image. `bundles/manifest.json`
  records it as a build input, so the gate and the build agree on one hash.
- **The gate passes on T0-C**: `sbom` shows `python 3.13.18`, severity drops from
  {Critical 3, High 2, Medium 17, Low 6} to {Critical 1, Medium 11, Low 4, Negligible 1}, and the
  remaining Critical is busybox's CVE-2022-48174, which has no upstream fix and therefore does not
  block. Proven by running it, not by assuming it.
- **The trade, stated plainly**: the patched interpreter costs size — the Store figure goes from
  ~20 MB (vendor-pruned) to ~79 MB, 105 MB on disk. Security over bytes, but it is a regression
  worth naming; shrinking it means a from-source minimal CPython build or aggressive `lib-dynload`
  pruning, not more COPY lines.
- `factory/scan.py`: SBOM (syft) + CVE (grype) in containers against a `podman save` archive. Fails
  on fixable High/Critical on the installed minor branch; exits 2 when the scan is untrustworthy.
  **Refuses to scan an image older than the Containerfile** — silent staleness is the one way this
  gate can certify last week's runtime.
- `requirements` are **refused at pack time**: measured, the vendor runtime pip-installs them at
  registration (`six 1.17.0`) — arbitrary code at registration. T0 has no pip, so it fails closed.
- `factory/build_image.py` builds on the provider and pins the returned digest; the factory never
  invents a digest.
- `factory/publish.py`: build → login (authfile) → push → verify. **Podman's default OCI manifest is
  not parsed by GitHub's repo linker**, so a labelled push still lands `unlinked`; `--format docker`
  (`application/vnd.docker.distribution.manifest.v2+json`) links it. Proven by A/B push.
- `ghcr.io/hal-fm/agent-t0:0.2.0` published **private and linked** to this repo
  (`repository: HAL-fm/microharness-factory`, digest `sha256:487eb5d9…`).
- `docs/PURVIEW.md` states which guarantees this repo enforces and which belong to the provider,
  the control plane, Hyperdex or OpenBao.

**Operations**

- `deploy/rebuild.sh`: rebuild → re-pin → scan → receipt. No approval step, because a gate the same
  commit can write is not a gate; promotion is the control plane's, read from the receipt.
- `deploy/hal-fm-agent-rebuild.{service,timer}`: weekly user timer.
- `VERSION` (0.2.0), this changelog.

**Verification**

- 48 stdlib tests, including a bundle that actually executes, an AST import audit, a requirements
  gate, and a probe of every adapter inside a packed bundle.
