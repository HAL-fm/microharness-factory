# The base image

The image is the attestation unit. Every package in it is a CVE surface, a licence obligation
and a reason the digest changes. So the rule is not "what does the agent need", it is **"what
is the smallest userland in which this harness cannot be talked into doing something else"**.

## What we are running today (measured, not estimated)

`ghcr.io/hal-fm/python-agent`, digest `sha256:b2c67bd0…`, measured from inside a live container:

| Fact | Value |
| --- | --- |
| OS | Debian 12 (bookworm) |
| Packages | 97 |
| `/usr` | 138 MB |
| Identity | **uid 0 (root)** |
| Package managers | `apt`, `apt-get`, `dpkg`, **`pip`** |
| Shells | `sh`, `bash`, `dash` |
| Compilers / network clients | none (`gcc`, `make`, `curl`, `wget`, `jq`, `git` all absent) |
| Python | 3.13.15 at `/usr/local` (source build), `/usr/local/bin/pip` present |

Largest packages: coreutils 18 MB, libc6 13 MB, perl-base 7.6 MB, bash 7.1 MB, dpkg 6.4 MB,
libssl3 6.0 MB, util-linux 5.0 MB, apt 4.2 MB.

Three findings matter:

1. **It can install software at run time.** `apt`/`dpkg`/`pip` in a runtime image defeats the
   whole "one file, no resolver" argument — the capability exists even if we never use it.
2. **It runs as root.** Any write the harness makes is a write to the container's whole
   filesystem, and a volume mount inherits root.
3. **It is 138 MB of userland to keep patched** for a harness that needs `json`, `urllib`,
   `subprocess`, `pwd`, `grp` and `sh`.

Our stdlib-only rule is currently enforced by a **CI test**, not by the image. That is the gap
this document closes.

## Three tiers, by what the agent actually is

| Tier | Agent kind | Image | Rough size | Contents |
| --- | --- | --- | --- | --- |
| T0 | deterministic procedure (bash) | `scratch` + static runner + `busybox sh` | ~4 MB | one binary, one shell, nothing else |
| T1 | model-driven microharness (python) | `python:3.13-slim` trimmed | ~50 MB | CPython, `dash`, coreutils subset, **no pip/setuptools/apt** |
| T2 | protocol-native harness (Go/Rust) | `scratch` + static binary | ~8 MB | our own `/register` `/run` client — the end state |

T0 is the interesting one: a procedure needs a shell and coreutils and nothing else. It does
not need Python at all, and 40 MB of it is pure liability.

## Measured: the T0 image we built (provider-side, scratch base)

Built on the local provider with `deploy/agent-t0.Containerfile` (`factory/build_image.py`
submits it), landing in the provider's Store as `sha256:a67339e9…`:

| | vendor image | T0 |
| --- | --- | --- |
| Size | 146,620,487 B (140 MiB) | **20,384,455 B (19.4 MiB)** |
| Packages | 97 | **0** |
| `apt` / `dpkg` / `pip` | present | **absent** |
| `perl` / `bash` | present | **absent** |
| Contents | full Debian userland | python-agent (20.8 MB static-pie), pruned stdlib, 9 shared libraries, static-musl busybox |

Proven on it, in the daemon:

- **procedure** (`host-inventory`): full inventory, `packages: 0`, exit 0, tokens 0.
- **microharness** (`iam-service`): privileged-access audit via the adapter, 2 steps, 1 tool call,
  1.3k tokens.

What the build taught, in order, because each failure was a missing dependency rather than a
bug: `python3` is a *separate* binary the runtime spawns (so scratch needs the interpreter, its
`libpython`, `libc`, `libm`, `libz` for `base64`, `libssl`/`libcrypto` for `urllib`); the runtime
writes to `/var/lib/diverge-python` and runs with `HOME=/root` (so those directories must exist,
or `spawn` fails with ENOENT); `/.diverge/DIVERGE.md` is a required contract file; and
`busybox:latest` is glibc-linked (needs GLIBC 2.38) while `busybox:stable-musl` is static — the
musl variant is the one to use.

**Honest limit:** T0 is 19 MB, not 4 MB, because the vendor runtime still spawns CPython on
every turn. Getting to single-digit MB means replacing the runtime — a static Rust or Go runner
that speaks the agent protocol itself and evaluates the loop natively. That is T2, and it is now
a smaller job than it looked: the contract is fully characterised (see
`docs/DESIGN.md` and the skill's `microharness-contract.md`), and `/bin/sh` plus the applets are
already a 1.2 MB problem.

## The rules for a HAL-fm agent image

1. **No package manager in the final layer.** No `apt`, `dpkg`, `apk`, `rpm`, `pip`, `npm`,
   `gem`, `cargo`. Build stages may have them; the shipped layer may not.
2. **No compiler or toolchain** (`cc`, `gcc`, `make`, `go`, `rustc`) in the final layer.
3. **No network client we did not write.** `curl`, `wget`, `nc`, `ssh` are out; the harness's
   own HTTP is the only egress path and it is visible in the bundle.
4. **One shell, at most.** `dash` (6× smaller than bash). A `bash`-only procedure is a design
   smell — it usually wants Python.
5. **Non-root.** `USER 10001:10001`; any volume mounted for work is owned by that uid. Root
   was a deliberate finding above, not an accident to keep.
6. **Labels that survive to the registry.** `org.opencontainers.image.source` (this is what
   links the ghcr package to its repo — the `local-llm-keyring` package is still `unlinked`
   because it lacks one), plus `revision` and `licenses`.
7. **Pin the base by digest**, build with buildkit, set `SOURCE_DATE_EPOCH`, and keep the
   build reproducible, so the same commit yields the same digest.
8. **SBOM next to the image** (`syft` output committed or attached), plus a CVE gate that
   fails the build on a fixable high.
9. **Rebuild on a cadence** even with no code change, or the "attested" claim goes stale.

## How this plugs into the control plane

The factory never builds an image and never invents a digest. The seam is:

```
Windmill job ── build image ──► ghcr.io/hal-fm/agent-base:<digest>
                                   │
factory/package.py ── reads agent.json ──► dist/template.json (image digest baked in)
                                   │
diverge run agents templates create ◄┘
```

So the build team owns the image, the factory owns the bundle, and an agent definition can
only reference an image **by digest**. `factory/pin.py` is the same idea for binaries: no pin,
no capability. When Git and CI move to GitHub/cloud, this seam does not change — only who runs
the Windmill job does.
