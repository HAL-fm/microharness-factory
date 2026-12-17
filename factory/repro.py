"""Prove the runtime image is reproducible, or say exactly which layer moved.

A digest is only an identity if two builds of the same inputs produce the same bytes. This
builds the Containerfile twice, without cache, with the timestamps pinned, and compares the
image id and every layer digest. Anything the builder stamps for free (creation time) is
neutralised by --timestamp 0; anything the recipe contributes should then be stable.

    python3 factory/repro.py                       # two builds, compare
    python3 factory/repro.py --keep                # keep both images for inspection

Exit 0 means: same id, same size, same layers. Exit 1 means they differ, and the first
differing index is printed. If they differ only because the *builder* cannot be told to pin
timestamps (the Diverge provider's build request takes no flags today), that is a builder
limitation to fix upstream, not a recipe bug — this script only makes the difference visible.
"""

import argparse
import json
import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FLAGS = ["--no-cache", "--timestamp", "0", "--rewrite-timestamp"]


def build(tag, containerfile, timeout):
    started = time.time()
    done = subprocess.run(["podman", "build", "-q"] + FLAGS + ["-t", tag, "-f", containerfile, ROOT],
                          capture_output=True, text=True, timeout=timeout)
    if done.returncode != 0:
        raise SystemExit("build failed:\n%s\n%s" % (done.stdout[-1500:], done.stderr[-1500:]))
    return round(time.time() - started, 1)


def facts(tag):
    done = subprocess.run(["podman", "image", "inspect", tag, "--format", "{{json .}}"],
                          capture_output=True, text=True, timeout=120)
    if done.returncode != 0:
        raise SystemExit("cannot inspect %s: %s" % (tag, done.stderr[-500:]))
    data = json.loads(done.stdout)
    return {"id": data.get("Id"), "size": data.get("Size"),
            "layers": ((data.get("RootFS") or {}).get("Layers") or [])}


def main(argv):
    parser = argparse.ArgumentParser()
    parser.add_argument("--containerfile", default=os.path.join(ROOT, "deploy",
                                                                "agent-t0.Containerfile"))
    parser.add_argument("--keep", action="store_true")
    parser.add_argument("--timeout", type=int, default=1800)
    args = parser.parse_args(argv)

    tags = ["localhost/hal-fm/t0-repro-a", "localhost/hal-fm/t0-repro-b"]
    for tag in tags:
        elapsed = build(tag, os.path.abspath(args.containerfile), args.timeout)
        print("built %s in %ss" % (tag.rsplit("-", 1)[-1], elapsed))

    first, second = facts(tags[0]), facts(tags[1])
    print("id     %s vs %s" % (first["id"][:19], second["id"][:19]))
    print("size   %s vs %s" % (first["size"], second["size"]))
    print("layers %d vs %d" % (len(first["layers"]), len(second["layers"])))

    same = first == second
    if not same:
        for index, (left, right) in enumerate(zip(first["layers"], second["layers"])):
            if left != right:
                print("first difference at layer %d:\n  %s\n  %s" % (index, left, right))
                break

    if not args.keep:
        subprocess.run(["podman", "rmi", "-f"] + tags, capture_output=True)

    if same:
        print("\nreproducible: two clean builds produced identical bytes")
        return 0
    print("\nNOT reproducible: the build carries something non-deterministic")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
