"""Schema validation and R3 (undeclared references, uid rules), with line numbers."""
from conftest import FIXTURES, cell, rules


def test_unknown_references_are_r3_with_lines(run_fixture):
    res = run_fixture("unknown-ref.yaml")
    assert rules(res) == ["R3", "R3", "R3"]
    lines = (FIXTURES / "unknown-ref.yaml").read_text().splitlines()
    found = set()
    for i in res.errors:
        token = next(t for t in ("amr", "ghost", "phantom") if f"'{t}'" in i.message)
        found.add(token)
        # the reported line really contains the offending token
        assert i.line is not None and token in lines[i.line - 1], (i.message, i.line)
    assert found == {"amr", "ghost", "phantom"}


def test_duplicate_uid_is_r3(run_text):
    res = run_text(cell('  a: { uid: 2001, trust: trusted }\n  b: { uid: 2001, trust: trusted }\n'))
    assert rules(res) == ["R3"]
    assert "duplicates agent 'a'" in res.errors[0].message
    assert res.errors[0].line == 9


def test_uid_colliding_with_gate_is_r3(run_text):
    res = run_text(cell('  a: { uid: 1500, trust: trusted }\n'))
    assert rules(res) == ["R3"]
    assert "collides with gate 'armgate'" in res.errors[0].message


def test_uid_below_1000_is_r3(run_text):
    res = run_text(cell('  a: { uid: 0, trust: trusted }\n'))
    assert rules(res) == ["R3"]
    assert "must be >= 1000" in res.errors[0].message


def test_unknown_key_reports_line(run_text):
    res = run_text(cell('  a: { uid: 2001, trust: trusted }\n  b:\n    uid: 2002\n    trust: trusted\n    capabilites: [ "x" ]\n'))
    (i,) = res.errors
    assert i.rule == "SCHEMA" and "unknown key 'capabilites'" in i.message
    assert i.line == 12 and i.where == "agents.b.capabilites"


def test_missing_required_and_wrong_types(run_text):
    res = run_text(cell('  a: { trust: maybe }\n  b: { uid: "2002", trust: trusted }\n'))
    msgs = " | ".join(i.message for i in res.errors)
    assert "missing required key 'uid'" in msgs
    assert "trust must be one of trusted, untrusted" in msgs
    assert "'uid' must be an integer" in msgs
    assert set(rules(res)) == {"SCHEMA"}


def test_unsupported_version(run_text):
    res = run_text(cell('  a: { uid: 2001, trust: trusted }\n').replace("version: 1", "version: 2"))
    assert any("unsupported schema version 2" in i.message for i in res.errors)


def test_yaml_syntax_error_has_line(run_text):
    res = run_text("version: 1\ncell: x\nagents:\n  a: { uid: 2001, trust: trusted\n  b: 1\n")
    (i,) = res.errors
    assert i.rule == "SCHEMA" and i.message.startswith("YAML syntax error") and i.line is not None


def test_duplicate_agent_key_is_caught(run_text):
    res = run_text(cell('  a: { uid: 2001, trust: trusted }\n  a: { uid: 2002, trust: trusted }\n'))
    assert any(i.rule == "R3" and "duplicate key 'a'" in i.message and i.line == 9 for i in res.errors)


def test_gate_actuator_wiring_mismatch(run_text):
    text = cell('  a: { uid: 2001, trust: trusted }\n').replace("guards: arm", "guards: leg")
    res = run_text(text)
    assert any("guards undeclared actuator 'leg'" in i.message for i in res.errors)


def test_dev_capability_on_gate_path_is_rejected(run_text):
    res = run_text(cell('  a: { uid: 2001, trust: trusted, capabilities: [ "dev:/dev/arm" ] }\n'))
    assert rules(res) == ["R3"]
    assert "declare 'arm.move' instead" in res.errors[0].message


def test_self_send_and_self_accept_rejected(run_text):
    res = run_text(cell('  a: { uid: 2001, trust: trusted, capabilities: [ "send:a" ], accepts_from: [ a ] }\n'))
    assert sorted(rules(res)) == ["R3", "R3"]


def test_empty_document(run_text):
    res = run_text("")
    assert not res.ok and rules(res) == ["SCHEMA"]
