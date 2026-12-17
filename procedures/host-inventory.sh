#!/bin/sh
# Deterministic host inventory: no model, no network, read-only.
# Every command is in the attested image userland; nothing here installs or mutates.
set -eu

say() { printf '\n== %s ==\n' "$1"; }

say identity
id
printf 'kernel: %s\n' "$(uname -sr)"
printf 'host:   %s\n' "$(uname -n)"

say os
if [ -r /etc/os-release ]; then
  grep -E '^(PRETTY_NAME|VERSION_ID)=' /etc/os-release | sed 's/^/  /'
fi

say accounts_uid_ge_1000
awk -F: '$3 >= 1000 && $1 != "nobody" { printf "  %-16s uid=%-6s shell=%s\n", $1, $3, $7 }' /etc/passwd

say uid_zero
awk -F: '$3 == 0 { printf "  %s\n", $1 }' /etc/passwd

say privileged_groups
for g in root sudo wheel admin; do
  line=$(awk -F: -v g="$g" '$1 == g { print $1 "(" $3 "):" $4 }' /etc/group)
  [ -n "$line" ] && printf '  %s\n' "$line"
done

say sudoers
present=no
for f in /etc/sudoers /etc/sudoers.d/*; do
  if [ -f "$f" ]; then
    present=yes
    printf '  present: %s\n' "$f"
    if [ -r "$f" ]; then
      grep -vE '^[[:space:]]*(#|$)' "$f" 2>/dev/null | head -20 | sed 's/^/    /' || true
    else
      printf '    unreadable\n'
    fi
  fi
done
[ "$present" = no ] && printf '  no sudoers file: sudo is not configured on this host\n'

say disk
df -h / 2>/dev/null | sed 's/^/  /'

say memory
awk '/MemTotal|MemAvailable/ { printf "  %-14s %s kB\n", $1, $2 }' /proc/meminfo

say listening_sockets
if command -v ss >/dev/null 2>&1; then
  ss -ltn 2>/dev/null | sed 's/^/  /'
elif [ -r /proc/net/tcp ]; then
  printf '  ss not installed; /proc/net/tcp present (%s rows)\n' "$(wc -l < /proc/net/tcp)"
else
  printf '  no socket inventory available\n'
fi

say runtime
if command -v python3 >/dev/null 2>&1; then
  printf '  %s\n' "$(python3 -c 'import sys;print("python "+sys.version.split()[0])' 2>/dev/null || echo 'python3 present')"
else
  printf '  no python in this image\n'
fi
printf '  packages: %s\n' "$(dpkg -l 2>/dev/null | grep -c '^ii' || echo 'n/a')"

printf '\n== end ==\n'
