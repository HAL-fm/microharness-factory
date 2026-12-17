"""Sign what an image contains, so the claim survives two builders.

The digest cannot be the subject of a cross-builder attestation while one builder stamps "now" on
every build (measured: two provider builds of identical inputs, two digests). Content can. So this
signs a statement over the **content manifest**: every file's path, mode and hash, minus the paths
the runtime injects.

Signing is OpenSSH's, not a bespoke scheme: `ssh-keygen -Y sign` writes a signature over the exact
bytes, `ssh-keygen -Y verify` checks it against an allowed-signers policy. No new dependency, no
key material leaving the host, and the private key is a 0600 file until OpenBao Transit replaces it.

    python3 factory/attest.py --image localhost/hal-fm/agent-t0:0.2.1 --agent equiv-probe
    python3 factory/attest.py --verify receipts/<stamp>-agent-t0.json
    python3 factory/attest.py --recheck receipts/<stamp>-agent-t0.json --image ... --agent ...

A receipt that cannot be verified is not a receipt; `--verify` fails loudly on any byte change.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from factory.manifest import (compare, digest_of, file_sha256, in_daemon, listing,  # noqa: E402
                              locally)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NAMESPACE = "hal-fm-attest"
PRINCIPAL = "hal-fm"
DEFAULT_KEY = os.path.expanduser("~/.config/hal-fm/attest_ed25519")


def ensure_key(path):
    if os.path.exists(path):
        return path
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    done = subprocess.run(["ssh-keygen", "-t", "ed25519", "-N", "", "-C", "hal-fm attest", "-f", path],
                          capture_output=True, text=True)
    if done.returncode != 0:
        raise SystemExit("could not create a signing key: %s" % done.stderr[-400:])
    os.chmod(path, 0o600)
    print("created signing key %s (0600)" % path)
    return path


def sign(path, key):
    done = subprocess.run(["ssh-keygen", "-Y", "sign", "-f", key, "-n", NAMESPACE, path],
                          capture_output=True, text=True)
    if done.returncode != 0:
        raise SystemExit("signing failed: %s" % done.stderr[-400:])
    return path + ".sig"


def verify(path, signature, key):
    public = key + ".pub"
    with open(public) as handle:
        pubkey = handle.read().strip()
    allowed = path + ".allowed_signers"
    with open(allowed, "w") as handle:
        handle.write("%s %s\n" % (PRINCIPAL, pubkey))
    os.chmod(allowed, 0o600)
    try:
        done = subprocess.run(["ssh-keygen", "-Y", "verify", "-f", allowed, "-I", PRINCIPAL,
                               "-n", NAMESPACE, "-s", signature],
                              stdin=open(path, "rb"), capture_output=True, text=True)
    finally:
        os.unlink(allowed)
    return done.returncode == 0, (done.stdout + done.stderr).strip()


def bases(containerfile):
    with open(os.path.join(ROOT, containerfile)) as handle:
        text = handle.read()
    return sorted(set(re.findall(r"@(sha256:[0-9a-f]{64})", text)))


def interpreter(image):
    done = subprocess.run(["podman", "run", "--rm", "--entrypoint", "/usr/local/bin/python3",
                           image, "-V"], capture_output=True, text=True, timeout=120)
    return (done.stdout or done.stderr).strip()


def build_statement(args):
    containerfile = args.containerfile
    image = args.image

    local_rows = listing(locally(image))
    statement = {
        "schema": 1,
        "name": args.name,
        "created": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "builder": {"issuer": args.issuer, "subject": args.subject},
        "inputs": {
            "containerfile": containerfile,
            "containerfile_sha256": file_sha256(os.path.join(ROOT, containerfile)),
            "bases": bases(containerfile),
            "toolchain": {"interpreter": interpreter(image)},
        },
        "content": {"files": len(local_rows), "manifest_sha256": digest_of(local_rows)},
        "outputs": {"local_image": image,
                    "local_digest": subprocess.run(
                        ["podman", "image", "inspect", image, "--format", "{{.Id}}"],
                        capture_output=True, text=True).stdout.strip()},
    }
    if args.agent:
        remote_rows = listing(in_daemon(args.agent))
        comparison = compare(local_rows, remote_rows)
        statement["content"]["container"] = {
            "files": len(remote_rows), "manifest_sha256": digest_of(remote_rows),
            "equivalent": comparison["equivalent"],
            "differences": {k: len(v) for k, v in comparison.items() if isinstance(v, list)},
        }
    if args.store_digest:
        statement["outputs"]["store_digest"] = args.store_digest
        statement["cross"] = {"digest": args.store_digest,
                              "note": "the other builder's output; content-equivalent, not "
                                      "digest-equal, while the builder stamps its own time"}
    return statement


def main(argv):
    parser = argparse.ArgumentParser()
    parser.add_argument("--image")
    parser.add_argument("--agent", help="running agent built from the store image, for the cross check")
    parser.add_argument("--store-digest")
    parser.add_argument("--containerfile", default="deploy/agent-t0.Containerfile")
    parser.add_argument("--name", default="agent-runtime-t0")
    parser.add_argument("--issuer", default="ssh-keygen")
    parser.add_argument("--subject", default=PRINCIPAL)
    parser.add_argument("--key", default=DEFAULT_KEY)
    parser.add_argument("--outdir", default=os.path.join(ROOT, "receipts"))
    parser.add_argument("--verify", help="verify an existing receipt and exit")
    parser.add_argument("--recheck", help="verify a receipt, then recompute its content claims")
    args = parser.parse_args(argv)

    if args.verify or args.recheck:
        path = args.verify or args.recheck
        ok, note = verify(path, path + ".sig", args.key)
        print("signature:", "VALID" if ok else "INVALID", "|", note.splitlines()[-1] if note else "")
        if not ok:
            return 1
        if args.recheck:
            with open(path) as handle:
                statement = json.load(handle)
            if not args.image:
                raise SystemExit("--recheck needs --image to recompute the manifest")
            rows = listing(locally(args.image))
            same = digest_of(rows) == statement["content"]["manifest_sha256"]
            print("content:  ", "matches the receipt" if same else "DOES NOT MATCH the receipt")
            return 0 if same else 1
        return 0

    if not args.image:
        raise SystemExit("--image is required to build a statement")
    key = ensure_key(args.key)
    statement = build_statement(args)

    os.makedirs(args.outdir, exist_ok=True)
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    path = os.path.join(args.outdir, "%s-%s.json" % (stamp, args.name))
    with open(path, "w") as handle:
        json.dump(statement, handle, indent=2, sort_keys=True)
        handle.write("\n")
    signature = sign(path, key)

    ok, note = verify(path, signature, key)
    print("receipt   %s" % os.path.relpath(path, ROOT))
    print("signature %s" % os.path.relpath(signature, ROOT))
    print("content   %d files, manifest %s" % (statement["content"]["files"],
                                               statement["content"]["manifest_sha256"][:16]))
    if "container" in statement["content"]:
        print("cross     container manifest %s, equivalent=%s"
              % (statement["content"]["container"]["manifest_sha256"][:16],
                 statement["content"]["container"]["equivalent"]))
    print("verified  %s" % ("yes" if ok else "NO — " + note))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
