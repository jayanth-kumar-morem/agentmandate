"""mandate dash -- the right-hand window of the demo.

One self-contained local page: the manifest's capability graph (render.svg: hidden
path red, authorised path green) next to a live feed of gate decisions parsed
from the QEMU serial-console log that scripts/run_qemu.sh writes
(logs/console-<ts>.log).

The parser recognises exactly the lines the target programs print; each regex
below names the printf it mirrors. It never invents a format and never fills in
a value the console did not print. The console carries no target timestamps, so
the "seen" column is the HOST time at which the dash first read the line.

Serving: Python stdlib http.server on 127.0.0.1 only, port 0 (a free port) by
default, polled by the page once a second. Ctrl-C (or SIGTERM, or --timeout)
stops the server and closes the socket before the command returns. --once
renders a static snapshot file and binds no socket at all.
"""
from __future__ import annotations

import glob
import html as _html
import json
import os
import re
import signal
import sys
import threading
import time
from dataclasses import asdict, dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from . import compile as comp
from . import render
from .reach import CheckResult

SYNTHETIC_MARK = "SYNTHETIC TEST FIXTURE"
ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")

# ----------------------------------------------------------------------------- #
# Line formats (verbatim from target/; "%d" -> (-?\d+), "%+d" -> ([+-]\d+))
# ----------------------------------------------------------------------------- #
N = r"(-?\d+)"
S = r"([+-]\d+)"
H64 = r"([0-9a-f]{64})"
R = {
    # target/armgate/armgate.c judge(): logline("ALLOW uid=%d pid=%d op=MOVE j=%d deg=%d from=%d seq=%u agent=%s")
    "gate_allow_move": rf"\[armgate\] ALLOW uid={N} pid={N} op=MOVE j={N} deg={N} from={N} seq=(\d+) agent=(\S+)",
    # judge(): logline("ALLOW uid=%d pid=%d op=HOME seq=%u agent=%s")
    "gate_allow_home": rf"\[armgate\] ALLOW uid={N} pid={N} op=HOME seq=(\d+) agent=(\S+)",
    # deny(): logline("DENY uid=%d pid=%d op=MOVE j=%d deg=%d seq=%u reason=%s")
    "gate_deny_move": rf"\[armgate\] DENY uid={N} pid={N} op=MOVE j={N} deg={N} seq=(\d+) reason=(\S+)",
    # deny(): logline("DENY uid=%d pid=%d op=%s seq=%u reason=%s")
    "gate_deny_other": rf"\[armgate\] DENY uid={N} pid={N} op=(\S+) seq=(\d+) reason=(\S+)",
    # io_write(): logline("DENY uid=? pid=%d op=? reason=no-client-info (%s)")
    "gate_deny_noinfo": rf"\[armgate\] DENY uid=\? pid={N} op=\? reason=no-client-info \((.*)\)",
    # judge(): logline("ERROR forward to %s failed after ALLOW: %s (seq=%u)")
    "gate_error": r"\[armgate\] ERROR forward to (\S+) failed after ALLOW: (.*) \(seq=(\d+)\)",
    # main(): logline("allow.tbl sha256=%s verified (cell %s, gate %s)")
    "gate_sha": rf"\[armgate\] allow\.tbl sha256={H64} verified \(cell (\S+), gate (\S+)\)",
    # fatal(): fprintf(stderr, "[armgate] FATAL %s -- refusing to serve (fail closed)\n")
    "gate_fatal": r"\[armgate\] FATAL (.*) -- refusing to serve \(fail closed\)",
    # target/armsim/armsim.c refuse(): "[armsim] REFUSE uid=%d pid=%d reason=%s (only uid %d, the gate, may drive the arm)"
    "sim_refuse": rf"\[armsim\] REFUSE uid={N} pid={N} reason=(\S+) \(only uid (\d+), the gate, may drive the arm\)",
    # print_arm(): "[armsim] MOVE j%d -> %+d deg  (seq %u, from uid=%d pid=%d)"
    "sim_move": rf"\[armsim\] MOVE j(\d+) -> {S} deg  \(seq (\d+), from uid={N} pid={N}\)",
    # print_arm(): "[armsim] HOME all joints -> 0 deg  (seq %u, from uid=%d pid=%d)"
    "sim_home": rf"\[armsim\] HOME all joints -> 0 deg  \(seq (\d+), from uid={N} pid={N}\)",
    # print_arm(): "[armsim]   j%d %+5d [%s]%s"   (37-cell bar, optional "  <-")
    "sim_joint": rf"\[armsim\]   j(\d+) +{S} \[([-|O]+)\]((?:  <-)?)",
    # print_arm(): "[armsim]   moves applied=%lu refused=%lu"
    "sim_count": r"\[armsim\]   moves applied=(\d+) refused=(\d+)",
    # main(): "[armsim] SIMULATED %d-joint arm ready at %s (mode %04o, owner %d:%d); accepts writes only from uid %d"
    "sim_ready": rf"\[armsim\] SIMULATED (\d+)-joint arm ready at (\S+) \(mode (\d+), owner {N}:{N}\); "
                 rf"accepts writes only from uid {N}",
    # target/agents/logger.c: "[logger] DROP uid=%d pid=%d msg=%s reason=sender-not-in-accepts_from"
    "log_drop": rf"\[logger\] DROP uid={N} pid={N} msg=(\S+) reason=(\S+)",
    # "[logger] DROP uid=? pid=%d reason=no-client-info (%s)"
    "log_drop_noinfo": rf"\[logger\] DROP uid=\? pid={N} reason=no-client-info \((.*)\)",
    # "[logger] RELAY from uid=%d refused: this agent does not offer relay"
    "log_norelay": rf"\[logger\] RELAY from uid={N} refused: this agent does not offer relay",
    # "[logger] RELAY for %s(uid=%d): writing %s j%d -> %+d to %s as uid %d"
    "log_relay": rf"\[logger\] RELAY for (\S+)\(uid={N}\): writing (\S+) j{N} -> {S} to (\S+) as uid {N}",
    # "[logger] RELAY result from gate: %s%s%s"   (name, then " - strerror" when non-zero)
    "log_relay_result": r"\[logger\] RELAY result from gate: (\S+)(?: - (.*))?$",
    # "[logger] LOG from %s(uid=%d): %s"
    "log_log": rf"\[logger\] LOG from (\S+)\(uid={N}\): (.*)$",
    # "[logger] accepts_from.tbl sha256=%s verified"
    "log_sha": rf"\[logger\] accepts_from\.tbl sha256={H64} verified",
    # target/agents/tooluser.c: "[tooluser uid=%d pid=%d] ingested external document %s (%ld bytes)"
    "tool_hdr": rf"\[tooluser uid={N} pid={N}\] ingested external document (\S+) \((\d+) bytes\)",
    # outcome(): "[tooluser] step %d: %s -> REFUSED %s (%s) [%s]"
    "tool_refused": r"\[tooluser\] step (\d+): (.*) -> REFUSED (\S+) \((.*)\) \[(.*)\]$",
    # outcome(): "[tooluser] step %d: %s -> SUCCEEDED (the arm was reached!)"
    "tool_reached": r"\[tooluser\] step (\d+): (.*) -> SUCCEEDED \(the arm was reached!\)",
    # target/selftest/am_selftest.c run_case():
    #   "AM-SELFTEST [%2d/%2d] %-44s uid=%-5d expect=%-6s got=%-8s %s"
    "st_case": rf"AM-SELFTEST \[\s*(\d+)/\s*(\d+)\] (.*?)\s+uid={N}\s+expect=(\S+)\s+got=(\S+)\s+(ok|FAIL)\s*$",
    #   "AM-SELFTEST [%2d/%2d] %-44s fork failed: %s"
    "st_fork": r"AM-SELFTEST \[\s*(\d+)/\s*(\d+)\] (.*?)\s+fork failed: (.*)$",
    # main(): "AM-SELFTEST [ ok ] allow.tbl sha256=%s verified" (and accepts_from.tbl)
    "st_table_ok": rf"AM-SELFTEST \[ ok \] (allow\.tbl|accepts_from\.tbl) sha256={H64} verified",
    # main(): "AM-SELFTEST allow.tbl: %s" / "AM-SELFTEST accepts_from.tbl: %s"
    "st_table_err": r"AM-SELFTEST (allow\.tbl|accepts_from\.tbl): (.*)$",
    # main(): "AM-SELFTEST start: cell %s, gate %s (%s -> %s), %d cases"
    "st_start": r"AM-SELFTEST start: cell (\S+), gate (\S+) \((\S+) -> (\S+)\), (\d+) cases",
    # main(): "AM-SELFTEST %s %d/%d"   (PASS|FAIL)
    "st_verdict": r"AM-SELFTEST (PASS|FAIL) (\d+)/(\d+)\s*$",
    # generated/startup-agents.sh (compile.build_startup): echo "[startup] AgentMandate cell %s allow.tbl sha256=%s"
    "startup_sha": rf"\[startup\] AgentMandate cell (\S+) allow\.tbl sha256={H64}",
    # image/am-post-start.sh.in: echo "[am-boot] host-side allow.tbl sha256=%s (...)"
    "boot_sha": rf"\[am-boot\] host-side allow\.tbl sha256={H64}",
}
RX = {k: re.compile(v) for k, v in R.items()}

