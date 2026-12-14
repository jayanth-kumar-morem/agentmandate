#!/usr/bin/env bash
# Runs INSIDE the amd64 toolchain container with qnxsdp-env.sh sourced (via env.sh).
# Builds a QEMU-bootable QNX 8.0 image from the templates image/assemble.sh rendered.
#
# usage: mkimage_in_container.sh --arch x86_64|aarch64le --src <image-src dir> --dest <out/<arch> dir>
#
# Verified with SDP 8.0 (T1e/B3): mkqnximage reads local/snippets/{ifs_files,post_start}.custom
# from its cwd and writes output/ifs.bin + output/disk-qemu(.vmdk). Default flags
# "--type=qemu --arch=<arch> --build --ssh-ident=none --noprompt" (override: MKQNXIMAGE_ARGS);
# --ssh-ident=none/--noprompt stop mkqnximage from asking for an ssh key (see --help).
set -euo pipefail

ARCH=""; SRC=""; DEST=""
while [ $# -gt 0 ]; do
  case "$1" in
    --arch) ARCH="$2"; shift 2;;
    --src) SRC="$2"; shift 2;;
    --dest) DEST="$2"; shift 2;;
    *) echo "mkimage: unknown argument $1" >&2; exit 1;;
  esac
done
[ -n "$ARCH" ] && [ -d "$SRC/local/snippets" ] && [ -n "$DEST" ] || { echo "mkimage: bad arguments" >&2; exit 1; }

command -v qcc >/dev/null || { echo "mkimage: qcc not on PATH (is qnxsdp-env.sh sourced?)" >&2; exit 5; }
command -v mkqnximage >/dev/null || { echo "mkimage: mkqnximage not on PATH" >&2; exit 5; }
for b in armsim armgate planner tooluser logger am_selftest; do
  [ -x "/work/target/build/$ARCH/$b" ] || { echo "mkimage: missing target binary $b (make -C target ARCH=$ARCH)" >&2; exit 5; }
done

WORK="$DEST/mkqnximage"
rm -rf "$WORK"
mkdir -p "$WORK"
cp -R "$SRC/local" "$WORK/"
cd "$WORK"
ARGS="${MKQNXIMAGE_ARGS:---type=qemu --arch=$ARCH --build --ssh-ident=none --noprompt}"
echo "[mkimage] cwd=$WORK"
echo "[mkimage] mkqnximage $ARGS"
# shellcheck disable=SC2086
mkqnximage $ARGS 2>&1 | tee "$DEST/mkqnximage.log"
rc=${PIPESTATUS[0]}
[ "$rc" -eq 0 ] || { echo "mkimage: mkqnximage exit $rc" >&2; exit 5; }

if [ -d output ]; then
  cp -R output/. "$DEST/"
fi
found=0
for f in "$DEST"/ifs*.bin "$DEST"/*.ifs "$DEST"/disk*; do
  [ -e "$f" ] && { echo "[mkimage] artefact: $f"; found=1; }
done
[ $found -eq 1 ] || { echo "mkimage: no IFS/disk artefact found in $WORK/output" >&2; ls -la "$WORK" >&2; exit 5; }
