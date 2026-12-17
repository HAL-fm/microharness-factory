# Changelog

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

- `factory/scan.py`: SBOM (syft) + CVE (grype) both run **in containers** against a `podman save`
  archive — nothing installed on the host. Fails on fixable High/Critical on the installed minor
  branch; exits 2 when the scan itself is untrustworthy (pull failure, crash, empty SBOM).
- **The gate is red, for a real reason.** 29 findings on the T0 image; **4 block** and all four are
  the same root cause — `ghcr.io/hal-fm/python-agent` ships **CPython 3.13.15**, fixed in 3.13.16 /
  3.13.18. busybox's Critical (CVE-2022-48174) has no upstream fix and therefore does not block.
  Clearing them means a newer base: a rebuilt vendor image, or our own CPython build. Until then T0
  is not shippable, and that is the gate working.
- **The gate is narrower than it looks**: a scratch image has no package DB, so syft sees 3
  components (busybox, python, the archive itself) and the nine copied `.so` files carry no version
  record — glibc/OpenSSL CVEs are invisible to it. Documented in `docs/SBOM.md`.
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
