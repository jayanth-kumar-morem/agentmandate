# AgentMandate — Devpost submission draft

<!-- DRAFT. Not submitted. The author submits it by hand. Fill the placeholders after T1/B3 and the upload. -->

- **Project name:** AgentMandate
- **Tagline:** One capability manifest for a robot cell's AI agents: checked for hidden paths before the image is built, enforced by QNX 8.0 at run time.
- **Category:** Robotics & Medical
- **Also for:** Best Use of QNX-specific Technologies
- **Repo:** `<REPO_URL>` (Apache-2.0)
- **Video:** `<YOUTUBE_URL>` (under 3 minutes)

---

## Inspiration

Robot cells are starting to run teams of AI agents: one plans motions, one reads documents
and calls tools, one keeps the logs. Safety reviews tend to look at each agent on its own,
and on its own each one looks fine. The trouble is the composition. If the logger relays
messages *and* holds the right to move the arm, then the tool-user — the agent that reads
untrusted documents — can reach the motor through the logger, and nobody ever wrote that path
down.

*Each AI looked safe on its own. Together, they could reach the motor.*

We wanted the team to be declared once and for that one declaration to (1) catch the hidden
path before the system is built and (2) be what the operating system actually enforces when
it runs. QNX already gives each process its own identity and lets a resource manager ask the
kernel who sent a message, so it fits that second half well.

## What it does

The developer writes one manifest, `cell.yaml`: agents with uids and trust levels, what each
agent may do (`arm.move`, `send:logger`), who each agent accepts messages from, which agents
offer a relay service, and the gate and actuator.

- **`mandate check`** builds the capability graph and computes exhaustive reachability over
  the declared manifest. If an untrusted agent can reach an actuator by any chain, it refuses
  (exit 2), prints the witness path
  (`tooluser --send--> logger --relay/arm.move--> armgate --> arm [HIDDEN PATH]`) with
  one-edge fixes, and draws it in red in a self-contained `graph.html`. Once fixed, the
  authorised path is drawn green.
- **`mandate compile`** turns the checked manifest into the run-time artefacts: an allow
  table for the gate with a SHA-256 in its header, an `accepts_from` table for the relay, a
  startup script that launches every agent under its own uid, and boot-image file entries
  with owners and permissions.
- **`mandate build`** refuses leaky manifests (no image is produced), then compiles the target
  C with qcc and builds a QNX 8.0 image with mkqnximage, inside an amd64 Docker container.
- **On QNX** (QEMU):
  - `armgate` is a resource manager on `/dev/arm`. Anyone may open it; every write is judged
    on the caller uid that the kernel supplies with the message, checked against the allow
    table and the joint/step bounds, and logged as ALLOW or DENY.
  - `armsim`, the simulated 6-joint arm, sits behind `/dev/armraw` (mode 0600, owned by the
    gate uid) and re-checks that the caller is the gate.
  - The `logger` drops messages from senders the manifest did not declare. When it relays,
    the gate judges the logger's own uid.
  - A scripted "prompt injection" makes the tool-user try all three routes to the arm. All
    three are refused.

<!-- FILL AFTER T1/B3: console evidence (one short excerpt: ALLOW uid=2001, DENY uid=2002, DENY uid=2003, AM-SELFTEST PASS n/n) -->

## How we built it

- **Host (Python 3.11, stdlib + PyYAML, no network):**
  - `host/mandate/manifest.py`: schema with line-numbered errors.
  - `host/mandate/reach.py`: the graph has two nodes per agent (what it can do itself, and
    what it receives), so relay chains and confused deputies are explicit edges. `check()`
    runs BFS from every untrusted agent and extracts all shortest witness paths (rules R1–R4).
  - `host/mandate/compile.py`: emits the tables and startup script.
  - `host/mandate/render.py`: ASCII, SVG and a self-contained HTML report.
  - pytest covers 3+-hop paths, cycles, relay chains, gate bypass, schema errors, generated
    formats and the build pipeline's exit codes.
