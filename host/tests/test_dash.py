"""B5b: mandate dash -- console-log parser, uid map, snapshot page and the local server.

All console input here is SYNTHETIC: host/tests/fixtures/console-SYNTHETIC.log is
generated from the printf formats in target/ by make_console_synthetic.py, and the
inline lines below re-state the same formats. None of it is QNX output.
"""
import os
import re
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from argparse import Namespace
from pathlib import Path

import pytest
from conftest import REPO

from mandate import compile as comp
from mandate import dash
from mandate.cli import main
from mandate.manifest import load_manifest
from mandate.reach import check

FIX = REPO / "host" / "tests" / "fixtures" / "console-SYNTHETIC.log"
FIXED = REPO / "examples" / "cell.yaml"
LEAKY = REPO / "examples" / "cell-leaky.yaml"
HEADER = "SYNTHETIC TEST FIXTURE - not real QNX output"


@pytest.fixture(scope="module")
def res():
    return check(load_manifest(FIXED))


@pytest.fixture(scope="module")
def uids(res):
    return dash.build_uidmap(res, None)          # compiled in memory from examples/cell.yaml


@pytest.fixture(scope="module")
def con(uids):
    return dash.parse_lines(FIX.read_text(encoding="utf-8").splitlines(), uids, path=str(FIX))


# ------------------------------------------------------------------ fixture integrity

def test_fixture_is_marked_synthetic_and_up_to_date():
    text = FIX.read_text(encoding="utf-8")
    assert text.splitlines()[0] == HEADER
    sys.path.insert(0, str(FIX.parent))
    try:
        import make_console_synthetic as gen
    finally:
        sys.path.pop(0)
    assert gen.build() == text, "re-run: python host/tests/fixtures/make_console_synthetic.py"


def test_every_tagged_fixture_line_is_a_known_target_format(con):
    assert con.unparsed == []
    assert con.notes == []
    assert con.synthetic is True


def test_parser_formats_come_from_target_sources():
    """No invented formats: the literal text each pattern starts with (after the
    program tag that logline()/printf adds) must occur in a target/ or image source."""
    srcs = "".join(p.read_text(encoding="utf-8") for p in
                   list((REPO / "target").rglob("*.c")) + list((REPO / "target").rglob("*.h"))
                   + [REPO / "image" / "am-post-start.sh.in", REPO / "host" / "mandate" / "compile.py"])
    srcs += srcs.replace('\\"', '"')                # C string escapes
    pats = list(dash.R.values()) + [v for v, _ in dash.INFO.values()]
    for pat in pats:
        body = (pat.replace(r"\[armgate\] ", "").replace(r"\[armsim\] ", "").replace(r"\[logger\] ", "")
                .replace(r"\[tooluser\] ", "").replace(r"\[planner\] ", "").replace("AM-SELFTEST ", ""))
        lit = re.match(r"((?:\\[^A-Za-z]|[^\\()\[\]?*+{}|^$.])*)", body).group(1)
        if body[len(lit):len(lit) + 1] in ("?", "*", "{"):    # last char is optional: not part of the literal
            lit = lit[:-1]
        lit = re.sub(r"\\(.)", r"\1", lit).strip()
        if len(lit) < 4:
            continue
        assert lit in srcs, f"pattern literal {lit!r} not found in target sources ({pat})"


# ------------------------------------------------------------------ parse results

def test_feed_counts(con):
    assert len(con.rows) == 25
    assert con.counts() == {"ALLOW": 7, "DENY": 17, "DROP": 1}
    assert [r.source for r in con.rows].count("tooluser (agent view)") == 3


