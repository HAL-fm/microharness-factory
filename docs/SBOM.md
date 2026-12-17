# SBOM and CVE gate

`factory/scan.py` answers two questions about the runtime image and refuses to spotlight a
clean answer it did not earn:

- **what is in this image?** — a SPDX 2.3 SBOM, from `anchore/syft`
- **is any of it known-bad?** — a vulnerability report, from `anchore/grype`

Both scanners run as containers. Nothing is installed on the host that runs the gate, so a
build box needs podman, and network access to `docker.io` for the two scanner images, and
nothing else.

## Why the archive and not the daemon socket

The usual syft invocation bind-mounts `/var/run/docker.sock`. This factory does not have one:
the local daemon is podman, its Docker-compatible socket is not enabled, and the canonical
image is built on a Diverge provider whose Store the host cannot see. So the gate takes the one
interface every daemon shares — the image itself:

```
podman save --format docker-archive -o sbom/t0.tar localhost/hal-fm/agent-t0:0.2.0
podman run --rm -v $PWD/sbom:/out anchore/syft  docker-archive:/out/t0.tar ...
podman run --rm -v $PWD/sbom:/out anchore/grype docker-archive:/out/t0.tar ...
```

The image goes in as bytes, the reports come out as files. `factory/scan.py` does all three
steps and deletes the 52 MB archive afterwards.

## Running it

```
podman build -t localhost/hal-fm/agent-t0:0.2.0 -f deploy/agent-t0.Containerfile .
python3 factory/scan.py
```

`--build` runs that `podman build` first. `--image REF` scans something else (for example the
Store-built canonical image, after pulling it). `--name` renames the reports (`t0` by default).
`--keep-tar` leaves the archive behind for a manual syft/grype run.

Exit codes: **0** clean, **1** the gate failed with findings, **2** the scan could not be
trusted (pull failed, no components, scanner crashed). An untrustworthy scan never passes.

Outputs land in `sbom/` and are not committed:

- `sbom/t0.spdx.json` — SBOM, SPDX 2.3
- `sbom/t0.grype.json` — full grype report, including matches the gate does not block on
- `sbom/.cache/grype/` — the vulnerability database, kept between runs so a re-scan is ~2 s
  rather than a fresh download

## What the gate blocks

A finding blocks when **all three** hold: severity is High or Critical, grype reports a fix
(`fix.state == "fixed"`), and that fix exists on the **minor branch we already ship** — a Python
3.13 image can take 3.13.18, it cannot take 3.16.

That last clause is the whole policy. "Fixable" means *patch the base image*, not *migrate the
runtime*. Findings whose only fix is a newer minor are printed under a separate heading and
written to the report, but do not fail the build; unfixed Criticals (busybox's
CVE-2022-48174 is one) are reported and do not fail the build either, because there is nothing
to merge. The gate exists to catch the case where somebody has to act and nobody has.

## Status at the last run

Image: `localhost/hal-fm/agent-t0:0.2.0`, local build of `deploy/agent-t0.Containerfile`
(local digest `sha256:340eaf34…`, 54 MB on disk; the canonical Store digest
`sha256:a67339e9…` is built by `factory/build_image.py` on a provider and must be scanned
separately with `--image`).

Scanners: syft 1.58.0, grype 0.122.1, database built 2026-12-16. **Gate fails**, 4 findings:

| severity | CVE | package | installed | fixed in |
|---|---|---|---|---|
| Critical | CVE-2026-115557 | python | 3.13.15 | 3.13.18 |
| Critical | CVE-2026-19445 | python | 3.13.15 | 3.13.16 |
| High | CVE-2026-19553 | python | 3.13.15 | 3.13.16 |
| High | CVE-2026-82049 | python | 3.13.15 | 3.13.16 |

Everything else: 17 Medium, 6 Low, 1 Negligible, all busybox or unfixed-out-of-branch python.
The busybox Critical CVE-2022-48174 has no upstream fix and is not gated.

The single actionable item is the interpreter: `ghcr.io/hal-fm/python-agent` ships CPython
3.13.15, and every blocking finding is fixed by 3.13.16 or 3.13.18. Rebuilding that base image
on a current 3.13 patch release clears all four.

## Known limitation: the SBOM is binary-only

`scratch` has no package database, by design — that is what makes the image 54 MB instead of
140 MB, and it is also why `dpkg`-style inventory is impossible. syft therefore falls back to
its binary cataloger and reports **two components**: `busybox 1.36.1` and `python 3.13.15`,
plus 92 files.

The nine copied shared libraries (`libssl.so.3`, `libcrypto.so.3`, `libc.so.6`, …) appear as
files with no versioned package record, so **grype cannot match OpenSSL or glibc CVEs against
this image.** Two of the three largest CVE surfaces in the container are unmeasured. The
matches that do appear are CPE-matched (`nvd:cpe` namespace) from the two binary versions, which
is heuristic in both directions — it can flag an unfixed-version string and it cannot see a
backported fix.

Closing that gap means keeping one small pinned manifest of the upstream Debian package versions
the libraries were copied from, and attaching those as components. Until then, treat a green
gate as "python and busybox are clean on the shipped branch", not "the image has no CVEs".

Pages: [BASE-IMAGE.md](BASE-IMAGE.md) for why the image is scratch-shaped, [DESIGN.md](DESIGN.md)
for the harness, [PROCEDURES.md](PROCEDURES.md) for what runs inside it.