- **Target (C, QNX 8.0 APIs):**
  - `target/armgate/armgate.c`: `io_write()` → `am_client_creds()` (kernel-supplied caller
    credentials via `ConnectClientInfo`) → `judge()` → forward to `/dev/armraw`; decisions
    go to the console and slog2.
  - `target/armsim/armsim.c`: refuses any uid but the gate's.
  - `target/agents/{planner,tooluser,logger}.c`: scripted agents; the logger uses
    `name_attach` / `MsgReceive` / `MsgReply`.
  - `target/common/am_table.c`: fail-closed table parsers with SHA-256 verification.
  - `target/selftest/am_selftest.c`: counts our gate's expected ALLOW/DENY outcomes on target.
- **Toolchain:**
  - QNX Software Center and SDP 8.0 installed by `scripts/toolchain/install_sdp.sh` into a
    `linux/amd64` Docker container on an Apple Silicon Mac. Credentials are read from a
    chmod-600 file outside the repo and masked in all output.
  - `scripts/build_image.sh` goes from manifest to image.
  - `scripts/run_qemu.sh` boots with Homebrew QEMU, keeps a console log, a hard timeout and
    a kill-on-exit trap.

## Challenges we ran into

- **Making the hidden path visible, not just detected.** A plain reachability set says
  "tooluser reaches arm" without explaining why. We split each agent into an "own" and a
  "receives" node so that a relay becomes an explicit edge, then extract every shortest
  witness path and suggest which single edge to cut.
- **Keeping one source of truth.** Host and target must agree byte for byte, so the tables
  carry a SHA-256 of their body. The gate verifies it at start and refuses to serve on a
  mismatch, and the selftest prints the hash for comparison with the host's
  `generated/allow.sha256`.
- **Building for QNX from an Apple Silicon Mac.** The SDP host tools are x86-64 Linux, so
  everything QNX runs in an amd64 container. The pipeline refuses to fake a step: without the
  SDP it stops with a clear exit code instead of pretending to build.
- **Being honest about identity.** The gate never takes "who am I" from the request body; it
  asks the kernel for the sender of the current message.

## Accomplishments that we're proud of

- The leaky cell is rejected with a readable witness path and a one-line fix, and the fixed
  cell compiles into exactly the tables the target enforces.
- `mandate build` will not produce an image from a leaky manifest: it always runs the check
  before anything else (it has no option to skip it), and `mandate compile` writes no tables
  for a rejected manifest.
- Three independent layers stand between an untrusted agent and the motor: device
  permissions, the gate's credential check, and the relay's sender check. The scripted
  injection tries each of them.

<!-- FILL AFTER T1/B3: console evidence (what the selftest reported on QNX) -->

## What we learned

- Composition is where agent safety breaks. Per-agent review misses relay chains, so the check
  has to be over the whole declared graph.
- A resource manager is a natural enforcement point: agents use plain `open()`/`write()`, and
  the gate decides per message, using the kernel's answer to "who sent this".
- The scope has to be stated precisely: the check covers declared channels; shared memory,
  files and network are out of scope until they are declared too.

## What's next

- Run the full pipeline on the real SDP 8.0 (T1/B3) and replace every placeholder with
  console evidence.
- More channel types in the manifest (shared memory, files, network) so that more of the
  cell's real wiring is inside the check.
- Optional per-agent QNX security policies as a further layer — not part of this submission.
- Bounds that depend on cell state (speed and zone limits), still enforced at the gate.

## Built with

QNX SDP 8.0 · QNX Software Center · qcc · mkqnximage · QNX resource manager framework
(resmgr / iofunc / dispatch) · QNX native message passing · slog2 · QEMU · Docker
(linux/amd64) · Python 3 · PyYAML · pytest · C · SVG/HTML

## Honesty / limits (also in the README)

- Research prototype, not a certified safety product; no ISO 26262 / IEC 61508 / IEC 62304
  claim.
- It does not stop prompt injection. It limits what a hijacked agent can reach.
- No language model runs on the target: agents and the injection are scripted C.
- Exhaustive reachability over the declared manifest, not formal verification. Undeclared
  channels are out of scope.
- No QNX performance numbers and no OS comparisons; the counts we report come from our own
  selftest.
- No security policies (secpol) are used. The arm is simulated.
- Related work that shaped the idea (their results are theirs, not ours):
  - arXiv:2611.38113, *Taming AI Agents with seL4*
  - arXiv:2612.14107, Huang, Li, Shen, Duan, *The Agent Runs in Ring 3: An Operating System
    Kernel for LLM Agents (AaOS)*
