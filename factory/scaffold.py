"""Scaffold a new microharness agent from the IAM template.

    python3 factory/scaffold.py backup-auditor --permutation linux
"""

import json
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEMPLATE = os.path.join(ROOT, "agents", "iam-service")


def main(argv):
    if not argv:
        raise SystemExit("usage: scaffold.py <name> [--permutation aws|gcp|keycloak|linux]")
    name = argv[0]
    permutation = "linux"
    if "--permutation" in argv:
        permutation = argv[argv.index("--permutation") + 1]

    target = os.path.join(ROOT, "agents", name)
    if os.path.exists(target):
        raise SystemExit("%s already exists" % target)
    shutil.copytree(TEMPLATE, target, ignore=shutil.ignore_patterns("dist"))
    with open(os.path.join(target, "agent.json")) as handle:
        data = json.load(handle)
    data["name"] = name
    data["permutation"] = permutation
    with open(os.path.join(target, "agent.json"), "w") as handle:
        json.dump(data, handle, indent=2)
        handle.write("\n")
    print("created %s (permutation=%s)" % (os.path.relpath(target, ROOT), permutation))
    print("next: edit %s, then python3 factory/package.py agents/%s" %
          (os.path.join(os.path.relpath(target, ROOT), "prompt.md"), name))


if __name__ == "__main__":
    main(sys.argv[1:])
