#!/usr/bin/env bash
# T1 preflight: report which prerequisites for building the QNX image are present.
# Prints only yes/no, paths, file modes and tool versions -- never file contents,
# never credentials (the secrets file is checked with stat, not read).
#
# usage: scripts/toolchain/preflight.sh
# Exit 0 if everything T1 needs is present, else 1.
# Env: AM_PREFLIGHT_SKIP_DOCKER=1 skips the docker probe (tests).
# Written for macOS /bin/bash 3.2.
set -u

SDP_HOST="${QNX_SDP_HOST:-$HOME/qnx800}"
LIC_HOST="${QNX_LIC_HOST:-$HOME/.qnx}"
SECRETS="${AM_SECRETS_DIR:-$HOME/qnx-secrets}/myqnx.env"
IMAGE="${AM_TOOLCHAIN_IMAGE:-agentmandate-toolchain:dev}"
missing=""

row() { printf '%-26s %-4s %s\n' "$1" "$2" "$3"; [ "$2" = yes ] || missing="$missing, $1"; }

# 1. QSC Linux installer
inst=""
for f in "${AM_QSC_INSTALLER:-}" "$HOME"/Downloads/qnx-setup*.run "$HOME"/Downloads/qnxsoftwarecenter*.run; do
  [ -n "$f" ] && [ -f "$f" ] && { inst="$f"; break; }
done
if [ -n "$inst" ]; then row "installer present" yes "$inst"; else row "installer present" no "~/Downloads/qnx-setup*.run or qnxsoftwarecenter*.run"; fi

# 2. secrets file (mode only; contents are never read)
if [ -f "$SECRETS" ]; then
  mode="$(stat -f '%Lp' "$SECRETS" 2>/dev/null || stat -c '%a' "$SECRETS" 2>/dev/null)"
  if [ "$mode" = 600 ] || [ "$mode" = 400 ]; then row "secrets file present" yes "$SECRETS (mode $mode)"
  else row "secrets file present" no "$SECRETS exists but mode $mode (chmod 600 it)"; fi
else
  row "secrets file present" no "$SECRETS"
fi

# 3. licence store written by QSC
if [ -d "$LIC_HOST" ] && [ -n "$(ls -A "$LIC_HOST" 2>/dev/null)" ]; then
  row "~/.qnx licence present" yes "$LIC_HOST (non-empty)"
else
  row "~/.qnx licence present" no "$LIC_HOST (created by install_sdp.sh / QSC)"
fi

# 4. SDP
if [ -f "$SDP_HOST/qnxsdp-env.sh" ]; then row "~/qnx800 present" yes "$SDP_HOST/qnxsdp-env.sh"
else row "~/qnx800 present" no "$SDP_HOST/qnxsdp-env.sh"; fi

# 5. docker
if [ "${AM_PREFLIGHT_SKIP_DOCKER:-0}" = 1 ]; then
  row "docker up" no "(probe skipped)"
elif docker info >/dev/null 2>&1; then
  if docker image inspect "$IMAGE" >/dev/null 2>&1; then row "docker up" yes "daemon running; $IMAGE present"
  else row "docker up" no "daemon running but $IMAGE missing (make toolchain-image)"; fi
else
  row "docker up" no "daemon not reachable (start Docker Desktop)"
fi

# 6. qemu
q86="$(qemu-system-x86_64 --version 2>/dev/null | head -1)"
qa64="$(qemu-system-aarch64 --version 2>/dev/null | head -1)"
if [ -n "$q86" ] && [ -n "$qa64" ]; then row "qemu present" yes "x86_64: $q86; aarch64: $qa64"
else row "qemu present" no "x86_64: ${q86:-missing}; aarch64: ${qa64:-missing}"; fi

if [ -z "$missing" ]; then
  echo "PREFLIGHT: READY for T1"
  exit 0
fi
echo "PREFLIGHT: NOT READY -- missing: ${missing#, }"
exit 1
