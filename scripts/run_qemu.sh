#!/usr/bin/env bash
# Boot an AgentMandate QNX 8.0 image with the NATIVE Mac qemu (Homebrew QEMU 11.1.x).
# Serial console -> stdout, teed to logs/console-<ts>.log; hard timeout; qemu is
# always killed on exit (trap). Refuses to start if no image exists.
#
# usage: scripts/run_qemu.sh [options]
#   --arch x86_64|aarch64     target arch (aarch64le accepted)          (default x86_64)
#   --image-dir DIR           where build_image.sh put the image        (default out/<arch-dir>)
#   --kernel FILE             IFS to boot   (default: first of DIR/ifs.bin, DIR/ifs-*.bin, DIR/*.ifs)
#   --disk FILE               disk image    (default: first of DIR/disk-qemu.vmdk, DIR/disk*.img/.qcow2/.vmdk)
#   --timeout SEC             hard kill after SEC seconds                 (default 300)
#   --until REGEX             stop (exit 0) as soon as the console log matches REGEX (grep -E)
#   --input FILE              type FILE's lines into the console after --boot-wait s, --line-delay s apart
#                             (blank lines and lines starting with '#' are skipped)
#   --boot-wait SEC           (default 30)     --line-delay SEC (default 2)
#   --mem MB                  (default 1024)   --smp N (default 2)
#   --hvf                     aarch64 only: try -accel hvf -cpu host instead of TCG (UNVERIFIED for QNX)
#   --dry-run                 print the qemu command line and exit (needs the image files to exist)
# Extra qemu args: QEMU_EXTRA="...".
#
# Exit: qemu's exit status; 0 if --until matched; 124 on timeout; 66 if no image; 69 if qemu missing.
#
# Verified in T1e: the x86_64 command below booted an SDP 8.0 `mkqnximage --type=qemu
# --arch=x86_64` image (output/ifs.bin + output/disk-qemu.vmdk) to a root shell under TCG.
# The flags mirror mkqnximage's qemu/runimage, with user-mode networking instead of a bridge.
# UNVERIFIED: the aarch64 command (same runimage source, not booted yet) and --hvf.
# Written for macOS /bin/bash 3.2.
set -u

ARCH=x86_64; IMAGE_DIR=""; KERNEL=""; DISK=""; TIMEOUT=300; UNTIL=""; INPUT=""
BOOT_WAIT=30; LINE_DELAY=2; MEM=1024; SMP=2; HVF=0; DRY=0

while [ $# -gt 0 ]; do
  case "$1" in
    --arch) ARCH="$2"; shift 2;;
    --image-dir) IMAGE_DIR="$2"; shift 2;;
    --kernel) KERNEL="$2"; shift 2;;
    --disk) DISK="$2"; shift 2;;
    --timeout) TIMEOUT="$2"; shift 2;;
    --until) UNTIL="$2"; shift 2;;
    --input) INPUT="$2"; shift 2;;
    --boot-wait) BOOT_WAIT="$2"; shift 2;;
    --line-delay) LINE_DELAY="$2"; shift 2;;
    --mem) MEM="$2"; shift 2;;
    --smp) SMP="$2"; shift 2;;
    --hvf) HVF=1; shift;;
    --dry-run) DRY=1; shift;;
    -h|--help) sed -n '2,28p' "$0"; exit 0;;
    *) echo "run_qemu: unknown option $1" >&2; exit 64;;
  esac
done

REPO="$(cd "$(dirname "$0")/.." && pwd)"
case "$ARCH" in
  x86_64) ARCH_DIR=x86_64; QEMU=qemu-system-x86_64;;
  aarch64|aarch64le) ARCH=aarch64; ARCH_DIR=aarch64le; QEMU=qemu-system-aarch64;;
  *) echo "run_qemu: --arch must be x86_64 or aarch64" >&2; exit 64;;
esac
[ -n "$IMAGE_DIR" ] || IMAGE_DIR="$REPO/out/$ARCH_DIR"

first_file() { for f in "$@"; do if [ -f "$f" ]; then echo "$f"; return 0; fi; done; return 1; }
if [ -z "$KERNEL" ]; then
  KERNEL="$(first_file "$IMAGE_DIR/ifs.bin" "$IMAGE_DIR"/ifs-*.bin "$IMAGE_DIR"/*.ifs || true)"
fi
if [ -z "$DISK" ]; then
  DISK="$(first_file "$IMAGE_DIR/disk-qemu.vmdk" "$IMAGE_DIR"/disk*.img "$IMAGE_DIR"/disk*.qcow2 "$IMAGE_DIR"/disk*.vmdk || true)"
fi
if [ -f "$IMAGE_DIR/STAGED-NOT-AN-IMAGE.txt" ] && [ -z "$KERNEL" ]; then
  echo "run_qemu: $IMAGE_DIR holds staged templates only (STAGED-NOT-AN-IMAGE.txt), not an image" >&2
fi
if [ -z "$KERNEL" ] && [ -z "$DISK" ]; then
  echo "run_qemu: no image in $IMAGE_DIR (no IFS, no disk) -- build one with: mandate build examples/cell.yaml" >&2
  exit 66
fi
if [ -n "$KERNEL" ] && [ ! -f "$KERNEL" ]; then echo "run_qemu: kernel $KERNEL not found" >&2; exit 66; fi
if [ -n "$DISK" ] && [ ! -f "$DISK" ]; then echo "run_qemu: disk $DISK not found" >&2; exit 66; fi

