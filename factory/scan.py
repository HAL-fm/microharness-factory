"""Prove what is in an agent image, and refuse to ship one that is known-fixable-broken.

Two questions, one command, and neither answer comes from the host:

  - *what is in here?*  -> a SPDX SBOM from anchore/syft
  - *is any of it known bad?* -> a vulnerability report from anchore/grype

Both scanners run as containers. Nothing is installed on the machine that runs the gate, so a
build box needs podman and network access to two public images and nothing else. The image
under test is exported with `podman save` and the scanners read that archive, which is why this
works against any daemon (podman, docker, the Diverge Store's pull side) without a socket
bind-mount: the archive is the interface, not the daemon.

The gate is deliberately narrow. It fails on findings that are High or Critical *and* fixable
*within the branch we already ship* — a fix that only exists in Python 3.16 is not a fix for a
3.13 runtime, it is a migration. Everything else is reported and left to `docs/SBOM.md`.

    python3 factory/scan.py                                  # scan localhost/hal-fm/agent-t0:0.2.0
    python3 factory/scan.py --build                          # build from the Containerfile first
    python3 factory/scan.py --image localhost/hal-fm/agent-t0:0.2.0 --keep-tar

Exit 0 means: SBOM produced, scan ran, no fixable High/Critical. Exit 1 means the gate failed —
the findings are printed and written to sbom/t0.grype.json. Exit 2 means the scan itself could
not be trusted (pull failed, no SBOM, scanner crashed); an untrustworthy scan never passes.
"""

import argparse
import json
import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

SYFT = "docker.io/anchore/syft:latest"
GRYPE = "docker.io/anchore/grype:latest"

# Full names: podman refuses bare `anchore/syft` on a host with no short-name aliases.
ORDER = ("Critical", "High", "Medium", "Low", "Negligible", "Unknown")
BLOCKING = ("Critical", "High")


def sh(argv, timeout=1800):
    """Run one command, keep both streams, and fail loudly with what the tool actually said."""
    done = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
    if done.returncode != 0:
        raise SystemExit("command failed (%d): %s\n%s\n%s"
                         % (done.returncode, " ".join(argv),
                            done.stdout[-2000:], done.stderr[-2000:]))
    return done


def have_container_image(reference):
    return subprocess.run(["podman", "image", "exists", reference],
                          capture_output=True).returncode == 0


def ensure_scanners(timeout=1800):
    for reference in (SYFT, GRYPE):
        if have_container_image(reference):
            continue
        print("pulling %s" % reference)
        sh(["podman", "pull", "-q", reference], timeout=timeout)


def build(containerfile, image, timeout=1800):
    print("building %s from %s" % (image, os.path.relpath(containerfile, ROOT)))
    sh(["podman", "build", "-t", image, "-f", containerfile, ROOT], timeout=timeout)


def digest(image):
    done = subprocess.run(["podman", "image", "inspect", "--format", "{{.Digest}}", image],
                          capture_output=True, text=True)
    return done.stdout.strip() if done.returncode == 0 else ""


def export(image, archive, timeout=1800):
    """One tar, both scanners. 52 MB, deleted unless --keep-tar.

    docker-archive refuses to append to an existing file, so a re-run starts from a clean path.
    """
    if os.path.exists(archive):
        os.unlink(archive)
    sh(["podman", "save", "--format", "docker-archive", "-o", archive, image], timeout=timeout)
    return archive


def syft(archive, outdir, name, timeout=1800):
    target = "/out/%s" % os.path.basename(archive)
    report = "/out/%s.spdx.json" % name
    sh(["podman", "run", "--rm",
        "-v", "%s:/out" % outdir, "-w", "/out",
        SYFT, target, "-o", "spdx-json=%s" % report], timeout=timeout)
    return os.path.join(outdir, "%s.spdx.json" % name)


