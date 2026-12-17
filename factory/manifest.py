"""The content manifest: what an image *contains*, independent of who built it or when.

A container digest covers builder metadata (creation time, layer mtimes), so one recipe built by
two builders never matches — measured: the Diverge provider produced two different digests for
identical inputs back to back. Content is answerable, and it is what an attestation should be
about until the builder can pin timestamps.

The listing is (path, mode, content-hash) for regular files and (path, target) for symlinks, sorted
and hashed. Runtime-injected paths are excluded because they belong to the container, not the image.
"""

import hashlib
import json
import os
import subprocess

ROOTS = ("/usr", "/etc", "/bin", "/lib64", "/.diverge")
RUNTIME_PATHS = ("/etc/hostname", "/etc/hosts", "/etc/resolv.conf",
                 "/.diverge/diverge-container-proxy")

SCRIPT = r'''
import hashlib, os
for root in %s:
    for base, dirs, files in os.walk(root):
        for name in sorted(files):
            path = os.path.join(base, name)
            try:
                st = os.lstat(path)
                if os.path.islink(path):
                    print("%%s|link|%%s" %% (path, os.readlink(path)))
                    continue
                digest = hashlib.sha256()
                with open(path, "rb") as handle:
                    for chunk in iter(lambda: handle.read(1 << 20), b""):
                        digest.update(chunk)
                print("%%s|%%o|%%s" %% (path, st.st_mode & 0o7777, digest.hexdigest()))
            except OSError as error:
                print("%%s|error|%%s" %% (path, error.errno))
''' % (list(ROOTS),)


def locally(image, timeout=300):
    done = subprocess.run(["podman", "run", "--rm", "--entrypoint", "/usr/local/bin/python3",
                           image, "-c", SCRIPT], capture_output=True, text=True, timeout=timeout)
    if done.returncode != 0:
        raise RuntimeError("local run failed: %s" % done.stderr[-600:])
    return done.stdout


def in_daemon(agent, timeout=300):
    body = {"agent": {"name": agent}, "argv": ["/usr/local/bin/python3", "-c", SCRIPT]}
    done = subprocess.run(["diverge", "run", "agents", "exec", "--raw", json.dumps(body)],
                          capture_output=True, text=True, timeout=timeout,
                          env=dict(os.environ,
                                   PATH=os.path.expanduser("~/.diverge/bin") + ":" +
                                   os.environ.get("PATH", "")))
    if done.returncode != 0 or not done.stdout.strip():
        raise RuntimeError("daemon exec failed: %s%s" % (done.stderr[-400:], done.stdout[-200:]))
    return done.stdout


def listing(text):
    """path -> "mode|hash" for files, "link|target" for links, with runtime paths dropped."""
    rows = {}
    for line in text.splitlines():
        if "|" not in line:
            continue
        path, rest = line.split("|", 1)
        if path in RUNTIME_PATHS:
            continue
        rows[path] = rest
    return rows


def digest_of(rows):
    blob = "\n".join("%s|%s" % (path, rows[path]) for path in sorted(rows)).encode()
    return hashlib.sha256(blob).hexdigest()


def compare(left, right):
    only_left = sorted(set(left) - set(right))
    only_right = sorted(set(right) - set(left))
    changed = sorted(path for path in set(left) & set(right) if left[path] != right[path])
    return {"only_local": only_left, "only_remote": only_right, "changed": changed,
            "equivalent": not (only_left or only_right or changed)}


def file_sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()
