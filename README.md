# AgentMandate

**One capability manifest for a multi-agent robot cell: checked on the host for hidden
agent → actuator paths before the image is built, then compiled into what QNX 8.0
enforces at run time.**

> *Each AI looked safe on its own. Together, they could reach the motor.*

QNX Global Hackathon entry, category **Robotics & Medical**. Research prototype, not a
certified safety product (see [Honesty / limits](#honesty--limits)). Licence: Apache-2.0.

| | |
|---|---|
| QNX version | QNX SDP 8.0 (QNX Software Center, run in a `linux/amd64` Docker container on an Apple Silicon Mac) |
| Target | QEMU (Homebrew QEMU 11.1.4 on macOS). Scripts support `x86_64` (default) and `aarch64le`. <!-- FILL AFTER T1/B3: which target arch was proven to boot --> |
| Host tools | Python 3.11+ (`mandate` CLI, stdlib + PyYAML), Docker Desktop, QEMU |
| Status | Host checker/compiler, image pipeline glue and tests run today (pytest: 108 tests). The QNX side (target C, image, boot) is written but **has not yet been built or run on QNX**: the SDP install (T1) is pending. Every QNX-console result below is a placeholder until then. |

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

The diagram shows the **design**. The run-time outcomes are what the target code is written
to do; the console evidence goes here after T1/B3:

<!-- FILL AFTER T1/B3: console evidence -->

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

Everything below runs on an Apple Silicon Mac. Steps 1–2 work today. Steps 3–6 need the
QNX SDP 8.0 and **have not been run end to end yet** (T1/B3); they are written to the
scripts' current behaviour and will be confirmed against the real SDP.

### 1. Host checker (no QNX needed)

```sh
git clone <REPO_URL> agentmandate && cd agentmandate     # <!-- FILL: repo URL -->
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
   # create ~/qnx-secrets/myqnx.env with two lines: MYQNX_USER=...  and  MYQNX_PASSWORD=...
   chmod 600 ~/qnx-secrets/myqnx.env
   ```
3. Install:
   ```sh
   scripts/toolchain/install_sdp.sh --dry-run   # prints the plan, starts nothing
   scripts/toolchain/install_sdp.sh             # QSC -> docker volume agentmandate-qsc, SDP 8.0 -> ~/qnx800
   make preflight                               # expect READY
   scripts/toolchain/env.sh qcc -V              # qcc inside the amd64 container
   ```
   Output is masked (user → `<myqnx-user>`, password → `********`) and teed to
   `logs/install_sdp-<ts>.log`. The CLT flags were checked in T1; the QSC installer arguments are still UNVERIFIED.

### 4. Build the image from the manifest

```sh
make image                     # = mandate build examples/cell.yaml --arch x86_64
# or: .venv/bin/mandate build examples/cell.yaml --arch aarch64le
```

This runs check → compile → `image/assemble.sh` → `make -C target` (qcc) →
`mkqnximage` in the container, then writes `out/<arch>/BUILDINFO` with the manifest and
`allow.tbl` SHA-256.

<!-- FILL AFTER T1/B3: console evidence (build log tail, out/ listing) -->

### 5. Boot in QEMU

```sh
make qemu                      # = scripts/run_qemu.sh --arch x86_64 (default timeout 300 s)
scripts/run_qemu.sh --arch x86_64 --timeout 300 --until 'AM-SELFTEST (PASS|FAIL)'
```

`run_qemu.sh` refuses to start without an image (exit 66), tees the serial console to
`logs/console-<ts>.log`, enforces a hard timeout and always kills QEMU on exit.

At boot the image starts armsim, armgate, the three agents and `am_selftest`. What you
should see on the console:

<!-- FILL AFTER T1/B3: console evidence (uname -a, ls -l /dev/arm*, per-agent uids, [armgate] ALLOW uid=2001 ..., [armsim] arm state, [armgate] DENY uid=2002 ..., [armgate] DENY uid=2003 ..., AM-SELFTEST PASS n/n, allow.tbl sha256 equal to generated/allow.sha256) -->

### 6. Demo

```sh
scripts/demo_record.sh                         # host half step by step, pauses for narration
scripts/demo_record.sh --non-interactive       # same, no pauses (stops with exit 3 while the SDP is absent)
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

<!-- FILL AFTER T1/B3: console evidence (dash screenshot or --once summary from a real boot log) -->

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
| `target/selftest/am_selftest.c` | on-target selftest: expected ALLOW/DENY outcomes of our gate, `AM-SELFTEST PASS n/n` |
| `image/` | `assemble.sh` + snippet templates; `doc-injected.txt` (clearly fake scripted injection text) |
| `scripts/build_image.sh`, `scripts/run_qemu.sh`, `scripts/demo_record.sh` | manifest → image; boot with console log + timeout; demo driver |
| `scripts/toolchain/` | `Dockerfile`, `install_sdp.sh`, `env.sh` (`qsh`), `preflight.sh`, `mkimage_in_container.sh` |
| `docs/architecture.svg` | the diagram above |

## Honesty / limits

- **Not a safety product.** A research prototype; no certification and no ISO 26262,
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
  selftest (`AM-SELFTEST PASS n/n`).
- **No security policy (secpol) is used.** Isolation here is uids, device permissions, and
  the gate's credential check.
- **No real robot.** The arm is `armsim`, a simulated 6-joint arm that prints its state.
- **UNVERIFIED items.** Most QNX 8.0 details were checked against the real SDP and boot
  console in T1/B3. Still marked UNVERIFIED in the code: the `ConnectClientInfoExt` build
  variant, the aarch64 QEMU command, `--hvf`, and the QSC installer arguments.
- **Related work, not our results.** The papers below inspired the direction; none of their
  numbers are ours.

## Lineage

- *Taming AI Agents with seL4*, arXiv:2611.38113.
- Huang, Li, Shen, Duan, *The Agent Runs in Ring 3: An Operating System Kernel for LLM Agents
  (AaOS)*, arXiv:2612.14107, 9 Dec 2026.

## Licence

Apache License 2.0, see [LICENSE](LICENSE).
