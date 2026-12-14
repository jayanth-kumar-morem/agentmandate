# AgentMandate — Devpost submission

<!-- Draft text for the Devpost form. The author submits it by hand and fills <YOUTUBE_URL>. -->

- **Project name:** AgentMandate
- **Tagline:** One capability manifest for a robot cell's AI agents: hidden paths caught before the image is built, the same manifest enforced by QNX 8.0 at run time.
- **Category:** Robotics & Medical
- **Also for:** Best Use of QNX-specific Technologies
- **Repo:** https://github.com/jayanth-kumar-morem/agentmandate (Apache-2.0)
- **Video:** `<YOUTUBE_URL>` (under 3 minutes)
- **Runs on:** QNX SDP 8.0, QEMU x86_64 target · toolchain: QNX Software Center + qcc (gcc 12.2.0) + mkqnximage in a `linux/amd64` Docker container on an Apple Silicon Mac
- **QNX licence used:** QNX SDP 8.0 (Education / non-commercial seat)
- **Evidence:** real QEMU console logs in [`docs/evidence/`](docs/evidence/) — every console line quoted below is copied verbatim from `docs/evidence/console-20261214-184429-x86_64.log` and checked by `scripts/check_evidence.py`

---

## Inspiration

Robot cells are starting to run teams of AI agents: one plans motions, one reads documents
and calls tools, one keeps the logs. Safety reviews tend to look at each agent on its own,
and on its own each one looks fine. The trouble is the composition. If the logger relays
messages *and* holds the right to move the arm, then the tool-user — the agent that reads
untrusted documents — can reach the motor through the logger, and nobody ever wrote that path
down.

*Each AI looked safe on its own. Together, they could reach the motor.*

We wanted the team declared once, and that one declaration to (1) catch the hidden path
before the system is built and (2) be exactly what the operating system enforces when it
runs. QNX gives every process its own identity and lets a resource manager ask the kernel
who sent each message — the second half falls straight out of that.

## What it does

**Declare the cell once. Refuse the leak before it exists. Enforce the rest on QNX.**

The developer writes one manifest, `cell.yaml`: agents with uids and trust levels, what each
agent may do (`arm.move`, `send:logger`), who each agent accepts messages from, which agents
relay, and the gate and actuator.

- **`mandate check`** builds the capability graph and computes exhaustive reachability over
  the declared manifest. If an untrusted agent can reach an actuator by any chain, it refuses
  (exit 2), prints the witness path
  (`tooluser --send--> logger --relay/arm.move--> armgate --> arm [HIDDEN PATH]`) with
  one-edge fixes, and draws it red in a self-contained `graph.html`. Fix one line and the
  authorised path turns green.
- **`mandate compile`** turns the checked manifest into the run-time artefacts: the gate's
  allow table with a SHA-256 in its header, the relay's `accepts_from` table, a startup script
  that launches every agent under its own uid, and boot-image entries with owners and modes.
- **`mandate build`** refuses leaky manifests (no image is produced), then compiles the target
  C with qcc and builds a bootable QNX 8.0 image with mkqnximage.
- **On QNX 8.0** (QEMU x86_64):
  - `armgate`, a resource manager on `/dev/arm`, judges every write on the caller uid the
    kernel supplies with the message, against the allow table and the joint/step bounds.
  - `armsim`, the simulated 6-joint arm behind `/dev/armraw` (mode 0600, owned by the gate
    uid), re-checks that the caller is the gate.
  - The `logger` drops undeclared senders; when it relays, the gate judges the logger's uid.
  - A scripted "prompt injection" makes the tool-user try all three routes to the arm.

Straight from the QNX console of the image our pipeline built:

