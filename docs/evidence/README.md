# Evidence: AgentMandate on QNX 8.0 (QEMU x86_64)

Every QNX console line quoted in `README.md`, `DEMO.md` and `devpost.md` is copied verbatim
from the files in this directory. `scripts/check_evidence.py` greps each quoted line here and
fails if one is missing (pytest runs it too).

| File | What it is |
|---|---|
| `console-20261214-184429-x86_64.log` | QEMU serial console of the boot, written by `scripts/run_qemu.sh` (raw bytes, CR/LF and terminal escapes kept) |
| `build-20261214-x86_64.log` | output of `make image` (= `mandate build examples/cell.yaml --arch x86_64`) that produced that image |
| `console-20261214-184733-x86_64-TAMPER-TEST.log` | negative test: boot of a hand-built image with one byte of `allow.tbl` changed (see below) |
| `console-b6-clean-clone.log` | B6 clean-clone check: README followed step by step in a fresh clone of commit `60481b9` (`make venv`, `make test`, the `mandate` commands, `make image`, then the README's `scripts/run_qemu.sh --arch x86_64 --timeout 300 --until 'AM-SELFTEST (PASS\|FAIL)'`); only the QEMU pidfile temp-dir path is replaced by `<tmp>/` |

## Provenance

- Image built by the pipeline from a fresh local `git clone` of commit `523007f`, with
  `make check`, `make check-leaky`, `make test` and `make image` run in that clone
  (`out/x86_64/BUILDINFO`: `git_rev=523007f`,
  `allow_tbl_sha256=fe4e6a3d5fa9024536bb96917eb86f2e81492843c8c4b66f3fe3e3105ccbdbc5`).
- Toolchain: QNX SDP 8.0 (QNX Software Center 2.0.4) in a `linux/amd64` Docker container,
  qcc (gcc 12.2.0, `gcc_ntox86_64`), mkqnximage `--type=qemu --arch=x86_64`.
- Booted with Homebrew QEMU 11.1.4 (`qemu-system-x86_64`, TCG) on an Apple Silicon Mac:
  `scripts/run_qemu.sh --arch x86_64 --timeout 420 --boot-wait 90 --line-delay 4
  --input examples/demo-console.txt --until '^AM-DEMO-END'`. The commands after boot
  (`uname -a`, `ls -l`, `pidin`) were typed by `run_qemu.sh` from `examples/demo-console.txt`.
- `mandate dash --once --log docs/evidence/console-20261214-184429-x86_64.log` on this file:
  `rows: 25 (ALLOW 7, DENY 17, DROP 1)`, `selftest: AM-SELFTEST PASS 21/21`, no unparsed
  lines, armgate's allow.tbl hash equal to the host's.

## What was changed in the copies

Nothing in the QNX output. Only host-side paths on the Mac were replaced:

- console log: the macOS temp-dir path of QEMU's pidfile → `<tmp>/`, the repo path → `<repo>/`,
  the clean-clone path → `<clean-clone>/` (6 replacements, all in `[run_qemu]` lines).
- build log: the clean-clone path → `<clean-clone>` (19), the local account name in `ls -l`
  owner columns → `<user>` (16), and the home directory in the SDP path → `~` (1).

No credentials, licence keys or account names appear in these files.

## The tamper check (B4)

`console-20261214-184733-x86_64-TAMPER-TEST.log` is a deliberate negative test, **not a
pipeline build**. The pipeline itself refuses a tampered table (`image/assemble.sh`: header
digest != body digest, exit 2), so to exercise the gate's own check the image was built by
hand around that step: templates rendered from the verified table, then one byte of
`allow.tbl` changed (`allow armgate 2001 ...` -> `allow armgate 2002 ...`, which would grant
the tool-user), then `mkqnximage` run directly. On boot armgate refuses to serve, `/dev/arm`
never appears and the selftest fails. Same scrubbing as above (6 host-path replacements in
`[run_qemu]` lines). A leaky manifest never gets this far: `mandate build
examples/cell-leaky.yaml` exits 2 before any image exists.