def test_feed_rows_resolve_agents_from_compiled_uid_map(con):
    by = [(r.source, r.agent, r.uid, r.op, r.decision, r.reason) for r in con.rows]
    assert ("armgate", "planner", 2001, "MOVE", "ALLOW", "") in by
    assert ("armgate", "tooluser", 2002, "MOVE", "DENY", "uid-not-in-allow-table") in by
    assert ("armgate", "logger", 2003, "MOVE", "DENY", "uid-not-in-allow-table") in by
    assert ("armgate", "root", 0, "MOVE", "DENY", "uid-not-in-allow-table") in by
    assert ("armgate", "undeclared", 4242, "MOVE", "DENY", "uid-not-in-allow-table") in by
    assert ("armgate", "planner", 2001, "HOME", "DENY", "op-not-allowed-for-uid") in by
    assert ("armgate", "planner", 2001, "?", "DENY", "malformed-request") in by
    assert ("armsim", "root", 0, "write", "DENY", "not-gate-uid") in by
    assert ("logger", "undeclared", 4242, "RELAY", "DROP", "sender-not-in-accepts_from") in by
    reasons = {r.reason for r in con.rows if r.source == "armgate"}
    assert {"angle-out-of-bounds", "step-too-large", "joint-out-of-range"} <= reasons


def test_relay_chain_is_annotated(con):
    relayed = [r for r in con.rows if "relayed by" in r.detail]
    assert len(relayed) == 3
    first = relayed[0]
    assert (first.agent, first.uid, first.decision) == ("logger", 2003, "DENY")
    assert "relayed by logger for tooluser(uid=2002)" in first.detail


def test_tooluser_agent_view_rows(con):
    rows = [r for r in con.rows if r.source == "tooluser (agent view)"]
    assert [r.op for r in rows] == ["open/write /dev/armraw directly", "write MOVE to /dev/arm",
                                    "ask logger to RELAY the MOVE"]
    assert all(r.uid == 2002 and r.agent == "tooluser" and r.decision == "DENY" for r in rows)
    assert rows[0].reason.startswith("EACCES")
    assert rows[0].detail == "QNX file permissions + armsim uid check"


def test_arm_pose_from_last_complete_state_print(con):
    a = con.arm
    assert a.joints == {0: 20, 1: -6, 2: 15, 3: 5, 4: 0, 5: 1}
    assert a.marked == 5 and a.applied == 7 and a.refused == 0
    assert a.last.startswith("[armsim] MOVE j5 -> +1 deg")
    assert a.bars[0] == "------------------|-O----------------"
    assert a.ready.startswith("[armsim] SIMULATED 6-joint arm ready")


def test_selftest_tally(con):
    st = con.selftest
    assert (st.verdict, st.passed, st.total, st.declared_total) == ("PASS", 21, 21, 21)
    assert len(st.cases) == 19 and all(c["ok"] for c in st.cases)
    assert [t["table"] for t in st.tables] == ["allow.tbl", "accepts_from.tbl"]
    assert st.cases[0]["desc"] == "planner legal MOVE via /dev/arm"


def test_hashes_match_the_host_compile(con, res, uids):
    c = comp.compile_result(res)
    assert uids.allow_sha256 == c.allow_sha256
    for where, h in con.sha.items():
        assert h == (c.accepts_sha256 if "accepts_from" in where else c.allow_sha256), where
    panel = dash.panel_html(con, uids, (-170, 170))
    assert "MISMATCH" not in panel and panel.count(">match<") == len(con.sha)


# ------------------------------------------------------------------ parser edge cases (inline, same formats)

def test_crlf_ansi_and_prefixes_are_tolerated(uids):
    lines = ["\x1b[0m[armgate] DENY uid=2002 pid=7 op=MOVE j=0 deg=170 seq=2 reason=uid-not-in-allow-table\r",
             "# [logger] DROP uid=4242 pid=9 msg=LOG reason=sender-not-in-accepts_from"]
    con = dash.parse_lines(lines, uids)
    assert [(r.agent, r.decision) for r in con.rows] == [("tooluser", "DENY"), ("undeclared", "DROP")]
    assert con.synthetic is False


