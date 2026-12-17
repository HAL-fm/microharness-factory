# HAL-fm agent runtime T0 — our own CPython, built on a Diverge provider into its Store.
#
# Why: the vendor python-agent image is Debian userland (140 MB, 97 packages, apt/dpkg/pip)
# wrapped around a 20.8 MB static-pie runtime. We keep the runtime (it speaks the agent
# protocol) and replace everything else: the interpreter is ours, from a pinned tarball whose
# sha256 is asserted *inside* the build, and the userland is scratch + static-musl busybox.
#
# Why our own interpreter: the vendor base ships CPython 3.13.15 and the CVE gate found four
# fixable High/Critical findings against it (fixed in 3.13.16 / 3.13.18). 3.13.18 clears them.
# Provenance: python-build-standalone 20261215, sha256 f047c021…, PSF-2.0. The same hash is
# recorded in bundles/manifest.json as a build input, so the gate and the build agree.

FROM ghcr.io/hal-fm/python-agent@sha256:b2c67bd901aa18664b2a444cc4b7a7a4200e6bcbea6e2db540646ff47e808e9a AS fetcher
RUN python3 -c "import hashlib,urllib.request as u; \
d=u.urlopen('https://github.com/astral-sh/python-build-standalone/releases/download/20261215/cpython-3.13.18+20261215-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz',timeout=300).read(); \
assert hashlib.sha256(d).hexdigest()=='ff74eb4cbfedf13968cb04545b4626bbcd1c05bf976f7dbaa625cb5143ef44b7','checksum mismatch'; \
open('/tmp/py.tgz','wb').write(d)" \
 && mkdir -p /py && tar -xzf /tmp/py.tgz -C /py \
 && rm -rf /py/python/lib/python3.13/site-packages \
           /py/python/lib/python3.13/ensurepip \
           /py/python/lib/python3.13/idlelib \
           /py/python/lib/python3.13/tkinter \
           /py/python/lib/python3.13/pydoc_data \
           /py/python/lib/python3.13/test \
           /py/python/lib/python3.13/config-* \
           /py/python/include /py/python/share \
           /py/python/bin/pip3 /py/python/bin/pip3.13 /py/python/bin/pip \
           /py/python/bin/idle3 /py/python/bin/pydoc3 \
 && find /py/python -name '__pycache__' -type d -prune -exec rm -rf {} +

# Applet links have to be made in a stage that has a shell; scratch cannot RUN.
FROM docker.io/library/busybox@sha256:cbf412bcf1379481c80f65208703910fe543b3a948ae74a32a10ca3789dc13ab AS toolbox
RUN mkdir -p /applets && for a in id awk df uname wc grep sed head tail cat printf sort \
        cut tr date hostname ls env sleep mkdir rm cp mv; do ln -sf /bin/busybox /applets/$a; done

FROM ghcr.io/hal-fm/python-agent@sha256:b2c67bd901aa18664b2a444cc4b7a7a4200e6bcbea6e2db540646ff47e808e9a AS runtime
RUN mkdir -p /var/lib/diverge-python /workspace /root \
 && printf 'PRETTY_NAME="HAL-fm agent runtime T0 (own CPython 3.13.18)"\nNAME="hal-fm-agent-t0"\nVERSION_ID="0.2.0"\nID=hal-fm-t0\n' > /etc/os-release

FROM scratch
# the protocol runtime, and our own interpreter + stdlib
COPY --from=runtime /usr/local/bin/python-agent /usr/local/bin/python-agent
COPY --from=fetcher /py/python /usr/local

# the paths the runtime writes to, and the identity it expects
COPY --from=runtime /var/lib/diverge-python /var/lib/diverge-python
COPY --from=runtime /workspace /workspace
COPY --from=runtime /root /root
COPY --from=runtime /.diverge /.diverge
COPY --from=runtime /tmp /tmp
COPY --from=runtime /etc/passwd /etc/passwd
COPY --from=runtime /etc/group /etc/group
COPY --from=runtime /etc/nsswitch.conf /etc/nsswitch.conf
COPY --from=runtime /etc/ssl /etc/ssl
COPY --from=runtime /etc/os-release /etc/os-release

# exactly the libraries the runtime, busybox and the interpreter link against
COPY --from=runtime /usr/lib/x86_64-linux-gnu/libc.so.6 /usr/lib/x86_64-linux-gnu/libc.so.6
COPY --from=runtime /usr/lib/x86_64-linux-gnu/libm.so.6 /usr/lib/x86_64-linux-gnu/libm.so.6
COPY --from=runtime /usr/lib/x86_64-linux-gnu/libz.so.1 /usr/lib/x86_64-linux-gnu/libz.so.1
COPY --from=runtime /usr/lib/x86_64-linux-gnu/libffi.so.8 /usr/lib/x86_64-linux-gnu/libffi.so.8
COPY --from=runtime /usr/lib/x86_64-linux-gnu/libresolv.so.2 /usr/lib/x86_64-linux-gnu/libresolv.so.2
COPY --from=runtime /usr/lib/x86_64-linux-gnu/libpthread.so.0 /usr/lib/x86_64-linux-gnu/libpthread.so.0
COPY --from=runtime /usr/lib/x86_64-linux-gnu/libdl.so.2 /usr/lib/x86_64-linux-gnu/libdl.so.2
COPY --from=runtime /usr/lib/x86_64-linux-gnu/libutil.so.1 /usr/lib/x86_64-linux-gnu/libutil.so.1
COPY --from=runtime /usr/lib/x86_64-linux-gnu/libssl.so.3 /usr/lib/x86_64-linux-gnu/libssl.so.3
COPY --from=runtime /usr/lib/x86_64-linux-gnu/libcrypto.so.3 /usr/lib/x86_64-linux-gnu/libcrypto.so.3
COPY --from=runtime /usr/lib/x86_64-linux-gnu/ld-linux-x86-64.so.2 /lib64/ld-linux-x86-64.so.2

# one shell for procedures, static, plus the applets they use
COPY --from=toolbox /bin/busybox /bin/sh
COPY --from=toolbox /bin/busybox /bin/busybox
COPY --from=toolbox /applets /bin

LABEL org.opencontainers.image.title="hal-fm/agent-t0" \
      org.opencontainers.image.description="Scratch agent runtime: our own CPython 3.13.18 (pinned tarball), attested python-agent protocol runtime, static musl busybox. No package manager, no distro userland." \
      org.opencontainers.image.source="https://github.com/HAL-fm/microharness-factory" \
      org.opencontainers.image.licenses="PSF-2.0 AND GPL-2.0-or-later"

ENTRYPOINT ["/usr/local/bin/python-agent"]
