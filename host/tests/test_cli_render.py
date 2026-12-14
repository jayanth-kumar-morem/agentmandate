"""CLI exit codes/output and the self-contained HTML/SVG renderer."""
import json
import re
import xml.etree.ElementTree as ET

from conftest import FIXTURES, REPO

from mandate.cli import main
from mandate.compile import GENERATED_FILES

LEAKY = str(REPO / "examples" / "cell-leaky.yaml")
FIXED = str(REPO / "examples" / "cell.yaml")
PATH = "tooluser --send--> logger --relay/arm.move--> armgate --> arm  [HIDDEN PATH]"


def test_cli_check_leaky_exit_2_prints_path(tmp_path, capsys):
    rc = main(["check", LEAKY, "--out", str(tmp_path), "--no-color"])
    out = capsys.readouterr().out
    assert rc == 2
    assert "REJECTED" in out and PATH in out
    assert (tmp_path / "graph.html").exists() and (tmp_path / "graph.svg").exists()


def test_cli_check_fixed_exit_0(tmp_path, capsys):
    assert main(["check", FIXED, "--out", str(tmp_path), "--no-color"]) == 0
    assert "PASS" in capsys.readouterr().out


def test_cli_check_json(tmp_path, capsys):
    rc = main(["check", LEAKY, "--json", "--no-graph"])
    d = json.loads(capsys.readouterr().out)
    assert rc == 2 and d["ok"] is False
    assert d["violations"][0]["paths"][0]["ascii"] == PATH


def test_cli_missing_file_exit_1(capsys):
    assert main(["check", "/nonexistent/cell.yaml", "--no-graph"]) == 1
    assert "cannot read manifest" in capsys.readouterr().err


def test_cli_compile_writes_every_file(tmp_path, capsys):
    assert main(["compile", FIXED, "--out", str(tmp_path), "--no-color"]) == 0
    for name in GENERATED_FILES:
        assert (tmp_path / name).stat().st_size > 0, name
    out = capsys.readouterr().out
    assert "allow uid 2001 (planner)" in out and "allow.tbl sha256=" in out


def test_cli_compile_leaky_refuses_and_clears_stale(tmp_path, capsys):
    assert main(["compile", FIXED, "--out", str(tmp_path)]) == 0
    assert (tmp_path / "allow.tbl").exists()
    assert main(["compile", LEAKY, "--out", str(tmp_path)]) == 2
    for name in ("allow.tbl", "allow.sha256", "accepts_from.tbl", "startup-agents.sh", "buildfile.snippet"):
        assert not (tmp_path / name).exists(), name
    assert "compile refused" in capsys.readouterr().err


def test_cli_build_refuses_leaky(tmp_path, capsys):
    out = tmp_path / "out"
    assert main(["build", LEAKY, "--image-out", str(out), "--generated", str(tmp_path / "gen")]) == 2
    assert "no image produced" in capsys.readouterr().err
    assert not out.exists()


def test_cli_selftest(capsys):
    assert main(["selftest"]) == 0
    assert "PASS 4/4" in capsys.readouterr().out


def test_graph_html_is_self_contained_and_marks_path(tmp_path):
    main(["check", LEAKY, "--out", str(tmp_path), "--no-color"])
    html = (tmp_path / "graph.html").read_text()
    assert html.startswith("<!doctype html>")
    # nothing that would fetch over the network or from other files
    assert not re.search(r"https?://", html)
    assert not re.search(r"<(link|img|iframe|object|embed)\b", html, re.I)
    assert not re.search(r"<script[^>]*\bsrc=", html, re.I)
    assert "@import" not in html and "url(http" not in html
    assert "<style>" in html and "<svg" in html
    # the witness edges and nodes are drawn hot (red)
    hot_edges = re.findall(r'<path class="am-edge am-hot"[^>]*data-from="([^"]+)"[^>]*data-to="([^"]+)"', html)
    assert set(hot_edges) == {("tooluser", "logger"), ("logger", "armgate"), ("armgate", "arm")}
    assert ('class="am-edge" data-kind="cap" data-from="planner"' in html)  # planner edge stays grey
    report = re.search(r'<script type="application/json" id="am-report">(.*?)</script>', html, re.S).group(1)
    assert json.loads(report)["violations"][0]["rule"] == "R1"


def test_graph_svg_is_valid_xml(tmp_path):
    main(["graph", str(FIXTURES / "multi-hop.yaml"), "--out", str(tmp_path)])
    root = ET.parse(tmp_path / "graph.svg").getroot()
    assert root.tag == "{http://www.w3.org/2000/svg}svg"
    names = {g.get("data-name") for g in root.iter("{http://www.w3.org/2000/svg}g") if g.get("data-name")}
    assert names == {"planner", "u", "r1", "r2", "r3", "armgate", "arm"}


def test_graph_ascii(capsys, tmp_path):
    main(["graph", LEAKY, "--ascii", "--out", str(tmp_path)])
    out = capsys.readouterr().out
    assert "tooluser (uid 2002, untrusted, ingests external-documents)" in out
    assert "[R1] " + PATH in out