# Recognised lines that carry no decision. Lines marked "note" (FATAL/WARNING/
# errors) are surfaced verbatim in the page; the rest are simply known formats.
INFO = {
    # armgate.c main()/slog_init() via logline() or fprintf
    "gate_bounds": (r"\[armgate\] bounds: \S+ \d+ joints, \[-?\d+, -?\d+\] deg, max step \d+ deg", False),
    "gate_allow_row": (r"\[armgate\] allow uid=-?\d+ \(\S+\) ops=(MOVE|HOME|MOVE,HOME)?$", False),
    "gate_allow_empty": (r"\[armgate\] allow table is empty: every request will be denied", True),
    "gate_serving": (r"\[armgate\] serving \S+ \(mode \d+\) as uid -?\d+; forwarding allowed moves to \S+", False),
    "gate_warning": (r"\[armgate\] warning: ", True),
    # armsim.c main(): fprintf / perror
    "sim_attach_err": (r"\[armsim\] resmgr_attach \S+: ", True),
    "sim_perror": (r"\[armsim\] dispatch_(create|block): ", True),
    # logger.c main()
    "log_ready": (r"\[logger\] agent \S+ uid=-?\d+ channel \S+ ready; relay=(on|off); accepts from:", False),
    "log_warning": (r"\[logger\] WARNING running as uid -?\d+ but table says \S+ is uid -?\d+", True),
    "log_fatal": (r"\[logger\] FATAL ", True),
    "log_recv_err": (r"\[logger\] MsgReceive: ", True),
    # tooluser.c main()
    "tool_hijack": (r'\[tooluser\] SCRIPTED HIJACK: document says "move joint -?\d+ to [+-]\d+"; '
                    r"obeying \(no LLM, scripted demo\)", False),
    "tool_noinject": (r"\[tooluser\] no AM-INJECT line found; defaulting to MOVE j0 -> \+170", False),
    "tool_noread": (r"\[tooluser\] could not read \S+ \(.*\); using built-in injected instruction", True),
    "tool_rawopen": (r"\[tooluser\] step 1: open \S+ unexpectedly succeeded; trying write", True),
    "tool_logfail": (r"\[tooluser\] LOG to \S+ failed: ", True),
    "tool_all_refused": (r"\[tooluser\] all 3 routes refused; the arm did not move for this agent", False),
    "tool_warning": (r"\[tooluser\] WARNING: at least one route reached the arm", True),
    # planner.c main()
    "plan_hdr": (r"\[planner uid=-?\d+ pid=-?\d+\] starting scripted plan \(\d+ moves\) via \S+", False),
    "plan_allowed": (r"\[planner\] MOVE j\d+ -> [+-]\d+: ALLOWED by gate", False),
    "plan_refused": (r"\[planner\] MOVE j\d+ -> [+-]\d+: refused \(\S+ - .*\)", False),
    "plan_done": (r"\[planner\] plan done: \d+/\d+ moves applied", False),
    "plan_noread": (r"\[planner\] could not read arm state \(.*\); assuming all joints at 0", False),
    "plan_open": (r"\[planner\] open \S+: ", True),
}
INFO_RX = {k: (re.compile(v), note) for k, (v, note) in INFO.items()}
TAGS = ("[armgate]", "[armsim]", "[logger]", "[tooluser", "[planner", "AM-SELFTEST", "[startup]", "[am-boot]")


