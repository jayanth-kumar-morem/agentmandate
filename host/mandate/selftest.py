"""`mandate selftest`: a quick, file-free sanity check of the checker and compiler.
(The full suite is the pytest suite under host/tests.)
"""
from __future__ import annotations

from .compile import compile_result, verify_table
from .manifest import load_manifest_text
from .reach import check

_BASE = """
version: 1
cell: selftest
actuators:
  arm: { device: /dev/armraw, gate: armgate, bounds: { joints: 6, min_deg: -170, max_deg: 170, max_step_deg: 15 } }
gates:
  armgate: { path: /dev/arm, uid: 1500, guards: arm }
agents:
  planner:  { uid: 2001, trust: trusted,   capabilities: [ "arm.move" ] }
  tooluser: { uid: 2002, trust: untrusted, ingests: [ "external-documents" ], capabilities: [ "send:logger" ] }
  logger:   { uid: 2003, trust: trusted,   capabilities: [ "log.write"%s ], services: [ relay ], accepts_from: [ tooluser, planner ] }
"""
LEAKY = _BASE % ', "arm.move"'
FIXED = _BASE % ""
EXPECTED = "tooluser --send--> logger --relay/arm.move--> armgate --> arm  [HIDDEN PATH]"


def run() -> tuple[bool, list[str]]:
    results: list[tuple[str, bool]] = []
    leaky = check(load_manifest_text(LEAKY, "selftest-leaky"))
    results.append(("leaky manifest is rejected", not leaky.ok))
    results.append(("leaky witness is " + EXPECTED, [w.ascii() for w in leaky.witnesses] == [EXPECTED]))
    fixed = check(load_manifest_text(FIXED, "selftest-fixed"))
    results.append(("fixed manifest passes", fixed.ok))
    ok_tbl = False
    if fixed.ok:
        c = compile_result(fixed)
        ok_tbl = verify_table(c.files["allow.tbl"])[0] and "allow armgate 2001 2001 planner move" in c.files["allow.tbl"]
    results.append(("allow.tbl digest verifies and allows only planner", ok_tbl))
    lines = [f"  {'ok  ' if r else 'FAIL'} {name}" for name, r in results]
    passed = sum(r for _, r in results)
    lines.append(f"mandate selftest: {'PASS' if passed == len(results) else 'FAIL'} {passed}/{len(results)}")
    return passed == len(results), lines
