"""B5a: demo tooling, graph colours, `mandate graph --open`, and the docs' honesty rules.

No QNX tooling runs here. The demo driver is exercised up to the real SDP-missing
stop (exit 3) with a QNX_SDP_HOST that does not exist.
"""
import os
import re
import shutil
import subprocess
import sys

import pytest
from conftest import REPO

from mandate import render
from mandate.cli import main
from mandate.manifest import load_manifest
from mandate.reach import check

LEAKY = REPO / "examples" / "cell-leaky.yaml"
FIXED = REPO / "examples" / "cell.yaml"
PATCH = REPO / "examples" / "fix-logger.patch"
DEMO = REPO / "scripts" / "demo_record.sh"
DOCS = [REPO / "README.md", REPO / "DEMO.md", REPO / "devpost.md"]
REPO_URL = "https://github.com/jayanth-kumar-morem/agentmandate"


def edges(svg: str, cls: str) -> set[tuple[str, str]]:
    return set(re.findall(rf'<path class="am-edge {cls}"[^>]*data-from="([^"]+)"[^>]*data-to="([^"]+)"', svg))


# ------------------------------------------------------------------ graph colours

def test_fixed_graph_draws_authorised_path_green_and_nothing_red():
    svg = render.svg(check(load_manifest(FIXED)))
    assert edges(svg, "am-ok") == {("planner", "armgate"), ("armgate", "arm")}
    assert edges(svg, "am-hot") == set()
    assert "authorised path (allow table; build allowed)" in svg
    assert "witness path (build refused)" not in svg


def test_leaky_graph_draws_witness_red_and_nothing_green():
    svg = render.svg(check(load_manifest(LEAKY)))
    assert edges(svg, "am-hot") == {("tooluser", "logger"), ("logger", "armgate"), ("armgate", "arm")}
    assert edges(svg, "am-ok") == set()
    assert "witness path (build refused)" in svg


