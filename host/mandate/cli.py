"""mandate -- check | compile | build | graph | dash | selftest

Exit codes: 0 = manifest passes / command succeeded
            2 = manifest REJECTED (any SCHEMA/R1-R4 violation): build refused
            1 = usage or I/O error (file missing, build script failed, ...)
            build only: 3 = QNX SDP not installed, 4 = docker/toolchain image unavailable,
                        5 = qcc/mkqnximage failed (see scripts/build_image.sh)
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from . import __version__
from . import compile as comp
from . import render
from .manifest import ManifestIOError, load_manifest
from .reach import CheckResult, check

EXIT_OK, EXIT_ERR, EXIT_REJECT = 0, 1, 2
REPO_ROOT = Path(__file__).resolve().parents[2]


class _Style:
    def __init__(self, enabled: bool):
        self.on = enabled

    def _w(self, code: str, s: str) -> str:
        return f"\033[{code}m{s}\033[0m" if self.on else s

    def red(self, s): return self._w("1;31", s)
    def green(self, s): return self._w("1;32", s)
    def yellow(self, s): return self._w("33", s)
    def dim(self, s): return self._w("2", s)
    def bold(self, s): return self._w("1", s)


def _style(args) -> _Style:
    want = not getattr(args, "no_color", False) and "NO_COLOR" not in os.environ
    return _Style(want and sys.stdout.isatty())


def _run_check(path: str) -> CheckResult:
    return check(load_manifest(path))


def _print_report(res: CheckResult, st: _Style, out=None) -> None:
    out = sys.stdout if out is None else out
    m = res.manifest
    w = lambda s="": print(s, file=out)
    w(f"cell: {m.cell or '?'}   agents: {len(m.agents)}   gates: {len(m.gates)}   actuators: {len(m.actuators)}"
      f"   ({m.filename}, sha256 {m.sha256[:12]})")
    if res.ok:
        w(st.green("PASS") + " - no untrusted agent can reach an actuator through any declared chain")
    else:
        n = len(res.errors)
        w(st.red(f"REJECTED - {n} violation{'s' if n != 1 else ''}, build refused"))
    for i in res.errors:
        w()
        w(st.red(f"[{i.rule}]") + f" {i.message}")
        w("     " + st.dim(i.location(m.filename)))
        for p in i.paths:
            w("     " + st.red(p.ascii()))
        if i.hint:
            w("     fix: " + i.hint)
    for i in res.warnings:
        w(st.yellow("[warning] ") + i.message + "  " + st.dim(i.location(m.filename)))
    if res.ok or not any(e.rule == "SCHEMA" for e in res.errors):
        w()
        w("reachability (exhaustive over the declared manifest):")
        reach = res.reach_summary()
        width = max((len(a) for a in m.agents), default=0)
        for ag in sorted(m.agents.values(), key=lambda a: a.uid):
            tag = "untrusted" if ag.untrusted else "trusted"
            acts = [n for n in reach[ag.name] if n in m.actuators]
            r = ", ".join(reach[ag.name]) or "nothing"
            mark = ""
            if ag.untrusted:
                mark = st.red("  <- reaches actuator") if acts else st.green("  ok: no actuator")
            w(f"  {ag.name:<{width}}  uid {ag.uid:<5} {tag:<9}  reaches: {r}{mark}")
        for g, rows in res.allow_table().items():
            who = ", ".join(f"{a}(uid {m.agents[a].uid})" for a, _ in rows) or "nobody"
            w(f"  gate {g} allow table: {who}")


def cmd_check(args) -> int:
    st = _style(args)
    res = _run_check(args.manifest)
    if args.json:
        print(json.dumps(res.to_dict(), indent=2, sort_keys=True))
    else:
        _print_report(res, st)
    if not args.no_graph:
        out = Path(args.out)
        out.mkdir(parents=True, exist_ok=True)
        (out / "graph.svg").write_text(render.svg(res), encoding="utf-8")
        (out / "graph.html").write_text(render.html(res), encoding="utf-8")
        if not args.json:
            print()
            print(f"graph: {out / 'graph.html'}" + ("  (witness path drawn in red)" if not res.ok else ""))
    return EXIT_OK if res.ok else EXIT_REJECT


def cmd_compile(args) -> int:
    st = _style(args)
    res = _run_check(args.manifest)
    if not res.ok:
        _print_report(res, st, out=sys.stderr)
        removed = comp.clear_enforcement_files(args.out)
        out = Path(args.out)
        out.mkdir(parents=True, exist_ok=True)
        (out / "graph.svg").write_text(render.svg(res), encoding="utf-8")
        (out / "graph.html").write_text(render.html(res), encoding="utf-8")
        print(st.red("compile refused: manifest rejected; no enforcement artefacts written"), file=sys.stderr)
        if removed:
            print("removed stale: " + ", ".join(removed), file=sys.stderr)
        print(f"graph: {out / 'graph.html'}", file=sys.stderr)
        return EXIT_REJECT
    c = comp.compile_result(res, bin_dir=args.bin_dir, gen_dir=args.gen_dir)
    written = comp.write(c, args.out)
    print(f"mandate compile {args.manifest} -> {args.out}/   " + st.green("check PASS"))
    for line in c.summary:
        print("  " + line)
    print("wrote:")
    for p in written:
        print(f"  {p}  ({Path(p).stat().st_size} bytes)")
    return EXIT_OK


def cmd_build(args) -> int:
    """check -> (refuse, exit 2, nothing written to out/) -> scripts/build_image.sh.

    build_image.sh owns compile -> SDP/docker checks -> assemble -> qcc -> mkqnximage
    and its exit codes: 0 ok, 1 error, 2 refused, 3 SDP not installed,
    4 docker/toolchain image unavailable, 5 target/image build failed.
    """
    st = _style(args)
    gen = Path(args.generated).resolve() if args.generated else REPO_ROOT / "generated"
    res = _run_check(args.manifest)
    if not res.ok:
        _print_report(res, st, out=sys.stderr)
        removed = comp.clear_enforcement_files(gen)
        if removed:
            print("removed stale: " + ", ".join(removed), file=sys.stderr)
        print(st.red("build refused: manifest rejected; no image produced"), file=sys.stderr)
        return EXIT_REJECT
    script = REPO_ROOT / "scripts" / "build_image.sh"
    if not script.exists():
        print(f"error: {script} not found", file=sys.stderr)
        return EXIT_ERR
    cmd = ["bash", str(script), "--manifest", str(Path(args.manifest).resolve()), "--arch", args.arch,
           "--generated", str(gen)]
    if args.image_out:
        cmd += ["--out", str(Path(args.image_out).resolve())]
    if args.stage_only:
        cmd.append("--stage-only")
    print("+ " + " ".join(cmd), flush=True)
    env = dict(os.environ, AM_PYTHON=sys.executable)
    r = subprocess.run(cmd, cwd=REPO_ROOT, env=env)
    return r.returncode if r.returncode in (0, 1, 2, 3, 4, 5) else EXIT_ERR


def cmd_graph(args) -> int:
    res = _run_check(args.manifest)
    if args.ascii:
        print(render.ascii_graph(res))
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "graph.svg").write_text(render.svg(res), encoding="utf-8")
    (out / "graph.html").write_text(render.html(res), encoding="utf-8")
    print(f"graph: {out / 'graph.svg'}  {out / 'graph.html'}  ({'PASS' if res.ok else 'REJECTED'})")
    if args.open:
        _open_in_browser(out / "graph.html")
    return EXIT_OK


def _open_in_browser(path: Path) -> None:
    """Open a local file in the default browser. AM_NO_OPEN=1 only prints the URI
    (tests, headless runs, scripted demo dry-runs)."""
    _open_in_browser_uri(path.resolve().as_uri())


def _open_in_browser_uri(uri: str) -> None:
    if os.environ.get("AM_NO_OPEN"):
        print(f"open: {uri}  (AM_NO_OPEN set; not launching a browser)", flush=True)
        return
    import webbrowser
    ok = webbrowser.open(uri)
    print(f"open: {uri}" + ("" if ok else "  (no browser found; open it manually)"), flush=True)


def cmd_dash(args) -> int:
    from . import dash
    res = _run_check(args.manifest)
    return dash.run(args, res, REPO_ROOT)


def cmd_selftest(args) -> int:
    from .selftest import run
    ok, lines = run()
    for line in lines:
        print(line)
    return EXIT_OK if ok else EXIT_ERR


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="mandate", description="AgentMandate: one capability manifest, checked on the "
                                "host for hidden agent->actuator paths, compiled into QNX run-time enforcement.")
    p.add_argument("--version", action="version", version=f"mandate {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp, out=True):
        sp.add_argument("manifest", help="cell manifest (YAML, schema v1)")
        sp.add_argument("--no-color", action="store_true", help="disable ANSI colour")
        if out:
            sp.add_argument("--out", default="generated", help="output directory (default: generated)")

    sp = sub.add_parser("check", help="check a manifest; exit 2 and draw the witness path if rejected")
    common(sp)
    sp.add_argument("--json", action="store_true", help="machine-readable report on stdout")
    sp.add_argument("--no-graph", action="store_true", help="do not write graph.svg/graph.html")
    sp.set_defaults(fn=cmd_check)

    sp = sub.add_parser("compile", help="check, then emit generated/ artefacts")
    common(sp)
    sp.add_argument("--bin-dir", default="target/build/x86_64",
                    help="where target binaries live, as written into buildfile.snippet")
    sp.add_argument("--gen-dir", default="generated",
                    help="where generated tables live, as written into buildfile.snippet")
    sp.set_defaults(fn=cmd_compile)

    sp = sub.add_parser("build", help="check + compile + image (scripts/build_image.sh); "
                                      "exit 2 refused, 3 SDP not installed")
    common(sp, out=False)
    sp.add_argument("--arch", default="x86_64", choices=["x86_64", "aarch64le"])
    sp.add_argument("--generated", default=None, help="generated/ directory (default: <repo>/generated)")
    sp.add_argument("--image-out", default=None, help="image output directory (default: <repo>/out)")
    sp.add_argument("--stage-only", action="store_true",
                    help="stop after rendering image templates (no SDP/docker); never produces an image")
    sp.set_defaults(fn=cmd_build)

    sp = sub.add_parser("graph", help="write graph.svg/graph.html (works for rejected manifests too)")
    common(sp)
    sp.add_argument("--ascii", action="store_true", help="also print the graph as text")
    sp.add_argument("--open", action="store_true", help="open graph.html in the default browser")
    sp.set_defaults(fn=cmd_graph)

    sp = sub.add_parser("dash", help="split-screen page: manifest graph + live gate decisions from the QEMU "
                                     "console log (127.0.0.1 only; --once writes a static snapshot)")
    sp.add_argument("manifest", nargs="?", default=str(REPO_ROOT / "examples" / "cell.yaml"),
                    help="cell manifest for the graph (default: examples/cell.yaml)")
    src = sp.add_mutually_exclusive_group()
    src.add_argument("--log", help="console log to read (re-read on every poll)")
    src.add_argument("--follow", action="store_true",
                     help="follow the newest logs/console-*.log (default when --log is not given)")
    sp.add_argument("--once", action="store_true", help="write <out>/dash.html once and exit (no server)")
    sp.add_argument("--out", default="generated", help="snapshot directory for --once (default: generated)")
    sp.add_argument("--generated", default=None,
                    help="compiled tables for the uid map and expected hashes (default: <repo>/generated)")
    sp.add_argument("--port", type=int, default=0, help="port on 127.0.0.1 (default: 0 = a free port)")
    sp.add_argument("--timeout", type=float, default=0, help="stop serving after SEC seconds (default: never)")
    sp.add_argument("--open", action="store_true", help="open the page in the default browser")
    sp.add_argument("--no-color", action="store_true", help=argparse.SUPPRESS)
    sp.set_defaults(fn=cmd_dash)

    sp = sub.add_parser("selftest", help="run the built-in host self-test (no files needed)")
    sp.set_defaults(fn=cmd_selftest)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.fn(args)
    except ManifestIOError as e:
        print(f"error: {e}", file=sys.stderr)
        return EXIT_ERR


if __name__ == "__main__":
    sys.exit(main())
