#!/usr/bin/env bash
# AgentMandate: manifest -> checked artefacts -> target binaries -> QNX 8.0 image.
#
# usage: scripts/build_image.sh --manifest <cell.yaml> [--arch x86_64|aarch64le] [--out DIR]
#                               [--generated DIR] [--stage-only]
#        scripts/build_image.sh --generated DIR ...      (skip check/compile; use existing artefacts)
#
# Pipeline (each stage only runs if the previous one succeeded):
#   1. mandate compile (= check + compile) -> generated/   REFUSED manifest: exit 2, out/ untouched
#   2. SDP present? ($QNX_SDP_HOST, default ~/qnx800/qnxsdp-env.sh)          missing: exit 3
#   3. docker up + agentmandate-toolchain:dev image present                  missing: exit 4
#   4. image/assemble.sh renders image templates into <out>/<arch>/image-src (container paths)
#   5. in the amd64 container (scripts/toolchain/env.sh): make -C target ARCH=<arch>   (qcc)
#   6. in the container: scripts/toolchain/mkimage_in_container.sh (mkqnximage)       fail: exit 5
#   7. <out>/<arch>/BUILDINFO records manifest sha256, allow.tbl sha256, arch, git rev
# --stage-only stops after step 4 (no SDP/docker needed) and writes STAGED-NOT-AN-IMAGE.txt;
# it never produces or pretends to produce a bootable image.
#
# Exit codes: 0 ok, 1 usage/internal error, 2 manifest refused, 3 SDP not installed,
#             4 docker/toolchain image unavailable, 5 target or image build failed.
# Written for macOS /bin/bash 3.2 and Linux bash.
set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
MANIFEST=""; ARCH="x86_64"; OUT="$REPO/out"; GEN="$REPO/generated"; STAGE_ONLY=0
QNX_SDP_HOST="${QNX_SDP_HOST:-$HOME/qnx800}"
AM_TOOLCHAIN_IMAGE="${AM_TOOLCHAIN_IMAGE:-agentmandate-toolchain:dev}"
SDP_MSG="SDP not installed: run scripts/toolchain/install_sdp.sh (needs myQNX licence)"

usage() { sed -n '2,22p' "$0"; exit 1; }
while [ $# -gt 0 ]; do
  case "$1" in
    --manifest) MANIFEST="$2"; shift 2;;
    --arch) ARCH="$2"; shift 2;;
    --out) OUT="$2"; shift 2;;
    --generated) GEN="$2"; shift 2;;
    --stage-only) STAGE_ONLY=1; shift;;
    -h|--help) usage;;
    *) echo "build_image: unknown argument $1" >&2; exit 1;;
  esac
done
case "$ARCH" in x86_64|aarch64le) ;; *) echo "build_image: --arch must be x86_64 or aarch64le" >&2; exit 1;; esac