def test_graph_open_respects_am_no_open(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("AM_NO_OPEN", "1")
    import webbrowser
    monkeypatch.setattr(webbrowser, "open", lambda *a, **k: pytest.fail("browser must not open"))
    rc = main(["graph", str(FIXED), "--out", str(tmp_path), "--open"])
    out = capsys.readouterr().out
    assert rc == 0
    assert f"open: {(tmp_path / 'graph.html').resolve().as_uri()}" in out
    assert "not launching a browser" in out


def test_graph_open_calls_default_browser(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("AM_NO_OPEN", raising=False)
    import webbrowser
    seen = []
    monkeypatch.setattr(webbrowser, "open", lambda uri, *a, **k: seen.append(uri) or True)
    assert main(["graph", str(LEAKY), "--out", str(tmp_path), "--open"]) == 0
    assert seen == [(tmp_path / "graph.html").resolve().as_uri()]


# ------------------------------------------------------------------ prepared fix

@pytest.mark.skipif(shutil.which("patch") is None, reason="patch(1) not installed")
def test_fix_patch_turns_leaky_into_the_fixed_cell(tmp_path):
    work = tmp_path / "cell.yaml"
    shutil.copy(LEAKY, work)
    r = subprocess.run(["patch", "-s", str(work), str(PATCH)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    patched, fixed = check(load_manifest(work)), check(load_manifest(FIXED))
    assert patched.ok and fixed.ok
    assert patched.allow_table() == fixed.allow_table()
    assert patched.reach_summary() == fixed.reach_summary()


# ------------------------------------------------------------------ demo driver

def test_demo_record_non_interactive_stops_at_missing_sdp(tmp_path):
    tmpdir = tmp_path / "tmp"
    tmpdir.mkdir()
    env = dict(os.environ, QNX_SDP_HOST=str(tmp_path / "no-sdp"), AM_NO_OPEN="1",
               AM_PYTHON=sys.executable, TMPDIR=str(tmpdir), NO_COLOR="1")
    r = subprocess.run(["bash", str(DEMO), "--non-interactive",
                        "--generated", str(tmp_path / "gen"), "--image-out", str(tmp_path / "out")],
                       capture_output=True, text=True, env=env, cwd=REPO, stdin=subprocess.DEVNULL, timeout=120)
    out = r.stdout + r.stderr
    assert r.returncode == 3, out
    # shot order and outcomes
    i_leaky = out.index("$ mandate check cell.yaml --out leaky")
    i_patch = out.index("$ patch cell.yaml < fix-logger.patch")
    i_fixed = out.index("$ mandate check cell.yaml --out fixed")
    i_comp = out.index("$ mandate compile cell.yaml --out generated")
    i_build = out.index("$ mandate build cell.yaml --arch x86_64")
    assert i_leaky < i_patch < i_fixed < i_comp < i_build
    assert "tooluser --send--> logger --relay/arm.move--> armgate --> arm  [HIDDEN PATH]" in out
    assert "[exit 2]" in out[i_leaky:i_patch]
    assert "PASS - no untrusted agent can reach an actuator" in out[i_fixed:i_comp]
    assert "allow armgate 2001 2001 planner move" in out[i_comp:i_build]
    assert "SDP not installed: run scripts/toolchain/install_sdp.sh (needs myQNX licence)" in out
    assert "[exit 3]" in out[i_build:]
    assert "run_qemu.sh" not in out[i_build:].replace("scripts/toolchain/install_sdp.sh", "")
    assert not (tmp_path / "out").exists()
    assert list(tmpdir.iterdir()) == []          # temp work dir removed


def test_demo_record_refuses_unknown_option():
    r = subprocess.run(["bash", str(DEMO), "--bogus"], capture_output=True, text=True, cwd=REPO)
    assert r.returncode == 64


# ------------------------------------------------------------------ docs

def test_docs_have_evidence_not_placeholders_and_citations():
    readme, demo, devpost = (p.read_text(encoding="utf-8") for p in DOCS)
    for text in (readme, demo, devpost):
        assert "FILL AFTER" not in text and "FILL:" not in text and "<REPO_URL>" not in text
        assert "docs/evidence/console-20261214-184429-x86_64.log" in text
    for text in (readme, devpost):
        assert "2611.38113" in text and "2612.14107" in text
    assert "Taming AI Agents with seL4" in readme
    assert "Apache" in readme and "Honesty / limits" in readme
    assert "docs/architecture.svg" in readme and (REPO / "docs" / "architecture.svg").is_file()
    assert "2:52" in demo and "Robotics & Medical" in devpost
    assert REPO_URL in devpost and REPO_URL in readme and "<YOUTUBE_URL>" in devpost
    assert "QNX SDP 8.0 (Education / non-commercial seat)" in devpost
    assert "Claude Code" in devpost and "reference implementation" in devpost
    assert "prototype" not in devpost.lower()


def test_every_quoted_console_line_is_verbatim_in_docs_evidence():
    r = subprocess.run([sys.executable, str(REPO / "scripts" / "check_evidence.py"), "-q"],
                       capture_output=True, text=True, cwd=REPO)
    assert r.returncode == 0, r.stdout + r.stderr
    assert " 0 missing, 0 placeholders left" in r.stdout


def test_evidence_logs_hold_no_host_paths():
    for p in (REPO / "docs" / "evidence").glob("*.log"):
        raw = p.read_bytes()
        assert b"/Users/" not in raw and b"/var/folders/" not in raw and b"b4-clone" not in raw, p.name


NEGATION = re.compile(r"\b(not|no|never|nothing|without|does not|isn't|out of scope)\b|n't", re.I)
SENSITIVE = re.compile(r"certif|ISO 26262|IEC 61508|IEC 62304|prevent|formal(ly)?\s+verif|secpol|"
                       r"latency|throughput|faster|slower|LLM on target|model on target", re.I)


@pytest.mark.parametrize("doc", DOCS + [REPO / "docs" / "architecture.svg"], ids=lambda p: p.name)
def test_docs_make_no_forbidden_claims(doc):
    """SPEC section 6: every sensitive term may appear only inside a negation."""
    text = doc.read_text(encoding="utf-8")
    # join soft-wrapped markdown lines so "not formal\n verification" is one sentence
    sentences = re.split(r"(?<=[.;:!?|])\s+|\n\s*\n|\n- ", re.sub(r"\n(?=[ \t]*[a-zA-Z(])", " ", text))
    bad = [s.strip() for s in sentences if SENSITIVE.search(s) and not NEGATION.search(s)]
    assert bad == [], bad
    assert not re.search(r"\bthe (first|only)\b", text, re.I)
    assert not re.search(r"\bprevents? prompt injection\b(?![\"'])", text.replace('"prevents prompt injection"', ""), re.I)