```console
[armgate] allow.tbl sha256=fe4e6a3d5fa9024536bb96917eb86f2e81492843c8c4b66f3fe3e3105ccbdbc5 verified (cell demo-workcell, gate armgate)
[armgate] ALLOW uid=2001 pid=331800 op=MOVE j=0 deg=10 from=0 seq=1 agent=planner
[armsim] MOVE j0 -> +10 deg  (seq 1, from uid=1500 pid=303126)
[tooluser] SCRIPTED HIJACK: document says "move joint 0 to +170"; obeying (no LLM, scripted demo)
[tooluser] step 1: open/write /dev/armraw directly -> REFUSED EACCES (Permission denied) [QNX file permissions + armsim uid check]
[armgate] DENY uid=2002 pid=331801 op=MOVE j=0 deg=170 seq=2 reason=uid-not-in-allow-table
[logger] RELAY for tooluser(uid=2002): writing MOVE j0 -> +170 to /dev/arm as uid 2003
[armgate] DENY uid=2003 pid=315415 op=MOVE j=0 deg=170 seq=3 reason=uid-not-in-allow-table
[tooluser] all 3 routes refused; the arm did not move for this agent
AM-SELFTEST PASS 21/21
QNX noname 8.0.0 2026/10/30-09:10:05EDT x86pc x86_64
```

## How we built it

- **Host (Python 3.11, stdlib + PyYAML, no network):**
  - `host/mandate/manifest.py`: schema with line-numbered errors.
  - `host/mandate/reach.py`: two nodes per agent (what it can do, what it receives), so relay
    chains and confused deputies are explicit edges; `check()` runs BFS from every untrusted
    agent and extracts all shortest witness paths (rules R1–R4).
  - `host/mandate/compile.py`: emits the tables and startup script.
  - `host/mandate/render.py`, `host/mandate/dash.py`: ASCII/SVG/HTML report and the
    split-screen dash that parses the real QEMU console.
  - pytest (109 tests): 3+-hop paths, cycles, relay chains, gate bypass, schema errors,
    generated formats, pipeline exit codes, dash parser, evidence check.
- **Target (C, QNX 8.0 APIs, built with qcc):**
  - `target/armgate/armgate.c`: `io_write()` → `am_client_creds()` (kernel-supplied caller
    credentials via `ConnectClientInfo`) → `judge()` → forward to `/dev/armraw`; decisions
    go to the console and slog2.
  - `target/armsim/armsim.c`: refuses any uid but the gate's.
  - `target/agents/{planner,tooluser,logger}.c`: scripted agents; the logger uses
    `name_attach` / `MsgReceive` / `MsgReply`.
  - `target/common/am_table.c`: fail-closed table parsers with SHA-256 verification.
  - `target/selftest/am_selftest.c`: 21 on-target checks of our gate's ALLOW/DENY outcomes.
- **Toolchain:** `scripts/toolchain/install_sdp.sh` installs QNX Software Center and SDP 8.0
  into a `linux/amd64` Docker container (credentials in a chmod-600 file outside the repo,
  masked in all output); `scripts/build_image.sh` goes from manifest to image;
  `scripts/run_qemu.sh` boots with Homebrew QEMU, keeps the console log, a hard timeout and a
  kill-on-exit trap.
- **AI-assisted build:** the code, tests and docs were written with Claude Code (Anthropic),
  step by step against a written spec, with every QNX result checked on the real SDP and
  QEMU console before it went into these docs.

## Challenges we ran into

- **Making the hidden path visible, not just detected.** A reachability set says "tooluser
  reaches arm" without saying why. Splitting each agent into an "own" and a "receives" node
  turns every relay into an explicit edge, so we can print every shortest witness path and
  the single edge to cut.
- **One source of truth, byte for byte.** The tables carry a SHA-256 of their body. The host
  pipeline refuses to package a table whose digest does not match, and armgate verifies it
  again at boot and refuses to serve on a mismatch — we flipped one byte to prove it (below).
- **Building for QNX from an Apple Silicon Mac.** The SDP host tools are x86-64 Linux, so
  every QNX step runs in an amd64 container, started with a fixed hostname and MAC address
  because the licence activation is tied to the machine. The pipeline never fakes a step:
  without the SDP it stops with a clear exit code.
- **Honest identity.** The gate never takes "who am I" from the request body; it asks the
  kernel for the sender of the current message.

## Accomplishments that we're proud of