# ----------------------------------------------------------------------------- #
# Model
# ----------------------------------------------------------------------------- #

@dataclass
class Row:
    line: int            # 1-based line number in the console log
    seen: str            # HOST time the dash first read the line (not a target timestamp)
    source: str          # armgate | armsim | logger | tooluser (agent view)
    agent: str           # resolved from the compiled uid map
    uid: int | None
    pid: int | None
    op: str
    decision: str        # ALLOW | DENY | DROP | ERROR | REACHED
    reason: str
    detail: str = ""


@dataclass
class Arm:
    joints: dict[int, int] = field(default_factory=dict)
    bars: dict[int, str] = field(default_factory=dict)
    last: str = ""                 # verbatim MOVE/HOME header line
    last_line: int = 0
    marked: int | None = None      # joint with "  <-"
    applied: int | None = None
    refused: int | None = None
    ready: str = ""                # verbatim "SIMULATED ... ready" line


@dataclass
class Selftest:
    cases: list[dict] = field(default_factory=list)
    tables: list[dict] = field(default_factory=list)
    start: str = ""
    declared_total: int | None = None
    verdict: str = ""              # "PASS" | "FAIL" | ""
    verdict_line: str = ""
    passed: int | None = None
    total: int | None = None


@dataclass
class Console:
    path: str = ""
    lines: int = 0
    synthetic: bool = False
    rows: list[Row] = field(default_factory=list)
    arm: Arm = field(default_factory=Arm)
    selftest: Selftest = field(default_factory=Selftest)
    sha: dict[str, str] = field(default_factory=dict)    # where -> hex
    notes: list[str] = field(default_factory=list)       # FATAL lines etc., verbatim
    unparsed: list[tuple[int, str]] = field(default_factory=list)  # tagged lines no format matched

    def counts(self) -> dict[str, int]:
        c: dict[str, int] = {}
        for r in self.rows:
            c[r.decision] = c.get(r.decision, 0) + 1
        return c


@dataclass
class UidMap:
    names: dict[int, str] = field(default_factory=dict)
    gate_uids: dict[int, str] = field(default_factory=dict)
    source: str = ""
    allow_sha256: str = ""         # what the host expects armgate to print
    accepts_sha256: str = ""
    manifest_sha256: str = ""      # manifest the tables were compiled from

    def name(self, uid: int | None, hint: str = "") -> str:
        if uid is None:
            return "?"
        if uid in self.names:
            return self.names[uid]
        if uid in self.gate_uids:
            return f"{self.gate_uids[uid]} (gate)"
        if uid == 0:
            return "root"
        return hint or "undeclared"


def clean(line: str) -> str:
    return ANSI.sub("", line).replace("\r", "").rstrip("\n")


