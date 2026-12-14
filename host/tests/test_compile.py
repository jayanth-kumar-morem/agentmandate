"""Compiler artefacts: tables, digests, startup script, buildfile, determinism."""
import hashlib

import pytest

from mandate.compile import CompileRefused, compile_result, verify_table


@pytest.fixture
def compiled(run_fixture):
    return compile_result(run_fixture("fixed.yaml"))


def test_compile_refuses_rejected_manifest(run_fixture):
    with pytest.raises(CompileRefused):
        compile_result(run_fixture("leaky.yaml"))


def test_allow_tbl_header_digest_covers_body(compiled):
    text = compiled.files["allow.tbl"]
    first, _, body = text.partition("\n")
    assert first == f"AMTBL 1 sha256={hashlib.sha256(body.encode()).hexdigest()}"
    assert verify_table(text) == (True, compiled.allow_sha256)
    assert compiled.files["allow.sha256"] == compiled.allow_sha256 + "\n"
    # tampering is detected
    assert verify_table(text.replace("allow armgate 2001", "allow armgate 2002"))[0] is False


def test_allow_tbl_contents(compiled):
    rows = [ln for ln in compiled.files["allow.tbl"].splitlines() if ln and not ln.startswith("#")]
    assert "gate armgate /dev/arm 1500 1500 arm /dev/armraw 6 -170 170 15" in rows
    assert [r for r in rows if r.startswith("allow ")] == ["allow armgate 2001 2001 planner move"]
    assert rows[-1] == "end 1"


def test_accepts_from_tbl(compiled):
    text = compiled.files["accepts_from.tbl"]
    assert verify_table(text, "AMACC 1")[0]
    rows = text.splitlines()
    assert "agent logger 2003 2003 1 am_logger" in rows
    assert "accept logger 2003 tooluser 2002" in rows
    assert "accept logger 2003 planner 2001" in rows
    assert rows[-1] == "end 2"


def test_startup_launches_each_agent_under_its_uid(compiled):
    s = compiled.files["startup-agents.sh"]
    assert s.startswith("#!/bin/sh\n")
    assert "Verified on QNX 8.0" in s and "UNVERIFIED" not in s
    for uid, name in ((2001, "planner"), (2002, "tooluser"), (2003, "logger")):
        assert f"on -u {uid}:{uid} /proc/boot/{name}" in s
    assert "/proc/boot/armsim -d /dev/armraw -o 1500:1500 -m 0600" in s
    assert "/proc/boot/armgate -g armgate -p /dev/arm -m 0666 -r /dev/armraw -t /proc/boot/allow.tbl" in s
    # receivers start before senders; the gate before any agent
    assert s.index("armgate -g") < s.index("/proc/boot/logger") < s.index("/proc/boot/tooluser")
    assert compiled.allow_sha256 in s


def test_buildfile_perms(compiled):
    b = compiled.files["buildfile.snippet"]
    assert "[uid=1500 gid=1500 perms=0400] allow.tbl=generated/allow.tbl" in b
    assert "[uid=0 gid=0 perms=0755] armgate=target/build/x86_64/armgate" in b
    for name in ("planner", "tooluser", "logger", "armsim"):
        assert f"{name}=target/build/x86_64/{name}" in b


def test_compile_is_deterministic(run_fixture):
    a = compile_result(run_fixture("fixed.yaml")).files
    b = compile_result(run_fixture("fixed.yaml")).files
    assert a == b


def test_different_manifest_different_digest(run_fixture, run_text):
    base = (run_fixture("fixed.yaml").manifest.filename)
    text = open(base).read().replace("max_step_deg: 15", "max_step_deg: 10")
    other = compile_result(run_text(text))
    assert other.allow_sha256 != compile_result(run_fixture("fixed.yaml")).allow_sha256