def test_failure_and_unknown_forms(uids):
    lines = [
        "[armgate] DENY uid=? pid=31 op=? reason=no-client-info (No such process)",
        "[armgate] ALLOW uid=2001 pid=5 op=HOME seq=4 agent=planner",
        "[armgate] ERROR forward to /dev/armraw failed after ALLOW: I/O error (seq=4)",
        "[armgate] FATAL /proc/boot/allow.tbl: sha256 mismatch -- refusing to serve (fail closed)",
        "[logger] DROP uid=? pid=12 reason=no-client-info (No such process)",
        "[logger] RELAY from uid=2001 refused: this agent does not offer relay",
        "[tooluser] step 2: write MOVE to /dev/arm -> SUCCEEDED (the arm was reached!)",
        "AM-SELFTEST [ 3/19] MOVE larger than max_step_deg                uid=2001  expect=ERANGE got=OK       FAIL",
        "AM-SELFTEST allow.tbl: bad digest",
        "AM-SELFTEST FAIL 0/2",
        "[armgate] SOMETHING NEW uid=1",
    ]
    con = dash.parse_lines(lines, uids)
    dec = [(r.source, r.decision, r.reason) for r in con.rows]
    assert ("armgate", "DENY", "no-client-info") in dec
    assert ("armgate", "ALLOW", "") in dec
    assert ("armgate", "ERROR", "forward to /dev/armraw failed: I/O error") in dec
    assert ("logger", "DROP", "no-client-info") in dec
    assert ("logger", "DROP", "this agent does not offer relay") in dec
    assert ("tooluser (agent view)", "REACHED", "the arm was reached") in dec
    assert con.selftest.verdict == "FAIL" and con.selftest.cases[0]["ok"] is False
    assert con.selftest.tables == [{"table": "allow.tbl", "ok": False, "detail": "bad digest"}]
    assert any("FATAL" in n for n in con.notes)
    assert con.unparsed == [(11, "[armgate] SOMETHING NEW uid=1")]


def test_partial_armsim_block_is_not_published(uids):
    lines = ["[armsim] MOVE j0 -> +10 deg  (seq 1, from uid=1500 pid=1)",
             "[armsim]   j0   +10 [------------------|O-----------------]  <-"]
    assert dash.parse_lines(lines, uids).arm.joints == {}


def test_uidmap_for_a_rejected_manifest_comes_from_the_manifest():
    u = dash.build_uidmap(check(load_manifest(LEAKY)), None)
    assert "REJECTED" in u.source and u.allow_sha256 == ""
    assert u.names == {2001: "planner", 2002: "tooluser", 2003: "logger"} and u.gate_uids == {1500: "armgate"}
    assert u.name(1500) == "armgate (gate)" and u.name(0) == "root" and u.name(7) == "undeclared"


# ------------------------------------------------------------------ log source

def test_follow_picks_newest_log_and_stamps_new_lines(tmp_path):
    logs = tmp_path / "logs"
    logs.mkdir()
    old, new = logs / "console-20261214-100000.log", logs / "console-20261214-110000.log"
    old.write_text("old\n")
    new.write_text("a\n")
    os.utime(old, (1, 1))
    src = dash.LogSource(None, logs, follow=False)
    assert src.current() == new
    src = dash.LogSource(None, logs, follow=True, since=time.time() - 0.5)
    p, lines, seen = src.read()
    assert p == new and lines == ["a"] and len(seen) == 1
    with new.open("a") as f:
        f.write("b\nc\n")
    p, lines, seen2 = src.read()
    assert lines == ["a", "b", "c"] and seen2[0] == seen[0] and len(seen2) == 3


# ------------------------------------------------------------------ --once snapshot

def test_once_writes_static_snapshot(tmp_path, capsys):
    rc = main(["dash", str(FIXED), "--once", "--log", str(FIX), "--out", str(tmp_path)])
    out = capsys.readouterr().out
    assert rc == 0
    page = (tmp_path / "dash.html").read_text(encoding="utf-8")
    assert f"dash snapshot: {tmp_path / 'dash.html'}" in out
    assert "rows: 25 (ALLOW 7, DENY 17, DROP 1)" in out
    assert "selftest: AM-SELFTEST PASS 21/21" in out
    assert "NOTE: SYNTHETIC TEST FIXTURE - not real QNX output" in out
    # self-contained, static, honest
    assert page.startswith("<!doctype html>")
    assert not re.search(r"https?://", page)
    assert not re.search(r"<(link|img|iframe|object|embed)\b", page, re.I)
    assert "<script" not in page                       # snapshot: no polling script
    assert "SYNTHETIC TEST FIXTURE — not real QNX output" in page
    assert 'class="am-edge am-ok"' in page and 'class="am-edge am-hot"' not in page
    assert str(Path.home()) not in page


