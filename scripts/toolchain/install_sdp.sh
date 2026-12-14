#!/usr/bin/env bash
# Install QNX Software Center (QSC) + QNX SDP 8.0 for AgentMandate (step T1).
#
# Run on the Mac:   scripts/toolchain/install_sdp.sh [--dry-run] [--clt-help | --activate]
#
# HOST mode (default) does:
#   1. find the QSC Linux installer in ~/Downloads (qnx-setup*.run / qnxsoftwarecenter*.run;
#      override with AM_QSC_INSTALLER=/path/to/file.run)
#   2. require ~/qnx-secrets/myqnx.env (chmod 600, OUTSIDE the repo) with lines
#        MYQNX_USER=<myQNX login>
#        MYQNX_PASSWORD=<myQNX password>
#        QNX_LICENSE_KEY=<XXXX-XXXX-XXXX-XXXX-XXXX>   (needed for --activate only)
#      (the file is parsed as KEY=VALUE text, never executed, never printed)
#   3. require Docker Desktop + the agentmandate-toolchain:dev image
#   4. docker run --platform linux/amd64 with
#        <installer dir>  -> /installers (ro)      ~/qnx-secrets -> /secrets (ro)
#        ~/qnx800         -> /root/qnx800          ~/.qnx        -> /root/.qnx   (licence store)
#        docker volume agentmandate-qsc -> /root/qnx (persistent QSC install)
#        repo             -> /work (ro)
#      with a FIXED machine identity: --hostname agentmandate-qsc --mac-address 02:42:ac:11:00:aa
#      (myQNX licence activation is tied to the machine; a fresh container would otherwise look
#      like a new machine every run; override with AM_QSC_HOSTNAME / AM_QSC_MAC), and ~/.qnx
#      mounted as the licence store so the activation persists between runs,
#      and re-runs this script inside with --in-container.
#   Output is teed to logs/install_sdp-<ts>.log with the user name and password masked.
#
# CONTAINER mode (--in-container) installs QSC into the volume if needed, then
#   qnxsoftwarecenter_clt: sync licence keys, install SDP 8.0 into /root/qnx800 (= ~/qnx800),
#   then smoke-checks qnxsdp-env.sh, qcc -V and mkqnximage --help.
#
# --dry-run   host mode: print what would run (paths and mounts only), start nothing
# --clt-help  container mode: print `qnxsoftwarecenter_clt -help` instead of installing (for T1)
# --activate  container mode: run, each exactly once, -addLicenseKey <QNX_LICENSE_KEY>,
#             -activateAll, -listLicenseKeys (all output masked), then exit without installing
#             (T1d). Activation is tied to the machine identity above; do not loop it.
#             (T1c showed -syncLicenseKeys stores no key locally, so -activateAll alone found none.)
#
# UNVERIFIED:
#   - QSC installer arguments "force-override disable-auto-start agree-to-license-terms <dir>"
#     (QSC was already in the agentmandate-qsc volume for T1a-T1d, so this path did not run)
#   - whether the CLT can take the password other than on its command line (inside the
#     throw-away container the password is visible to `ps` for the duration of the call)
# Verified with QSC 2.0.4 (2026-12-14):
#   T1a: `-myqnx.user <u> -myqnx.password <p>` (space form) with -syncLicenseKeys /
#     -listAccessible; baseline id com.qnx.qnx800 (p2 name "QNX Software Development
#     Platform 8.0", packageType=baseline, version 8.0.0.00141T202311271501L). QSC names its
#     server-cache repos after the login with non-alphanumerics turned into "_", so that form
#     is masked too.
#   T1b: -cleanInstall tries to delete the destination itself, a bind-mount root here
#     ("Cannot delete /root/qnx800 fully"), so it is not used; the CLT prints licence keys in
#     plain text in its errors, so any XXXX-XXXX-XXXX-XXXX-XXXX string is masked.
#   T1d: -addLicenseKey + -activateAll (fixed machine identity), then -installBaseline
#     com.qnx.qnx800 -destination /root/qnx800 installed SDP 8.0 (381 s).
# Written for macOS /bin/bash 3.2 (host mode) and Ubuntu bash (container mode).
set -euo pipefail
set +x

