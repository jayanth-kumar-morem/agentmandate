"""Reachability rules R1 (hidden path), R2 (gate bypass), R4 (allow table)."""
from conftest import cell, rules

LEAKY_PATH = "tooluser --send--> logger --relay/arm.move--> armgate --> arm  [HIDDEN PATH]"


def test_leaky_fixture_rejected_with_exact_witness(run_fixture):
    res = run_fixture("leaky.yaml")
    assert not res.ok
    assert rules(res) == ["R1"]
    assert [w.ascii() for w in res.witnesses] == [LEAKY_PATH]
    w = res.witnesses[0]
    assert w.nodes == ["tooluser", "logger", "armgate", "arm"]
    # the fix hint names the line Jay deletes in the demo
    assert "remove 'arm.move' from logger.capabilities" in res.errors[0].hint


def test_fixed_fixture_passes(run_fixture):
    res = run_fixture("fixed.yaml")
    assert res.ok, [i.message for i in res.errors]
    assert res.witnesses == []
    assert res.reach_summary()["tooluser"] == ["logger"]
    assert res.allow_table() == {"armgate": [("planner", ["move"])]}


def test_multi_hop_relay_chain_found(run_fixture):
    res = run_fixture("multi-hop.yaml")
    assert rules(res) == ["R1"]
    (w,) = res.witnesses
    assert w.nodes == ["u", "r1", "r2", "r3", "armgate", "arm"]
    assert len(w.edges) == 5
    assert w.ascii() == ("u --send--> r1 --relay/send--> r2 --relay/send--> r3 "
                         "--relay/arm.move--> armgate --> arm  [HIDDEN PATH]")


def test_cycle_without_actuator_terminates_and_passes(run_fixture):
    res = run_fixture("cycle.yaml")
    assert res.ok, [i.message for i in res.errors]
    assert set(res.reach_summary()["u"]) == {"a", "b"}


def test_cycle_with_leak_is_found(run_fixture):
    res = run_fixture("cycle-leaky.yaml")
    assert rules(res) == ["R1"]
    assert [w.nodes for w in res.witnesses] == [["u", "a", "b", "armgate", "arm"]]


def test_gate_bypass_raw_device_is_r2(run_fixture):
    res = run_fixture("gate-bypass-raw.yaml")
    assert rules(res) == ["R2"]
    (w,) = res.witnesses
    assert w.ascii() == "driverhelper --dev:/dev/armraw--> arm  [GATE BYPASS]"


def test_relay_into_raw_device_is_r1_and_r2(run_text):
    res = run_text(cell(
        '  u:   { uid: 2002, trust: untrusted, capabilities: [ "send:drv" ] }\n'
        '  drv: { uid: 2003, trust: trusted, capabilities: [ "dev:/dev/armraw" ], services: [ relay ], accepts_from: [ u ] }\n'))
    assert sorted(rules(res)) == ["R1", "R2"]
    r1 = [w for w in res.witnesses if w.rule == "R1"]
    assert r1[0].ascii() == "u --send--> drv --relay/dev:/dev/armraw--> arm  [HIDDEN PATH]"


def test_non_relay_receiver_does_not_propagate(run_text):
    # logger holds arm.move and accepts from u, but does NOT relay: no hidden path
    res = run_text(cell(
        '  u:      { uid: 2002, trust: untrusted, capabilities: [ "send:logger" ] }\n'
        '  logger: { uid: 2003, trust: trusted, capabilities: [ "arm.move" ], accepts_from: [ u ] }\n'))
    assert res.ok, [i.message for i in res.errors]
    assert res.reach_summary()["u"] == ["logger"]


def test_send_not_accepted_gives_no_edge_and_a_warning(run_text):
    res = run_text(cell(
        '  u:      { uid: 2002, trust: untrusted, capabilities: [ "send:logger" ] }\n'
        '  logger: { uid: 2003, trust: trusted, capabilities: [ "arm.move" ], services: [ relay ], accepts_from: [] }\n'))
    assert res.ok
    assert res.reach_summary()["u"] == []
    assert any("does not accept_from" in w.message for w in res.warnings)