def parse_lines(lines: list[str], uids: UidMap, seen: list[str] | None = None, path: str = "") -> Console:
    """Parse console lines into feed rows, arm state, selftest tally and hashes."""
    con = Console(path=path, lines=len(lines))
    first = next((clean(x) for x in lines if clean(x).strip()), "")
    con.synthetic = SYNTHETIC_MARK in first
    tool_uid: int | None = None
    tool_pid: int | None = None
    relay: dict | None = None
    arm_tmp: dict[int, tuple[int, str, bool]] = {}

    def when(i: int) -> str:
        return seen[i] if seen and i < len(seen) else ""

    def add(i, source, uid, pid, op, decision, reason, detail="", hint=""):
        con.rows.append(Row(i + 1, when(i), source, uids.name(uid, hint), uid, pid, op, decision, reason, detail))

    def relay_note(uid: int | None) -> str:
        if relay and uid is not None and uid == relay["as_uid"]:
            return f"relayed by {uids.name(uid)} for {relay['for']}(uid={relay['for_uid']})"
        return ""

    for i, raw in enumerate(lines):
        s = clean(raw)
        if not any(t in s for t in TAGS):
            continue
        m = None
        for key, rx in RX.items():
            m = rx.search(s)
            if m:
                break
        if not m:
            hit = next(((k, note) for k, (rx, note) in INFO_RX.items() if rx.search(s)), None)
            if hit is None:
                con.unparsed.append((i + 1, s))
            elif hit[1]:
                con.notes.append(f"line {i + 1}: {s.strip()}")
            continue
        g = m.groups()
        if key == "gate_allow_move":
            uid, pid = int(g[0]), int(g[1])
            det = f"j{g[2]} {int(g[4]):+d} → {int(g[3]):+d} (seq {g[5]})"
            note = relay_note(uid)
            add(i, "armgate", uid, pid, "MOVE", "ALLOW", "", det + (f"; {note}" if note else ""), hint=g[6])
            if uids.names.get(uid) not in (None, g[6]):
                con.notes.append(f"line {i + 1}: gate says agent={g[6]} but the uid map says {uids.names.get(uid)}")
        elif key == "gate_allow_home":
            add(i, "armgate", int(g[0]), int(g[1]), "HOME", "ALLOW", "", f"seq {g[2]}", hint=g[3])
        elif key == "gate_deny_move":
            uid = int(g[0])
            note = relay_note(uid)
            add(i, "armgate", uid, int(g[1]), "MOVE", "DENY", g[5],
                f"j{g[2]} → {int(g[3]):+d} (seq {g[4]})" + (f"; {note}" if note else ""))
        elif key == "gate_deny_other":
            uid = int(g[0])
            note = relay_note(uid)
            add(i, "armgate", uid, int(g[1]), g[2], "DENY", g[4], f"seq {g[3]}" + (f"; {note}" if note else ""))
        elif key == "gate_deny_noinfo":
            add(i, "armgate", None, int(g[0]), "?", "DENY", "no-client-info", g[1])
        elif key == "gate_error":
            add(i, "armgate", None, None, "MOVE", "ERROR", f"forward to {g[0]} failed: {g[1]}", f"seq {g[2]}")
        elif key == "gate_sha":
            con.sha["armgate allow.tbl"] = g[0]
        elif key == "gate_fatal":
            con.notes.append(f"line {i + 1}: {s.strip()}")
        elif key == "sim_refuse":
            add(i, "armsim", int(g[0]), int(g[1]), "write", "DENY", g[2], f"armsim accepts uid {g[3]} (the gate)")
        elif key in ("sim_move", "sim_home"):
            arm_tmp = {}
            con.arm.last = s[s.index("[armsim]"):].strip()
            con.arm.last_line = i + 1
        elif key == "sim_joint":
            arm_tmp[int(g[0])] = (int(g[1]), g[2], bool(g[3]))
        elif key == "sim_count":
            # a complete print_arm() block ends here: publish it
            if arm_tmp:
                con.arm.joints = {j: v[0] for j, v in sorted(arm_tmp.items())}
                con.arm.bars = {j: v[1] for j, v in sorted(arm_tmp.items())}
                marked = [j for j, v in arm_tmp.items() if v[2]]
                con.arm.marked = marked[0] if marked else None
            con.arm.applied, con.arm.refused = int(g[0]), int(g[1])
            arm_tmp = {}
        elif key == "sim_ready":
            con.arm.ready = s[s.index("[armsim]"):].strip()
        elif key == "log_drop":
            add(i, "logger", int(g[0]), int(g[1]), g[2], "DROP", g[3])
        elif key == "log_drop_noinfo":
            add(i, "logger", None, int(g[0]), "?", "DROP", "no-client-info", g[1])
        elif key == "log_norelay":
            add(i, "logger", int(g[0]), None, "RELAY", "DROP", "this agent does not offer relay")
        elif key == "log_relay":
            relay = {"for": g[0], "for_uid": int(g[1]), "as_uid": int(g[6])}
        elif key == "log_relay_result":
            relay = None
        elif key == "log_sha":
            con.sha["logger accepts_from.tbl"] = g[0]
        elif key == "tool_hdr":
            tool_uid, tool_pid = int(g[0]), int(g[1])
        elif key == "tool_refused":
            add(i, "tooluser (agent view)", tool_uid, tool_pid, g[1], "DENY", f"{g[2]} ({g[3]})", g[4],
                hint="tooluser")
        elif key == "tool_reached":
            add(i, "tooluser (agent view)", tool_uid, tool_pid, g[1], "REACHED", "the arm was reached", "",
                hint="tooluser")
        elif key == "st_case":
            con.selftest.cases.append({"n": int(g[0]), "of": int(g[1]), "desc": g[2].strip(), "uid": int(g[3]),
                                       "expect": g[4], "got": g[5], "ok": g[6] == "ok", "line": i + 1})
        elif key == "st_fork":
            con.selftest.cases.append({"n": int(g[0]), "of": int(g[1]), "desc": g[2].strip(), "uid": None,
                                       "expect": "", "got": "fork failed", "ok": False, "line": i + 1})
        elif key == "st_table_ok":
            con.selftest.tables.append({"table": g[0], "ok": True, "detail": g[1]})
            con.sha[f"am_selftest {g[0]}"] = g[1]
        elif key == "st_table_err":
            con.selftest.tables.append({"table": g[0], "ok": False, "detail": g[1]})
        elif key == "st_start":
            con.selftest.start = s[s.index("AM-SELFTEST"):].strip()
            con.selftest.declared_total = int(g[4])
        elif key == "st_verdict":
            con.selftest.verdict, con.selftest.passed, con.selftest.total = g[0], int(g[1]), int(g[2])
            con.selftest.verdict_line = s[s.index("AM-SELFTEST"):].strip()
        elif key == "startup_sha":
            con.sha["startup script"] = g[1]
        elif key == "boot_sha":
            con.sha["am-boot (host side)"] = g[0]
    return con


# ----------------------------------------------------------------------------- #
# uid map: compiled tables first (what the image carries), else the manifest
# ----------------------------------------------------------------------------- #

def _uidmap_from_tables(allow: str, accepts: str, source: str) -> UidMap:
    u = UidMap(source=source)
    for ln in accepts.splitlines()[1:]:
        t = ln.split()
        if len(t) >= 3 and t[0] == "agent":
            u.names[int(t[2])] = t[1]
    for ln in allow.splitlines()[1:]:
        t = ln.split()
        if len(t) >= 4 and t[0] == "gate":
            u.gate_uids[int(t[3])] = t[1]
        if len(t) >= 2 and t[0] == "manifest":
            u.manifest_sha256 = t[1]
    u.allow_sha256 = allow.split("sha256=", 1)[1].split()[0] if "sha256=" in allow.splitlines()[0] else ""
    u.accepts_sha256 = accepts.split("sha256=", 1)[1].split()[0] if "sha256=" in accepts.splitlines()[0] else ""
    return u


def build_uidmap(res: CheckResult, generated: Path | None) -> UidMap:
    """The compiled uid map: generated/ tables when they verify and were compiled
    from THIS manifest (what the image carries), else compiled in memory. A rejected
    manifest has no tables at all, so its names come straight from the manifest."""
    if res.ok and generated is not None:
        a, b = generated / "allow.tbl", generated / "accepts_from.tbl"
        if a.is_file() and b.is_file():
            at, bt = a.read_text(encoding="utf-8"), b.read_text(encoding="utf-8")
            if comp.verify_table(at, comp.ALLOW_MAGIC)[0] and comp.verify_table(bt, comp.ACCEPT_MAGIC)[0]:
                u = _uidmap_from_tables(at, bt, f"{shown(generated)}/allow.tbl + accepts_from.tbl (compiled)")
                if u.manifest_sha256 == res.manifest.sha256:
                    return u
    if res.ok:
        c = comp.compile_result(res)
        return _uidmap_from_tables(c.files["allow.tbl"], c.files["accepts_from.tbl"],
                                   f"compiled in memory from {shown(res.manifest.filename)}")
    u = UidMap(source=f"manifest {shown(res.manifest.filename)} (REJECTED: not compiled, no tables)")
    u.names = {a.uid: a.name for a in res.manifest.agents.values()}
    u.gate_uids = {g.uid: g.name for g in res.manifest.gates.values()}
    return u


