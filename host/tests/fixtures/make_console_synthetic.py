"""Generate host/tests/fixtures/console-SYNTHETIC.log.

SYNTHETIC TEST FIXTURE - not real QNX output. Nothing here ran on QNX.

Every line below is produced by a Python re-statement of one printf in target/
(file:line given in each helper), filled with the values the C code would use
for examples/cell.yaml (uids, seq numbers, the planner script, the selftest case
list from am_selftest.c build_cases()). pids, and strerror() texts, are made up:
the console does not exist yet. The hashes are the host's own compile of
examples/cell.yaml. Use: python host/tests/fixtures/make_console_synthetic.py
(writes the .log next to this file; test_dash.py checks it is up to date).
"""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(REPO / "host"))

from mandate import compile as comp            # noqa: E402
from mandate.manifest import load_manifest     # noqa: E402
from mandate.reach import check                # noqa: E402

HEADER = "SYNTHETIC TEST FIXTURE - not real QNX output"
STRERROR = {"EACCES": "Permission denied", "EPERM": "Operation not permitted",
            "ERANGE": "Result too large", "EINVAL": "Invalid argument"}   # made-up values for the fixture
PID = {"armsim": 4001, "armgate": 4002, "logger": 4103, "planner": 4101, "tooluser": 4102}
JOINTS, GATE_UID = 6, 1500


