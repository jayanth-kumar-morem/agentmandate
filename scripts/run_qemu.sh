#!/usr/bin/env bash
# Boot a QNX 8.0 image with the NATIVE Mac (Homebrew) qemu, serial console on
# stdout, a copy teed to logs/console-<ts>.log, a hard timeout, and qemu killed
# on exit no matter what.
#
# usage: scripts/run_qemu.sh [options] [IMAGE_DIR]
#   --arch x86_64|aarch64   target arch (default x86_64)
#   --timeout SEC           kill qemu after SEC seconds (default 300)
#   --input FILE            feed FILE line-by-line to the serial console after
#                           --boot-wait seconds (one line every --line-delay s)
#   --boot-wait SEC         default 25
#   --line-delay SEC        default 2
#   --kernel FILE           IFS to boot (default: first of IMAGE_DIR/{ifs.bin,output/ifs.bin,*.ifs})
#   --disk FILE             optional disk image (default: IMAGE_DIR/output/disk-qemu.vmdk if present)
#   --dry-run               print the qemu command and exit
# Extra qemu args: QEMU_EXTRA="..." env var.
#
# UNVERIFIED: the image file names mkqnximage --type=qemu produces and the exact
# machine/cpu flags QNX 8.0 expects. T1 replaces the defaults below with what
# mkqnximage's own generated run script uses.
# Written for macOS /bin/bash 3.2 (no associative arrays, no ${a[@]} on empty arrays).
set -eu

ARCH=x86_64; TIMEOUT=300; INPUT=""; BOOT_WAIT=25; LINE_DELAY=2
KERNEL=""; DISK=""; DRY=0; IMAGE_DIR="out"

while [ $# -gt 0 ]; do
  case "$1" in
    --arch) ARCH="$2"; shift 2;;
    --timeout) TIMEOUT="$2"; shift 2;;
    --input) INPUT="$2"; shift 2;;
    --boot-wait) BOOT_WAIT="$2"; shift 2;;
    --line-delay) LINE_DELAY="$2"; shift 2;;
    --kernel) KERNEL="$2"; shift 2;;
    --disk) DISK="$2"; shift 2;;
    --dry-run) DRY=1; shift;;
    -h|--help) sed -n '2,22p' "$0"; exit 0;;
    -*) echo "unknown option $1" >&2; exit 64;;
    *) IMAGE_DIR="$1"; shift;;
  esac
done

REPO="$(cd "$(dirname "$0")/.." && pwd)"
LOG_DIR="$REPO/logs"; mkdir -p "$LOG_DIR"
TS="$(date +%Y%m%d-%H%M%S)"
LOG="$LOG_DIR/console-$TS.log"
PIDFILE="$(mktemp -t amqemu.XXXXXX)"; rm -f "$PIDFILE"

if [ -z "$KERNEL" ]; then
  for k in "$IMAGE_DIR/ifs.bin" "$IMAGE_DIR/output/ifs.bin" "$IMAGE_DIR"/*.ifs; do
    if [ -f "$k" ]; then KERNEL="$k"; break; fi
  done
fi
if [ -z "$DISK" ] && [ -f "$IMAGE_DIR/output/disk-qemu.vmdk" ]; then DISK="$IMAGE_DIR/output/disk-qemu.vmdk"; fi

case "$ARCH" in
  x86_64)
    QEMU=qemu-system-x86_64
    set -- -m 1G -smp 2 -nographic -no-reboot -pidfile "$PIDFILE" \
           -netdev user,id=net0 -device e1000,netdev=net0
    ;;
  aarch64|aarch64le)
    QEMU=qemu-system-aarch64
    # UNVERIFIED machine/cpu for the QNX 8.0 qemu BSP.
    set -- -machine virt -cpu cortex-a57 -m 1G -smp 2 -nographic -no-reboot -pidfile "$PIDFILE" \
           -netdev user,id=net0 -device virtio-net-device,netdev=net0
    ;;
  *) echo "unsupported arch $ARCH" >&2; exit 64;;
esac
if [ -n "$KERNEL" ]; then set -- "$@" -kernel "$KERNEL"; fi
if [ -n "$DISK" ]; then set -- "$@" -drive "file=$DISK,if=ide,format=vmdk"; fi
# shellcheck disable=SC2086
if [ -n "${QEMU_EXTRA:-}" ]; then set -- "$@" $QEMU_EXTRA; fi

if [ "$DRY" = 1 ]; then echo "$QEMU $*"; exit 0; fi
command -v "$QEMU" >/dev/null || { echo "$QEMU not found (brew install qemu)" >&2; exit 1; }
if [ -z "$KERNEL" ] && [ -z "$DISK" ]; then echo "no kernel/disk found under $IMAGE_DIR" >&2; exit 1; fi

WATCHDOG=""
cleanup() {
  if [ -f "$PIDFILE" ]; then
    qp="$(cat "$PIDFILE" 2>/dev/null || true)"
    if [ -n "$qp" ] && kill -0 "$qp" 2>/dev/null; then kill "$qp" 2>/dev/null || true; sleep 1; kill -9 "$qp" 2>/dev/null || true; fi
    rm -f "$PIDFILE"
  fi
  if [ -n "$WATCHDOG" ]; then kill "$WATCHDOG" 2>/dev/null || true; fi
}
trap cleanup EXIT INT TERM

( sleep "$TIMEOUT"
  if [ -f "$PIDFILE" ]; then echo "[run_qemu] timeout ${TIMEOUT}s reached, killing qemu" >&2; kill "$(cat "$PIDFILE")" 2>/dev/null || true; fi
) &
WATCHDOG=$!

echo "[run_qemu] $QEMU $*" | tee "$LOG"
feeder() {
  if [ -n "$INPUT" ]; then
    sleep "$BOOT_WAIT"
    while IFS= read -r line || [ -n "$line" ]; do
      printf '%s\r' "$line"; sleep "$LINE_DELAY"
    done < "$INPUT"
  fi
  # keep stdin open until qemu exits so it does not see EOF early
  n=0; while [ ! -s "$PIDFILE" ] && [ $n -lt 30 ]; do sleep 1; n=$((n+1)); done
  while :; do
    qp="$(cat "$PIDFILE" 2>/dev/null || true)"
    [ -n "$qp" ] && kill -0 "$qp" 2>/dev/null || break
    sleep 1
  done
}
set +e
feeder | "$QEMU" "$@" 2>&1 | tee -a "$LOG"
rc=${PIPESTATUS[1]}
set -e
echo "[run_qemu] qemu exit=$rc log=$LOG" | tee -a "$LOG"