MODE=host; DRY=0; CLT_HELP=0; CLT_ACTIVATE=0
for a in "$@"; do
  case "$a" in
    --in-container) MODE=container;;
    --dry-run) DRY=1;;
    --clt-help) CLT_HELP=1;;
    --activate) CLT_ACTIVATE=1;;
    -h|--help) sed -n '2,54p' "$0"; exit 0;;
    *) echo "install_sdp: unknown argument $a" >&2; exit 64;;
  esac
done

log() { echo "[install_sdp] $*"; }
die() { echo "[install_sdp] ERROR: $1" >&2; exit "${2:-1}"; }

# ============================================================================ host
if [ "$MODE" = host ]; then
  REPO="$(cd "$(dirname "$0")/../.." && pwd)"
  SECRETS_DIR="${AM_SECRETS_DIR:-$HOME/qnx-secrets}"
  SECRETS="$SECRETS_DIR/myqnx.env"
  SDP_HOST="${QNX_SDP_HOST:-$HOME/qnx800}"
  LIC_HOST="${QNX_LIC_HOST:-$HOME/.qnx}"
  IMAGE="${AM_TOOLCHAIN_IMAGE:-agentmandate-toolchain:dev}"
  VOLUME="${AM_QSC_VOLUME:-agentmandate-qsc}"
  QSC_HOSTNAME="${AM_QSC_HOSTNAME:-agentmandate-qsc}"
  QSC_MAC="${AM_QSC_MAC:-02:42:ac:11:00:aa}"

  INSTALLER="${AM_QSC_INSTALLER:-}"
  if [ -z "$INSTALLER" ]; then
    for f in "$HOME"/Downloads/qnx-setup*.run "$HOME"/Downloads/qnxsoftwarecenter*.run; do
      [ -f "$f" ] && { INSTALLER="$f"; break; }
    done
  fi
  [ -n "$INSTALLER" ] && [ -f "$INSTALLER" ] || \
    die "no QSC Linux installer found (looked for ~/Downloads/qnx-setup*.run and ~/Downloads/qnxsoftwarecenter*.run; set AM_QSC_INSTALLER=...)" 2
  log "installer: $INSTALLER"

  [ -f "$SECRETS" ] || die "credentials file $SECRETS not found (create it, chmod 600, with MYQNX_USER= and MYQNX_PASSWORD= lines)" 2
  perm="$(stat -f '%Lp' "$SECRETS" 2>/dev/null || stat -c '%a' "$SECRETS")"
  [ "$perm" = 600 ] || [ "$perm" = 400 ] || die "$SECRETS has mode $perm; run: chmod 600 $SECRETS" 2
  grep -q '^MYQNX_USER=.' "$SECRETS" || die "$SECRETS has no MYQNX_USER= line" 2
  grep -q '^MYQNX_PASSWORD=.' "$SECRETS" || die "$SECRETS has no MYQNX_PASSWORD= line" 2
  [ $CLT_ACTIVATE -eq 0 ] || grep -q '^QNX_LICENSE_KEY=.' "$SECRETS" || die "$SECRETS has no QNX_LICENSE_KEY= line (needed for --activate)" 2
  case "$SECRETS_DIR" in "$REPO"|"$REPO"/*) die "secrets dir must be outside the repo" 2;; esac
  log "credentials: $SECRETS (mode $perm; contents not shown)"

  inst_dir="$(cd "$(dirname "$INSTALLER")" && pwd)"; inst_name="$(basename "$INSTALLER")"
  set -- docker run --rm -i --platform linux/amd64 \
    --hostname "$QSC_HOSTNAME" --mac-address "$QSC_MAC" \
    -v "$inst_dir:/installers:ro" -v "$SECRETS_DIR:/secrets:ro" \
    -v "$SDP_HOST:/root/qnx800" -v "$LIC_HOST:/root/.qnx" \
    -v "$VOLUME:/root/qnx" -v "$REPO:/work:ro" \
    -e "AM_QSC_INSTALLER=/installers/$inst_name" -e "AM_CLT_HELP=$CLT_HELP" -e "AM_CLT_ACTIVATE=$CLT_ACTIVATE" \
    "$IMAGE" bash /work/scripts/toolchain/install_sdp.sh --in-container
  if [ $DRY -eq 1 ]; then
    log "dry run; would create (if missing): $SDP_HOST $LIC_HOST, docker volume $VOLUME"
    log "dry run; would run: $*"
    exit 0
  fi
  docker info >/dev/null 2>&1 || die "docker is not running (start Docker Desktop)" 4
  docker image inspect "$IMAGE" >/dev/null 2>&1 || die "toolchain image $IMAGE missing: make toolchain-image" 4
  mkdir -p "$SDP_HOST" "$LIC_HOST" "$REPO/logs"
  LOGF="$REPO/logs/install_sdp-$(date +%Y%m%d-%H%M%S).log"
  log "log: $LOGF (credentials masked)"
  # The container masks credentials in everything it prints; --rm removes it on exit.
  set +e
  "$@" 2>&1 | tee "$LOGF"
  rc=${PIPESTATUS[0]}
  set -e
  if [ "$rc" -ne 0 ]; then log "failed (exit $rc)"
  elif [ $CLT_HELP -eq 1 ]; then log "CLT help printed (nothing installed)"
  elif [ $CLT_ACTIVATE -eq 1 ]; then log "activation run finished (nothing installed)"
  else log "SDP 8.0 installed in $SDP_HOST -- next: scripts/toolchain/preflight.sh"; fi
  exit "$rc"
fi

# ======================================================================= container
[ "$(uname -m)" = x86_64 ] || die "container mode must run under linux/amd64 (uname -m = $(uname -m))"
QSC_DIR="${QSC_DIR:-/root/qnx/qnxsoftwarecenter}"
SDP_DIR="${SDP_DIR:-/root/qnx800}"
SDP_BASELINE="${SDP_BASELINE:-com.qnx.qnx800}"       # verified with -listAccessible in T1a

# Read KEY=VALUE pairs without executing the file. Optional surrounding quotes are stripped.
MYQNX_USER=""; MYQNX_PASSWORD=""; QNX_LICENSE_KEY=""
if [ -f /secrets/myqnx.env ]; then
  while IFS= read -r line || [ -n "$line" ]; do
    case "$line" in
      MYQNX_USER=*) v="${line#MYQNX_USER=}";;
      MYQNX_PASSWORD=*) v="${line#MYQNX_PASSWORD=}";;
      QNX_LICENSE_KEY=*) v="${line#QNX_LICENSE_KEY=}";;
      *) continue;;
    esac
    v="${v%\"}"; v="${v#\"}"; v="${v%\'}"; v="${v#\'}"
    case "$line" in
      MYQNX_USER=*) MYQNX_USER="$v";;
      MYQNX_PASSWORD=*) MYQNX_PASSWORD="$v";;
      *) QNX_LICENSE_KEY="$v";;
    esac
  done < /secrets/myqnx.env
fi
[ -n "$MYQNX_USER" ] && [ -n "$MYQNX_PASSWORD" ] || die "no credentials in /secrets/myqnx.env"
export AM_MASK_1="$MYQNX_PASSWORD" AM_MASK_2="$MYQNX_USER" AM_MASK_3="${MYQNX_USER//[^A-Za-z0-9]/_}"
export AM_MASK_4="$QNX_LICENSE_KEY" AM_MASK_5="${QNX_LICENSE_KEY//-/}"

# Replace any occurrence of the password / user name in a stream (values come from the
# environment, so they never appear on awk's command line).
mask() {
  awk 'BEGIN { p = ENVIRON["AM_MASK_1"]; u = ENVIRON["AM_MASK_2"]; d = ENVIRON["AM_MASK_3"]
               k = ENVIRON["AM_MASK_4"]; c = ENVIRON["AM_MASK_5"] }
       { line = $0
         if (p != "") while ((i = index(line, p)) > 0) line = substr(line, 1, i-1) "********" substr(line, i+length(p))
         if (u != "") while ((i = index(line, u)) > 0) line = substr(line, 1, i-1) "<myqnx-user>" substr(line, i+length(u))
         if (d != "") while ((i = index(line, d)) > 0) line = substr(line, 1, i-1) "<myqnx-user>" substr(line, i+length(d))
         if (k != "") while ((i = index(line, k)) > 0) line = substr(line, 1, i-1) "<licence-key>" substr(line, i+length(k))
         if (c != "") while ((i = index(line, c)) > 0) line = substr(line, 1, i-1) "<licence-key>" substr(line, i+length(c))
         print line; fflush() }' | sed -u -E 's/[A-Z0-9]{4}(-[A-Z0-9]{4}){4}/<licence-key>/g'
}

CLT="$QSC_DIR/qnxsoftwarecenter/qnxsoftwarecenter_clt"   # the installer appends /qnxsoftwarecenter to its target dir (verified with QSC 2.0.4)
if [ ! -x "$CLT" ]; then
  [ -f "${AM_QSC_INSTALLER:-}" ] || die "installer ${AM_QSC_INSTALLER:-<unset>} not mounted"
  log "installing QSC from $(basename "$AM_QSC_INSTALLER") into $QSC_DIR (persistent volume)"
  mkdir -p "$(dirname "$QSC_DIR")"
  tmp="$(mktemp -d)"; cp "$AM_QSC_INSTALLER" "$tmp/qsc.run"; chmod +x "$tmp/qsc.run"
  "$tmp/qsc.run" force-override disable-auto-start agree-to-license-terms "$QSC_DIR" 2>&1 | mask   # UNVERIFIED args
  rm -rf "$tmp"
fi
[ -x "$CLT" ] || die "$CLT not found after QSC install"

if [ "${AM_CLT_HELP:-0}" = 1 ]; then
  "$CLT" -help 2>&1 | mask
  exit 0
fi

if [ "${AM_CLT_ACTIVATE:-0}" = 1 ]; then
  # QSC 2.0.4 -help: "-addLicenseKey <key> - activate license key", "-activateAll - activate all
  # license keys that require remote activation". Each runs exactly once; never retried here.
  [ -n "$QNX_LICENSE_KEY" ] || die "no QNX_LICENSE_KEY in /secrets/myqnx.env"
  set +e
  log "hostname $(hostname); -addLicenseKey <licence-key> (once)"
  "$CLT" -myqnx.user "$MYQNX_USER" -myqnx.password "$MYQNX_PASSWORD" -addLicenseKey "$QNX_LICENSE_KEY" 2>&1 | mask
  krc=${PIPESTATUS[0]}
  log "addLicenseKey exit $krc; -activateAll (once)"
  "$CLT" -myqnx.user "$MYQNX_USER" -myqnx.password "$MYQNX_PASSWORD" -activateAll 2>&1 | mask
  arc=${PIPESTATUS[0]}
  log "activateAll exit $arc; -listLicenseKeys (keys masked):"
  "$CLT" -listLicenseKeys 2>&1 | mask
  log "listLicenseKeys exit ${PIPESTATUS[0]}"
  [ "$krc" -eq 0 ] && [ "$arc" -eq 0 ]; exit $?
fi

log "syncing myQNX licence keys"
"$CLT" -myqnx.user "$MYQNX_USER" -myqnx.password "$MYQNX_PASSWORD" -syncLicenseKeys 2>&1 | mask
log "installing $SDP_BASELINE into $SDP_DIR (-installBaseline/-destination verified in T1d)"
"$CLT" -myqnx.user "$MYQNX_USER" -myqnx.password "$MYQNX_PASSWORD" \
  -installBaseline "$SDP_BASELINE" -destination "$SDP_DIR" 2>&1 | mask
unset MYQNX_PASSWORD AM_MASK_1

[ -f "$SDP_DIR/qnxsdp-env.sh" ] || die "$SDP_DIR/qnxsdp-env.sh missing: SDP install did not complete"
# shellcheck disable=SC1091
. "$SDP_DIR/qnxsdp-env.sh" >/dev/null
log "QNX_HOST=$QNX_HOST"
log "QNX_TARGET=$QNX_TARGET"
qcc -V 2>&1 | head -20 || true
# mkqnximage writes an options file into the current directory (/work is read-only here), and
# `| head` closes the pipe early (SIGPIPE, exit 141 under pipefail): run it from /tmp and do
# not let the truncated help fail the install (seen in T1d after a successful install).
if command -v mkqnximage >/dev/null; then (cd /tmp && mkqnximage --help 2>&1 | head -60) || true; else log "mkqnximage not on PATH"; fi
log "done"
