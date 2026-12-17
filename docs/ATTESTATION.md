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

## Single identity, reached

The package is public and the provider can fetch it: a template naming
`sha256:af3116af…` with `references: [{"registry": "ghcr.io", "name": "hal-fm/agent-t0"}]` runs,
and the agent reports `python 3.13.18` from inside it. So there is now one digest in two stores
instead of two digests in two stores — the provider pulls the published manifest rather than
rebuilding it.

Consequences:

- Agents are pinned to the **published** digest with a registry reference, so `agent.json` names the
  same bytes ghcr serves. No local rebuild is involved on the provider side.
- For those agents the cross-signature can claim **identity**, not just equivalence.
- Content equivalence (`factory/equiv.py`) is still the tool for the case that remains: comparing
  two *builds*. It is no longer needed to reconcile two *identities*.

What still needs the missing `delete:packages` scope: the two untagged manifests left in the
package, one of which is the vulnerable `0.2.0`. Both tags now serve the safe image, so nothing is
offered by tag, but the old manifest is still pullable by anyone who knows its digest.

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

## Signing, implemented

`factory/attest.py` builds the statement, signs it and verifies the signature before it reports
success. Signing is OpenSSH's: `ssh-keygen -Y sign -n hal-fm-attest`, verified against an
allowed-signers policy with principal `hal-fm`. No new dependency, and the private key is a 0600
file at `~/.config/hal-fm/attest_ed25519` until OpenBao Transit takes over — swapping the signer is
one function, not a redesign.

```
$ python3 factory/attest.py --image localhost/hal-fm/t0-noflag --agent equiv-probe \
      --store-digest sha256:c8572c2a…
receipt   receipts/20261217T074246Z-agent-runtime-t0.json
signature receipts/20261217T074246Z-agent-runtime-t0.json.sig
content   1192 files, manifest 009b4b4e96a68f34
cross     container manifest 009b4b4e96a68f34, equivalent=True
verified  yes
```

What the receipt carries: builder, `containerfile_sha256`, both base digests, the toolchain, the
content manifest for the local image **and** for the container the daemon runs, the local output
digest, and the cross digest with the note that it is content-equivalent rather than digest-equal.

Proven to detect tampering: flipping one field in the statement makes `--verify` report
`Signature verification failed: incorrect signature`. `--recheck` goes further and recomputes the
manifest from the image, so a valid signature over a stale claim is caught too.

What it does not prove: that the key holder built it. A signature binds the statement to a key, and
the content hash ties that statement to an image — the chain from key to *person* is the identity
provider's job (Keycloak), which is why the issuer and subject are fields rather than assumptions.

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
