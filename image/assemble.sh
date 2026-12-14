#!/usr/bin/env bash
# Render the image templates in image/ from the artefacts `mandate compile` wrote
# to generated/. Pure shell, no QNX tools: runs on the Mac or in the container.
#
# usage: image/assemble.sh [--generated DIR] [--bin-dir DIR] [--root DIR] [--out DIR] [--selftest-wait SECS]
#   --generated      generated/ from mandate compile         (default: <repo>/generated)
#   --bin-dir        qcc output dir with the 6 binaries     (default: <root>/target/build/x86_64)
#   --root           prefix for relative paths in buildfile.snippet (default: <repo>)
#   --out            where rendered files go                 (default: <repo>/out/image-src)
#   --selftest-wait  seconds am_selftest waits after boot    (default: 12)
#   --ref-out        path of --out as the IFS builder will see it (default: --out);
#                    build_image.sh renders on the Mac but mkifs runs in the container (/work/...)
#
# Output (in --out):
#   local/snippets/ifs_files.custom   mkqnximage snippet route   (UNVERIFIED name, T1/B3)
#   local/snippets/post_start.custom  mkqnximage snippet route   (UNVERIFIED name, T1/B3)
#   agentmandate.build                same IFS lines, for a hand-written mkifs buildfile
#   am-post-start.sh                  boot hook placed in the IFS
#
# Refuses (exit 2) if generated/ is missing an enforcement file or if
# allow.tbl's header digest does not match its body and allow.sha256.
# Written for macOS /bin/bash 3.2 as well as Linux bash.
set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
GEN="$REPO/generated"; ROOT="$REPO"; BIN=""; OUT="$REPO/out/image-src"; WAIT=12; REFOUT=""

while [ $# -gt 0 ]; do
  case "$1" in
    --generated) GEN="$2"; shift 2;;
    --bin-dir) BIN="$2"; shift 2;;
    --root) ROOT="$2"; shift 2;;
    --out) OUT="$2"; shift 2;;
    --selftest-wait) WAIT="$2"; shift 2;;
    --ref-out) REFOUT="$2"; shift 2;;
    -h|--help) sed -n '2,20p' "$0"; exit 0;;
    *) echo "assemble: unknown argument $1" >&2; exit 64;;
  esac
done
[ -n "$BIN" ] || BIN="$ROOT/target/build/x86_64"

die() { echo "assemble: $*" >&2; exit 2; }

for f in allow.tbl allow.sha256 accepts_from.tbl startup-agents.sh buildfile.snippet; do
  [ -s "$GEN/$f" ] || die "missing $GEN/$f -- run 'mandate compile <manifest>' first (a rejected manifest leaves none)"
done

sha256_stdin() {
  if command -v sha256sum >/dev/null 2>&1; then sha256sum | awk '{print $1}'; else shasum -a 256 | awk '{print $1}'; fi
}
HDR="$(head -n 1 "$GEN/allow.tbl" | sed -n 's/^AMTBL 1 sha256=\([0-9a-f]\{64\}\)$/\1/p')"
BODY="$(tail -n +2 "$GEN/allow.tbl" | sha256_stdin)"
FILE="$(tr -d '\n' < "$GEN/allow.sha256")"
[ -n "$HDR" ] || die "allow.tbl has no valid 'AMTBL 1 sha256=' header"
[ "$HDR" = "$BODY" ] || die "allow.tbl header digest $HDR != body digest $BODY"
[ "$HDR" = "$FILE" ] || die "allow.tbl digest $HDR != allow.sha256 $FILE"
GATE="$(awk '$1=="gate"{print $2; exit}' "$GEN/allow.tbl")"
[ -n "$GATE" ] || die "allow.tbl has no gate row"

mkdir -p "$OUT/local/snippets"
OUT="$(cd "$OUT" && pwd)"
[ -n "$REFOUT" ] || REFOUT="$OUT"

# buildfile.snippet with relative host paths made absolute under --root
SNIPFILE="$OUT/.buildfile.snippet.abs"
trap 'rm -f "$SNIPFILE"' EXIT
awk -v root="$ROOT" '
  /^\[[^]]*\] [^=]+=/ {
    b = index($0, "] "); rest = substr($0, b + 2); i = index(rest, "=")
    lhs = substr($0, 1, b + 1) substr(rest, 1, i); rhs = substr(rest, i + 1)
    if (substr(rhs, 1, 1) != "/") rhs = root "/" rhs
    print lhs rhs; next
  }
  { print }' "$GEN/buildfile.snippet" > "$SNIPFILE"

render() {  # render <template> <dest>
  awk -v snipfile="$SNIPFILE" -v bin="$BIN" -v img="$ROOT/image" -v out="$REFOUT" \
      -v sha="$HDR" -v gate="$GATE" -v wait="$WAIT" '
    $0 == "@AM_BUILDFILE_SNIPPET@" { while ((getline l < snipfile) > 0) print l; close(snipfile); next }
    {
      gsub(/@AM_BIN_DIR@/, bin); gsub(/@AM_IMAGE_DIR@/, img); gsub(/@AM_OUT_DIR@/, out)
      gsub(/@AM_ALLOW_SHA256@/, sha); gsub(/@AM_GATE@/, gate); gsub(/@AM_SELFTEST_WAIT@/, wait)
      print
    }' "$1" > "$2"
  if grep -q '@AM_[A-Z0-9_]*@' "$2"; then die "unrendered placeholder left in $2"; fi
}

render "$REPO/image/ifs_files.custom.in"   "$OUT/local/snippets/ifs_files.custom"
render "$REPO/image/post_start.custom.in"  "$OUT/local/snippets/post_start.custom"
render "$REPO/image/am-post-start.sh.in"   "$OUT/am-post-start.sh"
cp "$OUT/local/snippets/ifs_files.custom" "$OUT/agentmandate.build"
chmod 0755 "$OUT/am-post-start.sh"

echo "assemble: allow.tbl sha256=$HDR (header == body == allow.sha256)"
echo "assemble: gate=$GATE bin-dir=$BIN root=$ROOT ref-out=$REFOUT"
echo "assemble: wrote $OUT/local/snippets/ifs_files.custom"
echo "assemble: wrote $OUT/local/snippets/post_start.custom"
echo "assemble: wrote $OUT/agentmandate.build"
echo "assemble: wrote $OUT/am-post-start.sh"