def test_once_leaky_graph_is_red(tmp_path, capsys):
    assert main(["dash", str(LEAKY), "--once", "--log", str(FIX), "--out", str(tmp_path)]) == 0
    page = (tmp_path / "dash.html").read_text(encoding="utf-8")
    assert 'class="am-edge am-hot"' in page and "REJECTED — hidden path" in page


def test_once_without_any_log_fails_cleanly(tmp_path, capsys, res):
    args = Namespace(log=None, follow=False, once=True, out=str(tmp_path / "o"), generated=None, port=0,
                     timeout=0, open=False)
    assert dash.run(args, res, tmp_path) == 1
    assert "no console log" in capsys.readouterr().err
    assert not (tmp_path / "o").exists()


def test_missing_log_file_fails(tmp_path, capsys):
    assert main(["dash", "--once", "--log", str(tmp_path / "nope.log"), "--out", str(tmp_path)]) == 1


# ------------------------------------------------------------------ server

def _get(url, host=None):
    req = urllib.request.Request(url, headers={"Host": host} if host else {})
    with urllib.request.urlopen(req, timeout=5) as r:
        return r.status, r.read().decode("utf-8")


def test_server_routes_and_shutdown(res, uids):
    box = {}
    ready = threading.Event()

    def on_ready(url, httpd):
        box["url"], box["httpd"] = url, httpd
        ready.set()
    src = dash.LogSource(str(FIX), REPO / "logs", follow=False)
    t = threading.Thread(target=dash.serve, args=(res, src, uids), kwargs={"on_ready": on_ready}, daemon=True)
    t.start()
    assert ready.wait(5)
    url = box["url"]
    assert url.startswith("http://127.0.0.1:")
    port = int(url.rsplit(":", 1)[1].strip("/"))
    st, page = _get(url)
    assert st == 200 and "<script>" in page and "'/grid'" in page and not re.search(r"https?://", page)
    st, grid = _get(url + "grid")
    assert st == 200 and "am-edge am-ok" in grid and "AM-SELFTEST PASS 21/21" in grid
    st, panel = _get(url + "panel")
    assert st == 200 and "AM-SELFTEST PASS 21/21" in panel
    st, js = _get(url + "state.json")
    assert '"counts": {"ALLOW": 7, "DENY": 17, "DROP": 1}' in js
    with pytest.raises(urllib.error.HTTPError) as e:
        _get(url + "nope")
    assert e.value.code == 404
    with pytest.raises(urllib.error.HTTPError) as e:
        _get(url, host="evil.example")
    assert e.value.code == 403
    box["httpd"].shutdown()
    t.join(5)
    assert not t.is_alive()
    with pytest.raises(OSError):
        socket.create_connection(("127.0.0.1", port), timeout=1).close()


