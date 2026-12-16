"""Pin a bundle binary by sha256, so its adapter may switch on.

    python3 factory/pin.py aws-cli ./aws
"""

import hashlib
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MANIFEST = os.path.join(ROOT, "bundles", "manifest.json")


def main(argv):
    if len(argv) != 2:
        raise SystemExit("usage: pin.py <bundle-id> <path-to-binary>")
    bundle_id, binary = argv
    with open(MANIFEST) as handle:
        data = json.load(handle)
    entry = (data.get("bundles") or {}).get(bundle_id)
    if not entry:
        raise SystemExit("no such bundle %r; declared: %s" %
                         (bundle_id, ", ".join(data.get("bundles") or {})))
    hasher = hashlib.sha256()
    with open(binary, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 16), b""):
            hasher.update(chunk)
    entry["sha256"] = hasher.hexdigest()
    entry["enabled"] = True
    entry["path"] = os.path.basename(binary)
    entry["reason"] = "pinned; re-verified on every run"
    data["bundles"][bundle_id] = entry
    with open(MANIFEST, "w") as handle:
        json.dump(data, handle, indent=2, sort_keys=True)
        handle.write("\n")
    print("%-12s sha256=%s enabled=%s" % (bundle_id, entry["sha256"], entry["enabled"]))
    print("record provenance (url + version) in the manifest before committing")


if __name__ == "__main__":
    main(sys.argv[1:])