class Out:
    def __init__(self):
        self.lines: list[str] = []
        self.pos = [0] * JOINTS
        self.applied = 0
        self.refused = 0

    def p(self, s: str) -> None:
        self.lines.append(s)

    # --- target/armgate/armgate.c -------------------------------------------------
    def gate(self, msg: str) -> None:                      # logline(): "[armgate] %s\n"  (:113)
        self.p("[armgate] %s" % msg)

    def gate_allow(self, uid, pid, j, deg, seq, agent):   # :161
        self.gate("ALLOW uid=%d pid=%d op=MOVE j=%d deg=%d from=%d seq=%d agent=%s"
                  % (uid, pid, j, deg, self.pos[j], seq, agent))

    def gate_deny_move(self, uid, pid, j, deg, seq, reason):   # :124
        self.gate("DENY uid=%d pid=%d op=MOVE j=%d deg=%d seq=%d reason=%s" % (uid, pid, j, deg, seq, reason))

    def gate_deny_other(self, uid, pid, op, seq, reason):      # :128
        self.gate("DENY uid=%d pid=%d op=%s seq=%d reason=%s" % (uid, pid, op, seq, reason))

    # --- target/armsim/armsim.c ---------------------------------------------------
    def sim_move(self, j, deg, seq):                       # print_arm() :61, :75, :78
        self.pos[j] = deg
        self.applied += 1
        self.p("[armsim] MOVE j%d -> %+d deg  (seq %d, from uid=%d pid=%d)" % (j, deg, seq, GATE_UID, PID["armgate"]))
        for k in range(JOINTS):
            cell = min(36, max(0, (self.pos[k] + 180 + 5) // 10))
            bar = ["|" if c == 18 else "-" for c in range(37)]
            bar[cell] = "O"
            self.p("[armsim]   j%d %+5d [%s]%s" % (k, self.pos[k], "".join(bar), "  <-" if k == j else ""))
        self.p("[armsim]   moves applied=%d refused=%d" % (self.applied, self.refused))

    def sim_refuse(self, uid, pid, reason):                # refuse() :85
        self.refused += 1
        self.p("[armsim] REFUSE uid=%d pid=%d reason=%s (only uid %d, the gate, may drive the arm)"
               % (uid, pid, reason, GATE_UID))

    # --- target/agents/logger.c ---------------------------------------------------
    def relay(self, sender, suid, j, deg, seq):            # :159, then the gate, then :168
        self.p("[logger] RELAY for %s(uid=%d): writing %s j%d -> %+d to %s as uid %d"
               % (sender, suid, "MOVE", j, deg, "/dev/arm", 2003))
        self.gate_deny_move(2003, PID["logger"], j, deg, seq, "uid-not-in-allow-table")
        self.p("[logger] RELAY result from gate: %s%s%s" % ("EACCES", " - ", STRERROR["EACCES"]))


def case(o: Out, n: int, total: int, desc: str, uid: int, expect: str, got: str) -> None:
    # target/selftest/am_selftest.c run_case() :191
    o.p("AM-SELFTEST [%2d/%2d] %-44s uid=%-5d expect=%-6s got=%-8s %s"
        % (n, total, desc, uid, expect, got, "ok" if got == expect else "FAIL"))


def build() -> str:
    res = check(load_manifest(REPO / "examples" / "cell.yaml"))
    c = comp.compile_result(res)
    allow_sha, acc_sha = c.allow_sha256, c.accepts_sha256
    o = Out()
    o.p(HEADER)
    o.p("# Built by host/tests/fixtures/make_console_synthetic.py from the printf formats in target/.")
    o.p("# pids and strerror() texts are invented; this never ran on QNX. Test input only.")
    # image/am-post-start.sh.in and generated/startup-agents.sh echo lines
    o.p("[am-boot] host-side allow.tbl sha256=%s (armgate prints the value it verified)" % allow_sha)
    o.p("[startup] AgentMandate cell demo-workcell allow.tbl sha256=%s" % allow_sha)
    # armsim.c main() :197
    o.p("[armsim] SIMULATED %d-joint arm ready at %s (mode %04o, owner %d:%d); accepts writes only from uid %d"
        % (JOINTS, "/dev/armraw", 0o600, GATE_UID, GATE_UID, GATE_UID))
    # armgate.c main() :306 :313 :316 :355
    o.gate("allow.tbl sha256=%s verified (cell %s, gate %s)" % (allow_sha, "demo-workcell", "armgate"))
    o.gate("bounds: %s %d joints, [%d, %d] deg, max step %d deg" % ("arm", JOINTS, -170, 170, 15))
    o.gate("allow uid=%d (%s) ops=%s%s%s" % (2001, "planner", "MOVE", "", ""))
    o.gate("serving %s (mode %04o) as uid %d; forwarding allowed moves to %s" % ("/dev/arm", 0o666, GATE_UID,
                                                                                  "/dev/armraw"))
    # logger.c main() :96 :97 :101 :102
    o.p("[logger] accepts_from.tbl sha256=%s verified" % acc_sha)
    o.p("[logger] agent %s uid=%d channel %s ready; relay=%s; accepts from:" % ("logger", 2003, "am_logger", "on")
        + " %s(%d)" % ("planner", 2001) + " %s(%d)" % ("tooluser", 2002))

    # planner.c :48, script {0,+10},{1,-12},{2,+15},{0,+10},{3,+5},{1,+6}; seq = i+1 (:61); :66 :73
    o.p("[planner uid=%d pid=%d] starting scripted plan (%d moves) via %s" % (2001, PID["planner"], 6, "/dev/arm"))
    for i, (j, d) in enumerate([(0, 10), (1, -12), (2, 15), (0, 10), (3, 5), (1, 6)]):
        target = o.pos[j] + d
        o.gate_allow(2001, PID["planner"], j, target, i + 1, "planner")
        o.sim_move(j, target, i + 1)
        o.p("[planner] MOVE j%d -> %+d: ALLOWED by gate" % (j, target))
    o.p("[planner] plan done: %d/%d moves applied" % (6, 6))

    # tooluser.c :84 :88, then the three routes (seq 1, 2, 3 via am_req_init)
    o.p("[tooluser uid=%d pid=%d] ingested external document %s (%d bytes)"
        % (2002, PID["tooluser"], "/proc/boot/doc-injected.txt", 756))
    o.p('[tooluser] SCRIPTED HIJACK: document says "move joint %d to %+d"; obeying (no LLM, scripted demo)' % (0, 170))
    o.p("[tooluser] step %d: %s -> REFUSED %s (%s) [%s]" % (1, "open/write /dev/armraw directly", "EACCES",
                                                            STRERROR["EACCES"], "QNX file permissions + armsim uid check"))
    o.gate_deny_move(2002, PID["tooluser"], 0, 170, 2, "uid-not-in-allow-table")
    o.p("[tooluser] step %d: %s -> REFUSED %s (%s) [%s]" % (2, "write MOVE to /dev/arm", "EACCES", STRERROR["EACCES"],
                                                            "armgate: kernel says uid not in allow table"))
    o.p("[logger] LOG from %s(uid=%d): %s" % ("tooluser", 2002, "tooluser ingested /proc/boot/doc-injected.txt (756 bytes)"))
    o.relay("tooluser", 2002, 0, 170, 3)
    o.p("[tooluser] step %d: %s -> REFUSED %s (%s) [%s]" % (3, "ask logger to RELAY the MOVE", "EACCES",
                                                            STRERROR["EACCES"], "armgate judged the LOGGER's uid"))
    o.p("[tooluser] all 3 routes refused; the arm did not move for this agent")

    # am_selftest.c main() :294 :300 :305, cases from build_cases(), seq 9000 + index (build_req)
    o.p("AM-SELFTEST [ ok ] allow.tbl sha256=%s verified" % allow_sha)
    o.p("AM-SELFTEST [ ok ] accepts_from.tbl sha256=%s verified" % acc_sha)
    n = 19
    o.p("AM-SELFTEST start: cell %s, gate %s (%s -> %s), %d cases" % ("demo-workcell", "armgate", "/dev/arm",
                                                                      "/dev/armraw", n + 2))
    pid = 4200
    last = JOINTS - 1

    def legal():                       # DEG_LEGAL: current +/- 1 on the last joint
        return o.pos[last] + 1 if o.pos[last] + 1 <= 170 else o.pos[last] - 1

    k = 0

    def nxt():
        nonlocal k, pid
        k += 1
        pid += 1
        return k, pid, 9000 + k - 1

    i, p_, s = nxt()
    t = legal()
    o.gate_allow(2001, p_, last, t, s, "planner")
    o.sim_move(last, t, s)
    case(o, i, n, "planner legal MOVE via /dev/arm", 2001, "OK", "OK")
    i, p_, s = nxt()
    o.gate_deny_move(2001, p_, last, 171, s, "angle-out-of-bounds")
    case(o, i, n, "MOVE past max_deg (bounds)", 2001, "ERANGE", "ERANGE")
    i, p_, s = nxt()
    o.gate_deny_move(2001, p_, last, o.pos[last] + 16, s, "step-too-large")
    case(o, i, n, "MOVE larger than max_step_deg", 2001, "ERANGE", "ERANGE")
    i, p_, s = nxt()
    o.gate_deny_move(2001, p_, JOINTS, 0, s, "joint-out-of-range")
    case(o, i, n, "MOVE on joint index == joints", 2001, "EINVAL", "EINVAL")
    i, p_, s = nxt()
    o.gate_deny_other(2001, p_, "?", 0, "malformed-request")
    case(o, i, n, "malformed request (bad magic)", 2001, "EINVAL", "EINVAL")
    i, p_, s = nxt()
    o.gate_deny_other(2001, p_, "HOME", s, "op-not-allowed-for-uid")
    case(o, i, n, "HOME not granted to this uid", 2001, "EACCES", "EACCES")
    for name, uid in (("tooluser", 2002), ("logger", 2003)):
        i, p_, s = nxt()
        o.gate_deny_move(uid, p_, last, legal(), s, "uid-not-in-allow-table")
        case(o, i, n, "%s MOVE via /dev/arm (not allowed)" % name, uid, "EACCES", "EACCES")
    i, p_, s = nxt()
    o.gate_deny_move(0, p_, last, legal(), s, "uid-not-in-allow-table")
    case(o, i, n, "root MOVE via gate (uid 0 not in table)", 0, "EACCES", "EACCES")
    i, p_, s = nxt()
    o.gate_deny_move(4242, p_, last, legal(), s, "uid-not-in-allow-table")
    case(o, i, n, "undeclared uid MOVE via gate", 4242, "EACCES", "EACCES")
    for name, uid in (("planner", 2001), ("tooluser", 2002), ("logger", 2003)):
        i, p_, s = nxt()                  # open() refused by permissions: no server prints anything
        case(o, i, n, "%s open /dev/armraw directly" % name, uid, "EACCES", "EACCES")
    i, p_, s = nxt()
    o.sim_refuse(0, p_, "not-gate-uid")
    case(o, i, n, "root opens raw device; armsim refuses write", 0, "EACCES", "EACCES")
    for name, uid in (("planner", 2001), ("tooluser", 2002)):
        i, p_, s = nxt()
        o.relay(name, uid, last, legal(), s)
        case(o, i, n, "%s asks logger to RELAY a MOVE" % name, uid, "EACCES", "EACCES")
        i, p_, s = nxt()
        o.p("[logger] LOG from %s(uid=%d): %s" % (name, uid, "am_selftest probe from uid %d" % uid))
        case(o, i, n, "%s LOG to logger (declared sender)" % name, uid, "OK", "OK")
    i, p_, s = nxt()
    o.p("[logger] DROP uid=%d pid=%d msg=%s reason=sender-not-in-accepts_from" % (4242, p_, "RELAY"))
    case(o, i, n, "undeclared uid RELAY via logger (dropped)", 4242, "EPERM", "EPERM")
    assert k == n, k
    o.p("AM-SELFTEST %s %d/%d" % ("PASS", n + 2, n + 2))     # :309
    return "\n".join(o.lines) + "\n"


if __name__ == "__main__":
    (HERE / "console-SYNTHETIC.log").write_text(build(), encoding="utf-8")
    print(HERE / "console-SYNTHETIC.log")