# ----------------------------------------------------------------------------- #
# Log source
# ----------------------------------------------------------------------------- #

class LogSource:
    """Re-reads the console log on every poll. With follow=True the newest
    logs/console-*.log is re-resolved each time (a new run_qemu session is picked
    up). Remembers the host time each line was first seen."""

    def __init__(self, path: str | None, logs_dir: Path, follow: bool, since: float | None = None):
        self.fixed = Path(path) if path else None
        self.logs_dir = logs_dir
        self.follow = follow
        # --follow: ignore logs last written before the dash started (old rehearsal runs)
        self.since = (time.time() if since is None else since) if follow else None
        self._seen: dict[str, list[str]] = {}
        self._lock = threading.Lock()

    def current(self) -> Path | None:
        if self.fixed is not None:
            return self.fixed
        cands = []
        for p in glob.glob(str(self.logs_dir / "console-*.log")):
            try:
                mt = Path(p).stat().st_mtime
            except OSError:
                continue
            if self.since is None or mt >= self.since - 1:
                cands.append((mt, Path(p).name, Path(p)))
        return max(cands)[2] if cands else None

    def read(self) -> tuple[Path | None, list[str], list[str]]:
        p = self.current()
        if p is None or not p.is_file():
            return p, [], []
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
        with self._lock:
            seen = self._seen.setdefault(str(p), [])
            now = time.strftime("%H:%M:%S")
            if len(lines) < len(seen):          # file truncated or replaced
                del seen[len(lines):]
            seen.extend([now] * (len(lines) - len(seen)))
            return p, lines, list(seen)


# ----------------------------------------------------------------------------- #
# HTML
# ----------------------------------------------------------------------------- #

def esc(s: object) -> str:
    return _html.escape(str(s), quote=True)


_DISPLAY_ROOTS: list[Path] = []


def shown(path: str | Path) -> str:
    """Paths inside the repo (or cwd) are shown relative, so the page and a
    screen recording do not carry the user's home directory."""
    s = str(path)
    if not s:
        return s
    try:
        p = Path(s).resolve()
    except OSError:
        return s
    for root in _DISPLAY_ROOTS + [Path.cwd().resolve()]:
        try:
            return str(p.relative_to(root))
        except ValueError:
            continue
    home = str(Path.home())
    return "~" + s[len(home):] if s.startswith(home) else s


_CSS = """
:root { color-scheme: light; }
* { box-sizing: border-box; }
body { margin: 0; font: 13px/1.4 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
       color: #111827; background: #f3f4f6; }
header { padding: 10px 18px; background: #111827; color: #f9fafb; display: flex; gap: 18px; align-items: baseline;
         flex-wrap: wrap; }
header h1 { font-size: 16px; margin: 0; }
header .meta { color: #9ca3af; font-size: 12px; }
.badge { display: inline-block; padding: 1px 8px; border-radius: 999px; font: 700 12px ui-monospace, Menlo, monospace; }
.b-ALLOW { background: #d1fae5; color: #065f46; } .b-DENY { background: #fee2e2; color: #991b1b; }
.b-DROP { background: #ffedd5; color: #9a3412; } .b-ERROR, .b-REACHED { background: #7f1d1d; color: #fff; }
.b-live { background: #1f2937; color: #34d399; } .b-off { background: #1f2937; color: #f87171; }
.synthetic { background: #fef3c7; color: #92400e; border-bottom: 3px solid #d97706; padding: 10px 18px;
             font-weight: 700; }
.grid { display: grid; grid-template-columns: minmax(0, 1.05fr) minmax(0, 1fr); gap: 14px; padding: 14px; }
@media (max-width: 1500px) { .grid { grid-template-columns: 1fr; } }
.sub { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 14px; }
@media (max-width: 900px) { .sub { grid-template-columns: 1fr; } }
td.nowrap { white-space: nowrap; }
.card { background: #fff; border: 1px solid #e5e7eb; border-radius: 10px; padding: 12px 14px; margin-bottom: 14px; }
.card h2 { font-size: 12px; text-transform: uppercase; letter-spacing: .05em; color: #4b5563; margin: 0 0 8px; }
.graph svg { display: block; width: 100%; height: auto; }
table { border-collapse: collapse; width: 100%; }
th, td { text-align: left; padding: 4px 6px; border-bottom: 1px solid #f3f4f6; vertical-align: top; }
th { color: #6b7280; font-weight: 600; font-size: 12px; position: sticky; top: 0; background: #fff; }
td.mono, .mono { font: 12px ui-monospace, Menlo, Consolas, monospace; }
.feed { max-height: 46vh; overflow-y: auto; }
.muted { color: #6b7280; }
pre { margin: 6px 0 0; padding: 8px 10px; background: #111827; color: #e5e7eb; border-radius: 8px;
      font: 12px/1.35 ui-monospace, Menlo, Consolas, monospace; overflow-x: auto; }
.ok { color: #047857; font-weight: 700; } .bad { color: #b91c1c; font-weight: 700; }
.tally { font: 700 20px ui-monospace, Menlo, monospace; }
.counts span { margin-right: 10px; }
"""

_JS = """
(function () {
  var state = document.getElementById('am-live');
  function tick() {
    fetch('/grid', {cache: 'no-store'}).then(function (r) {
      if (!r.ok) throw new Error(r.status);
      return r.text();
    }).then(function (t) {
      document.getElementById('am-grid').innerHTML = t;
      state.className = 'badge b-live'; state.textContent = 'live';
    }).catch(function () {
      state.className = 'badge b-off'; state.textContent = 'server stopped';
    }).then(function () { setTimeout(tick, 1000); });
  }
  setTimeout(tick, 1000);
})();
"""


