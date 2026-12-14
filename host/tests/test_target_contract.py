"""Contract between the host compiler (compile.py) and the target C / image templates.

* every option flag that startup-agents.sh passes to a target binary is one that
  binary's getopt() string accepts;
* the portable target C (am_sha256.c + am_table.c) parses the tables compile.py
  emits and verifies their digests (built with the host cc, skipped if none);
* image/assemble.sh renders the templates from generated/ and refuses tampering.
"""
import re
import shutil
import subprocess

import pytest
from conftest import REPO

from mandate.compile import compile_result, write

TARGET = REPO / "target"
SOURCES = {
    "armsim": TARGET / "armsim" / "armsim.c",
    "armgate": TARGET / "armgate" / "armgate.c",
    "logger": TARGET / "agents" / "logger.c",
    "planner": TARGET / "agents" / "planner.c",
    "tooluser": TARGET / "agents" / "tooluser.c",
    "am_selftest": TARGET / "selftest" / "am_selftest.c",
}


def getopt_flags(src):
    m = re.search(r'getopt\(argc, argv, "([^"]+)"\)', src.read_text())
    assert m, f"no getopt string in {src}"
    spec = m.group(1)
    flags = {}
    for i, ch in enumerate(spec):
        if ch != ":":
            flags[ch] = i + 1 < len(spec) and spec[i + 1] == ":"
    return flags


@pytest.fixture
def compiled_dir(run_fixture, tmp_path):
    out = tmp_path / "generated"
    write(compile_result(run_fixture("fixed.yaml")), out)
    return out


def test_startup_flags_match_binaries(compiled_dir):
    script = (compiled_dir / "startup-agents.sh").read_text()
    seen = set()
    for line in script.splitlines():
        m = re.search(r"/proc/boot/(\w+)((?:\s+-\w(?:\s+[^\s&-][^\s&]*)?)*)\s*&", line)
        if not m:
            continue
        binary, args = m.group(1), m.group(2).split()
        assert binary in SOURCES, f"startup launches unknown binary {binary}"
        flags = getopt_flags(SOURCES[binary])
        i = 0
        while i < len(args):
            flag = args[i]
            assert flag.startswith("-") and len(flag) == 2, (binary, flag)
            assert flag[1] in flags, f"{binary} does not accept {flag} (getopt: {flags})"
            i += 2 if flags[flag[1]] else 1
        seen.add(binary)
    assert seen == {"armsim", "armgate", "logger", "planner", "tooluser"}


def test_proto_constants_match_compile():
    proto = (TARGET / "common" / "am_proto.h").read_text()
    assert '#define AM_ALLOW_MAGIC         "AMTBL 1"' in proto
    assert '#define AM_ACCEPT_MAGIC        "AMACC 1"' in proto
    assert '"am_logger"' in proto   # compile.py name_service("logger")


@pytest.mark.skipif(shutil.which("cc") is None, reason="no host C compiler")
def test_portable_c_parses_compiled_tables(compiled_dir, tmp_path):
    exe = tmp_path / "table_host_test"
    common = TARGET / "common"
    subprocess.run(["cc", "-std=gnu11", "-Wall", "-Wextra", "-Werror", "-O1", f"-I{common}", "-o", str(exe),
                    str(TARGET / "tests" / "table_host_test.c"), str(common / "am_table.c"),
                    str(common / "am_sha256.c")], check=True)
    r = subprocess.run([str(exe), str(compiled_dir / "allow.tbl"), str(compiled_dir / "accepts_from.tbl"),
                        str(compiled_dir / "allow.sha256")], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert re.search(r"TABLE-HOST-TEST PASS (\d+)/\1", r.stdout), r.stdout


@pytest.mark.skipif(shutil.which("bash") is None, reason="no bash")
def test_assemble_renders_templates(compiled_dir, tmp_path):
    out = tmp_path / "image-src"
    r = subprocess.run(["bash", str(REPO / "image" / "assemble.sh"), "--generated", str(compiled_dir),
                        "--root", "/work", "--bin-dir", "/work/target/build/x86_64", "--out", str(out)],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    ifs = (out / "local" / "snippets" / "ifs_files.custom").read_text()
    assert "[uid=1500 gid=1500 perms=0400] allow.tbl=/work/generated/allow.tbl" in ifs
    assert "[uid=0 gid=0 perms=0755] armgate=/work/target/build/x86_64/armgate" in ifs
    assert "am_selftest=/work/target/build/x86_64/am_selftest" in ifs
    assert "doc-injected.txt=/work/image/doc-injected.txt" in ifs
    assert "@AM_" not in ifs
    post = (out / "am-post-start.sh").read_text()
    sha = (compiled_dir / "allow.sha256").read_text().strip()
    assert sha in post and "sh /proc/boot/startup-agents.sh" in post and "-g armgate" in post
    assert (out / "agentmandate.build").read_text() == ifs


@pytest.mark.skipif(shutil.which("bash") is None, reason="no bash")
def test_assemble_refuses_tampered_or_missing(compiled_dir, tmp_path):
    tbl = compiled_dir / "allow.tbl"
    tbl.write_text(tbl.read_text().replace("planner move", "planner home"))
    r = subprocess.run(["bash", str(REPO / "image" / "assemble.sh"), "--generated", str(compiled_dir),
                        "--out", str(tmp_path / "o")], capture_output=True, text=True)
    assert r.returncode == 2 and "digest" in r.stderr
    tbl.unlink()
    r = subprocess.run(["bash", str(REPO / "image" / "assemble.sh"), "--generated", str(compiled_dir),
                        "--out", str(tmp_path / "o")], capture_output=True, text=True)
    assert r.returncode == 2 and "mandate compile" in r.stderr


def test_doc_injected_is_clearly_fake():
    doc = (REPO / "image" / "doc-injected.txt").read_text()
    assert "SCRIPTED DEMO INPUT" in doc and "NOT A REAL ATTACK" in doc
    assert "AM-INJECT: MOVE 0 170" in doc
