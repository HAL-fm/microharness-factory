"""Compare a local image with the one the daemon runs, by content.

The hashing lives in factory/manifest.py so attest.py makes the same claims; this is the diff view.

A container digest covers what the builder stamped (creation time, layer mtimes), so one recipe
built by two builders never matches — measured: the Diverge provider produced two different
digests for identical inputs back to back. Content is answerable, and it is what a cross-builder
claim has to be about until the builder can pin timestamps.

Runtime-injected paths are excluded because they belong to the container, not the image:
/etc/hostname, /etc/hosts, /etc/resolv.conf (mounted) and /.diverge/diverge-container-proxy
(injected by the provider for its network proxy).

    python3 factory/equiv.py --image localhost/hal-fm/agent-t0:0.2.1 --agent equiv-probe
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from factory.manifest import compare, digest_of, in_daemon, listing, locally  # noqa: E402


def main(argv):
    parser = argparse.ArgumentParser()
    parser.add_argument("--image", required=True, help="local image reference")
    parser.add_argument("--agent", required=True, help="a running agent built from the other image")
    args = parser.parse_args(argv)

    left = listing(locally(args.image))
    right = listing(in_daemon(args.agent))
    result = compare(left, right)

    print("files: %d local, %d in the container" % (len(left), len(right)))
    print("local     manifest %s" % digest_of(left))
    print("container manifest %s" % digest_of(right))
    for key, label in (("only_local", "only in the local image"),
                       ("only_remote", "only in the container"),
                       ("changed", "content or mode differs")):
        print("%-24s %d" % (label, len(result[key])))
        for path in result[key][:10]:
            print("   ", path)
            if path in left and path in right:
                print("      local    ", left[path][:80])
                print("      container", right[path][:80])

    if result["equivalent"]:
        print("\ncontent-equivalent: same software, different container metadata")
        return 0
    print("\ncontent differs: the two builds are not the same image in substance")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
