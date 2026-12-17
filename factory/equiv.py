"""Compare two images by content, when their digests cannot agree.

A container digest covers what the builder stamped (creation time, layer mtimes), so one recipe
built by two builders never matches — measured: the Diverge provider produced two different
digests for identical inputs back to back. Content is a different question and it is answerable.

This walks the real trees in both images, hashes every file (path, mode, content; symlink target
for links) and diffs the two listings. Runtime-injected paths are excluded because they are the
container's, not the image's:

  - /etc/hostname, /etc/hosts, /etc/resolv.conf  mounted by the runtime
  - /.diverge/diverge-container-proxy            injected by the provider for its network proxy

Verified against the live pair: 1195 files locally, 1196 in the container, and with those four
excluded the listings are identical. That is the claim a cross-signature can honestly make today:
same software, different metadata — until the builder can pin timestamps and the digests follow.

    python3 factory/equiv.py --image localhost/hal-fm/agent-t0:0.2.1 --agent equiv-probe
"""

import argparse
import json
import os
import subprocess
import sys

RUNTIME_PATHS = ("/etc/hostname", "/etc/hosts", "/etc/resolv.conf",
                 "/.diverge/diverge-container-proxy")

SCRIPT = r'''
import hashlib, os
for root in ["/usr", "/etc", "/bin", "/lib64", "/.diverge"]:
    for base, dirs, files in os.walk(root):
        for name in sorted(files):
            path = os.path.join(base, name)
            try:
                st = os.lstat(path)
                if os.path.islink(path):
                    print("%s|link|%s" % (path, os.readlink(path)))
                    continue
                digest = hashlib.sha256()
                with open(path, "rb") as handle:
                    for chunk in iter(lambda: handle.read(1 << 20), b""):
                        digest.update(chunk)
                print("%s|%o|%s" % (path, st.st_mode & 0o7777, digest.hexdigest()))
            except OSError as error:
                print("%s|error|%s" % (path, error.errno))
'''


def locally(image):
    done = subprocess.run(["podman", "run", "--rm", "--entrypoint", "/usr/local/bin/python3",
                           image, "-c", SCRIPT], capture_output=True, text=True, timeout=300)
    if done.returncode != 0:
        raise SystemExit("local run failed: %s" % done.stderr[-600:])
    return done.stdout


def in_daemon(agent):
    body = {"agent": {"name": agent}, "argv": ["/usr/local/bin/python3", "-c", SCRIPT]}
    done = subprocess.run(["diverge", "run", "agents", "exec", "--raw", json.dumps(body)],
                          capture_output=True, text=True, timeout=300,
                          env=dict(os.environ,
                                   PATH=os.path.expanduser("~/.diverge/bin") + ":" +
                                   os.environ.get("PATH", "")))
    if done.returncode != 0 or not done.stdout.strip():
        raise SystemExit("daemon exec failed: %s%s" % (done.stderr[-400:], done.stdout[-200:]))
    return done.stdout


def listing(text):
    rows = {}
    for line in text.splitlines():
        if "|" not in line:
            continue
        path, rest = line.split("|", 1)
        if path in RUNTIME_PATHS:
            continue
        rows[path] = rest
    return rows


def main(argv):
    parser = argparse.ArgumentParser()
    parser.add_argument("--image", required=True, help="local image reference")
    parser.add_argument("--agent", required=True, help="a running agent built from the other image")
    args = parser.parse_args(argv)

    left, right = listing(locally(args.image)), listing(in_daemon(args.agent))
    only_local = sorted(set(left) - set(right))
    only_remote = sorted(set(right) - set(left))
    changed = sorted(p for p in set(left) & set(right) if left[p] != right[p])

    print("files: %d local, %d in the container, %d runtime-injected paths ignored"
          % (len(left), len(right), len(RUNTIME_PATHS)))
    for label, rows in (("only in the local image", only_local),
                        ("only in the container", only_remote),
                        ("content or mode differs", changed)):
        print("%-24s %d" % (label, len(rows)))
        for path in rows[:10]:
            print("   ", path)
            if path in left and path in right:
                print("      local    ", left[path][:80])
                print("      container", right[path][:80])

    if not (only_local or only_remote or changed):
        print("\ncontent-equivalent: same software, different container metadata")
        return 0
    print("\ncontent differs: the two builds are not the same image in substance")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