abspath() { case "$1" in /*) echo "$1";; *) echo "$PWD/$1";; esac; }
OUT="$(abspath "$OUT")"; GEN="$(abspath "$GEN")"
# path of a host path inside the container (repo mounted at /work); empty if outside the repo
in_container() { case "$1" in "$REPO") echo /work;; "$REPO"/*) echo "/work/${1#"$REPO"/}";; *) echo "";; esac; }
GEN_REF="$(in_container "$GEN")"; OUT_REF="$(in_container "$OUT")"
BIN_REF="/work/target/build/$ARCH"

say() { echo "[build_image] $*"; }

# ---- 1. check + compile ------------------------------------------------------
if [ -n "$MANIFEST" ]; then
  if [ -n "${AM_PYTHON:-}" ]; then PY="$AM_PYTHON"
  elif [ -x "$REPO/.venv/bin/python" ]; then PY="$REPO/.venv/bin/python"
  else PY=python3; fi
  say "1/7 mandate compile $MANIFEST (check first; refuses on any violation)"
  set +e
  PYTHONPATH="$REPO/host${PYTHONPATH:+:$PYTHONPATH}" "$PY" -m mandate compile "$MANIFEST" \
    --out "$GEN" --gen-dir "${GEN_REF:-$GEN}" --bin-dir "$BIN_REF"
  rc=$?
  set -e
  if [ $rc -eq 2 ]; then
    echo "[build_image] build refused: manifest rejected; no image produced (out/ untouched)" >&2
    exit 2
  elif [ $rc -ne 0 ]; then
    echo "[build_image] mandate compile failed (exit $rc)" >&2
    exit 1
  fi
fi
for f in allow.tbl allow.sha256 accepts_from.tbl startup-agents.sh buildfile.snippet; do
  [ -s "$GEN/$f" ] || { echo "[build_image] missing $GEN/$f: run 'mandate compile <manifest>' first" >&2; exit 1; }
done

# ---- 2/3. preconditions for a real build (checked before anything is written to out/) ----
if [ $STAGE_ONLY -eq 0 ]; then
  say "2/7 SDP: $QNX_SDP_HOST/qnxsdp-env.sh"
  if [ ! -f "$QNX_SDP_HOST/qnxsdp-env.sh" ]; then
    echo "$SDP_MSG" >&2
    exit 3
  fi
  say "3/7 docker + $AM_TOOLCHAIN_IMAGE"
  if ! docker info >/dev/null 2>&1; then
    echo "[build_image] docker is not running (start Docker Desktop)" >&2; exit 4
  fi
  if ! docker image inspect "$AM_TOOLCHAIN_IMAGE" >/dev/null 2>&1; then
    echo "[build_image] toolchain image $AM_TOOLCHAIN_IMAGE missing: make toolchain-image" >&2; exit 4
  fi
  if [ -z "$GEN_REF" ] || [ -z "$OUT_REF" ]; then
    echo "[build_image] --generated and --out must be inside the repo (it is mounted at /work)" >&2; exit 1
  fi
fi

# ---- 4. render image templates ----------------------------------------------
DEST="$OUT/$ARCH"
rm -rf "$DEST"
mkdir -p "$DEST"
say "4/7 assemble image templates -> $DEST/image-src"
ROOT_REF="$REPO"; [ -n "$OUT_REF" ] && ROOT_REF=/work
bash "$REPO/image/assemble.sh" --generated "$GEN" --root "$ROOT_REF" \
  --bin-dir "$BIN_REF" --out "$DEST/image-src" --ref-out "${OUT_REF:-$OUT}/$ARCH/image-src" \
  | sed 's/^/[build_image]   /'

ALLOW_SHA="$(tr -d '\n' < "$GEN/allow.sha256")"
MANIFEST_SHA="$(awk '$1=="manifest"{print $2; exit}' "$GEN/allow.tbl")"

if [ $STAGE_ONLY -eq 1 ]; then
  {
    echo "STAGED ONLY -- this directory is NOT a bootable image."
    echo "Templates were rendered from generated/; qcc and mkqnximage were not run."
    echo "manifest_sha256=$MANIFEST_SHA"
    echo "allow_tbl_sha256=$ALLOW_SHA"
    echo "arch=$ARCH"
  } > "$DEST/STAGED-NOT-AN-IMAGE.txt"
  say "staged only (no SDP/docker used): $DEST/STAGED-NOT-AN-IMAGE.txt"
  exit 0
fi

# ---- 5. target binaries with qcc --------------------------------------------
say "5/7 qcc: make -C target ARCH=$ARCH (in container)"
if ! AM_REPO_ROOT="$REPO" bash "$REPO/scripts/toolchain/env.sh" make -C target ARCH="$ARCH"; then
  echo "[build_image] target build failed" >&2; exit 5
fi

# ---- 6. image ----------------------------------------------------------------
say "6/7 image: mkqnximage (in container)"
if ! AM_REPO_ROOT="$REPO" bash "$REPO/scripts/toolchain/env.sh" bash /work/scripts/toolchain/mkimage_in_container.sh \
      --arch "$ARCH" --src "$OUT_REF/$ARCH/image-src" --dest "$OUT_REF/$ARCH"; then
  echo "[build_image] image build failed (see $DEST/mkqnximage.log)" >&2; exit 5
fi

# ---- 7. provenance ----------------------------------------------------------
{
  echo "manifest=${MANIFEST:-<precompiled>}"
  echo "manifest_sha256=$MANIFEST_SHA"
  echo "allow_tbl_sha256=$ALLOW_SHA"
  echo "arch=$ARCH"
  echo "git_rev=$(git -C "$REPO" rev-parse --short HEAD 2>/dev/null || echo unknown)"
  echo "built=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
} > "$DEST/BUILDINFO"
say "7/7 done: $DEST (allow.tbl sha256=$ALLOW_SHA)"
ls -la "$DEST"
