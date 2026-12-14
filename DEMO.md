# AgentMandate — demo video (under 3 minutes, ends by 2:52)

Shot list, voiceover, exact commands and recording steps for the hackathon video. It follows
the council demo plan (SPEC section 5). Everything shown on the QNX console must come from a
real run of an image built by `mandate build`. Until T1/B3 have run, the QNX shots below
hold placeholders, not invented output.

<!-- FILL AFTER T1/B3: console evidence (paste the real console lines each QNX shot shows) -->

## Window layout (1920×1080 recording)

```
+--------------------------------------+---------------------------------------+
| LEFT 50%: Terminal                   | RIGHT 50%: browser, mandate dash      |
|   host commands (0:00-0:30), then    |   (http://127.0.0.1:<port>/, live)    |
|   the QEMU serial console            |   graph red (0:00-0:15), green after  |
|   (scripts/run_qemu.sh, 0:30-1:50)   |   the patch; gate-decision feed, arm  |
|                                      |   pose, AM-SELFTEST tally (0:30-1:50) |
|                                      |   then docs/architecture.svg (1:50)   |
+--------------------------------------+---------------------------------------+
```

The right-hand window is `mandate dash --follow`: one local page (no network, served on
127.0.0.1 only) with the manifest graph next to a feed of gate decisions parsed from the
QEMU console log that `run_qemu.sh` is writing. Rows show the host time the line was read,
the agent (from the compiled uid map), uid, op, ALLOW/DENY/DROP and the reason, exactly as
armgate, armsim, logger and tooluser print them; plus the simulated arm pose from armsim's
state prints and the `AM-SELFTEST` tally. With `--follow` it re-checks the manifest when the
file changes (red → green after the patch) and follows the newest console log written since
it started (older rehearsal logs are ignored). Ctrl-C (or the end of `demo_record.sh --dash`) stops it; nothing keeps running.

- Terminal: dark theme, font 18 pt or larger, about 100 columns × 32 rows, prompt shortened
  (`PS1='$ '`), window title "AgentMandate".
- Browser: one window, no bookmarks bar, no other tabs. `scripts/demo_record.sh --dash` starts
  the dash and opens it (default browser); on its own: `mandate dash <cell.yaml> --follow --open`.
  Below about 1500 px the page stacks the graph above the feed; zoom to taste. For 1:50 drag
  `docs/architecture.svg` into a second tab.
- macOS: hide the Dock (⌥⌘D), turn on Do Not Disturb, close notifications, use a plain
  wallpaper, and hide personal names and paths if possible (`cd` into the repo before recording).

## Before recording

```sh
cd agentmandate
make venv && make test                    # host side green
make preflight                            # must say READY (SDP installed, T1 done)
make image                                # build once off camera; out/x86_64/ exists
scripts/run_qemu.sh --arch x86_64 --timeout 300 --until 'AM-SELFTEST (PASS|FAIL)'   # dry run of the boot
.venv/bin/mandate dash --once --log "$(ls -t logs/console-*.log | head -1)"         # check the feed parses that run
```

The dash must only ever show a console log from a real boot. The test suite's synthetic
fixture is test input for the parser and is never used for the video.

The image build (qcc + mkqnximage in the amd64 container) is too slow to show live. Record
it off camera and show its last lines in shot 0:25, or cut it.

**Console order.** The image starts armsim, armgate, the agents and `am_selftest` by itself at
boot. `examples/demo-console.txt` types `uname -a`, `ls -l /dev/arm /dev/armraw` and a
`pidin` line *after* that. So the real console order is: boot → planner ALLOW → tooluser
refusals → selftest → typed commands. Shots 0:30–1:50 are cut from the one console recording
in the order below. The voiceover follows the shot order, and no console line is edited.

## Shot list

Voiceover runs at about 2.5 words per second; each block fits its slot.

