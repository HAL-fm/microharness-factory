"""Permutation registry: pick an adapter, prove it is usable, or say why not."""

import os

from adapters.iam.aws import AwsIam
from adapters.iam.gcp import GcpIam
from adapters.iam.keycloak import KeycloakIam
from adapters.iam.linux import LinuxIam

PERMUTATIONS = {"linux": LinuxIam, "aws": AwsIam, "gcp": GcpIam, "keycloak": KeycloakIam}
DEFAULT = "linux"


def names():
    return sorted(PERMUTATIONS)


def select(name=None):
    """Return (adapter, reason). Falls back to the default permutation loudly."""
    wanted = (name or os.environ.get("HARNESS_IAM") or DEFAULT).strip()
    factory = PERMUTATIONS.get(wanted)
    if not factory:
        return (PERMUTATIONS[DEFAULT](),
                "unknown permutation %r; known: %s — using %r" %
                (wanted, ", ".join(names()), DEFAULT))
    adapter = factory()
    usable, reason = adapter.probe()
    if not usable:
        fallback = PERMUTATIONS[DEFAULT]()
        return (fallback, "permutation %r is not usable (%s); using %r" % (wanted, reason, DEFAULT))
    return (adapter, "using %r: %s" % (wanted, reason))


def inventory():
    rows = []
    for name in names():
        adapter = PERMUTATIONS[name]()
        usable, reason = adapter.probe()
        rows.append({"permutation": name, "usable": usable, "reason": reason,
                     "capabilities": [c["name"] for c in adapter.capabilities()],
                     "requires": list(adapter.requires)})
    return rows