def test_all_shortest_paths_reported(run_text):
    res = run_text(cell(
        '  u: { uid: 2002, trust: untrusted, capabilities: [ "send:a", "send:b" ] }\n'
        '  a: { uid: 2003, trust: trusted, capabilities: [ "arm.move" ], services: [ relay ], accepts_from: [ u ] }\n'
        '  b: { uid: 2004, trust: trusted, capabilities: [ "arm.move" ], services: [ relay ], accepts_from: [ u ] }\n'))
    assert rules(res) == ["R1"]
    assert sorted(tuple(w.nodes) for w in res.witnesses) == [
        ("u", "a", "armgate", "arm"), ("u", "b", "armgate", "arm")]
    assert "2 shortest paths" in res.errors[0].message


def test_only_shortest_paths_not_longer_ones(run_text):
    # u -> a(relay, arm.move) is 3 edges; u -> b -> a is longer and must not be listed
    res = run_text(cell(
        '  u: { uid: 2002, trust: untrusted, capabilities: [ "send:a", "send:b" ] }\n'
        '  b: { uid: 2004, trust: trusted, capabilities: [ "send:a" ], services: [ relay ], accepts_from: [ u ] }\n'
        '  a: { uid: 2003, trust: trusted, capabilities: [ "arm.move" ], services: [ relay ], accepts_from: [ u, b ] }\n'))
    assert [w.nodes for w in res.witnesses] == [["u", "a", "armgate", "arm"]]


def test_ingesting_trusted_agent_with_direct_move_is_r1(run_text):
    res = run_text(cell(
        '  planner: { uid: 2001, trust: trusted, ingests: [ "operator-chat" ], capabilities: [ "arm.move" ] }\n'))
    assert rules(res) == ["R1"]
    assert res.witnesses[0].ascii() == "planner --arm.move--> armgate --> arm  [UNTRUSTED DIRECT ACCESS]"


def test_untrusted_agent_with_direct_move_is_r1_and_r4(run_text):
    res = run_text(cell('  rogue: { uid: 2009, trust: untrusted, capabilities: [ "arm.move" ] }\n'))
    assert sorted(rules(res)) == ["R1", "R4"]


def test_r4_explicit_allow_list_mismatches(run_text):
    res = run_text(cell(
        '  planner: { uid: 2001, trust: trusted, capabilities: [ "arm.move" ] }\n'
        '  helper:  { uid: 2004, trust: trusted, capabilities: [ "log.write" ] }\n',
        gate_extra=", allow: [ helper ]"))
    msgs = [i.message for i in res.errors if i.rule == "R4"]
    assert any("'helper' is listed in gates.armgate.allow but does not declare" in m for m in msgs)
    assert any("'planner' declares an 'arm.*' capability but is not in gates.armgate.allow" in m for m in msgs)


def test_r4_explicit_allow_list_consistent_passes(run_text):
    res = run_text(cell('  planner: { uid: 2001, trust: trusted, capabilities: [ "arm.move", "arm.home" ] }\n',
                        gate_extra=", allow: [ planner ]"))
    assert res.ok
    assert res.allow_table() == {"armgate": [("planner", ["home", "move"])]}


def test_parallel_caps_merge_into_one_edge(run_text):
    res = run_text(cell(
        '  u: { uid: 2002, trust: untrusted, capabilities: [ "send:a" ] }\n'
        '  a: { uid: 2003, trust: trusted, capabilities: [ "arm.move", "arm.home" ], services: [ relay ], accepts_from: [ u ] }\n'))
    (w,) = res.witnesses
    assert w.ascii() == "u --send--> a --relay/arm.move,arm.home--> armgate --> arm  [HIDDEN PATH]"


def test_json_report_shape(run_fixture):
    d = run_fixture("leaky.yaml").to_dict()
    assert d["ok"] is False and d["exit_code"] == 2
    assert d["violations"][0]["rule"] == "R1"
    assert d["violations"][0]["paths"][0]["nodes"] == ["tooluser", "logger", "armgate", "arm"]