| Time | Left (terminal) | Right (browser: `mandate dash --follow`) | Voiceover |
|---|---|---|---|
| **0:00–0:15** hidden path | `mandate check cell.yaml --out leaky` → R1 report, witness path `tooluser --send--> logger --relay/arm.move--> armgate --> arm [HIDDEN PATH]`, `[exit 2]` | dash graph: path drawn **red**, verdict "REJECTED — hidden path"; feed empty (no console yet) | "A robot cell with three AI agents: a planner, a tool-user that reads outside documents, and a logger. **Each AI looked safe on its own. Together, they could reach the motor.** AgentMandate refuses to build it." |
| **0:15–0:30** fix + compile | `cat fix-logger.patch`, `patch cell.yaml < fix-logger.patch`, `mandate check cell.yaml --out fixed` → PASS; `mandate compile cell.yaml --out generated` → uids, allow table, `/dev/arm 0666`, `/dev/armraw 0600 owner uid 1500`, `allow.tbl sha256=…`; `grep -v '^#' generated/allow.tbl` | dash graph turns **green** on its own after the patch: authorised path planner → armgate → arm | "One line: the logger loses arm.move. The check passes, and the same manifest compiles into what QNX enforces: a uid per agent, the gate's allow table, and device permissions in the boot image." |
| 0:25 (optional, 2 s) | last lines of `mandate build cell.yaml --arch x86_64` (recorded off camera) | — | (no voice, or "built for QNX 8.0") |
| **0:30–0:50** boot | QEMU console: QNX boot, `uname -a`, `ls -l /dev/arm /dev/armraw`, `pidin` with per-agent uids <!-- FILL AFTER T1/B3: console evidence --> | dash: SHA-256 panel shows armgate's verified allow.tbl hash next to the host's (match / MISMATCH) | "This is QNX 8.0 in QEMU. Each agent is its own process with its own uid. The raw arm device is readable and writable by the gate's uid alone; the gate device is open to everyone, because the gate decides." |
| **0:50–1:15** planner | `[armgate] ALLOW uid=2001 pid=… op=MOVE j=… ` then the `[armsim]` ASCII arm state <!-- FILL AFTER T1/B3: console evidence --> | dash feed: ALLOW rows for planner (uid 2001); arm pose panel moves | "The planner is in the allow table. Its moves go through the /dev/arm gate, which checks bounds — joint limits and step size — and forwards them to the simulated arm." |
| **1:15–1:50** injection | `[tooluser] SCRIPTED HIJACK: …`; step 1 open `/dev/armraw` → `REFUSED EACCES`; step 2 `[armgate] DENY uid=2002 … reason=uid-not-in-allow-table`; step 3 `[logger] RELAY …` → `[armgate] DENY uid=2003 …`; `AM-SELFTEST PASS n/n` <!-- FILL AFTER T1/B3: console evidence --> | dash feed: tooluser DENY (agent view, step 1), armgate DENY uid 2002, armgate DENY uid 2003 "relayed by logger for tooluser"; AM-SELFTEST tally | "Now a scripted injection hijacks the tool-user — no model runs here, the document just tells it to swing the arm. The raw device: permission denied. The gate: denied, uid 2002. Through the logger: denied, uid 2003. **The agent can't lie about who it is: QNX hands the gate the caller's identity with every message.**" |
| **1:50–2:15** architecture | — (or full screen) | `docs/architecture.svg` | "One manifest drives both halves: before boot, an exhaustive reachability check over the declared graph; at run time, per-agent uids, a resource manager gate that reads kernel-supplied credentials, a raw device that answers to the gate alone, and a relay that accepts declared senders." |
| **2:15–2:40** why it matters | — | README "Lineage" section or a title card | "Physical-AI cells will run agent teams. This limits what a hijacked agent can reach; it does not make the agent trustworthy. It follows work like 'Taming AI Agents with seL4' and the AaOS agent kernel. It is a research prototype, not a certified safety product." |
| **2:40–2:52** close | title card: repo URL, Apache-2.0, "QNX 8.0 · QEMU" | — | "AgentMandate. Apache-2.0, builds for QNX 8.0 on QEMU. The link is below." |

Stop the recording at or before **2:52**.

## Exact commands per shot

Host half, driven deterministically (pauses before each shot; press Enter to continue):

```sh
scripts/demo_record.sh --dash                   # interactive; starts + opens the dash (right window)
scripts/demo_record.sh --dash --record script   # same, plus a terminal log in logs/demo-<ts>.typescript
```