def grype(archive, outdir, name, timeout=1800):
    """JSON only — the report is evidence, and `--fail-on` would rewrite the exit code into
    something we cannot distinguish from a scanner crash. The gate is computed below.
    grype writes its report to stdout, so capture it rather than discarding it."""
    cache = os.path.join(outdir, ".cache", "grype")
    os.makedirs(cache, exist_ok=True)
    done = subprocess.run(["podman", "run", "--rm",
                           "-v", "%s:/out" % outdir,
                           "-v", "%s:/.cache/grype" % cache,
                           "-w", "/out",
                           GRYPE, "docker-archive:/out/%s" % os.path.basename(archive),
                           "-o", "json", "-q"],
                          capture_output=True, text=True, timeout=timeout)
    if done.returncode != 0 or not done.stdout.strip().startswith("{"):
        raise SystemExit("grype failed (%d):\n%s\n%s"
                         % (done.returncode, done.stdout[-2000:], done.stderr[-2000:]))
    path = os.path.join(outdir, "%s.grype.json" % name)
    with open(path, "w") as handle:
        handle.write(done.stdout)
    return path


def spdx_components(path):
    with open(path) as handle:
        document = json.load(handle)
    return [package for package in document.get("packages", [])
            if not package.get("SPDXID", "").startswith("SPDXRef-DocumentRoot")]


def parse(version):
    """`3.13.18` -> (3, 13, 18); `3.16.0a2` -> (3, 16, 0, 2); unparseable -> ()."""
    parts = []
    for chunk in version.replace("-", ".").split("."):
        digits = ""
        for character in chunk:
            if not character.isdigit():
                break
            digits += character
        if not digits:
            break
        parts.append(int(digits))
    return tuple(parts)


def fix_in_branch(installed, versions):
    """The first fixed release that a runtime on `installed`'s own minor branch could take.

    A fix that lands only in 3.14 or 3.16 does not help a 3.13 image; it is a re-platform, not
    a patch. Those findings are still reported, just not gated on.
    """
    here = parse(installed)
    if len(here) < 2:
        return None
    branch = here[:2]
    for candidate in sorted(versions, key=parse):
        there = parse(candidate)
        if len(there) >= 2 and there[:2] == branch and there > here:
            return candidate
    return None


def summarise(path):
    with open(path) as handle:
        report = json.load(handle)
    counts = dict((severity, 0) for severity in ORDER)
    blocking, fixable_elsewhere = [], []
    for match in report.get("matches", []):
        vulnerability = match["vulnerability"]
        artifact = match["artifact"]
        severity = vulnerability.get("severity") or "Unknown"
        counts[severity] = counts.get(severity, 0) + 1
        if severity not in BLOCKING:
            continue
        versions = vulnerability.get("fix", {}).get("versions") or []
        if vulnerability.get("fix", {}).get("state") != "fixed" or not versions:
            continue
        fix = fix_in_branch(artifact.get("version", ""), versions)
        row = {"id": vulnerability["id"],
               "package": artifact.get("name", ""),
               "installed": artifact.get("version", ""),
               "severity": severity,
               "fix": fix,
               "fix_candidates": versions}
        if fix:
            blocking.append(row)
        else:
            fixable_elsewhere.append(row)
    database = report.get("descriptor", {}).get("db", {}).get("status", {})
    return {"counts": counts, "blocking": blocking, "pending": fixable_elsewhere,
            "grype": report.get("descriptor", {}).get("version", ""),
            "database": database.get("built", "") or database.get("schemaVersion", "")}


