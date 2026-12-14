"""B4a: manifest -> image pipeline glue, tested without any QNX tooling.

Nothing here runs qcc, mkqnximage, qemu or docker: the SDP-missing path is the
real behaviour on a machine without the SDP, the qemu tests use --dry-run or
the no-image refusal, and preflight skips the docker probe.
"""
import os
import subprocess
import sys

import pytest
from conftest import REPO

from mandate.cli import main

LEAKY = str(REPO / "examples" / "cell-leaky.yaml")
FIXED = str(REPO / "examples" / "cell.yaml")
SDP_MSG = "SDP not installed: run scripts/toolchain/install_sdp.sh (needs myQNX licence)"
BUILD = REPO / "scripts" / "build_image.sh"
RUNQ = REPO / "scripts" / "run_qemu.sh"
PREFLIGHT = REPO / "scripts" / "toolchain" / "preflight.sh"
INSTALL = REPO / "scripts" / "toolchain" / "install_sdp.sh"
ENVSH = REPO / "scripts" / "toolchain" / "env.sh"


def sh(args, env=None, **kw):
    e = dict(os.environ, NO_COLOR="1", AM_PYTHON=sys.executable)
    e.update(env or {})
    return subprocess.run(["bash", *map(str, args)], capture_output=True, text=True, env=e, cwd=REPO, **kw)


@pytest.fixture
def no_sdp(tmp_path, monkeypatch):
    path = tmp_path / "no-sdp-here"
    monkeypatch.setenv("QNX_SDP_HOST", str(path))
    return path


# ------------------------------------------------------------------ mandate build

def test_mandate_build_leaky_exits_2_and_creates_no_out(tmp_path, capfd):
    out, gen = tmp_path / "out", tmp_path / "gen"
    rc = main(["build", LEAKY, "--image-out", str(out), "--generated", str(gen), "--no-color"])
    err = capfd.readouterr().err
    assert rc == 2
    assert "tooluser --send--> logger --relay/arm.move--> armgate --> arm  [HIDDEN PATH]" in err
    assert "build refused: manifest rejected; no image produced" in err
    assert not out.exists()
    assert not (gen / "allow.tbl").exists()


def test_mandate_build_fixed_exits_3_without_sdp(tmp_path, capfd, no_sdp):
    out, gen = tmp_path / "out", tmp_path / "gen"
    rc = main(["build", FIXED, "--image-out", str(out), "--generated", str(gen), "--no-color"])
    cap = capfd.readouterr()
    assert rc == 3
    assert SDP_MSG in cap.err
    assert not out.exists()                      # nothing written to out/ before the SDP check
    assert (gen / "allow.tbl").exists()          # check + compile did run


def test_build_image_script_leaky_exits_2(tmp_path):
    r = sh([BUILD, "--manifest", LEAKY, "--out", tmp_path / "out", "--generated", tmp_path / "gen"])
    assert r.returncode == 2, r.stdout + r.stderr
    assert "build refused" in r.stderr
    assert not (tmp_path / "out").exists()


def test_build_image_script_fixed_exits_3_without_sdp(tmp_path, no_sdp):
    r = sh([BUILD, "--manifest", FIXED, "--out", tmp_path / "out", "--generated", tmp_path / "gen"])
    assert r.returncode == 3, r.stdout + r.stderr
    assert r.stderr.strip().endswith(SDP_MSG)
    assert not (tmp_path / "out").exists()


def test_build_stage_only_renders_but_is_not_an_image(tmp_path, no_sdp):
    out = tmp_path / "out"
    r = sh([BUILD, "--manifest", FIXED, "--out", out, "--generated", tmp_path / "gen", "--stage-only"])
    assert r.returncode == 0, r.stdout + r.stderr
    dest = out / "x86_64"
    assert (dest / "STAGED-NOT-AN-IMAGE.txt").read_text().startswith("STAGED ONLY")
    assert (dest / "image-src" / "local" / "snippets" / "ifs_files.custom").exists()
    assert not list(dest.glob("ifs*")) and not (dest / "BUILDINFO").exists()
    # binaries are referenced by their container path
    assert "armgate=/work/target/build/x86_64/armgate" in (dest / "image-src" / "agentmandate.build").read_text()
    # and run_qemu refuses to boot a staged directory
    q = sh([RUNQ, "--image-dir", dest])
    assert q.returncode == 66 and "staged templates only" in q.stderr


def test_build_compile_paths_point_into_container(tmp_path, no_sdp):
    gen = REPO / "generated"
    before = {p.name: p.read_bytes() for p in gen.glob("*")} if gen.exists() else {}
    try:
        r = sh([BUILD, "--manifest", FIXED, "--out", tmp_path / "out", "--stage-only"])
        assert r.returncode == 0, r.stderr
        snippet = (gen / "buildfile.snippet").read_text()
        assert "allow.tbl=/work/generated/allow.tbl" in snippet
        assert "armgate=/work/target/build/x86_64/armgate" in snippet
    finally:   # leave the developer's generated/ as it was
        for p in gen.glob("*"):
            if p.name in before:
                p.write_bytes(before[p.name])


# ------------------------------------------------------------------ run_qemu

def test_run_qemu_refuses_without_image(tmp_path):
    logs = REPO / "logs"
    before = set(logs.glob("console-*")) if logs.exists() else set()
    r = sh([RUNQ, "--image-dir", tmp_path / "empty"])
    assert r.returncode == 66
    assert "no image in" in r.stderr and "mandate build" in r.stderr
    after = set(logs.glob("console-*")) if logs.exists() else set()
    assert after == before          # refused before any console log is opened (qemu never started)


