# Attestation: which identity signs what, and what a cross-signature can honestly claim

Two builders produce the same recipe today and get different digests (ghcr `af3116af…`, provider
Store `2e133b29…`). The temptation is to sign both and call it "double attested". Before doing
that, this file fixes what each signature can mean.

## What reproducibility we actually have

`factory/repro.py` builds the Containerfile twice with `--no-cache --timestamp 0
--rewrite-timestamp` and compares the image id, size and every layer digest:

```
built a in 96.4s
built b in 95.1s
id     9d62338e029a2503d3 vs 9d62338e029a2503d3
size   110242291 vs 110242291
layers 26 vs 26
reproducible: two clean builds produced identical bytes
```

So the recipe is deterministic **given a builder that pins timestamps**, and both bases are now
pinned by digest in the Containerfile (`ghcr.io/hal-fm/python-agent@sha256:b2c67bd9…`,
`docker.io/library/busybox@sha256:cbf412bc…`). Two builds cannot drift through a moving tag.

What is still missing for cross-*builder* equality: the Diverge provider's build request carries
no flags (`provider`, `containerfile`, `context`, `platforms`, `relay`), so it cannot be told
`--timestamp 0` or `--format docker`. Until it can, a provider build carries a creation timestamp
of "now" and therefore its own digest. That is an upstream ask, in the same category as non-root.

## Content equivalence, measured

Digests cannot agree across builders while the provider stamps "now" (measured: two back-to-back
provider builds of identical inputs gave `c8572c2a…` and `98d7b932…`; locally, dropping the
timestamp flags shifts the image by 53 bytes). Content is a different question, and `factory/equiv.py`
answers it by hashing every file in both images and diffing the listings:

```
files: 1192 local, 1192 in the container, 4 runtime-injected paths ignored
only in the local image  0
only in the container    0
content or mode differs  0

content-equivalent: same software, different container metadata
```

The only differences between the two builds are runtime injection, not recipe:
`/etc/hostname`, `/etc/hosts`, `/etc/resolv.conf` (mounted) and
`/.diverge/diverge-container-proxy` (a binary the provider injects into every container for its
network proxy — a trust dependency worth naming out loud).

So the honest cross-signature today is over a **content manifest hash**, not a digest. That claim
is true across builders and testable by anyone with the image and a container. Digest equality
arrives the day the provider can pin timestamps; the statement format does not change when it does.

## Can GitHub be the identity provider?

**For anything built in GitHub Actions, yes — keyless.** A workflow with `id-token: write` gets a
short-lived OIDC token whose claims name the repository, ref, commit and workflow; Sigstore's
Fulcio issues a certificate binding that identity, and cosign signs with it. No long-lived key
exists, and verification is a policy against the claims ("accept if repository ==
HAL-fm/microharness-factory and ref == refs/heads/main").

**For the provider build, no.** Those OIDC tokens only exist inside an Actions run. A build that
happens on the Diverge provider has no GitHub identity to present, so it can only be identified by
something the provider holds — its Diverge identity, or a pinned key.

Two caveats worth stating before anyone clicks "enable":

1. **Fulcio and Rekor are public services.** An entry reveals the repository, the digest and the
   time, to the internet, forever. That is a real leak for a private repo.
2. The Diverge ledger is already a transparency log with a public key
   (`ZFZUpb7szV8oPUWXTVn0Uz00dl9+g4h4O4hgM5k+rP4=`, kid `067785846e3565ef`). For private
   infrastructure it is the better log: same append-only role, no public metadata.

## The shape that works today

A statement per build, issuer-agnostic:

```json
{"builder":   {"issuer": "...", "subject": "..."},
 "inputs":    {"containerfile_sha256": "...", "bases": ["sha256:...", "sha256:..."],
               "toolchain": {"buildah": "...", "python": "3.13.18"}},
 "output":    {"digest": "sha256:..."},
 "created":   "...",
 "cross":     {"digest": "sha256:..."}}
```

`cross.digest` names the other builder's output. Each statement is signed by its own issuer, and
the verifier's policy decides what it will accept from whom. Then:

- **Two signatures, inputs agree, digests differ** → "two independent builds of one recipe; they
  are not claimed identical". Honest, useful, and what we can say today.
- **Two signatures, inputs and digests agree** → the strong claim, and it only becomes available
  when the provider can pin timestamps.

Cross-signing does not need *one* identity provider. It needs each signer to have an identity the
verifier trusts, plus a policy for what agreement means. Mixing issuers is the normal case; the
artifact should not care which one signed it.