PIDFILE="${TMPDIR:-/tmp}/amqemu.$$.pid"
case "$ARCH" in
  x86_64)
    # Mirrors SDP 8.0 mkqnximage qemu/runimage (x86_64): -cpu max (no KVM on macOS), IDE disk,
    # virtio-net-pci (the image starts vtnet_pci), virtio-rng-pci; user-mode net instead of a bridge.
    set -- -cpu max -m "$MEM" -smp "$SMP" -nographic -no-reboot -pidfile "$PIDFILE" \
           -netdev user,id=net0 -device virtio-net-pci,netdev=net0 \
           -object rng-random,filename=/dev/urandom,id=rng0 -device virtio-rng-pci,rng=rng0
    [ -n "$DISK" ] && set -- "$@" -drive "file=$DISK,if=ide,id=drv0"
    ;;
  aarch64)
    if [ $HVF -eq 1 ]; then set -- -machine virt -accel hvf -cpu host
    else set -- -machine virt-4.2 -cpu cortex-a57; fi   # runimage default (--aarch64-version=8)
    set -- "$@" -m "$MEM" -smp "$SMP" -nographic -no-reboot -pidfile "$PIDFILE" \
           -netdev user,id=net0 -device virtio-net-device,netdev=net0 \
           -object rng-random,filename=/dev/urandom,id=rng0 -device virtio-rng-device,rng=rng0
    [ -n "$DISK" ] && set -- "$@" -drive "file=$DISK,if=none,id=drv0" -device virtio-blk-device,drive=drv0
    ;;
esac
[ -n "$KERNEL" ] && set -- "$@" -kernel "$KERNEL"
# shellcheck disable=SC2086
[ -n "${QEMU_EXTRA:-}" ] && set -- "$@" $QEMU_EXTRA

RUNNER="$(first_file "$IMAGE_DIR/mkqnximage/runimage" "$IMAGE_DIR/runimage" "$IMAGE_DIR/run.sh" "$IMAGE_DIR/build/qemu_options" || true)"
if [ $DRY -eq 1 ]; then
  echo "$QEMU $*"
  [ -n "$RUNNER" ] && echo "# mkqnximage runner for comparison: $RUNNER"
  exit 0
fi
command -v "$QEMU" >/dev/null 2>&1 || { echo "run_qemu: $QEMU not found (brew install qemu)" >&2; exit 69; }

mkdir -p "$REPO/logs"
LOG="$REPO/logs/console-$(date +%Y%m%d-%H%M%S).log"
WATCHDOG=""; UNTILPID=""; QPID=""
STATUSFILE="${TMPDIR:-/tmp}/amqemu.$$.status"; rm -f "$STATUSFILE"

kill_qemu() {
  local p=""
  [ -f "$PIDFILE" ] && p="$(cat "$PIDFILE" 2>/dev/null || true)"
  if [ -n "$p" ] && kill -0 "$p" 2>/dev/null; then
    kill "$p" 2>/dev/null; sleep 1; kill -9 "$p" 2>/dev/null
  fi
}
cleanup() {
  kill_qemu
  for p in $WATCHDOG $UNTILPID; do kill "$p" 2>/dev/null; done
  rm -f "$PIDFILE" "$STATUSFILE"
}
trap cleanup EXIT
trap 'exit 130' INT TERM

{
  echo "[run_qemu] $(date '+%Y-%m-%d %H:%M:%S') $($QEMU --version | head -1)"
  echo "[run_qemu] $QEMU $*"
  echo "[run_qemu] timeout=${TIMEOUT}s until=${UNTIL:-<none>} log=$LOG"
  [ -n "$RUNNER" ] && echo "[run_qemu] mkqnximage runner present for comparison: $RUNNER"
} | tee "$LOG"

( sleep "$TIMEOUT"; echo timeout > "$STATUSFILE"
  echo "[run_qemu] hard timeout ${TIMEOUT}s reached, killing qemu" >&2; kill_qemu ) &
WATCHDOG=$!
if [ -n "$UNTIL" ]; then
  ( while sleep 1; do
      if grep -Eq "$UNTIL" "$LOG" 2>/dev/null; then
        echo until > "$STATUSFILE"; sleep 2; echo "[run_qemu] matched /$UNTIL/, stopping qemu" >&2; kill_qemu; break
      fi
    done ) &
  UNTILPID=$!
fi

feeder() {
  if [ -n "$INPUT" ]; then
    sleep "$BOOT_WAIT"
    # lines starting with '#' (and blank lines) are notes for humans, not typed
    while IFS= read -r line || [ -n "$line" ]; do
      case "$line" in ''|'#'*) continue;; esac
      printf '%s\r' "$line"; sleep "$LINE_DELAY"
    done < "$INPUT"
  fi
  # keep qemu's stdin open until it exits (EOF on stdin would end -nographic early)
  n=0; while [ ! -s "$PIDFILE" ] && [ $n -lt 30 ]; do sleep 1; n=$((n+1)); done
  while p="$(cat "$PIDFILE" 2>/dev/null)" && [ -n "$p" ] && kill -0 "$p" 2>/dev/null; do sleep 1; done
}
feeder | "$QEMU" "$@" 2>&1 | tee -a "$LOG"
rc=${PIPESTATUS[1]}
status="$(cat "$STATUSFILE" 2>/dev/null || true)"
case "$status" in
  until) rc=0;;
  timeout) rc=124;;
esac
echo "[run_qemu] qemu finished (exit=$rc${status:+, $status}) log=$LOG" | tee -a "$LOG"
exit $rc
