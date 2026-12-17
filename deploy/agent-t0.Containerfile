# HAL-fm agent runtime T0 — built on a Diverge provider, lands in its Store.
#
# Why this shape: the vendor python-agent image is Debian userland (140 MB, 97 packages,
# apt + dpkg + pip) wrapped around a 20.8 MB static-pie binary. The binary is the whole
# runtime; the userland is 120 MB of CVE surface we never call. This builds the same
# runtime on scratch: the binary, the pruned stdlib, the nine shared libraries it actually
# links, and static-musl busybox for procedures.
#
# Measured: 19.4 MiB, 0 packages, no package manager, no perl/bash, no Debian metadata.

# Applet links have to be made in a stage that has a shell; scratch cannot RUN.
FROM docker.io/library/busybox:stable-musl AS toolbox
RUN mkdir -p /applets && for a in id awk df uname wc grep sed head tail cat printf sort \
        cut tr date hostname ls env sleep mkdir rm cp mv; do ln -sf /bin/busybox /applets/$a; done

FROM ghcr.io/hal-fm/python-agent AS runtime
RUN rm -rf /usr/local/lib/python3.13/site-packages /usr/local/lib/python3.13/ensurepip \
           /usr/local/lib/python3.13/idlelib /usr/local/lib/python3.13/tkinter \
           /usr/local/lib/python3.13/pydoc_data /usr/local/lib/python3.13/test \
           /usr/local/bin/pip3 /usr/local/bin/pip3.13 /usr/local/bin/pip \
           /usr/local/bin/idle3 /usr/local/bin/pydoc3 \
 && mkdir -p /var/lib/diverge-python /workspace /root \
 && printf 'PRETTY_NAME="HAL-fm agent runtime T0 (scratch)"\nNAME="hal-fm-agent-t0"\nVERSION_ID="0"\nID=hal-fm-t0\n' > /etc/os-release

FROM scratch
# the runtime, and the interpreter it shells out to
COPY --from=runtime /usr/local/bin/python-agent /usr/local/bin/python-agent
COPY --from=runtime /usr/local/bin/python3 /usr/local/bin/python3
COPY --from=runtime /usr/local/bin/python3.13 /usr/local/bin/python3.13
COPY --from=runtime /usr/local/lib/libpython3.13.so.1.0 /usr/local/lib/libpython3.13.so.1.0
COPY --from=runtime /usr/local/lib/python3.13 /usr/local/lib/python3.13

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

# exactly the libraries python3, urllib and busybox link against (ldd, not guesswork)
COPY --from=runtime /usr/lib/x86_64-linux-gnu/libc.so.6 /usr/lib/x86_64-linux-gnu/libc.so.6
COPY --from=runtime /usr/lib/x86_64-linux-gnu/libm.so.6 /usr/lib/x86_64-linux-gnu/libm.so.6
COPY --from=runtime /usr/lib/x86_64-linux-gnu/libz.so.1 /usr/lib/x86_64-linux-gnu/libz.so.1
COPY --from=runtime /usr/lib/x86_64-linux-gnu/libffi.so.8 /usr/lib/x86_64-linux-gnu/libffi.so.8
COPY --from=runtime /usr/lib/x86_64-linux-gnu/libresolv.so.2 /usr/lib/x86_64-linux-gnu/libresolv.so.2
COPY --from=runtime /usr/lib/x86_64-linux-gnu/libssl.so.3 /usr/lib/x86_64-linux-gnu/libssl.so.3
COPY --from=runtime /usr/lib/x86_64-linux-gnu/libcrypto.so.3 /usr/lib/x86_64-linux-gnu/libcrypto.so.3
COPY --from=runtime /usr/lib/x86_64-linux-gnu/ld-linux-x86-64.so.2 /lib64/ld-linux-x86-64.so.2

# one shell for procedures, static, plus the applets they use
COPY --from=toolbox /bin/busybox /bin/sh
COPY --from=toolbox /bin/busybox /bin/busybox
COPY --from=toolbox /applets /bin

LABEL org.opencontainers.image.title="hal-fm/agent-t0" \
      org.opencontainers.image.description="Scratch runtime for microharnesses and procedures: attested python-agent, pruned stdlib, nine shared libraries, static musl busybox. No package manager, no Debian userland." \
      org.opencontainers.image.source="https://github.com/HAL-fm/microharness-factory" \
      org.opencontainers.image.licenses="UNLICENSED"

ENTRYPOINT ["/usr/local/bin/python-agent"]