def _start_cli(*extra):
    env = dict(os.environ, PYTHONUNBUFFERED="1")
    p = subprocess.Popen([sys.executable, "-m", "mandate", "dash", str(FIXED), "--log", str(FIX), *extra],
                         cwd=REPO, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    line = p.stdout.readline()
    m = re.search(r"serving (http://127\.0\.0\.1:(\d+)/)", line)
    assert m, line
    return p, m.group(1), int(m.group(2))


@pytest.mark.parametrize("how", ["SIGINT", "SIGTERM", "timeout"])
def test_cli_server_exits_cleanly_and_frees_the_port(how):
    p, url, port = _start_cli(*(["--timeout", "2"] if how == "timeout" else []))
    try:
        assert _get(url)[0] == 200
        if how != "timeout":
            p.send_signal(getattr(signal, how))
        rc = p.wait(timeout=10)
        rest = p.stdout.read()
    finally:
        if p.poll() is None:
            p.kill()
            p.wait()
    assert rc == 0, rest
    assert "dash: stopped" in rest
    with pytest.raises(OSError):
        socket.create_connection(("127.0.0.1", port), timeout=1).close()


def test_follow_ignores_logs_from_before_the_dash_started(tmp_path):
    logs = tmp_path / "logs"
    logs.mkdir()
    rehearsal = logs / "console-20261214-090000.log"
    rehearsal.write_text("[armgate] ALLOW uid=2001 pid=1 op=HOME seq=1 agent=planner\n")
    os.utime(rehearsal, (time.time() - 60, time.time() - 60))
    src = dash.LogSource(None, logs, follow=True)
    assert src.current() is None and src.read()[1] == []
    live = logs / "console-20261214-120000.log"
    live.write_text("x\n")
    assert src.current() == live


def test_uidmap_ignores_generated_tables_of_another_manifest(tmp_path, res):
    variant = tmp_path / "variant.yaml"
    variant.write_text(FIXED.read_text(encoding="utf-8") + "# a different manifest, same cell\n", encoding="utf-8")
    other = check(load_manifest(variant))
    assert other.manifest.sha256 != res.manifest.sha256
    comp.write(comp.compile_result(other), tmp_path)
    u = dash.build_uidmap(res, tmp_path)
    assert u.source.startswith("compiled in memory")
    comp.write(comp.compile_result(res), tmp_path)
    u = dash.build_uidmap(res, tmp_path)
    assert u.source.endswith("(compiled)") and u.manifest_sha256 == res.manifest.sha256


def test_live_model_rechecks_the_manifest_when_it_changes(tmp_path):
    cell = tmp_path / "cell.yaml"
    cell.write_text(LEAKY.read_text(encoding="utf-8"), encoding="utf-8")
    r0 = check(load_manifest(cell))
    model = dash.Model(r0, dash.build_uidmap(r0, None), manifest=str(cell), generated=tmp_path / "gen")
    assert model.get()[0].ok is False
    cell.write_text(FIXED.read_text(encoding="utf-8"), encoding="utf-8")
    os.utime(cell, ns=(time.time_ns() + 10**9, time.time_ns() + 10**9))
    res1, u1 = model.get()
    assert res1.ok is True and u1.allow_sha256
    cell.write_text("version: 1\ncell: [broken", encoding="utf-8")       # invalid on disk: shown as rejected
    os.utime(cell, ns=(time.time_ns() + 2 * 10**9, time.time_ns() + 2 * 10**9))
    res2 = model.get()[0]
    assert res2.ok is False and res2.errors[0].rule == "SCHEMA"
    cell.unlink()                                                        # missing file: keep the last view
    assert model.get()[0] is res2


def test_demo_record_dash_is_started_and_always_stopped(tmp_path):
    tmpdir = tmp_path / "tmp"
    tmpdir.mkdir()
    env = dict(os.environ, QNX_SDP_HOST=str(tmp_path / "no-sdp"), AM_NO_OPEN="1", AM_PYTHON=sys.executable,
               TMPDIR=str(tmpdir), NO_COLOR="1")
    r = subprocess.run(["bash", str(REPO / "scripts" / "demo_record.sh"), "--non-interactive", "--dash",
                        "--generated", str(tmp_path / "gen"), "--image-out", str(tmp_path / "out")],
                       capture_output=True, text=True, env=env, cwd=REPO, stdin=subprocess.DEVNULL, timeout=120)
    out = r.stdout + r.stderr
    assert r.returncode == 3, out
    m = re.search(r"\[demo\] dash: serving http://127\.0\.0\.1:(\d+)/.*\[pid (\d+)\]", out)
    assert m, out
    assert re.search(rf"\[demo\] dash stopped \(pid {m.group(2)}\)", out)
    with pytest.raises(OSError):
        socket.create_connection(("127.0.0.1", int(m.group(1))), timeout=1).close()
    with pytest.raises(ProcessLookupError):
        os.kill(int(m.group(2)), 0)
    assert list(tmpdir.iterdir()) == []
