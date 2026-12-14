#!/usr/bin/env bash
# Drive the HOST half of the AgentMandate demo (DEMO.md) the same way every time:
#   check the leaky cell -> red hidden path, build refused (exit 2)
#   -> apply the prepared fix (examples/fix-logger.patch) to a TEMP copy
#   -> check passes (green graph) -> compile prints uids, allow table, device perms
#   -> mandate build (qcc + mkqnximage in the amd64 container) -> scripts/run_qemu.sh
# It pauses before each shot so you can narrate. It never fakes a QNX step: without
# the QNX SDP the build stops with exit 3 and so does this script.
#
# usage: scripts/demo_record.sh [options]
#   -y, --non-interactive   no keypress waits (sleep --pause seconds instead; default 0)
#   --pause SEC             seconds to wait before each shot in non-interactive mode
#   --record script|asciinema
#                           re-run this script under `script -q` or `asciinema rec`;
#                           the recording goes to logs/demo-<ts>.{typescript,cast}
#   --arch x86_64|aarch64le (default x86_64)
#   --qemu-timeout SEC      hard limit for the QEMU run (default 240)
#   --open | --no-open      open graph.html in the browser (default: open when interactive)
#   --generated DIR         passed to `mandate build --generated` (default: <repo>/generated)
#   --image-out DIR         passed to `mandate build --image-out` (default: <repo>/out)
#   --keep                  keep the temp work dir (printed at the start)
#   --dash                  also start `mandate dash <work copy> --follow` (127.0.0.1, free port) for
#                           the right-hand window; it follows the manifest (red -> green after the
#                           patch) and the next QEMU console log. Stopped when this script exits.
#
# Exit: 0 demo complete; 3 SDP not installed (target half not possible yet); 4 docker or
# toolchain image missing; 5 qcc/mkqnximage failed; 1 a host step did not behave as the
# demo expects (e.g. the leaky cell passed); otherwise the failing step's code.
# Written for macOS /bin/bash 3.2.
set -u

REPO="$(cd "$(dirname "$0")/.." && pwd)"
ORIG_ARGS=("$@")
INTERACTIVE=1; PAUSE=0; RECORD=""; ARCH=x86_64; QEMU_TIMEOUT=240; OPEN=""; KEEP=0; DASH=0; DASH_PID=""
GEN_ARG=(); OUT_ARG=()

while [ $# -gt 0 ]; do
  case "$1" in
    -y|--non-interactive) INTERACTIVE=0; shift;;
    --pause) PAUSE="$2"; shift 2;;
    --record) RECORD="$2"; shift 2;;
    --arch) ARCH="$2"; shift 2;;
    --qemu-timeout) QEMU_TIMEOUT="$2"; shift 2;;
    --open) OPEN=1; shift;;
    --no-open) OPEN=0; shift;;
    --generated) GEN_ARG=(--generated "$2"); shift 2;;
    --image-out) OUT_ARG=(--image-out "$2"); shift 2;;
    --keep) KEEP=1; shift;;
    --dash) DASH=1; shift;;
    -h|--help) sed -n '2,29p' "$0"; exit 0;;
    *) echo "demo_record: unknown option $1" >&2; exit 64;;
  esac
done
case "$ARCH" in x86_64) QARCH=x86_64;; aarch64|aarch64le) ARCH=aarch64le; QARCH=aarch64;;
  *) echo "demo_record: --arch must be x86_64 or aarch64le" >&2; exit 64;; esac
[ -t 0 ] || INTERACTIVE=0
[ -n "$OPEN" ] || OPEN=$INTERACTIVE

# ---- optional: re-run under a terminal recorder ---------------------------------
if [ -n "$RECORD" ]; then
  mkdir -p "$REPO/logs"
  ts="$(date +%Y%m%d-%H%M%S)"
  inner=()
  skip=0
  for a in ${ORIG_ARGS[@]+"${ORIG_ARGS[@]}"}; do
    if [ $skip = 1 ]; then skip=0; continue; fi
    if [ "$a" = "--record" ]; then skip=1; continue; fi
    inner+=("$a")
  done
  case "$RECORD" in
    script)
      out="$REPO/logs/demo-$ts.typescript"
      echo "[demo] recording terminal to $out (script -q)"
      script -q "$out" bash "$0" ${inner[@]+"${inner[@]}"}; rc=$?
      echo "[demo] recording saved: $out (replay: cat $out)"; exit $rc;;
    asciinema)
      command -v asciinema >/dev/null 2>&1 || { echo "demo_record: asciinema not installed (use --record script)" >&2; exit 69; }
      out="$REPO/logs/demo-$ts.cast"
      cmd="bash $(printf '%q' "$0")"
      for a in ${inner[@]+"${inner[@]}"}; do cmd="$cmd $(printf '%q' "$a")"; done
      asciinema rec --quiet -c "$cmd" "$out"; rc=$?
      echo "[demo] recording saved: $out (replay: asciinema play $out)"; exit $rc;;
    *) echo "demo_record: --record must be script or asciinema" >&2; exit 64;;
  esac
