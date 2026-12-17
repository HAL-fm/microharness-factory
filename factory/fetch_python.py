"""Fetch a python-build-standalone asset and verify it against the release's own checksum.

Nothing is trusted because the URL said so: the sha256 is compared with the published
companion file, and the result is what we pin in bundles/manifest.json.
"""

import hashlib
import json
import os
import sys
import urllib.request

ASSET = sys.argv[1] if len(sys.argv) > 1 else \
    "cpython-3.13.18+20261215-x86_64-unknown-linux-gnu-install_only.tar.gz"
RELEASE = sys.argv[2] if len(sys.argv) > 2 else "20261215"
BASE = "https://github.com/astral-sh/python-build-standalone/releases/download/%s" % RELEASE
OUT = "/tmp/cpython-standalone"
os.makedirs(OUT, exist_ok=True)


def fetch(url, path):
    with urllib.request.urlopen(url, timeout=180) as response, open(path, "wb") as handle:
        while True:
            chunk = response.read(1 << 16)
            if not chunk:
                break
            handle.write(chunk)


target = os.path.join(OUT, ASSET)
if not os.path.exists(target):
    print("downloading", ASSET)
    fetch("%s/%s" % (BASE, ASSET), target)

digest = hashlib.sha256()
with open(target, "rb") as handle:
    for chunk in iter(lambda: handle.read(1 << 16), b""):
        digest.update(chunk)
actual = digest.hexdigest()

published = None
for suffix in (".sha256", ".sha256sum"):
    try:
        with urllib.request.urlopen("%s/%s%s" % (BASE, ASSET, suffix), timeout=60) as response:
            published = response.read().decode().split()[0].strip()
        break
    except Exception:
        continue

print(json.dumps({"asset": ASSET, "url": "%s/%s" % (BASE, ASSET),
                  "bytes": os.path.getsize(target), "sha256": actual,
                  "published": published,
                  "match": (published == actual) if published else None}, indent=2))
if published and published != actual:
    raise SystemExit("checksum mismatch: refusing to use this asset")
if not published:
    print("WARNING: no published checksum found; the hash above is what we would pin")