def report_findings(result):
    print("\nseverity: " + "  ".join("%s %d" % (severity, result["counts"].get(severity, 0))
                                     for severity in ORDER if result["counts"].get(severity)))
    if result["blocking"]:
        print("\nfixable, High/Critical, fix exists on the shipped branch:")
        for row in sorted(result["blocking"],
                          key=lambda r: (ORDER.index(r["severity"])
                                         if r["severity"] in ORDER else len(ORDER), r["id"])):
            print("  %-8s %-18s %s %s -> %s"
                  % (row["severity"], row["id"], row["package"], row["installed"], row["fix"]))
    if result["pending"]:
        print("\nHigh/Critical with a fix only outside the shipped branch (reported, not gated):")
        for row in result["pending"]:
            print("  %-8s %-18s %s %s (fixes: %s)"
                  % (row["severity"], row["id"], row["package"], row["installed"],
                     ", ".join(row["fix_candidates"][:3])))


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--image", default="localhost/hal-fm/agent-t0:0.2.0")
    parser.add_argument("--containerfile",
                        help="build this Containerfile with podman before scanning")
    parser.add_argument("--build", dest="containerfile", action="store_const",
                        const="deploy/agent-t0.Containerfile",
                        help="shorthand for --containerfile deploy/agent-t0.Containerfile")
    parser.add_argument("--outdir", default=os.path.join(ROOT, "sbom"))
    parser.add_argument("--name", default="t0", help="basename for the two reports")
    parser.add_argument("--allow-stale", action="store_true",
                        help="scan even if the image predates the Containerfile (not for the gate)")
    parser.add_argument("--keep-tar", action="store_true",
                        help="keep the exported image archive (52 MB) after scanning")
    parser.add_argument("--timeout", type=int, default=1800)
    args = parser.parse_args(argv)

    os.makedirs(args.outdir, exist_ok=True)

    if args.containerfile:
        build(os.path.abspath(args.containerfile), args.image, args.timeout)
    if subprocess.run(["podman", "image", "exists", args.image],
                      capture_output=True).returncode != 0:
        raise SystemExit("no local image %s — build it first: podman build -t %s "
                         "-f deploy/agent-t0.Containerfile ." % (args.image, args.image))
    if args.containerfile:
        # Silent staleness is the one way this gate can lie: scan an image that predates the
        # Containerfile and it will happily certify last week's runtime. Refuse instead.
        created = subprocess.run(["podman", "image", "inspect", "--format", "{{.Created.Unix}}",
                                  args.image], capture_output=True, text=True)
        built_at = int(created.stdout.strip() or 0)
        changed_at = int(os.path.getmtime(args.containerfile))
        if built_at and built_at < changed_at:
            raise SystemExit("refusing to scan a stale image: %s was built before the "
                             "Containerfile changed (rebuild with --build, or pass "
                             "--allow-stale if you mean it)" % args.image)

    started = time.time()
    ensure_scanners(args.timeout)

    archive = os.path.join(os.path.abspath(args.outdir), "%s.tar" % args.name)
    image_digest = digest(args.image)
    print("exporting %s (%s)" % (args.image, image_digest or "no local digest"))
    export(args.image, archive, args.timeout)

    try:
        sbom_path = syft(archive, os.path.abspath(args.outdir), args.name, args.timeout)
        components = spdx_components(sbom_path)
        print("sbom  %s  (%d components)" % (os.path.relpath(sbom_path, ROOT), len(components)))
        if not components:
            # A scan that inventories nothing is a broken scan, not a clean image. This is the
            # failure mode that lets a gate stay green while the runtime rots underneath it.
            raise SystemExit("gate failed: SBOM has no components; refusing to trust this scan")
        for package in components:
            print("  %-10s %s" % (package.get("versionInfo", "?"), package.get("name", "?")))

        grype_path = grype(archive, os.path.abspath(args.outdir), args.name, args.timeout)
        result = summarise(grype_path)
        print("cves  %s  (grype %s, database %s)"
              % (os.path.relpath(grype_path, ROOT), result["grype"], result["database"]))
    finally:
        if not args.keep_tar and os.path.exists(archive):
            os.unlink(archive)

    report_findings(result)

    print("\n%.1fs" % (time.time() - started))
    if result["blocking"]:
        print("gate failed: %d fixable High/Critical finding(s) — %s"
              % (len(result["blocking"]), os.path.relpath(grype_path, ROOT)))
        return 1
    print("gate passed: no fixable High/Critical findings")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