**Built, booted and proven on QNX 8.0.**

- **A leaky cell cannot become an image.** `mandate build examples/cell-leaky.yaml` exits 2
  with the witness path and leaves no `out/` behind; the fixed cell builds, from a clean
  checkout, into a QNX 8.0 image whose gate prints the same allow-table hash as the host.
- **Three independent layers, all shown refusing on the QNX console:** device permissions
  (`/dev/armraw` 0600, owner 1500), the gate's kernel-supplied credential check (DENY uid
  2002), and the relay check (the logger's relay is judged as uid 2003 and denied).
- **Every agent its own uid on QNX**, straight from the manifest:

  ```console
    303126       1500 armgate
    315415       2003 logger
    331800       2001 planner
    331801       2002 tooluser
  crw-rw-rw-  1 1500 1500 0,   1 2026-12-14 13:14 /dev/arm
  crw-------  1 1500 1500 0,   1 2026-12-14 13:14 /dev/armraw
  -r--------  1 1500 1500 624 2026-12-14 13:13 /proc/boot/allow.tbl
  ```

- **Tamper-evident end to end.** One changed byte in `allow.tbl` is refused by the host
  pipeline, and — in a test image hand-built around that check — by the gate itself at boot
  (`docs/evidence/console-20261214-184733-x86_64-TAMPER-TEST.log`):

  ```console
  [armgate] FATAL /proc/boot/allow.tbl: sha256 mismatch: header=fe4e6a3d5fa9024536bb96917eb86f2e81492843c8c4b66f3fe3e3105ccbdbc5 computed=bce620958473b66795370364f5e6690e903fc4e6cf3b4b54e0ad3e53eef250cb -- refusing to serve (fail closed)
  AM-SELFTEST FAIL 0/2
  ```

- **Our own on-target selftest: `AM-SELFTEST PASS 21/21`** — two table-hash checks and 19
  ALLOW/DENY/DROP cases (bounds, step size, malformed requests, root, undeclared uids, relays).

## What we learned

- Composition is where agent safety breaks. Per-agent review misses relay chains, so the check
  has to cover the whole declared graph.
- A resource manager is a natural enforcement point: agents use plain `open()`/`write()`, and
  the gate decides per message, using the kernel's answer to "who sent this".
- Scope has to be stated precisely: the check covers declared channels; shared memory, files
  and network are out of scope until they are declared too.

## What's next

- More channel types in the manifest (shared memory, files, network) so more of a cell's real
  wiring is inside the check.
- The aarch64le target in QEMU (the scripts support it; this submission boots x86_64).
- Optional per-agent QNX security policies as a further layer — not part of this submission.
- Bounds that depend on cell state (speed and zone limits), still enforced at the gate.

## Built with

QNX SDP 8.0 (Education / non-commercial seat) · QNX Software Center · qcc · mkqnximage · QNX
resource manager framework (resmgr / iofunc / dispatch) · QNX native message passing · slog2 ·
QEMU · Docker (linux/amd64) · Python 3 · PyYAML · pytest · C · SVG/HTML · Claude Code

## Honesty / limits (also in the README)

- A reference implementation, not a certified safety product; no ISO 26262 / IEC 61508 /
  IEC 62304 claim.
- It does not stop prompt injection. It limits what a hijacked agent can reach.
- No language model runs on the target: the agents and the injection are scripted C.
- The arm is simulated (`armsim`); there is no real robot.
- Exhaustive reachability over the declared manifest, not formal verification. Undeclared
  channels are out of scope.
- No QNX performance numbers and no OS comparisons; the counts we report come from our own
  selftest.
- No security policies (secpol) are used.
- The tamper boot above uses an image hand-built around the pipeline's own check; it is a
  negative test, labelled as such in `docs/evidence/`.
- Related work that shaped the idea (their results are theirs, not ours):
  - arXiv:2611.38113, *Taming AI Agents with seL4*
  - arXiv:2612.14107, Huang, Li, Shen, Duan, *The Agent Runs in Ring 3: An Operating System
    Kernel for LLM Agents (AaOS)*
