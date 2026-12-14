"""Capability graph + transitive reachability + witness paths.

Graph semantics (SPEC section 3):

* nodes: agents, gates, actuators. Each agent appears twice internally:
    own(A)  - A acting with its own capabilities
    recv(A) - A handling a message someone else sent it
* own(A)  --send-->            recv(B)  if A declares send:B AND B.accepts_from has A
* recv(B) --relay/send-->      recv(C)  if B offers relay, B declares send:C, C accepts B
  (a relayed message keeps travelling; the receiver sees B's identity, so the
  accepts_from check is against B)
* own(A)  --<act>.<op>-->      gate(G)  if A declares <act>.<op> and G guards <act>
* recv(B) --relay/<act>.<op>-> gate(G)  same, if B offers relay (confused deputy)
* own(A)  --dev:<device>-->    actuator if A declares the raw device (gate bypass)
* recv(B) --relay/dev:...-->   actuator
* gate(G) --> actuator(G.guards)

A recv(B) node with no relay has no outgoing edges: B received the message but
does not act on it on the sender's behalf.

Reachability is a plain BFS, so cycles terminate. For every (untrusted source,
actuator) pair we return ALL shortest witness paths (capped) by walking the BFS
predecessor DAG.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

from .manifest import Issue, Manifest

MAX_WITNESSES_PER_PAIR = 16


@dataclass(frozen=True)
class Node:
    kind: str          # "agent" | "gate" | "actuator"
    name: str
    role: str = ""     # for agents: "own" | "recv"

    @property
    def label(self) -> str:
        return self.name

    def to_dict(self) -> dict:
        d = {"kind": self.kind, "name": self.name}
        if self.role:
            d["role"] = self.role
        return d


@dataclass(frozen=True)
class Edge:
    src: Node
    dst: Node
    label: str         # text shown on the arrow ("" for gate -> actuator)
    kind: str          # send | relay-send | cap | relay-cap | dev | relay-dev | guards
    fixes: tuple = ()  # manifest edits that would remove this edge

    @property
    def logical(self) -> tuple:
        """Key of the drawn edge this internal edge maps to (agent roles collapse)."""
        base = {"relay-send": "send", "relay-cap": "cap", "relay-dev": "dev"}.get(self.kind, self.kind)
        return (self.src.kind, self.src.name, self.dst.kind, self.dst.name, base)

    def to_dict(self) -> dict:
        return {"from": self.src.name, "to": self.dst.name, "label": self.label, "kind": self.kind}


@dataclass
class Witness:
    rule: str
    tag: str
    edges: list[Edge]

    @property
    def nodes(self) -> list[str]:
        if not self.edges:
            return []
        return [self.edges[0].src.name] + [e.dst.name for e in self.edges]

    def ascii(self) -> str:
        parts = [self.edges[0].src.name]
        for e in self.edges:
            arrow = f" --{e.label}--> " if e.label else " --> "
            parts.append(arrow + e.dst.name)
        return "".join(parts) + f"  [{self.tag}]"

    def fixes(self) -> list[str]:
        seen: list[str] = []
        for e in self.edges:
            for f in e.fixes:
                if f not in seen:
                    seen.append(f)
        return seen

    def to_dict(self) -> dict:
        return {"rule": self.rule, "tag": self.tag, "nodes": self.nodes,
                "edges": [e.to_dict() for e in self.edges], "ascii": self.ascii(), "fixes": self.fixes()}


@dataclass
class Graph:
    nodes: set[Node] = field(default_factory=set)
    adj: dict[Node, list[Edge]] = field(default_factory=dict)

    def add(self, e: Edge) -> None:
        self.nodes.update((e.src, e.dst))
        lst = self.adj.setdefault(e.src, [])
        for i, old in enumerate(lst):
            if old.dst == e.dst and old.kind == e.kind:
                # merge parallel edges (e.g. arm.move + arm.home -> "arm.move,arm.home",
                # relayed: "relay/arm.move,arm.home")
                prefix = "relay/" if old.label.startswith("relay/") else ""
                have = old.label[len(prefix):].split(",")
                new = e.label[len(prefix):]
                if new not in have:
                    lst[i] = Edge(old.src, old.dst, prefix + ",".join(have + [new]),
                                  old.kind, tuple(dict.fromkeys(old.fixes + e.fixes)))
                return
        lst.append(e)

    def edges(self) -> list[Edge]:
        return [e for lst in self.adj.values() for e in lst]

    def out(self, n: Node) -> list[Edge]:
        return self.adj.get(n, [])


def own(a: str) -> Node:
    return Node("agent", a, "own")


def recv(a: str) -> Node:
    return Node("agent", a, "recv")


def build_graph(m: Manifest) -> Graph:
    g = Graph()
    for ag in m.agents.values():
        g.nodes.add(own(ag.name))
    for gt in m.gates.values():
        g.nodes.add(Node("gate", gt.name))
    for act in m.actuators.values():
        g.nodes.add(Node("actuator", act.name))

    for gt in m.gates.values():
        if gt.guards in m.actuators:
            g.add(Edge(Node("gate", gt.name), Node("actuator", gt.guards), "", "guards"))

    for ag in m.agents.values():
        for c in ag.capabilities:
            if c.kind == "send":
                tgt = m.agents.get(c.target)
                if tgt is None or ag.name not in tgt.accepts_from or tgt.name == ag.name:
                    continue
                fx_send = (f"remove '{c.raw}' from {ag.name}.capabilities",
                           f"remove '{ag.name}' from {tgt.name}.accepts_from")
                g.add(Edge(own(ag.name), recv(tgt.name), "send", "send", fx_send))
                if ag.relays:
                    g.add(Edge(recv(ag.name), recv(tgt.name), "relay/send", "relay-send",
                               (f"drop 'relay' from {ag.name}.services",) + fx_send))
            elif c.kind == "actuate":
                gate = m.gate_for(c.target)
                if gate is None:
                    continue
                fx = (f"remove '{c.raw}' from {ag.name}.capabilities",)
                g.add(Edge(own(ag.name), Node("gate", gate.name), c.raw, "cap", fx))
                if ag.relays:
                    g.add(Edge(recv(ag.name), Node("gate", gate.name), "relay/" + c.raw, "relay-cap",
                               (f"drop 'relay' from {ag.name}.services",) + fx))
            elif c.kind == "dev":
                act = m.actuator_by_device(c.target)
                if act is None:
                    continue   # non-actuator device: no edge in this model
                fx = (f"remove '{c.raw}' from {ag.name}.capabilities (go through gate "
                      f"'{act.gate}' with '{act.name}.move')",)
                g.add(Edge(own(ag.name), Node("actuator", act.name), c.raw, "dev", fx))
                if ag.relays:
                    g.add(Edge(recv(ag.name), Node("actuator", act.name), "relay/" + c.raw, "relay-dev",
                               (f"drop 'relay' from {ag.name}.services",) + fx))
    return g


def bfs(g: Graph, src: Node) -> tuple[dict[Node, int], dict[Node, list[Edge]]]:
    dist = {src: 0}
    preds: dict[Node, list[Edge]] = {}
    q = deque([src])
    while q:
        n = q.popleft()
        for e in g.out(n):
            d = dist[n] + 1
            if e.dst not in dist:
                dist[e.dst] = d
                preds[e.dst] = [e]
                q.append(e.dst)
            elif dist[e.dst] == d:
                preds[e.dst].append(e)
    return dist, preds


def all_shortest_paths(g: Graph, src: Node, dst: Node, limit: int = MAX_WITNESSES_PER_PAIR) -> list[list[Edge]]:
    dist, preds = bfs(g, src)
    if dst not in dist or dst == src:
        return []
    out: list[list[Edge]] = []

    def walk(n: Node, suffix: list[Edge]) -> None:
        if len(out) >= limit:
            return
        if n == src:
            out.append(list(reversed(suffix)))
            return
        for e in preds.get(n, []):
            walk(e.src, suffix + [e])

    walk(dst, [])
    out.sort(key=lambda p: [(e.dst.name, e.label) for e in p])
    return out


def reachable(g: Graph, src: Node) -> set[Node]:
    return set(bfs(g, src)[0])


@dataclass
class CheckResult:
    manifest: Manifest
    graph: Graph
    issues: list[Issue]

    @property
    def errors(self) -> list[Issue]:
        return [i for i in self.issues if not i.is_warning]

    @property
    def warnings(self) -> list[Issue]:
        return [i for i in self.issues if i.is_warning]

    @property
    def ok(self) -> bool:
        return not self.errors

    @property
    def witnesses(self) -> list[Witness]:
        return [w for i in self.issues for w in i.paths]

    def allow_table(self) -> dict[str, list[tuple[str, list[str]]]]:
        """gate -> [(agent, ops)] as it will be compiled."""
        return allow_table(self.manifest)

    def reach_summary(self) -> dict[str, list[str]]:
        """agent -> sorted names of everything its own(A) node reaches (excluding itself)."""
        out = {}
        for ag in self.manifest.agents.values():
            names = {n.name for n in reachable(self.graph, own(ag.name)) if n != own(ag.name)}
            out[ag.name] = sorted(names)
        return out

    def to_dict(self) -> dict:
        m = self.manifest
        return {
            "manifest": m.filename,
            "manifest_sha256": m.sha256,
            "cell": m.cell,
            "ok": self.ok,
            "exit_code": 0 if self.ok else 2,
            "violations": [i.to_dict() for i in self.errors],
            "warnings": [i.to_dict() for i in self.warnings],
            "allow_table": {g: [{"agent": a, "uid": m.agents[a].uid, "ops": ops} for a, ops in rows]
                            for g, rows in self.allow_table().items()},
            "reach": self.reach_summary(),
            "graph": {"edges": [e.to_dict() for e in self.graph.edges()]},
        }


def allow_table(m: Manifest) -> dict[str, list[tuple[str, list[str]]]]:
    out: dict[str, list[tuple[str, list[str]]]] = {}
    for gt in m.gates.values():
        rows = []
        explicit = gt.allow
        for ag in sorted(m.agents.values(), key=lambda a: a.uid):
            ops = [c.op for c in ag.caps("actuate") if c.target == gt.guards]
            if explicit is not None:
                if ag.name in explicit and ops:
                    rows.append((ag.name, sorted(set(ops))))
            elif ops:
                rows.append((ag.name, sorted(set(ops))))
        out[gt.name] = rows
    return out


def check(m: Manifest) -> CheckResult:
    """Run every rule. Schema/R3 issues come from the loader; R1, R2, R4 here.

    If the manifest has SCHEMA/R3 errors we still build the graph from whatever
    parsed, so the user sees hidden paths too, but the result is never ok.
    """
    g = build_graph(m)
    issues = list(m.issues)

    # ---- R2: raw actuator device edges (gate bypass) --------------------------
    for ag in m.agents.values():
        for c in ag.caps("dev"):
            act = m.actuator_by_device(c.target)
            if act is None:
                continue
            gate = m.gates.get(act.gate)
            if gate is not None and ag.uid == gate.uid:
                continue  # SPEC: allowed only for the gate's own uid (also an R3 collision)
            e = next(x for x in g.out(own(ag.name)) if x.kind == "dev" and x.dst.name == act.name)
            w = Witness("R2", "GATE BYPASS", [e])
            issues.append(Issue("R2", f"gate bypass: agent '{ag.name}' holds raw device '{c.target}' of actuator "
                                      f"'{act.name}' instead of going through gate '{act.gate}'",
                                c.where, c.line, paths=[w], hint="; ".join(w.fixes())))

    # ---- R1: untrusted / ingesting agents must not reach any actuator ----------
    for ag in sorted(m.agents.values(), key=lambda a: a.uid):
        if not ag.untrusted:
            continue
        why = []
        if ag.trust == "untrusted":
            why.append("trust: untrusted")
        if ag.ingests:
            why.append("ingests: " + ", ".join(ag.ingests))
        for act in sorted(m.actuators.values(), key=lambda a: a.name):
            paths = all_shortest_paths(g, own(ag.name), Node("actuator", act.name))
            if not paths:
                continue
            ws = []
            for p in paths:
                via_agents = {e.dst.name for e in p if e.dst.kind == "agent"}
                tag = "HIDDEN PATH" if via_agents else (
                    "GATE BYPASS" if p[0].kind == "dev" else "UNTRUSTED DIRECT ACCESS")
                ws.append(Witness("R1", tag, p))
            hidden = any(w.tag == "HIDDEN PATH" for w in ws)
            fixes = []
            for w in ws:
                fixes += [f for f in w.fixes() if f not in fixes]
            msg = (f"{'hidden path' if hidden else 'untrusted actuation'}: agent '{ag.name}' "
                   f"({'; '.join(why)}) can reach actuator '{act.name}' "
                   f"({len(ws)} shortest path{'s' if len(ws) != 1 else ''}, {len(ws[0].edges)} hops)")
            issues.append(Issue("R1", msg, f"agents.{ag.name}", ag.line, paths=ws,
                                hint="cut any one edge: " + " | ".join(fixes)))

    # ---- R4: allow table must contain only trusted agents that declare the op ---
    for gt in m.gates.values():
        act = m.actuators.get(gt.guards)
        if act is None:
            continue
        declared = {ag.name for ag in m.agents.values() if any(c.target == act.name for c in ag.caps("actuate"))}
        allowed = set(gt.allow) if gt.allow is not None else declared
        for name in sorted(allowed):
            ag = m.agents.get(name)
            if ag is None:
                continue  # R3 already reported
            if ag.trust != "trusted":
                issues.append(Issue("R4", f"agent '{name}' is in gate '{gt.name}' allow table but is trust: {ag.trust}",
                                    f"agents.{name}.trust", ag.line,
                                    hint=f"remove '{act.name}.*' from {name}.capabilities or make it a trusted agent"))
            if name not in declared:
                issues.append(Issue("R4", f"agent '{name}' is listed in gates.{gt.name}.allow but does not declare "
                                          f"'{act.name}.move' (or another {act.name}.* op) directly",
                                    f"gates.{gt.name}.allow", gt.line))
        if gt.allow is not None:
            for name in sorted(declared - allowed):
                ag = m.agents[name]
                issues.append(Issue("R4", f"agent '{name}' declares an '{act.name}.*' capability but is not in "
                                          f"gates.{gt.name}.allow; the manifest must say what the gate will enforce",
                                    f"agents.{name}.capabilities", ag.line))

    order = {"SCHEMA": 0, "R3": 1, "R1": 2, "R2": 3, "R4": 4, "W": 9}
    issues.sort(key=lambda i: (order.get(i.rule, 5), i.line or 0, i.message))
    return CheckResult(m, g, issues)