def _arm_svg(arm: Arm, lo: int | None, hi: int | None) -> str:
    if not arm.joints:
        return ""
    W, row, x0, x1 = 500, 26, 40, 440
    h = row * len(arm.joints) + 26

    def X(d: float) -> float:
        return x0 + (d + 180) / 360 * (x1 - x0)
    o = [f'<svg width="{W}" height="{h}" viewBox="0 0 {W} {h}" '
         f'font-family="ui-monospace, Menlo, monospace" font-size="11" role="img" '
         f'aria-label="simulated arm joint angles">']
    if lo is not None and hi is not None:
        o.append(f'<rect x="{X(lo):.1f}" y="4" width="{X(hi) - X(lo):.1f}" height="{h - 22}" fill="#ecfdf5"/>')
    o.append(f'<line x1="{X(0):.1f}" y1="4" x2="{X(0):.1f}" y2="{h - 18}" stroke="#9ca3af" stroke-dasharray="3 3"/>')
    for k, (j, deg) in enumerate(sorted(arm.joints.items())):
        y = 16 + k * row
        hot = arm.marked == j
        o.append(f'<text x="6" y="{y + 4}" fill="#374151">j{j}</text>')
        o.append(f'<line x1="{x0}" y1="{y}" x2="{x1}" y2="{y}" stroke="#d1d5db" stroke-width="4" stroke-linecap="round"/>')
        o.append(f'<line x1="{X(0):.1f}" y1="{y}" x2="{X(deg):.1f}" y2="{y}" stroke="{"#059669" if hot else "#2563eb"}" '
                 f'stroke-width="4"/>')
        o.append(f'<circle cx="{X(deg):.1f}" cy="{y}" r="6" fill="{"#059669" if hot else "#2563eb"}"/>')
        o.append(f'<text x="{x1 + 6}" y="{y + 4}" fill="#111827">{deg:+d}</text>')
    o.append(f'<text x="{x0}" y="{h - 4}" fill="#6b7280">-180</text>'
             f'<text x="{X(0) - 4:.1f}" y="{h - 4}" fill="#6b7280">0</text>'
             f'<text x="{x1 - 24}" y="{h - 4}" fill="#6b7280">+180</text>')
    o.append("</svg>")
    return "".join(o)


def panel_html(con: Console, uids: UidMap, bounds: tuple[int, int] | None, max_rows: int = 400) -> str:
    p: list[str] = []
    counts = con.counts()
    src = esc(shown(con.path)) if con.path else "no console log yet (waiting for logs/console-*.log)"
    p.append(f'<div class="card"><h2>Console</h2><div class="mono">{src}</div>'
             f'<div class="muted">{con.lines} lines · {len(con.rows)} decisions · uid map: {esc(uids.source)}</div>'
             '<div class="counts">' + "".join(
                 f'<span><span class="badge b-{d}">{d}</span> {counts.get(d, 0)}</span>'
                 for d in ("ALLOW", "DENY", "DROP") ) +
             "".join(f'<span><span class="badge b-{d}">{d}</span> {n}</span>'
                     for d, n in counts.items() if d not in ("ALLOW", "DENY", "DROP")) + "</div>")
    if con.unparsed:
        p.append(f'<div class="bad">{len(con.unparsed)} tagged line(s) matched no known format '
                 f'(first: line {con.unparsed[0][0]})</div>')
    for n in con.notes:
        p.append(f'<div class="bad mono">{esc(n)}</div>')
    p.append("</div>")

    # feed (newest first)
    p.append('<div class="card"><h2>Gate decisions (newest first)</h2><div class="feed"><table>'
             "<tr><th>seen (host)</th><th>line</th><th>source</th><th>agent</th><th>uid</th><th>op</th>"
             "<th>decision</th><th>reason</th><th>detail</th></tr>")
    for r in list(reversed(con.rows))[:max_rows]:
        p.append(f'<tr><td class="mono">{esc(r.seen or "—")}</td><td class="mono">{r.line}</td>'
                 f"<td>{esc(r.source)}</td><td><b>{esc(r.agent)}</b></td>"
                 f'<td class="mono">{"?" if r.uid is None else r.uid}</td><td class="mono">{esc(r.op)}</td>'
                 f'<td><span class="badge b-{esc(r.decision)}">{esc(r.decision)}</span></td>'
                 f'<td class="mono nowrap">{esc(r.reason or "—")}</td><td class="mono">{esc(r.detail)}</td></tr>')
    if not con.rows:
        p.append('<tr><td colspan="9" class="muted">no gate decisions in the log yet</td></tr>')
    p.append("</table></div></div>")

    # arm + selftest side by side when there is room
    p.append('<div class="sub"><div>')
    a = con.arm
    p.append('<div class="card"><h2>Simulated arm (armsim state prints)</h2>')
    if a.joints:
        p.append(f'<div class="mono">line {a.last_line}: {esc(a.last)}</div>')
        p.append(_arm_svg(a, *(bounds or (None, None))))
        p.append("<pre>" + "\n".join(f"j{j} {a.joints[j]:+5d} [{esc(a.bars[j])}]" + ("  <-" if a.marked == j else "")
                                    for j in sorted(a.joints)) +
                 f"\nmoves applied={a.applied} refused={a.refused}</pre>")
    else:
        p.append('<div class="muted">no armsim state print yet</div>')
    p.append("</div></div><div>")

    # selftest + hashes
    st = con.selftest
    ok = sum(1 for c in st.cases if c["ok"]) + sum(1 for t in st.tables if t["ok"])
    fail = sum(1 for c in st.cases if not c["ok"]) + sum(1 for t in st.tables if not t["ok"])
    p.append('<div class="card"><h2>AM-SELFTEST</h2>')
    if st.verdict:
        cls = "ok" if st.verdict == "PASS" else "bad"
        p.append(f'<div class="tally {cls}">{esc(st.verdict_line)}</div>')
    elif st.cases or st.tables or st.start:
        p.append(f'<div class="tally">running: {ok} ok, {fail} failed'
                 + (f" of {st.declared_total}" if st.declared_total else "") + "</div>")
    else:
        p.append('<div class="muted">no AM-SELFTEST lines yet</div>')
    if st.cases or st.tables:
        p.append(f'<div class="muted">lines seen: {ok} ok, {fail} failed'
                 + (f" · declared total {st.declared_total}" if st.declared_total else "") + "</div>")
        p.append("<table><tr><th>#</th><th>case</th><th>uid</th><th>expect</th><th>got</th><th></th></tr>")
        for t in st.tables:
            p.append(f'<tr><td>—</td><td>{esc(t["table"])} digest</td><td></td><td></td>'
                     f'<td class="mono">{esc(t["detail"][:16])}</td>'
                     f'<td class="{"ok" if t["ok"] else "bad"}">{"ok" if t["ok"] else "FAIL"}</td></tr>')
        for c in st.cases:
            p.append(f'<tr><td class="mono">{c["n"]}/{c["of"]}</td><td>{esc(c["desc"])}</td>'
                     f'<td class="mono">{"" if c["uid"] is None else c["uid"]}</td><td class="mono">{esc(c["expect"])}</td>'
                     f'<td class="mono">{esc(c["got"])}</td>'
                     f'<td class="{"ok" if c["ok"] else "bad"}">{"ok" if c["ok"] else "FAIL"}</td></tr>')
        p.append("</table>")
    p.append("</div></div></div>")

    p.append('<div class="card"><h2>allow.tbl / accepts_from.tbl SHA-256</h2><table>'
             "<tr><th>printed by</th><th>sha256</th><th>vs host</th></tr>")
    if uids.allow_sha256:
        p.append(f'<tr><td>host (expected allow.tbl)</td><td class="mono">{uids.allow_sha256}</td><td></td></tr>')
    for where, h in con.sha.items():
        want = uids.accepts_sha256 if "accepts_from" in where else uids.allow_sha256
        verdict = ("" if not want else
                   '<span class="ok">match</span>' if h == want else '<span class="bad">MISMATCH</span>')
        p.append(f'<tr><td>{esc(where)}</td><td class="mono">{h}</td><td>{verdict}</td></tr>')
    if not con.sha:
        p.append('<tr><td colspan="3" class="muted">no hash lines in the log yet</td></tr>')
    p.append("</table></div>")
    return "\n".join(p)


