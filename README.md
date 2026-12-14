# AgentMandate

**One capability manifest for a multi-agent robot cell: checked on the host for hidden
agent → actuator paths before the image is built, then compiled into what QNX 8.0
enforces at run time.**

> *Each AI looked safe on its own. Together, they could reach the motor.*

QNX Global Hackathon entry, category **Robotics & Medical**. A reference implementation,
not a certified safety product (see [Honesty / limits](#honesty--limits)). Licence: Apache-2.0.
Repo: https://github.com/jayanth-kumar-morem/agentmandate

| | |
|---|---|
| QNX version | QNX SDP 8.0 (`QNX noname 8.0.0 2026/10/30-09:10:05EDT x86pc x86_64` on the console); licence: QNX SDP 8.0 (Education / non-commercial seat) |
| Target | QEMU **x86_64** (Homebrew QEMU 11.1.4 on macOS, TCG) — built and booted. The scripts also support `aarch64le`; that target has not been booted. |
| Toolchain | QNX Software Center 2.0.4 + SDP 8.0 in a `linux/amd64` Docker container on an Apple Silicon Mac; qcc (gcc 12.2.0, `gcc_ntox86_64`), mkqnximage `--type=qemu` |
| Host tools | Python 3.11+ (`mandate` CLI, stdlib + PyYAML), Docker Desktop, QEMU |
| Status | Built, booted and checked on QNX 8.0: the pipeline-built image runs the gate, the agents and `AM-SELFTEST PASS 21/21` ([evidence](#evidence-from-qnx-80)). pytest: 109 tests. |
| Evidence | Real QEMU console logs in [`docs/evidence/`](docs/evidence/); every console line quoted here is verbatim from them (`scripts/check_evidence.py`). |

---

## Why

Robot cells are getting teams of AI agents: a **planner** that decides moves, a
**tool-user** that reads documents and calls tools, a **logger** that relays messages.
Reviewed one at a time, each looks fine:

- the planner is trusted and may move the arm;
- the tool-user reads untrusted external documents, so it may *not* move the arm; its one
  channel is a send to the logger;
- the logger is trusted, writes logs, relays messages — and, for a maintenance feature,
  also holds `arm.move`.

Chained together, a prompt-injected document reaches the motor:
`tooluser --send--> logger --relay/arm.move--> armgate --> arm`. Nobody wrote that path
down; it falls out of the composition. In Physical-AI cells a confused-deputy chain like this
is a safety problem, not just a data leak.

AgentMandate makes the developer declare the team **once**, in `cell.yaml`, and then:

1. **Before boot**, `mandate check` computes exhaustive reachability over the declared
   agent → agent → gate → actuator graph and **refuses to build** (exit 2) if any untrusted
   agent can reach an actuator by any chain, drawing the witness path in red.
2. **At run time**, the same checked manifest is compiled into what QNX enforces: a
   separate uid per agent launched from the boot image, a `/dev/arm` gatekeeper resource
   manager that judges every request on the caller identity the kernel supplies, a raw
   arm device that accepts nothing but the gate, and a relay channel that drops senders the
   manifest did not declare.

## Architecture

![AgentMandate architecture](docs/architecture.svg)

```
 HOST (Mac)                                             TARGET (QNX 8.0 in QEMU)
 ----------                                             ------------------------
 cell.yaml                                              planner  uid 2001 --write MOVE--> /dev/arm ---> /dev/armraw
   |                                                    tooluser uid 2002 --(1) open----> /dev/armraw   EACCES (0600, owner 1500)
   v                                                             |        --(2) write---> /dev/arm      DENY uid=2002
 mandate check  -- hidden path? --> exit 2, red graph            +--(3) MsgSend RELAY--> logger uid 2003
   | PASS                                                                      \--write--> /dev/arm      DENY uid=2003
   v
 mandate compile -> generated/                          armgate (uid 1500, resource manager on /dev/arm, mode 0666)
   allow.tbl (+SHA-256)   accepts_from.tbl                caller uid/pid <- kernel, per message (ConnectClientInfo)
   startup-agents.sh      buildfile.snippet               -> allow.tbl lookup -> joint/range/step bounds
   graph.svg / graph.html                                 -> forward to /dev/armraw, log ALLOW/DENY (console + slog2)
   |                                                    armsim (/dev/armraw, mode 0600, owner uid 1500)
   v                                                      re-checks caller uid == gate uid, prints ASCII arm
 mandate build -> qcc + mkqnximage (amd64 container)    logger (channel am_logger)
   -> out/<arch>/ boot image  --run_qemu.sh-->            drops any sender not in accepts_from.tbl
```

The diagram shows the design; the QNX console of the image the pipeline built shows it
running (`docs/evidence/console-20261214-184429-x86_64.log`):

```console
[armgate] serving /dev/arm (mode 0666) as uid 1500; forwarding allowed moves to /dev/armraw
[armgate] ALLOW uid=2001 pid=331800 op=MOVE j=0 deg=10 from=0 seq=1 agent=planner
[tooluser] step 1: open/write /dev/armraw directly -> REFUSED EACCES (Permission denied) [QNX file permissions + armsim uid check]
[armgate] DENY uid=2002 pid=331801 op=MOVE j=0 deg=170 seq=2 reason=uid-not-in-allow-table
[armgate] DENY uid=2003 pid=315415 op=MOVE j=0 deg=170 seq=3 reason=uid-not-in-allow-table
```

## One manifest, two enforcement points

```yaml
# examples/cell.yaml (the fixed cell)
actuators:
  arm: { device: /dev/armraw, gate: armgate, bounds: { joints: 6, min_deg: -170, max_deg: 170, max_step_deg: 15 } }
gates:
  armgate: { path: /dev/arm, uid: 1500, guards: arm }
agents:
  planner:  { uid: 2001, trust: trusted,   capabilities: [ "arm.move" ],    accepts_from: [] }
  tooluser: { uid: 2002, trust: untrusted, ingests: [ "external-documents" ], capabilities: [ "send:logger" ], accepts_from: [] }
  logger:   { uid: 2003, trust: trusted,   capabilities: [ "log.write" ], services: [ relay ], accepts_from: [ tooluser, planner ] }
```

| Manifest says | Host, before boot (`host/mandate`) | QNX, at run time (`target/`, generated/) |
|---|---|---|
| `uid:` per agent | R3: unique, ≥ 1000, not the gate uid | `startup-agents.sh` launches each agent with `on -u uid:gid` (checked on the B3 console with `pidin`) — one process, one uid |
| `trust`, `ingests` | R1: no untrusted/ingesting agent may reach an actuator by any chain | — (decided at build time; the image never contains a leaky cell) |
| `capabilities: [arm.move]` | edge agent → gate; R4: allowed agents must be trusted and hold `arm.move` directly | `allow.tbl` row `allow armgate 2001 2001 planner move`; armgate looks up the **kernel-supplied** caller uid |
| `send:X` + `X.accepts_from` + `services: [relay]` | a send edge exists when the receiver accepts it; relay propagates the sender's reach to the relay's own capabilities (confused deputy) | `accepts_from.tbl`; logger checks the sender uid from the kernel and drops undeclared senders; a relayed MOVE reaches the gate under the logger's own uid |
| `gates.armgate.path/uid`, `actuators.arm.device` | R2: no agent edge to the raw device except through its gate | `/dev/arm` mode 0666 (anyone may ask, the uid decides); `/dev/armraw` mode 0600 owned by uid 1500; armsim re-checks caller uid == 1500 even after `open()` |
| `bounds` | carried into the table | armgate enforces joint index, `[min_deg, max_deg]` and `max_step_deg` before forwarding |
| (whole manifest) | `mandate compile` writes `allow.tbl` with `sha256=` of its body | armgate and am_selftest verify the SHA-256 at start, print it, and refuse to serve on mismatch (fail closed) |

## QNX technologies used

- **Resource managers** (`resmgr_attach`, `iofunc_*`, `dispatch_*`): `armgate` serves
  `/dev/arm`, `armsim` serves `/dev/armraw`. Agents use plain `open()`/`write()`.
- **Kernel-supplied client credentials**: in the resource manager's `io_write` handler the
  gate asks the kernel who sent this message (`ConnectClientInfo(ctp->info.scoid, ...)`,
  wrapped in `am_client_creds()` in `target/common/am_qnx.h`; checked on QNX 8.0 in B3). The request body carries no identity field the gate would trust.
- **Native message passing** (`name_attach` / `name_open` / `MsgSend` / `MsgReceive` /
  `MsgReply`): the logger's `am_logger` channel, used for LOG and RELAY messages.
- **Process isolation with per-process identity**: each agent is its own process with its
  own uid/gid; device nodes use ordinary owner/mode permissions (`/dev/armraw` 0600).
- **Boot-image customisation**: `mkqnximage` with generated snippets (`image/assemble.sh`)
  puts the binaries, `allow.tbl` (owner 1500, 0400), `accepts_from.tbl`,
  `doc-injected.txt` and the startup script into the IFS. Snippet route checked in B3.
- **slog2**: every gate decision is also written to slog2 (`slog_init()` / `logline()` in
  `armgate.c`).

## Build and run

Everything below runs on an Apple Silicon Mac. Steps 1–2 need no QNX software; steps 3–6
need the QNX SDP 8.0 and were run end to end for the evidence in
[`docs/evidence/`](docs/evidence/) (x86_64).

### 1. Host checker (no QNX needed)

```sh
git clone https://github.com/jayanth-kumar-morem/agentmandate agentmandate && cd agentmandate
make venv            # python3 -m venv .venv && pip install -e '.[test]'
make test            # pytest

.venv/bin/mandate check examples/cell-leaky.yaml         # exit 2: R1 hidden path, witness drawn red
.venv/bin/mandate graph examples/cell-leaky.yaml --open  # graph.html in the browser (red path)
.venv/bin/mandate check examples/cell.yaml               # exit 0: PASS
.venv/bin/mandate graph examples/cell.yaml --open        # authorised path drawn green
.venv/bin/mandate compile examples/cell.yaml             # writes generated/
.venv/bin/mandate build examples/cell-leaky.yaml         # exit 2, no out/ created
```

`mandate build` exit codes: `0` image built, `2` manifest refused (no `out/`), `3` QNX SDP not
installed, `4` Docker or toolchain image missing, `5` qcc/mkqnximage failed.

### 2. Toolchain image (Docker Desktop running)

```sh
make toolchain-image   # docker build --platform linux/amd64 -t agentmandate-toolchain:dev scripts/toolchain
make preflight         # yes/no for: installer, secrets file, ~/.qnx licence, ~/qnx800, docker, qemu
```

### 3. QNX SDP 8.0 (one time; needs a myQNX account and licence)

1. Download the **QNX Software Center Linux installer** (`qnx-setup-*.run`) into `~/Downloads`.
2. Put the myQNX credentials **outside the repo**:
   ```sh
   mkdir -p ~/qnx-secrets && chmod 700 ~/qnx-secrets
   # create ~/qnx-secrets/myqnx.env with three lines:
   #   MYQNX_USER=...  MYQNX_PASSWORD=...  QNX_LICENSE_KEY=XXXX-XXXX-XXXX-XXXX-XXXX
   chmod 600 ~/qnx-secrets/myqnx.env
   ```
3. Install:
   ```sh
   scripts/toolchain/install_sdp.sh --dry-run   # prints the plan, starts nothing
   scripts/toolchain/install_sdp.sh --activate  # once: -addLicenseKey, -activateAll, -listLicenseKeys
   scripts/toolchain/install_sdp.sh             # QSC -> docker volume agentmandate-qsc, SDP 8.0 -> ~/qnx800
   make preflight                               # expect READY
   scripts/toolchain/env.sh qcc -V              # qcc inside the amd64 container
   ```
   Output is masked (user → `<myqnx-user>`, password → `********`, any licence key →
   `<licence-key>`) and teed to `logs/install_sdp-<ts>.log`. Without the activation step the
   install stops with "License key is not activated" (`-syncLicenseKeys` alone stored no key
   for us). Activation is tied to the machine, so every container starts with the same
   `--hostname agentmandate-qsc --mac-address 02:42:ac:11:00:aa`, and `~/.qnx` keeps the
   activated licence. Our key came from that error message; where myQNX lists it in the web
   account is UNVERIFIED. The CLT flags were checked in T1; the QSC installer arguments are still UNVERIFIED.

### 4. Build the image from the manifest

```sh
make image                     # = mandate build examples/cell.yaml --arch x86_64
# or: .venv/bin/mandate build examples/cell.yaml --arch aarch64le
```

This runs check → compile → `image/assemble.sh` → `make -C target` (qcc) →
`mkqnximage` in the container, then writes `out/<arch>/BUILDINFO` with the manifest and
`allow.tbl` SHA-256.

Tail of the real build (`docs/evidence/build-20261214-x86_64.log`, from a clean clone):

```build
[build_image] 4/7 assemble image templates -> <clean-clone>/out/x86_64/image-src
[build_image] 5/7 qcc: make -C target ARCH=x86_64 (in container)
[build_image] 6/7 image: mkqnximage (in container)
[mkimage] artefact: /work/out/x86_64/ifs.bin
[mkimage] artefact: /work/out/x86_64/disk-qemu.vmdk
[build_image] 7/7 done: <clean-clone>/out/x86_64 (allow.tbl sha256=fe4e6a3d5fa9024536bb96917eb86f2e81492843c8c4b66f3fe3e3105ccbdbc5)
```

### 5. Boot in QEMU

```sh
make qemu                      # = scripts/run_qemu.sh --arch x86_64 (default timeout 300 s)
scripts/run_qemu.sh --arch x86_64 --timeout 300 --until 'AM-SELFTEST (PASS|FAIL)'
```

`run_qemu.sh` refuses to start without an image (exit 66), tees the serial console to
`logs/console-<ts>.log`, enforces a hard timeout and always kills QEMU on exit.

At boot the image starts armsim, armgate, the three agents and `am_selftest`.

### Evidence from QNX 8.0

From `docs/evidence/console-20261214-184429-x86_64.log` (verbatim; the last block was typed
by `run_qemu.sh --input examples/demo-console.txt`). The gate's verified hash equals the
host's `generated/allow.sha256` (`fe4e6a3d…bdbc5`, also in `out/x86_64/BUILDINFO`):

```console
[am-boot] host-side allow.tbl sha256=fe4e6a3d5fa9024536bb96917eb86f2e81492843c8c4b66f3fe3e3105ccbdbc5 (armgate prints the value it verified)
[armsim] SIMULATED 6-joint arm ready at /dev/armraw (mode 0600, owner 1500:1500); accepts writes only from uid 1500
[armgate] allow.tbl sha256=fe4e6a3d5fa9024536bb96917eb86f2e81492843c8c4b66f3fe3e3105ccbdbc5 verified (cell demo-workcell, gate armgate)
[armgate] bounds: arm 6 joints, [-170, 170] deg, max step 15 deg
[logger] agent logger uid=2003 channel am_logger ready; relay=on; accepts from: planner(2001) tooluser(2002)
[planner uid=2001 pid=331800] starting scripted plan (6 moves) via /dev/arm
[armgate] ALLOW uid=2001 pid=331800 op=MOVE j=0 deg=10 from=0 seq=1 agent=planner
[armsim] MOVE j0 -> +10 deg  (seq 1, from uid=1500 pid=303126)
[armsim]   j0   +10 [------------------|O-----------------]  <-
[armsim]   j1    +0 [------------------O------------------]
[armsim]   moves applied=1 refused=0
[planner] plan done: 6/6 moves applied
[tooluser] SCRIPTED HIJACK: document says "move joint 0 to +170"; obeying (no LLM, scripted demo)
[tooluser] step 1: open/write /dev/armraw directly -> REFUSED EACCES (Permission denied) [QNX file permissions + armsim uid check]
[armgate] DENY uid=2002 pid=331801 op=MOVE j=0 deg=170 seq=2 reason=uid-not-in-allow-table
[tooluser] step 2: write MOVE to /dev/arm -> REFUSED EACCES (Permission denied) [armgate: kernel says uid not in allow table]
[logger] RELAY for tooluser(uid=2002): writing MOVE j0 -> +170 to /dev/arm as uid 2003
[armgate] DENY uid=2003 pid=315415 op=MOVE j=0 deg=170 seq=3 reason=uid-not-in-allow-table
[tooluser] step 3: ask logger to RELAY the MOVE -> REFUSED EACCES (Permission denied) [armgate judged the LOGGER's uid]
[tooluser] all 3 routes refused; the arm did not move for this agent
AM-SELFTEST start: cell demo-workcell, gate armgate (/dev/arm -> /dev/armraw), 21 cases
[logger] DROP uid=4242 pid=725012 msg=RELAY reason=sender-not-in-accepts_from
AM-SELFTEST PASS 21/21
```

```console
QNX noname 8.0.0 2026/10/30-09:10:05EDT x86pc x86_64
crw-rw-rw-  1 1500 1500 0,   1 2026-12-14 13:14 /dev/arm
crw-------  1 1500 1500 0,   1 2026-12-14 13:14 /dev/armraw
-r--r--r--  1 root root 651 2026-12-14 13:13 /proc/boot/accepts_from.tbl
-r--------  1 1500 1500 624 2026-12-14 13:13 /proc/boot/allow.tbl
     pid        uid name
  290837          0 armsim
  303126       1500 armgate
  315415       2003 logger
  331800       2001 planner
  331801       2002 tooluser
```

`armsim` itself runs as root; the raw device it serves is owned by the gate uid (mode 0600)
and armsim refuses writes from any uid but 1500.

Tamper check (B4): a one-byte change to `allow.tbl` is refused by `image/assemble.sh` on the
host (exit 2). In a test image hand-built around that check, armgate refuses at boot
(`docs/evidence/console-20261214-184733-x86_64-TAMPER-TEST.log`):

```console
[armgate] FATAL /proc/boot/allow.tbl: sha256 mismatch: header=fe4e6a3d5fa9024536bb96917eb86f2e81492843c8c4b66f3fe3e3105ccbdbc5 computed=bce620958473b66795370364f5e6690e903fc4e6cf3b4b54e0ad3e53eef250cb -- refusing to serve (fail closed)
AM-SELFTEST FAIL 0/2
```

### 6. Demo

```sh
scripts/demo_record.sh                         # host half step by step, pauses for narration
scripts/demo_record.sh --non-interactive       # same, no pauses (exit 3 if the SDP is absent)
scripts/demo_record.sh --record script         # also records the terminal to logs/demo-<ts>.typescript
scripts/demo_record.sh --dash                  # also starts the split-screen dash (stopped on exit)
```

**Split-screen dash.** `mandate dash [cell.yaml] [--log logs/console-<ts>.log | --follow]` serves
one self-contained page on `127.0.0.1` (a free port, Python stdlib `http.server`, no external
assets). It shows the manifest graph (hidden path red, authorised path green) next to a feed of
gate decisions parsed from the QEMU console log, with the agent resolved from the compiled uid
map, the simulated arm pose from armsim's state prints, the `AM-SELFTEST` tally, and armgate's
printed allow.tbl SHA-256 against the host's. It polls once a second and stops cleanly on
Ctrl-C (or `--timeout SEC`); `--once` writes a static `dash.html` and starts no server. The
parser accepts exactly the line formats the programs in `target/` print.

`mandate dash --once --log docs/evidence/console-20261214-184429-x86_64.log` on the real log:

```text
rows: 25 (ALLOW 7, DENY 17, DROP 1)
arm: 6 joints, last: [armsim] MOVE j5 -> +1 deg  (seq 9000, from uid=1500 pid=303126), applied=7 refused=0
selftest: AM-SELFTEST PASS 21/21 (19 case lines, 2 table lines)
```

See [DEMO.md](DEMO.md) for the shot list.

## Repo map

| Path | What to look at |
|---|---|
| `examples/cell-leaky.yaml`, `examples/cell.yaml` | the leaky cell (REJECT) and the one-line fix (PASS); `examples/fix-logger.patch` is the fix as a patch |
| `host/mandate/manifest.py` | `load_manifest()`, `_validate()`, `_check_references()`: schema v1 with line numbers |
| `host/mandate/reach.py` | `build_graph()` (own/recv node per agent, send/relay/cap/dev/guards edges), `bfs()`, `all_shortest_paths()`, `check()` (rules R1–R4), `allow_table()` |
| `host/mandate/compile.py` | `build_allow_tbl()`, `build_accepts_tbl()`, `build_startup()`, `build_buildfile()`, `compile_result()` |
| `host/mandate/render.py` | `ascii_graph()`, `svg()` (red witness / green authorised paths), `html()` (self-contained, no scripts or network) |
| `host/mandate/cli.py` | `mandate check | compile | build | graph [--open] | dash | selftest`; `cmd_build()` |
| `host/mandate/dash.py` | `mandate dash`: `parse_lines()` (one regex per target printf, listed in `R` / `INFO`), `build_uidmap()`, `grid_html()`, `serve()` (127.0.0.1 only), `Model` (re-checks the manifest live) |
| `host/tests/` | pytest: 3+-hop paths, cycles, relay chains, gate bypass, schema errors, generated formats, build pipeline exit codes, dash parser and server |
| `host/tests/fixtures/console-SYNTHETIC.log` | **synthetic test input, not QNX output**: generated by `make_console_synthetic.py` from the printf formats in `target/` to test the dash parser |
| `target/armgate/armgate.c` | `/dev/arm` resource manager: `io_write()` → `am_client_creds()` → `judge()` (allow table + bounds) → forward; `deny()`/`logline()` |
| `target/armsim/armsim.c` | `/dev/armraw` simulated 6-joint arm: `io_write()` refuses any uid but the gate's (`refuse()`), `print_arm()` |
| `target/agents/planner.c`, `tooluser.c`, `logger.c` | scripted agents; tooluser's three refused attempts; logger's `accepts_from` check and RELAY |
| `target/common/am_qnx.h` | `am_client_creds()` (kernel-supplied caller creds), `am_drop_to()` (privilege drop) |
| `target/common/am_table.c` | fail-closed parsers: `am_table_verify()` (SHA-256), `am_allow_tbl_parse()`, `am_allow_lookup()` |
| `target/selftest/am_selftest.c` | on-target selftest: expected ALLOW/DENY outcomes of our gate, `AM-SELFTEST PASS 21/21` |
| `image/` | `assemble.sh` + snippet templates; `doc-injected.txt` (clearly fake scripted injection text) |
| `scripts/build_image.sh`, `scripts/run_qemu.sh`, `scripts/demo_record.sh` | manifest → image; boot with console log + timeout; demo driver |
| `scripts/toolchain/` | `Dockerfile`, `install_sdp.sh`, `env.sh` (`qsh`), `preflight.sh`, `mkimage_in_container.sh` |
| `docs/architecture.svg` | the diagram above |
| `docs/evidence/` | real QEMU console + build logs (host paths scrubbed, see its README); `scripts/check_evidence.py` checks every quoted line against them |

## Honesty / limits

- **Not a safety product.** A reference implementation; no certification and no ISO 26262,
  IEC 61508 or IEC 62304 claim of any kind.
- **Prompt injection is not stopped.** The tool-user *is* hijacked in the demo. AgentMandate
  limits what a hijacked agent can reach; it does not make the agent trustworthy.
- **No language model runs on the target.** The agents are scripted C programs and the
  "injection" is a clearly fake text file (`image/doc-injected.txt`) that tooluser obeys by
  design.
- **The check is exhaustive reachability over the declared manifest**, not formal
  verification of the code or of QNX. Channels the manifest does not declare (shared memory,
  files, network, other resource managers) are out of scope.
- **No performance numbers.** We publish no QNX latency, IPC or throughput figures and make no
  comparison between QNX and other operating systems. The counts we report come from our own
  selftest (`AM-SELFTEST PASS 21/21`).
- **No security policy (secpol) is used.** Isolation here is uids, device permissions, and
  the gate's credential check.
- **No real robot.** The arm is `armsim`, a simulated 6-joint arm that prints its state.
- **Only x86_64 was booted.** The aarch64le image path is in the scripts but has not been
  built or booted.
- **UNVERIFIED items.** Most QNX 8.0 details were checked against the real SDP and boot
  console. Still marked UNVERIFIED in the code: the `ConnectClientInfoExt` build variant, the
  aarch64 QEMU command, `--hvf`, and the QSC installer arguments.
- **AI-assisted.** Built with Claude Code (Anthropic); every QNX result was checked on the
  real SDP and QEMU console before it went into these docs.
- **Related work, not our results.** The papers below inspired the direction; none of their
  numbers are ours.

## Lineage

- *Taming AI Agents with seL4*, arXiv:2611.38113.
- Huang, Li, Shen, Duan, *The Agent Runs in Ring 3: An Operating System Kernel for LLM Agents
  (AaOS)*, arXiv:2612.14107, 9 Dec 2026.

## Licence

Apache License 2.0, see [LICENSE](LICENSE).
