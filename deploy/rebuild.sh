#!/bin/sh
# Rebuild the agent runtime image, re-pin every agent to the new digest, scan it, and write a
# receipt. No approval step here: promotion is the control plane's decision, made from the
# receipt (see docs/PURVIEW.md).
#
#   deploy/rebuild.sh            # build, pin, scan, receipt
#   deploy/rebuild.sh --no-scan  # skip the CVE pass (offline)
set -eu

ROOT=$(cd "$(dirname "$0")/.." && pwd)
cd "$ROOT"

SCAN=yes
[ "${1:-}" = "--no-scan" ] && SCAN=no

mkdir -p receipts
STAMP=$(date -u +%Y%m%dT%H%M%SZ)
RECEIPT="receipts/$STAMP.json"
COMMIT=$(git rev-parse --short HEAD 2>/dev/null || echo "uncommitted")

echo "== building deploy/agent-t0.Containerfile on the provider =="
DIGEST=$(python3 factory/build_image.py deploy/agent-t0.Containerfile --pin agents \
         | tee /dev/stderr | awk '/^built /{print $2}')
[ -n "$DIGEST" ] || { echo "no digest returned; aborting" >&2; exit 1; }

SCAN_STATUS="skipped"
if [ "$SCAN" = yes ] && [ -f factory/scan.py ]; then
    echo "== scanning =="
    if python3 factory/scan.py; then SCAN_STATUS="clean"; else SCAN_STATUS="findings"; fi
fi

python3 - "$RECEIPT" "$DIGEST" "$COMMIT" "$SCAN_STATUS" <<'PY'
import json, sys, time
path, digest, commit, scan = sys.argv[1:5]
receipt = {"built_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
           "image": "deploy/agent-t0.Containerfile",
           "digest": digest, "commit": commit, "scan": scan,
           "note": "re-pinned mechanically; promotion is the control plane's decision"}
with open(path, "w") as handle:
    json.dump(receipt, handle, indent=2)
    handle.write("\n")
print("receipt: %s" % path)
PY

# re-pack so every template names the digest the receipt recorded
python3 factory/package.py agents/* >/dev/null
echo "agents re-packed against $DIGEST"
