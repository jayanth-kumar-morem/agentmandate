#!/usr/bin/env bash
# AgentMandate toolchain wrapper.
#
# Two ways to use it:
#   source scripts/toolchain/env.sh      # defines the shell function `qsh`
#   qsh qcc -V                           # runs a command in the amd64 container with
#                                        # qnxsdp-env.sh sourced
# or directly:
#   scripts/toolchain/env.sh qcc -V
#
# Mounts (nothing secret is copied into the image or the repo):
#   $QNX_SDP_HOST  (default ~/qnx800) -> /root/qnx800   SDP 8.0 install
#   $QNX_LIC_HOST  (default ~/.qnx)   -> /root/.qnx     myQNX licence store
#   repo root                          -> /work
# Machine identity: --hostname agentmandate-qsc --mac-address 02:42:ac:11:00:aa, the same as
# install_sdp.sh, because the myQNX licence in ~/.qnx was activated for that identity (T1d).
# Override with AM_QSC_HOSTNAME / AM_QSC_MAC.
#
# Env knobs: AM_TOOLCHAIN_IMAGE (default agentmandate-toolchain:dev)
#            AM_QSH_ALLOW_NO_SDP=1  run even if $QNX_SDP_HOST/qnxsdp-env.sh is missing
#                                   (container smoke tests only; nothing QNX will work)
# Exit 3 with "SDP not installed: ..." when the SDP is missing. Never creates
# ~/qnx800 or ~/.qnx (install_sdp.sh does that).

_am_env_repo_root() {
  local here
  here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  (cd "$here/../.." && pwd)
}

AM_REPO_ROOT="${AM_REPO_ROOT:-$(_am_env_repo_root)}"
AM_TOOLCHAIN_IMAGE="${AM_TOOLCHAIN_IMAGE:-agentmandate-toolchain:dev}"
QNX_SDP_HOST="${QNX_SDP_HOST:-$HOME/qnx800}"
QNX_LIC_HOST="${QNX_LIC_HOST:-$HOME/.qnx}"
AM_QSC_HOSTNAME="${AM_QSC_HOSTNAME:-agentmandate-qsc}"
AM_QSC_MAC="${AM_QSC_MAC:-02:42:ac:11:00:aa}"

qsh() {
  if [ "$#" -eq 0 ]; then
    echo "usage: qsh <command...>   (runs inside $AM_TOOLCHAIN_IMAGE with qnxsdp-env.sh sourced)" >&2
    return 64
  fi
  if [ ! -f "$QNX_SDP_HOST/qnxsdp-env.sh" ] && [ "${AM_QSH_ALLOW_NO_SDP:-0}" != 1 ]; then
    echo "SDP not installed: run scripts/toolchain/install_sdp.sh (needs myQNX licence)" >&2
    return 3
  fi
  if [ ! -d "$QNX_LIC_HOST" ]; then
    echo "[qsh] warning: licence store $QNX_LIC_HOST missing; qcc will likely refuse to run" >&2
  fi
  local tty_flags=()
  if [ -t 0 ] && [ -t 1 ]; then tty_flags=(-it); fi
  # The command is passed as positional args to bash -c so quoting survives.
  local mounts=(-v "$AM_REPO_ROOT:/work")
  [ -d "$QNX_SDP_HOST" ] && mounts+=(-v "$QNX_SDP_HOST:/root/qnx800")
  [ -d "$QNX_LIC_HOST" ] && mounts+=(-v "$QNX_LIC_HOST:/root/.qnx")
  docker run --rm ${tty_flags[@]+"${tty_flags[@]}"} --platform linux/amd64 \
    --hostname "$AM_QSC_HOSTNAME" --mac-address "$AM_QSC_MAC" \
    "${mounts[@]}" \
    -w /work \
    "$AM_TOOLCHAIN_IMAGE" \
    bash -c '
      if [ -f /root/qnx800/qnxsdp-env.sh ]; then
        # shellcheck disable=SC1091
        . /root/qnx800/qnxsdp-env.sh >/dev/null
      else
        echo "[qsh] warning: /root/qnx800/qnxsdp-env.sh not found (SDP not installed yet?)" >&2
      fi
      exec "$@"
    ' qsh "$@"
}

# Executed (not sourced): run the given command.
if [ "${BASH_SOURCE[0]}" = "$0" ]; then
  set -euo pipefail
  qsh "$@"
fi
