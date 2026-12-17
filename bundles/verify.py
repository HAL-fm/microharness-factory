"""The bundle gate.

A capability that needs an external binary may only run when that binary is either part of
the attested image (integrity covered by the image digest) or pinned by sha256 here. There
is no third state: an unpinned tool is a capability that does not exist.

In a packed bundle the manifest arrives as BUNDLES, injected by the packager; when run from
the repo it is read from bundles/manifest.json. Nothing here touches __file__ at import time,
because the container evaluates the bundle from a string.
"""

import hashlib
import json
import os
import shutil


def _shipped():
    try:
        return BUNDLES  # injected by the packager
    except NameError:
        return None


def manifest(path=None):
    if path is None:
        shipped = _shipped()
        if shipped is not None:
            return shipped
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "manifest.json")
    with open(path) as handle:
        return json.load(handle)


def digest_of(binary_path):
    hasher = hashlib.sha256()
    with open(binary_path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 16), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def bundle_state(bundle_id, data=None):
    """Return {"ok": bool, "reason": str, "path": str|None} for one bundle."""
    entry = ((data or manifest()).get("bundles") or {}).get(bundle_id)
    if not entry:
        return {"ok": False, "reason": "bundle %r is not declared in the manifest" % bundle_id,
                "path": None}

    if entry.get("provided_by") == "image":
        return {"ok": True, "reason": "provided by the attested image %s" %
                                      str(entry.get("image_digest", "?"))[:19], "path": None}
    if entry.get("provided_by") == "build":
        # A build input, not a runtime binary: the tarball's sha256 is verified while the image
        # is built, and the image digest is what records the result. Verifying it again inside
        # the container would compare against an extracted tree, which is a different artifact.
        return {"ok": True, "reason": "verified at build time (sha256 %s…)" %
                                      str(entry.get("sha256", "?"))[:12], "path": None}

    binary = shutil.which(entry.get("path") or bundle_id)
    if not binary:
        return {"ok": False, "reason": "%s is not installed in this container" % entry.get("path"),
                "path": None}
    if not entry.get("sha256"):
        return {"ok": False, "reason": "binary %s is present but not pinned; refusing to use it"
                                       % binary, "path": binary}
    if not entry.get("enabled"):
        return {"ok": False, "reason": "%s is pinned but disabled in the manifest" % bundle_id,
                "path": binary}
    actual = digest_of(binary)
    if actual != entry["sha256"]:
        return {"ok": False, "reason": "sha256 mismatch for %s: manifest %s, found %s" %
                                       (binary, str(entry["sha256"])[:12], actual[:12]),
                "path": binary}
    return {"ok": True, "reason": "pinned and verified", "path": binary}


def report(path=None):
    data = manifest(path)
    return {bundle_id: bundle_state(bundle_id, data) for bundle_id in (data.get("bundles") or {})}


if __name__ == "__main__":
    failures = 0
    data = manifest()
    for bundle_id in sorted(data.get("bundles") or {}):
        result = bundle_state(bundle_id, data)
        entry = data["bundles"][bundle_id]
        if result["ok"]:
            print("ok   %-16s %s" % (bundle_id, result["reason"]))
        elif not entry.get("enabled"):
            print("off  %-16s %s" % (bundle_id, result["reason"]))
        else:
            print("FAIL %-16s %s" % (bundle_id, result["reason"]))
            failures += 1
    raise SystemExit(1 if failures else 0)
