#!/usr/bin/env bash
# Install QNX Software Center (QSC) + SDP 8.0 INSIDE the amd64 toolchain container.
#
# NOT YET RUN against a real SDP (step B0 only writes it; step T1 runs it).
#
# Run from the Mac:
#   docker run --rm -it --platform linux/amd64 \
#     -v ~/qnx800:/root/qnx800 -v ~/.qnx:/root/.qnx \
#     -v ~/Downloads:/installers:ro -v ~/qnx-secrets:/secrets:ro \
#     -v "$PWD":/work agentmandate-toolchain:dev \
#     bash /work/scripts/toolchain/install_sdp.sh
#
# Credentials: read from /secrets/myqnx.env (= ~/qnx-secrets/myqnx.env on the Mac,
# chmod 600, OUTSIDE the repo) which must define MYQNX_USER and MYQNX_PASSWORD.
# If that file is absent the script asks for them interactively. They are never
# echoed, never written to disk by this script, and xtrace is kept off.
#
# UNVERIFIED (check against `qnxsoftwarecenter_clt -help` before trusting):
#   - the QSC Linux installer name pattern and its non-interactive arguments
#   - qnxsoftwarecenter_clt flag names (-myqnx.user, -myqnx.password,
#     -syncLicenseKeys, -installBaseline, -destination, -cleanInstall)
#   - the SDP 8.0 baseline id "com.qnx.qnx800"
set -euo pipefail
set +x   # never trace: credentials pass through variables below

QSC_DIR="${QSC_DIR:-/root/qnx/qnxsoftwarecenter}"
SDP_DIR="${SDP_DIR:-/root/qnx800}"
SDP_BASELINE="${SDP_BASELINE:-com.qnx.qnx800}"   # UNVERIFIED id
INSTALLER_GLOB="${INSTALLER_GLOB:-/installers/qnx-setup-*.run}"

log() { echo "[install_sdp] $*"; }

if [ "$(uname -m)" != "x86_64" ]; then
  log "ERROR: must run in the linux/amd64 container (uname -m = $(uname -m))"; exit 1
fi

# ---- 1. QNX Software Center ---------------------------------------------------
if [ ! -x "$QSC_DIR/qnxsoftwarecenter_clt" ]; then
  # shellcheck disable=SC2206
  candidates=( $INSTALLER_GLOB )
  if [ ! -f "${candidates[0]:-}" ]; then
    log "ERROR: no QSC Linux installer matching $INSTALLER_GLOB (mount ~/Downloads at /installers)"; exit 1
  fi
  installer="${candidates[0]}"
  log "installing QSC from $(basename "$installer") into $QSC_DIR"
  mkdir -p "$(dirname "$QSC_DIR")"
  tmp="$(mktemp -d)"; cp "$installer" "$tmp/qsc.run"; chmod +x "$tmp/qsc.run"
  # UNVERIFIED argument set for an unattended install; if it fails, run
  # "$tmp/qsc.run --help" and adjust.
  "$tmp/qsc.run" force-override disable-auto-start agree-to-license-terms "$QSC_DIR"
  rm -rf "$tmp"
fi
CLT="$QSC_DIR/qnxsoftwarecenter_clt"
[ -x "$CLT" ] || { log "ERROR: $CLT not found after install"; exit 1; }

# ---- 2. Credentials (never echoed) -------------------------------------------
if [ -f /secrets/myqnx.env ]; then
  # shellcheck disable=SC1091
  . /secrets/myqnx.env
fi
if [ -z "${MYQNX_USER:-}" ]; then read -r -p "myQNX user: " MYQNX_USER; fi
if [ -z "${MYQNX_PASSWORD:-}" ]; then read -r -s -p "myQNX password: " MYQNX_PASSWORD; echo; fi

# ---- 3. Licence sync + SDP 8.0 install -----------------------------------------
log "syncing licence keys (UNVERIFIED flags)"
"$CLT" -syncLicenseKeys -myqnx.user="$MYQNX_USER" -myqnx.password="$MYQNX_PASSWORD" >/dev/null

log "installing baseline $SDP_BASELINE into $SDP_DIR (UNVERIFIED flags)"
"$CLT" -myqnx.user="$MYQNX_USER" -myqnx.password="$MYQNX_PASSWORD" \
  -installBaseline "$SDP_BASELINE" -destination "$SDP_DIR" -cleanInstall
unset MYQNX_PASSWORD

# ---- 4. Smoke check ----------------------------------------------------------
if [ -f "$SDP_DIR/qnxsdp-env.sh" ]; then
  # shellcheck disable=SC1091
  . "$SDP_DIR/qnxsdp-env.sh" >/dev/null
  log "QNX_HOST=$QNX_HOST"
  log "QNX_TARGET=$QNX_TARGET"
  qcc -V 2>&1 | head -20 || true
  command -v mkqnximage && mkqnximage --help 2>&1 | head -40 || log "mkqnximage not on PATH"
else
  log "ERROR: $SDP_DIR/qnxsdp-env.sh missing; install did not complete"; exit 1
fi
log "done"
