"""Build an agent image on a Diverge provider, and optionally pin agents to the result.

The factory never builds on the local host and never invents a digest: the build runs on the
provider, the image lands in that provider's Store, and the digest comes back from the
daemon. That is the seam the control plane owns — a build team can run the same Containerfile
from Windmill and hand back the same digest.

    python3 factory/build_image.py deploy/agent-t0.Containerfile
    python3 factory/build_image.py deploy/agent-t0.Containerfile --pin agents/*

`--pin` rewrites each agent's image.digest, so no agent can quietly reference a stale runtime.
"""

import argparse
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ISSUER = "https://identity.diverge.network"


def build(containerfile, provider, platform="linux/amd64", timeout=600):
    with open(containerfile) as handle:
        specification = handle.read()
    body = {"provider": {"issuer": ISSUER, "subject": provider},
            "containerfile": specification,
            "platforms": [platform]}
    done = subprocess.run(["diverge", "run", "images", "build", json.dumps(body)],
                          capture_output=True, text=True, timeout=timeout)
    built = None
    for line in done.stdout.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            frame = json.loads(line)
        except ValueError:
            continue
        if "built" in frame:
            built = frame["built"]
    if not built:
        raise SystemExit("build failed:\n%s\n%s" % (done.stdout[-1500:], done.stderr[-1500:]))
    return built


def pin(paths, digest):
    changed = []
    for path in paths:
        for base, _, files in (os.walk(path) if os.path.isdir(path) else [(os.path.dirname(path),
                                                                          [], [os.path.basename(path)])]):
            if "agent.json" not in files:
                continue
            target = os.path.join(base, "agent.json")
            with open(target) as handle:
                data = json.load(handle)
            data.setdefault("image", {})["digest"] = digest
            data["image"].setdefault("references", [])
            with open(target, "w") as handle:
                json.dump(data, handle, indent=2)
                handle.write("\n")
            changed.append(os.path.relpath(target, ROOT))
    return changed


def main(argv):
    parser = argparse.ArgumentParser()
    parser.add_argument("containerfile")
    parser.add_argument("--provider", default="joeberg.provider")
    parser.add_argument("--platform", default="linux/amd64")
    parser.add_argument("--pin", nargs="*", default=[])
    args = parser.parse_args(argv)

    built = build(args.containerfile, args.provider, args.platform)
    print("built %s (%s bytes)" % (built["digest"], built.get("bytes")))
    for path in pin(args.pin, built["digest"]):
        print("pinned %s" % path)
    print("\nnext: python3 factory/package.py agents/<name>   # the template now names this digest")


if __name__ == "__main__":
    main(sys.argv[1:])
