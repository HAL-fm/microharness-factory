"""Build the agent runtime locally and publish it to ghcr.io, then prove the package is linked.

Publishing is three facts that have to hold at once, and each one is checked rather than assumed:

  - the image was built with `--format docker`. An OCI-format manifest (podman's default)
    pushes fine and stays PRIVATE, but GitHub does not read `org.opencontainers.image.source`
    out of it, so the package lands with `repository: null` — the "unlinked" state. Docker
    schema 2 is the format GitHub's linker actually parses.
  - the image carries `org.opencontainers.image.source` pointing at this repository. The
    Containerfile sets it; this script re-reads it off the built image before pushing.
  - the package is private and names HAL-fm/microharness-factory as its repository.

The credential never becomes an argument and never becomes an environment variable. It goes
from `gh auth token` into a 0600 file, from that file onto `podman login`'s stdin, and the
file is overwritten and unlinked before the push starts. `--authfile` keeps the login out of
~/.config/containers/auth.json, and the authfile is shredded on the way out.

    python3 factory/publish.py                    # build, push 0.2.0, verify
    python3 factory/publish.py --tag 0.3.0
    python3 factory/publish.py --verify-only      # re-check an already published tag
"""

import argparse
import json
import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REGISTRY = "ghcr.io"
ORG = "hal-fm"
REPO = "HAL-fm/microharness-factory"
SOURCE_LABEL = "org.opencontainers.image.source"


def shred(path):
    """Overwrite then unlink: a credential should not survive in a deleted inode."""
    try:
        size = os.path.getsize(path)
        with open(path, "r+b") as handle:
            handle.write(os.urandom(size))
            handle.flush()
            os.fsync(handle.fileno())
    except OSError:
        pass
    try:
        os.unlink(path)
    except OSError:
        pass


def gh(*args):
    done = subprocess.run(["gh"] + list(args), capture_output=True, text=True)
    if done.returncode != 0:
        raise SystemExit("gh %s failed: %s" % (" ".join(args), done.stderr.strip()[-800:]))
    return done.stdout.strip()


def login(registry, user, authfile, tokenfile):
    """gh auth token -> 0600 file -> podman login stdin -> shred. Nothing prints the token."""
    handle = os.open(tokenfile, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.close(handle)
    written = subprocess.run(["gh", "auth", "token", "--hostname", "github.com"],
                             stdout=open(tokenfile, "w"), stderr=subprocess.PIPE, text=True)
    if written.returncode != 0:
        shred(tokenfile)
        raise SystemExit("gh auth token failed (is `gh auth login` done?): %s"
                         % written.stderr.strip()[-400:])
    os.chmod(tokenfile, 0o600)
    # the token arrives on stdin, so it is absent from the process table and from argv
    with open(tokenfile) as source:
        done = subprocess.run(["podman", "login", registry, "-u", user,
                               "--password-stdin", "--authfile", authfile],
                              stdin=source, capture_output=True, text=True)
    shred(tokenfile)
    if done.returncode != 0:
        raise SystemExit("podman login %s failed: %s" % (registry, done.stderr.strip()[-400:]))
    os.chmod(authfile, 0o600)
    print("logged in to %s as %s (authfile %s)" % (registry, user, authfile))


def build(containerfile, image, authfile):
    done = subprocess.run(["podman", "build", "--authfile", authfile,
                           "--format", "docker", "-t", image, "-f", containerfile, ROOT],
                          capture_output=True, text=True)
    if done.returncode != 0:
        raise SystemExit("build failed:\n%s" % done.stderr.strip()[-1500:])
    labels = json.loads(subprocess.run(
        ["podman", "inspect", "--format", "{{json .Labels}}", image],
        capture_output=True, text=True, check=True).stdout)
    source = (labels or {}).get(SOURCE_LABEL)
    if source != "https://github.com/" + REPO:
        raise SystemExit("%s is %r; expected https://github.com/%s — an image without that "
                         "label publishes as an UNLINKED package" % (SOURCE_LABEL, source, REPO))
    print("built %s (%s)" % (image, source))
    return dict(labels)


def push(image, authfile):
    done = subprocess.run(["podman", "push", "--authfile", authfile, image],
                          capture_output=True, text=True)
    if done.returncode != 0:
        raise SystemExit("push failed:\n%s" % done.stderr.strip()[-1500:])
    print("pushed %s" % image)


def verify(tag):
    """Read the package back from GitHub: private, linked, and the tag is the one we pushed."""
    package = gh("api", "/orgs/%s/packages/container/agent-t0" % REPO.split("/")[0])
    data = json.loads(package)
    linked = (data.get("repository") or {}).get("full_name")
    visibility = data.get("visibility")
    print("package   %s" % data.get("html_url"))
    print("visibility %s" % visibility)
    print("repository %s" % (linked or "UNLINKED"))
    problems = []
    if linked != REPO:
        problems.append("repository is %r, not %r" % (linked, REPO))
    if visibility != "private":
        problems.append("visibility is %r, not 'private'" % visibility)
    versions = json.loads(gh("api", "/orgs/%s/packages/container/agent-t0/versions"
                            % REPO.split("/")[0]))
    newest = versions[0] if versions else {}
    tags = (newest.get("metadata") or {}).get("container", {}).get("tags") or []
    if tag not in tags:
        problems.append("tag %s is not in the newest version's tags %s" % (tag, tags))
    print("version   %s  tags=%s  created=%s"
          % (newest.get("name"), tags, newest.get("created_at")))
    if problems:
        raise SystemExit("publish did not land:\n  " + "\n  ".join(problems)
                         + "\n(the usual cause is an OCI-format build: rebuild with --format docker)")
    return newest.get("name")


def main(argv):
    parser = argparse.ArgumentParser()
    parser.add_argument("--tag", default="0.2.0")
    parser.add_argument("--containerfile", default=os.path.join("deploy", "agent-t0.Containerfile"))
    parser.add_argument("--user", default="josephgarrigan")
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args(argv)

    image = "%s/%s/agent-t0:%s" % (REGISTRY, ORG, args.tag)
    if args.verify_only:
        digest = verify(args.tag)
        print("\n%s@%s" % (image.rsplit(":", 1)[0], digest))
        return

    authfile = os.path.join(tempfile.gettempdir(), "ghcr-auth-%d.json" % os.getpid())
    tokenfile = os.path.join(tempfile.gettempdir(), "ghcr-token-%d.txt" % os.getpid())
    try:
        login(REGISTRY, args.user, authfile, tokenfile)
        build(args.containerfile, image, authfile)
        push(image, authfile)
    finally:
        shred(tokenfile)
        shred(authfile)
        print("shredded authfile and token file")
    digest = verify(args.tag)
    print("\n%s@%s" % (image.rsplit(":", 1)[0], digest))


if __name__ == "__main__":
    main(sys.argv[1:])