fi

# ---- helpers -----------------------------------------------------------------------
if [ -t 1 ]; then B=$'\033[1m'; D=$'\033[2m'; C=$'\033[36m'; Y=$'\033[33m'; Z=$'\033[0m'; else B=; D=; C=; Y=; Z=; fi
if [ -x "$REPO/.venv/bin/mandate" ]; then MANDATE="$REPO/.venv/bin/mandate"
elif command -v mandate >/dev/null 2>&1; then MANDATE="$(command -v mandate)"
else echo "demo_record: mandate CLI not found (run: make venv)" >&2; exit 1; fi
# show `mandate ...` on screen, run the real binary
mandate() { "$MANDATE" "$@"; }

WORK="$(mktemp -d "${TMPDIR:-/tmp}/am-demo.XXXXXX")"
stop_dash() {
  if [ -n "$DASH_PID" ] && kill -0 "$DASH_PID" 2>/dev/null; then
    kill -TERM "$DASH_PID" 2>/dev/null   # (async jobs of a script ignore SIGINT)
    n=0; while kill -0 "$DASH_PID" 2>/dev/null && [ $n -lt 50 ]; do sleep 0.1; n=$((n+1)); done
    kill -KILL "$DASH_PID" 2>/dev/null || true
    wait "$DASH_PID" 2>/dev/null || true
    echo "[demo] dash stopped (pid $DASH_PID)"
  fi
  DASH_PID=""
}
cleanup() {
  stop_dash
  if [ "$KEEP" = 1 ]; then echo "[demo] work dir kept: $WORK"; else rm -rf "$WORK"; fi
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

shot() {   # shot "<time>" "<title>" "<voiceover>"
  echo
  echo "${C}${B}==[ $1 ]== $2${Z}"
  [ -n "$3" ] && echo "${Y}VOICE: $3${Z}"
  if [ "$INTERACTIVE" = 1 ]; then
    printf '%s' "${D}(press Enter to run this shot)${Z}"; read -r _ </dev/tty || true
  elif [ "$PAUSE" != 0 ]; then
    sleep "$PAUSE"
  fi
}
# run "<display command>" cmd args... ; prints "$ <display>" then runs; sets RC
run() {
  local shown="$1"; shift
  echo "${B}\$ ${shown}${Z}"
  "$@"; RC=$?
  echo "${D}[exit $RC]${Z}"
}
expect_rc() {  # expect_rc <want> <what>
  if [ "$RC" != "$1" ]; then
    echo "[demo] unexpected: $2 exited $RC, expected $1 -- stopping" >&2; exit 1
  fi
}
open_graph() {  # open_graph <manifest> <outdir>
  if [ "$OPEN" = 1 ]; then
    run "mandate graph $1 --out $2 --open" mandate graph "$1" --out "$2" --open
  else
    run "mandate graph $1 --out $2" mandate graph "$1" --out "$2"
  fi
}

cd "$WORK" || exit 1
cp "$REPO/examples/cell-leaky.yaml" cell.yaml
cp "$REPO/examples/fix-logger.patch" fix-logger.patch
if [ "$DASH" = 1 ]; then
  dash_open=""; [ "$OPEN" = 1 ] && dash_open="--open"
  "$MANDATE" dash "$WORK/cell.yaml" --follow $dash_open ${GEN_ARG[@]+"${GEN_ARG[@]}"} > "$WORK/dash.out" 2>&1 &
  DASH_PID=$!
  n=0; while ! grep -q "serving" "$WORK/dash.out" 2>/dev/null && [ $n -lt 50 ]; do sleep 0.1; n=$((n+1)); done
  if grep -q "serving" "$WORK/dash.out"; then
    echo "[demo] $(grep serving "$WORK/dash.out")  [pid $DASH_PID]"
  else
    echo "[demo] dash did not start:" >&2; cat "$WORK/dash.out" >&2; exit 1
  fi
  OPEN=0   # the dash shows the graph; do not open graph.html pages as well
fi
echo "${D}[demo] AgentMandate host demo -- work dir $WORK (temp copy of examples/cell-leaky.yaml)${Z}"
echo "${D}[demo] mode: $([ "$INTERACTIVE" = 1 ] && echo interactive || echo non-interactive)  arch: $ARCH  browser: $([ "$OPEN" = 1 ] && echo open || echo no)${Z}"

# ---- 0:00 hidden path ------------------------------------------------------------
shot "0:00" "hidden path: check the leaky cell" \
     "Each AI looked safe on its own. Together, they could reach the motor."
run "mandate check cell.yaml --out leaky" mandate check cell.yaml --out leaky
expect_rc 2 "mandate check (leaky)"
open_graph cell.yaml leaky
expect_rc 0 "mandate graph (leaky)"

# ---- 0:15 fix ------------------------------------------------------------------------
shot "0:15" "fix: remove arm.move from logger, check again" \
     "One line: the logger keeps relaying, but it no longer holds arm.move. Now nothing untrusted reaches the arm."
run "cat fix-logger.patch" cat fix-logger.patch
run "patch cell.yaml < fix-logger.patch" patch -s cell.yaml fix-logger.patch
expect_rc 0 "patch"
run "mandate check cell.yaml --out fixed" mandate check cell.yaml --out fixed
expect_rc 0 "mandate check (fixed)"
open_graph cell.yaml fixed
expect_rc 0 "mandate graph (fixed)"

shot "0:20" "compile: what the checked manifest becomes" \
     "The same manifest compiles into what QNX enforces: a uid per agent, the gate's allow table with its hash, and the device permissions baked into the image."
run "mandate compile cell.yaml --out generated" mandate compile cell.yaml --out generated
expect_rc 0 "mandate compile"
run "grep -v '^#' generated/allow.tbl" grep -v '^#' generated/allow.tbl
run "grep -E '^(on |/proc/boot/arm)' generated/startup-agents.sh" grep -E '^(on |/proc/boot/arm)' generated/startup-agents.sh
run "grep perms generated/buildfile.snippet" grep perms generated/buildfile.snippet

# ---- 0:25 build the image ------------------------------------------------------------
shot "0:25" "build the QNX 8.0 image from the checked manifest" \
     "mandate build refuses anything that fails the check; this one passes, so it compiles the agents with qcc and builds the boot image."
run "mandate build cell.yaml --arch $ARCH" mandate build "$WORK/cell.yaml" --arch "$ARCH" \
    ${GEN_ARG[@]+"${GEN_ARG[@]}"} ${OUT_ARG[@]+"${OUT_ARG[@]}"}
case "$RC" in
  0) ;;
  3) echo "[demo] stopped at the build: QNX SDP 8.0 is not installed, so there is no image to boot."
     echo "[demo] next: scripts/toolchain/preflight.sh, then scripts/toolchain/install_sdp.sh (needs myQNX licence)."
     exit 3;;
  *) echo "[demo] mandate build failed (exit $RC); not starting QEMU." >&2; exit "$RC";;
esac

# ---- 0:30 boot -------------------------------------------------------------------------
IMG_DIR="$REPO/out/$ARCH"
if [ ${#OUT_ARG[@]} -gt 0 ]; then IMG_DIR="${OUT_ARG[1]}/$ARCH"; fi
shot "0:30" "boot QNX 8.0 in QEMU (console teed to logs/console-<ts>.log)" \
     "This is QNX 8.0 in QEMU. Every agent is its own process with its own uid."
run "scripts/run_qemu.sh --arch $QARCH --image-dir ${IMG_DIR#$REPO/} --timeout $QEMU_TIMEOUT --input examples/demo-console.txt --until AM-DEMO-END" \
    "$REPO/scripts/run_qemu.sh" --arch "$QARCH" --image-dir "$IMG_DIR" --timeout "$QEMU_TIMEOUT" \
    --input "$REPO/examples/demo-console.txt" --until 'AM-DEMO-END'
case "$RC" in
  0) echo "[demo] done. Console log: the newest logs/console-*.log";;
  124) echo "[demo] QEMU hit the ${QEMU_TIMEOUT}s limit before AM-DEMO-END; check the console log." >&2; exit 124;;
  *) exit "$RC";;
esac