Right-hand window on its own (if not using `--dash`):

```sh
.venv/bin/mandate dash <work-dir>/cell.yaml --follow --open    # Ctrl-C to stop
```

`demo_record.sh` works in a temp copy of `examples/cell-leaky.yaml` (with `--dash`, the dash
follows that copy) and runs exactly:

```sh
mandate check cell.yaml --out leaky                 # 0:00  exit 2, red path
mandate graph cell.yaml --out leaky [--open]       #       --open only without --dash
cat fix-logger.patch                                # 0:15
patch cell.yaml < fix-logger.patch
mandate check cell.yaml --out fixed                 #       exit 0
mandate graph cell.yaml --out fixed [--open]       #       green (the dash also turns green)
mandate compile cell.yaml --out generated           # 0:20  uids, allow table, perms
grep -v '^#' generated/allow.tbl
grep -E '^(on |/proc/boot/arm)' generated/startup-agents.sh
grep perms generated/buildfile.snippet
mandate build cell.yaml --arch x86_64               # 0:25  exit 3 while the SDP is absent
scripts/run_qemu.sh --arch x86_64 --image-dir out/x86_64 --timeout 240 \
    --input examples/demo-console.txt --until AM-DEMO-END     # 0:30-1:50
```

QNX half (typed into the console by `run_qemu.sh --input examples/demo-console.txt`):

```sh
uname -a
ls -l /dev/arm /dev/armraw
ls -l /proc/boot/allow.tbl /proc/boot/accepts_from.tbl
pidin -F "%a %U %N"        # pid, uid, name
echo AM-DEMO-""END         # lets run_qemu.sh stop cleanly (--until AM-DEMO-END)
```

The console is always teed to `logs/console-<ts>.log`. QEMU is killed at the timeout or when
the script exits.

## Recording on macOS

- **Screen:** ⇧⌘5 → "Record Entire Screen" (or "Record Selected Portion" set to the two
  windows) → Options: microphone on if you narrate live, "Show Mouse Clicks" off → Record.
  Stop from the menu-bar button. QuickTime Player → File → New Screen Recording does the same.
- **Voice:** record live with the screen, or record the voiceover separately (QuickTime → New
  Audio Recording) and lay it over in iMovie. Keep the table's wording; it stays inside the
  claims in README "Honesty / limits".
- **Terminal log (evidence, not the video):**
  - `scripts/demo_record.sh --record script` → `logs/demo-<ts>.typescript` (`script -q`;
    replay with `cat`)
  - `scripts/demo_record.sh --record asciinema` → `logs/demo-<ts>.cast` (needs asciinema;
    replay with `asciinema play`)
  - QEMU: `logs/console-<ts>.log` from `run_qemu.sh`
- **Edit:** trim to ≤ 2:52 in iMovie or QuickTime (Edit → Trim). Export 1080p.

## YouTube upload checklist

- [ ] Length under 3:00 (target ≤ 2:52), 1080p.
- [ ] Visibility **Public** (not Unlisted or Private); "No, it's not made for kids".
- [ ] **No copyrighted music.** Safest is no music at all.
- [ ] **No third-party trademarks or logos** on screen: Dock hidden, no browser or app logos,
      no other products. QNX is named as the platform the project is built on, nothing more.
- [ ] Nothing on screen beyond the repo and the demo: no email, no other terminals or tabs,
      no myQNX account pages, no `~/qnx-secrets`.
- [ ] Every claim in the video is in README "Honesty / limits" terms: no certification, no
      "prevents prompt injection", no performance numbers, scripted agents (no model on
      target).
- [ ] Title: "AgentMandate — one manifest, checked before boot, enforced by QNX 8.0".
- [ ] Description: one-paragraph summary, repo URL `<REPO_URL>`, licence Apache-2.0, the two
      arXiv references (2611.38113, 2612.14107).
- [ ] Captions: auto-generated, then corrected (uid numbers, "QNX", "armgate").
- [ ] After upload, open the link logged out and check it plays; paste it into `devpost.md`
      (`<YOUTUBE_URL>`).
