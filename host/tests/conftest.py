from pathlib import Path

import pytest

from mandate.manifest import load_manifest, load_manifest_text
from mandate.reach import check

FIXTURES = Path(__file__).parent / "fixtures"
REPO = Path(__file__).resolve().parents[2]

HEADER = """version: 1
cell: test-cell
actuators:
  arm: { device: /dev/armraw, gate: armgate, bounds: { joints: 6, min_deg: -170, max_deg: 170, max_step_deg: 15 } }
gates:
  armgate: { path: /dev/arm, uid: 1500, guards: arm%s }
agents:
"""


def cell(agents: str, gate_extra: str = "") -> str:
    """Build a manifest from an agents: block (each line indented two spaces)."""
    return HEADER % gate_extra + agents


@pytest.fixture
def run_text():
    def _run(text: str, name: str = "inline.yaml"):
        return check(load_manifest_text(text, name))
    return _run


@pytest.fixture
def run_fixture():
    def _run(name: str):
        return check(load_manifest(FIXTURES / name))
    return _run


def rules(res) -> list[str]:
    return [i.rule for i in res.errors]