@pytest.mark.parametrize("arch,expect", [
    # x86_64 args booted SDP 8.0 mkqnximage output in T1e; both mirror mkqnximage qemu/runimage
    ("x86_64", ["qemu-system-x86_64", "-cpu max", "-nographic", "-no-reboot",
                "-device virtio-net-pci,netdev=net0", "-device virtio-rng-pci,rng=rng0",
                "-drive file={d}/disk-qemu.vmdk,if=ide,id=drv0", "-kernel {d}/ifs.bin"]),
    ("aarch64", ["qemu-system-aarch64", "-machine virt-4.2 -cpu cortex-a57", "-device virtio-net-device",
                 "-device virtio-blk-device,drive=drv0", "-device virtio-rng-device,rng=rng0",
                 "-kernel {d}/ifs.bin"]),
])
def test_run_qemu_dry_run_command(tmp_path, arch, expect):
    (tmp_path / "ifs.bin").write_bytes(b"")          # placeholders: dry-run only builds the command line
    (tmp_path / "disk-qemu.vmdk").write_bytes(b"")
    r = sh([RUNQ, "--arch", arch, "--image-dir", tmp_path, "--dry-run"])
    assert r.returncode == 0, r.stderr
    for piece in expect:
        assert piece.format(d=tmp_path) in r.stdout, (piece, r.stdout)


# ------------------------------------------------------------------ toolchain scripts

def _fake_home(tmp_path, mode=0o600, installer=True):
    home = tmp_path / "home"
    (home / "Downloads").mkdir(parents=True)
    (home / "qnx-secrets").mkdir()
    if installer:
        (home / "Downloads" / "qnx-setup-2.0.0-linux.run").write_bytes(b"#!/bin/sh\n")
    sec = home / "qnx-secrets" / "myqnx.env"
    sec.write_text("MYQNX_USER=demo.user@example.invalid\nMYQNX_PASSWORD=s3cr3t-Pa55\n")
    sec.chmod(mode)
    return home


def test_preflight_reports_six_items_and_no_secrets(tmp_path):
    home = _fake_home(tmp_path)
    r = sh([PREFLIGHT], env={"HOME": str(home), "AM_PREFLIGHT_SKIP_DOCKER": "1",
                             "QNX_SDP_HOST": str(home / "qnx800"), "QNX_LIC_HOST": str(home / ".qnx")})
    assert r.returncode == 1
    for label in ("installer present", "secrets file present", "~/.qnx licence present", "~/qnx800 present",
                  "docker up", "qemu present"):
        assert label in r.stdout
    assert "installer present          yes" in r.stdout
    assert "secrets file present       yes" in r.stdout and "(mode 600)" in r.stdout
    assert "s3cr3t" not in r.stdout + r.stderr and "demo.user" not in r.stdout + r.stderr
    assert "PREFLIGHT: NOT READY" in r.stdout


def test_install_sdp_without_installer_exits_2(tmp_path):
    home = _fake_home(tmp_path, installer=False)
    r = sh([INSTALL, "--dry-run"], env={"HOME": str(home)})
    assert r.returncode == 2 and "no QSC Linux installer found" in r.stderr


def test_install_sdp_rejects_world_readable_secrets(tmp_path):
    home = _fake_home(tmp_path, mode=0o644)
    r = sh([INSTALL, "--dry-run"], env={"HOME": str(home)})
    assert r.returncode == 2 and "chmod 600" in r.stderr


def test_install_sdp_dry_run_never_prints_secrets_or_creates_dirs(tmp_path):
    home = _fake_home(tmp_path)
    r = sh([INSTALL, "--dry-run"], env={"HOME": str(home)})
    assert r.returncode == 0, r.stderr
    out = r.stdout + r.stderr
    assert "s3cr3t" not in out and "demo.user" not in out
    assert "-v agentmandate-qsc:/root/qnx" in out and "/installers:ro" in out and "/secrets:ro" in out
    # fixed machine identity so the myQNX licence activation survives fresh containers (T1c)
    assert "--hostname agentmandate-qsc --mac-address 02:42:ac:11:00:aa" in out
    assert "-v " + str(home / ".qnx") + ":/root/.qnx" in out
    assert not (home / "qnx800").exists() and not (home / ".qnx").exists()


def test_install_sdp_activate_needs_licence_key_line(tmp_path):
    home = _fake_home(tmp_path)
    r = sh([INSTALL, "--dry-run", "--activate"], env={"HOME": str(home)})
    assert r.returncode == 2 and "no QNX_LICENSE_KEY= line" in r.stderr
    sec = home / "qnx-secrets" / "myqnx.env"
    sec.write_text(sec.read_text() + "QNX_LICENSE_KEY=AAAA-BBBB-CCCC-DDDD-EEEE\n")
    r = sh([INSTALL, "--dry-run", "--activate"], env={"HOME": str(home)})
    assert r.returncode == 0, r.stderr
    out = r.stdout + r.stderr
    assert "AAAA-BBBB" not in out and "s3cr3t" not in out and "AM_CLT_ACTIVATE=1" in out


def test_env_sh_refuses_without_sdp(tmp_path):
    r = sh([ENVSH, "true"], env={"QNX_SDP_HOST": str(tmp_path / "none")})
    assert r.returncode == 3 and SDP_MSG in r.stderr
    assert not (tmp_path / "none").exists()