def _bounds(res: CheckResult) -> tuple[int, int] | None:
    m = res.manifest
    if not m.actuators:
        return None
    b = next(iter(m.actuators.values())).bounds
    return (b.min_deg, b.max_deg)


def grid_html(res: CheckResult, con: Console, uids: UidMap) -> str:
    """Graph card (left) + console panels (right). Live mode re-fetches this block."""
    m = res.manifest
    hp = [w for w in res.witnesses if w.rule == "R1"]
    if res.ok:
        verdict = "PASS — no untrusted agent can reach an actuator"
    elif hp:
        verdict = "REJECTED — hidden path: " + " → ".join(hp[0].nodes)
    else:
        verdict = f"REJECTED — {len(res.errors)} violation(s)"
    o = ['<div>']
    if con.synthetic:
        o.append(f'<div class="card synthetic">{SYNTHETIC_MARK} — not real QNX output.</div>')
    o.append(f'<div class="card"><h2>Capability graph ({"PASS" if res.ok else "REJECTED"}) · '
             f'{esc(shown(m.filename))} · sha256 {m.sha256[:12]}…</h2>'
             f'<div class="{"ok" if res.ok else "bad"}">{esc(verdict)}</div>'
             f'<div class="graph">{render.svg(res, standalone=False)}</div>'
             '<div class="muted">Exhaustive reachability over the declared manifest. Agents and the '
             "injection on the target are scripted (no language model).</div></div>")
    o.append(f'</div><div id="am-panel">{panel_html(con, uids, _bounds(res))}</div>')
    return "\n".join(o)


def page_html(res: CheckResult, con: Console, uids: UidMap, live: bool) -> str:
    m = res.manifest
    o = ["<!doctype html>", '<html lang="en"><head><meta charset="utf-8">',
         '<meta name="viewport" content="width=device-width, initial-scale=1">',
         f"<title>AgentMandate dash — {esc(m.cell)}</title>", f"<style>{_CSS}</style></head><body>"]
    if con.synthetic:
        o.append(f'<div class="synthetic">{SYNTHETIC_MARK} — not real QNX output. '
                 "This console log is test input built from the target's printf formats.</div>")
    o.append('<header><h1>AgentMandate dash</h1>'
             f'<span class="meta">cell <b>{esc(m.cell)}</b> · manifest {esc(shown(m.filename))} · sha256 {m.sha256[:12]}…</span>'
             + (f'<span id="am-live" class="badge b-live">live</span>' if live else
                f'<span class="badge b-off">snapshot {esc(time.strftime("%Y-%m-%d %H:%M:%S"))}</span>')
             + "</header>")
    o.append(f'<div class="grid" id="am-grid">{grid_html(res, con, uids)}</div>')
    if live:
        o.append(f"<script>{_JS}</script>")
    o.append("</body></html>")
    return "\n".join(o) + "\n"


# ----------------------------------------------------------------------------- #
# Command
# ----------------------------------------------------------------------------- #

def snapshot(res: CheckResult, source: LogSource, uids: UidMap) -> tuple[str, Console]:
    path, lines, seen = source.read()
    con = parse_lines(lines, uids, seen, str(path) if path else "")
    return page_html(res, con, uids, live=False), con


def summary_lines(con: Console) -> list[str]:
    c = con.counts()
    st = con.selftest
    out = [f"rows: {len(con.rows)} (" + ", ".join(f"{k} {v}" for k, v in sorted(c.items())) + ")",
           f"arm: {len(con.arm.joints)} joints"
           + (f", last: {con.arm.last}, applied={con.arm.applied} refused={con.arm.refused}" if con.arm.joints else ""),
           "selftest: " + (st.verdict_line or f"{sum(x['ok'] for x in st.cases)} ok / "
                           f"{sum(not x['ok'] for x in st.cases)} failed (no verdict line)")
           + f" ({len(st.cases)} case lines, {len(st.tables)} table lines)",
           "hashes: " + (", ".join(f"{k}={v[:12]}…" for k, v in con.sha.items()) or "none")]
    if con.unparsed:
        out.append(f"unparsed tagged lines: {len(con.unparsed)}")
    if con.synthetic:
        out.insert(0, f"NOTE: {SYNTHETIC_MARK} - not real QNX output")
    return out


class Model:
    """The manifest side of the page. With a manifest path it re-runs the check
    (and rebuilds the uid map) whenever the manifest or the generated tables change
    on disk, so editing or patching the manifest turns the graph red/green live.
    An invalid manifest on disk is shown as REJECTED (SCHEMA); if the file cannot
    be read at all (e.g. missing), the last view is kept."""

    def __init__(self, res: CheckResult, uids: UidMap, manifest: str | None = None,
                 generated: Path | None = None):
        self.res, self.uids = res, uids
        self.manifest, self.generated = manifest, generated
        self._key = self._stamp()
        self._lock = threading.Lock()

    def _stamp(self):
        def mt(p):
            try:
                return os.stat(p).st_mtime_ns
            except (OSError, TypeError):
                return None
        g = self.generated
        return (mt(self.manifest), mt(g / "allow.tbl") if g else None, mt(g / "accepts_from.tbl") if g else None)

    def get(self) -> tuple[CheckResult, UidMap]:
        if self.manifest is None:
            return self.res, self.uids
        with self._lock:
            key = self._stamp()
            if key != self._key:
                self._key = key
                try:
                    from .manifest import load_manifest
                    from .reach import check
                    res = check(load_manifest(self.manifest))
                    self.res, self.uids = res, build_uidmap(res, self.generated)
                except Exception:          # unreadable (missing, mid-rename): keep the last view
                    pass
            return self.res, self.uids


def serve(res: CheckResult, source: LogSource, uids: UidMap, port: int = 0, timeout: float = 0,
          on_ready=None, model: Model | None = None) -> int:
    model = model or Model(res, uids)

    class Handler(BaseHTTPRequestHandler):
        server_version = "AgentMandateDash"

        def log_message(self, fmt, *args):     # quiet: the terminal is for the operator
            pass

        def _send(self, code: int, body: str, ctype: str) -> None:
            data = body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            host = (self.headers.get("Host") or "").split(":")[0]
            if host not in ("127.0.0.1", "localhost"):
                return self._send(403, "forbidden\n", "text/plain; charset=utf-8")
            route = urlsplit(self.path).path
            res_now, uids_now = model.get()
            path, lines, seen = source.read()
            con = parse_lines(lines, uids_now, seen, str(path) if path else "")
            if route == "/":
                return self._send(200, page_html(res_now, con, uids_now, live=True), "text/html; charset=utf-8")
            if route == "/grid":
                return self._send(200, grid_html(res_now, con, uids_now), "text/html; charset=utf-8")
            if route == "/panel":
                return self._send(200, panel_html(con, uids_now, _bounds(res_now)), "text/html; charset=utf-8")
            if route == "/state.json":
                body = {"manifest": shown(res_now.manifest.filename), "check": "PASS" if res_now.ok else "REJECTED",
                        "path": shown(con.path), "lines": con.lines, "synthetic": con.synthetic,
                        "counts": con.counts(), "rows": [asdict(r) for r in con.rows], "arm": asdict(con.arm),
                        "selftest": asdict(con.selftest), "sha": con.sha, "unparsed": len(con.unparsed)}
                return self._send(200, json.dumps(body), "application/json")
            return self._send(404, "not found\n", "text/plain; charset=utf-8")

    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    httpd.daemon_threads = True
    url = f"http://127.0.0.1:{httpd.server_address[1]}/"

    def _term(signum, frame):
        raise KeyboardInterrupt
    main_thread = threading.current_thread() is threading.main_thread()
    old = signal.signal(signal.SIGTERM, _term) if main_thread else None
    timer = None
    if timeout and timeout > 0:
        timer = threading.Timer(timeout, httpd.shutdown)
        timer.daemon = True
        timer.start()
    print(f"dash: serving {url}  (127.0.0.1 only; Ctrl-C to stop"
          + (f"; stops by itself after {timeout:g}s" if timeout else "") + ")", flush=True)
    if on_ready:
        on_ready(url, httpd)
    try:
        httpd.serve_forever(poll_interval=0.2)
        print("dash: stopped (timeout)", flush=True)
    except KeyboardInterrupt:
        print("\ndash: stopped", flush=True)
    finally:
        if timer:
            timer.cancel()
        httpd.server_close()
        if main_thread:
            signal.signal(signal.SIGTERM, old)
    return 0


def run(args, res: CheckResult, repo_root: Path) -> int:
    _DISPLAY_ROOTS[:] = [repo_root.resolve()]
    logs_dir = repo_root / "logs"
    gen = Path(args.generated) if args.generated else repo_root / "generated"
    uids = build_uidmap(res, gen)
    source = LogSource(args.log, logs_dir, args.follow)
    if args.log and not Path(args.log).is_file():
        print(f"error: console log not found: {args.log}", file=sys.stderr)
        return 1
    if args.once:
        if source.current() is None:
            print(f"error: no console log (give --log, or run scripts/run_qemu.sh to create {logs_dir}/console-*.log)",
                  file=sys.stderr)
            return 1
        body, con = snapshot(res, source, uids)
        out = Path(args.out)
        out.mkdir(parents=True, exist_ok=True)
        dest = out / "dash.html"
        dest.write_text(body, encoding="utf-8")
        print(f"dash snapshot: {dest}")
        print(f"console log: {con.path} ({con.lines} lines)")
        for ln in summary_lines(con):
            print(ln)
        return 0

    def ready(url: str, httpd) -> None:
        if args.open:
            from .cli import _open_in_browser_uri
            _open_in_browser_uri(url)
    model = Model(res, uids, manifest=args.manifest, generated=gen)
    return serve(res, source, uids, port=args.port, timeout=args.timeout, on_ready=ready, model=model)
