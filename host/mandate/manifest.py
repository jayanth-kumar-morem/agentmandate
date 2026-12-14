"""Load and validate an AgentMandate capability manifest (cell.yaml, schema v1).

The loader walks PyYAML's composed node tree itself (instead of yaml.safe_load)
so that every value keeps the line it came from. Errors therefore point at
"cell.yaml:14 agents.logger.capabilities[1]" rather than at nothing.

Schema / reference problems are reported as Issues with rule "SCHEMA" (shape of
the document) or "R3" (undeclared reference, duplicate uid, uid colliding with a
gate uid, uid < 1000). Reachability rules (R1, R2, R4) live in reach.py.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

SCHEMA_VERSION = 1
MIN_UID = 1000
MAX_UID = 2**31 - 1
TRUST_LEVELS = ("trusted", "untrusted")
SERVICES = ("relay",)
# Operations on an actuator that cause motion. "<actuator>.<op>" is an
# actuating capability and becomes an edge to the actuator's gate.
ACTUATOR_OPS = ("move", "home")
NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,30}$")
DEV_RE = re.compile(r"^/dev/[A-Za-z0-9_./-]+$")


class ManifestIOError(Exception):
    """The manifest file could not be read at all (missing, unreadable)."""


@dataclass
class Issue:
    rule: str                 # "SCHEMA", "R1".."R4", or "W" for a warning
    message: str
    where: str = ""           # dotted YAML path, e.g. agents.logger.capabilities[1]
    line: int | None = None
    paths: list = field(default_factory=list)   # reach.Witness objects (R1/R2)
    hint: str = ""

    @property
    def is_warning(self) -> bool:
        return self.rule == "W"

    def location(self, filename: str = "") -> str:
        loc = filename
        if self.line is not None:
            loc = f"{loc}:{self.line}" if loc else f"line {self.line}"
        if self.where:
            loc = f"{loc}  {self.where}" if loc else self.where
        return loc

    def to_dict(self) -> dict:
        d = {"rule": self.rule, "message": self.message, "where": self.where, "line": self.line}
        if self.hint:
            d["hint"] = self.hint
        if self.paths:
            d["paths"] = [p.to_dict() for p in self.paths]
        return d


@dataclass
class Bounds:
    joints: int
    min_deg: int
    max_deg: int
    max_step_deg: int


@dataclass
class Actuator:
    name: str
    device: str
    gate: str
    bounds: Bounds
    line: int | None = None


@dataclass
class Gate:
    name: str
    path: str
    uid: int
    gid: int
    guards: str
    allow: list[str] | None = None      # explicit allow list; None = derived
    line: int | None = None


@dataclass
class Capability:
    raw: str
    kind: str                 # "actuate" | "send" | "dev" | "opaque"
    target: str = ""          # actuator name / agent name / device path
    op: str = ""              # for actuate
    where: str = ""
    line: int | None = None


@dataclass
class Agent:
    name: str
    uid: int
    gid: int
    trust: str
    ingests: list[str]
    capabilities: list[Capability]
    services: list[str]
    accepts_from: list[str]
    binary: str
    line: int | None = None
    accepts_lines: dict[str, int | None] = field(default_factory=dict)

    @property
    def untrusted(self) -> bool:
        """R1 source: declared untrusted OR ingests anything external."""
        return self.trust == "untrusted" or bool(self.ingests)

    @property
    def relays(self) -> bool:
        return "relay" in self.services

    def caps(self, kind: str) -> list[Capability]:
        return [c for c in self.capabilities if c.kind == kind]


@dataclass
class Manifest:
    filename: str
    sha256: str
    version: int | None = None
    cell: str = ""
    actuators: dict[str, Actuator] = field(default_factory=dict)
    gates: dict[str, Gate] = field(default_factory=dict)
    agents: dict[str, Agent] = field(default_factory=dict)
    issues: list[Issue] = field(default_factory=list)

    @property
    def errors(self) -> list[Issue]:
        return [i for i in self.issues if not i.is_warning]

    @property
    def warnings(self) -> list[Issue]:
        return [i for i in self.issues if i.is_warning]

    def gate_for(self, actuator: str) -> Gate | None:
        a = self.actuators.get(actuator)
        return self.gates.get(a.gate) if a else None

    def actuator_by_device(self, device: str) -> Actuator | None:
        for a in self.actuators.values():
            if a.device == device:
                return a
        return None

    def gate_by_path(self, path: str) -> Gate | None:
        for g in self.gates.values():
            if g.path == path:
                return g
        return None


# --------------------------------------------------------------------------- #
# YAML -> python with line numbers
# --------------------------------------------------------------------------- #

def _fmt_path(path: tuple) -> str:
    out = ""
    for p in path:
        if isinstance(p, int):
            out += f"[{p}]"
        else:
            out += ("." if out else "") + str(p)
    return out


class _Lined:
    """Result of the line-preserving YAML conversion."""

    def __init__(self) -> None:
        self.lines: dict[tuple, int] = {}
        self.issues: list[Issue] = []

    def line(self, path: tuple) -> int | None:
        while path:
            if path in self.lines:
                return self.lines[path]
            path = path[:-1]
        return self.lines.get(())


def _convert(loader: yaml.SafeLoader, node: yaml.Node, path: tuple, ctx: _Lined) -> Any:
    ctx.lines[path] = node.start_mark.line + 1
    if isinstance(node, yaml.MappingNode):
        out: dict = {}
        for k_node, v_node in node.value:
            if not isinstance(k_node, yaml.ScalarNode):
                ctx.issues.append(Issue("SCHEMA", "mapping keys must be plain scalars",
                                        _fmt_path(path), k_node.start_mark.line + 1))
                continue
            key = loader.construct_object(k_node, deep=True)
            key = str(key)
            if key == "<<":
                ctx.issues.append(Issue("SCHEMA", "YAML merge keys (<<) are not supported",
                                        _fmt_path(path), k_node.start_mark.line + 1))
                continue
            if key in out:
                ctx.issues.append(Issue("R3", f"duplicate key '{key}' (YAML would silently keep only the last one)",
                                        _fmt_path(path + (key,)), k_node.start_mark.line + 1))
            out[key] = _convert(loader, v_node, path + (key,), ctx)
            # point the key's path at the key line (more useful than the value line)
            ctx.lines[path + (key,)] = k_node.start_mark.line + 1
        return out
    if isinstance(node, yaml.SequenceNode):
        return [_convert(loader, v, path + (i,), ctx) for i, v in enumerate(node.value)]
    return loader.construct_object(node, deep=True)


def parse_yaml_with_lines(text: str) -> tuple[Any, _Lined]:
    ctx = _Lined()
    loader = yaml.SafeLoader(text)
    try:
        node = loader.get_single_node()
        data = None if node is None else _convert(loader, node, (), ctx)
    finally:
        loader.dispose()
    return data, ctx


# --------------------------------------------------------------------------- #
# Schema validation
# --------------------------------------------------------------------------- #

class _V:
    """Small helper that records issues with line numbers."""

    def __init__(self, ctx: _Lined, issues: list[Issue]):
        self.ctx = ctx
        self.issues = issues

    def err(self, rule: str, msg: str, path: tuple, hint: str = "") -> None:
        self.issues.append(Issue(rule, msg, _fmt_path(path), self.ctx.line(path), hint=hint))

    def warn(self, msg: str, path: tuple) -> None:
        self.issues.append(Issue("W", msg, _fmt_path(path), self.ctx.line(path)))

    def mapping(self, obj: Any, path: tuple, required: dict, optional: dict) -> dict | None:
        if not isinstance(obj, dict):
            self.err("SCHEMA", f"expected a mapping, got {_tname(obj)}", path)
            return None
        for k in obj:
            if k not in required and k not in optional:
                known = ", ".join(list(required) + list(optional))
                self.err("SCHEMA", f"unknown key '{k}' (known keys: {known})", path + (k,))
        for k in required:
            if k not in obj:
                self.err("SCHEMA", f"missing required key '{k}'", path)
        return obj

    def int_(self, obj: dict, key: str, path: tuple, default: int | None = None) -> int | None:
        if key not in obj:
            return default
        v = obj[key]
        if isinstance(v, bool) or not isinstance(v, int):
            self.err("SCHEMA", f"'{key}' must be an integer, got {_tname(v)}", path + (key,))
            return None
        return v

    def str_(self, obj: dict, key: str, path: tuple, default: str | None = None) -> str | None:
        if key not in obj:
            return default
        v = obj[key]
        if not isinstance(v, str) or not v:
            self.err("SCHEMA", f"'{key}' must be a non-empty string, got {_tname(v)}", path + (key,))
            return None
        return v

    def strlist(self, obj: dict, key: str, path: tuple) -> list[tuple[str, tuple]]:
        """Returns [(value, path)] for each valid string item."""
        if key not in obj or obj[key] is None:
            return []
        v = obj[key]
        if not isinstance(v, list):
            self.err("SCHEMA", f"'{key}' must be a list of strings, got {_tname(v)}", path + (key,))
            return []
        out = []
        for i, item in enumerate(v):
            p = path + (key, i)
            if not isinstance(item, str) or not item:
                self.err("SCHEMA", f"'{key}' items must be non-empty strings, got {_tname(item)}", p)
                continue
            out.append((item, p))
        return out


def _tname(v: Any) -> str:
    if v is None:
        return "nothing (null)"
    if isinstance(v, bool):
        return f"boolean {v}"
    if isinstance(v, dict):
        return "a mapping"
    if isinstance(v, list):
        return "a list"
    return f"{type(v).__name__} {v!r}"


def _parse_capability(raw: str, where: str, line: int | None) -> Capability:
    if raw.startswith("send:"):
        return Capability(raw, "send", target=raw[5:], where=where, line=line)
    if raw.startswith("dev:"):
        return Capability(raw, "dev", target=raw[4:], where=where, line=line)
    if "." in raw:
        head, _, op = raw.partition(".")
        if op in ACTUATOR_OPS:
            return Capability(raw, "actuate", target=head, op=op, where=where, line=line)
    return Capability(raw, "opaque", where=where, line=line)


def load_manifest(path: str | Path) -> Manifest:
    p = Path(path)
    try:
        raw = p.read_bytes()
    except OSError as e:
        raise ManifestIOError(f"cannot read manifest {p}: {e.strerror or e}") from e
    return load_manifest_text(raw.decode("utf-8", errors="replace"), str(p), raw)


def load_manifest_text(text: str, filename: str = "<string>", raw: bytes | None = None) -> Manifest:
    raw = text.encode("utf-8") if raw is None else raw
    m = Manifest(filename=filename, sha256=hashlib.sha256(raw).hexdigest())
    try:
        data, ctx = parse_yaml_with_lines(text)
    except yaml.YAMLError as e:
        mark = getattr(e, "problem_mark", None) or getattr(e, "context_mark", None)
        line = mark.line + 1 if mark is not None else None
        problem = getattr(e, "problem", None) or str(e)
        m.issues.append(Issue("SCHEMA", f"YAML syntax error: {problem}", "", line))
        return m
    m.issues.extend(ctx.issues)
    _validate(m, data, ctx)
    return m


def _validate(m: Manifest, data: Any, ctx: _Lined) -> None:
    v = _V(ctx, m.issues)
    root = ()
    top = v.mapping(data, root, {"version": 1, "cell": 1, "actuators": 1, "gates": 1, "agents": 1}, {})
    if top is None:
        return
    m.version = v.int_(top, "version", root)
    if m.version is not None and m.version != SCHEMA_VERSION:
        v.err("SCHEMA", f"unsupported schema version {m.version} (this checker understands version {SCHEMA_VERSION})",
              ("version",))
    m.cell = v.str_(top, "cell", root) or ""

    for section in ("actuators", "gates", "agents"):
        if section in top and (not isinstance(top[section], dict) or not top[section]):
            v.err("SCHEMA", f"'{section}' must be a non-empty mapping of name -> definition", (section,))

    # ---- actuators ----
    for name, body in (top.get("actuators") or {}).items() if isinstance(top.get("actuators"), dict) else []:
        p = ("actuators", name)
        if not NAME_RE.match(name):
            v.err("SCHEMA", f"actuator name '{name}' must match {NAME_RE.pattern}", p)
        b = v.mapping(body, p, {"device": 1, "gate": 1, "bounds": 1}, {})
        if b is None:
            continue
        device = v.str_(b, "device", p)
        if device and not DEV_RE.match(device):
            v.err("SCHEMA", f"device '{device}' must be a /dev/ path", p + ("device",))
        gate = v.str_(b, "gate", p)
        bounds = None
        bp = p + ("bounds",)
        bb = v.mapping(b.get("bounds"), bp, {"joints": 1, "min_deg": 1, "max_deg": 1, "max_step_deg": 1}, {}) \
            if "bounds" in b else None
        if bb is not None:
            vals = [v.int_(bb, k, bp) for k in ("joints", "min_deg", "max_deg", "max_step_deg")]
            if all(x is not None for x in vals):
                bounds = Bounds(*vals)  # type: ignore[arg-type]
                if not 1 <= bounds.joints <= 32:
                    v.err("SCHEMA", "bounds.joints must be between 1 and 32", bp + ("joints",))
                if bounds.min_deg >= bounds.max_deg:
                    v.err("SCHEMA", "bounds.min_deg must be < bounds.max_deg", bp + ("min_deg",))
                if bounds.max_step_deg <= 0:
                    v.err("SCHEMA", "bounds.max_step_deg must be > 0", bp + ("max_step_deg",))
        if device and gate and bounds:
            m.actuators[name] = Actuator(name, device, gate, bounds, ctx.line(p))

    # ---- gates ----
    for name, body in (top.get("gates") or {}).items() if isinstance(top.get("gates"), dict) else []:
        p = ("gates", name)
        if not NAME_RE.match(name):
            v.err("SCHEMA", f"gate name '{name}' must match {NAME_RE.pattern}", p)
        b = v.mapping(body, p, {"path": 1, "uid": 1, "guards": 1}, {"gid": 1, "allow": 1})
        if b is None:
            continue
        gpath = v.str_(b, "path", p)
        if gpath and not DEV_RE.match(gpath):
            v.err("SCHEMA", f"gate path '{gpath}' must be a /dev/ path", p + ("path",))
        uid = v.int_(b, "uid", p)
        gid = v.int_(b, "gid", p, default=uid)
        guards = v.str_(b, "guards", p)
        allow = None
        if "allow" in b:
            allow = [x for x, _ in v.strlist(b, "allow", p)]
        if gpath and uid is not None and gid is not None and guards:
            m.gates[name] = Gate(name, gpath, uid, gid, guards, allow, ctx.line(p))

    # ---- agents ----
    for name, body in (top.get("agents") or {}).items() if isinstance(top.get("agents"), dict) else []:
        p = ("agents", name)
        if not NAME_RE.match(name):
            v.err("SCHEMA", f"agent name '{name}' must match {NAME_RE.pattern} (it becomes a binary and table token)", p)
        b = v.mapping(body, p, {"uid": 1, "trust": 1},
                      {"gid": 1, "ingests": 1, "capabilities": 1, "services": 1, "accepts_from": 1, "binary": 1})
        if b is None:
            continue
        uid = v.int_(b, "uid", p)
        gid = v.int_(b, "gid", p, default=uid)
        trust = v.str_(b, "trust", p)
        if trust is not None and trust not in TRUST_LEVELS:
            v.err("SCHEMA", f"trust must be one of {', '.join(TRUST_LEVELS)}, got '{trust}'", p + ("trust",))
            trust = None
        ingests = [x for x, _ in v.strlist(b, "ingests", p)]
        caps = [_parse_capability(x, _fmt_path(cp), ctx.line(cp)) for x, cp in v.strlist(b, "capabilities", p)]
        services = []
        for s, sp in v.strlist(b, "services", p):
            if s not in SERVICES:
                v.err("SCHEMA", f"unknown service '{s}' (known: {', '.join(SERVICES)})", sp)
            else:
                services.append(s)
        acc = v.strlist(b, "accepts_from", p)
        binary = v.str_(b, "binary", p, default=name) or name
        if uid is not None and gid is not None and trust is not None:
            m.agents[name] = Agent(name, uid, gid, trust, ingests, caps, services,
                                   [x for x, _ in acc], binary, ctx.line(p),
                                   accepts_lines={x: ctx.line(ap) for x, ap in acc})

    _check_references(m, v)


def _check_references(m: Manifest, v: _V) -> None:
    """R3: undeclared references, duplicate uids, uid collisions, uid < 1000."""
    # names must be unique across kinds (they share one graph namespace)
    seen: dict[str, str] = {}
    for kind, table in (("actuator", m.actuators), ("gate", m.gates), ("agent", m.agents)):
        for name in table:
            if name in seen:
                v.err("R3", f"name '{name}' is used by both {seen[name]} and {kind}", (kind + "s", name))
            seen[name] = kind

    # actuator <-> gate wiring
    for a in m.actuators.values():
        g = m.gates.get(a.gate)
        if g is None:
            v.err("R3", f"actuator '{a.name}' names undeclared gate '{a.gate}'", ("actuators", a.name, "gate"))
        elif g.guards != a.name:
            v.err("R3", f"actuator '{a.name}' names gate '{a.gate}' but that gate guards '{g.guards}'",
                  ("actuators", a.name, "gate"))
    for g in m.gates.values():
        a = m.actuators.get(g.guards)
        if a is None:
            v.err("R3", f"gate '{g.name}' guards undeclared actuator '{g.guards}'", ("gates", g.name, "guards"))
        elif a.gate != g.name:
            v.err("R3", f"gate '{g.name}' guards '{a.name}' but that actuator names gate '{a.gate}'",
                  ("gates", g.name, "guards"))
        for who in g.allow or []:
            if who not in m.agents:
                v.err("R3", f"gate '{g.name}' allow list names undeclared agent '{who}'", ("gates", g.name, "allow"))
    paths: dict[str, str] = {}
    for a in m.actuators.values():
        paths.setdefault(a.device, f"actuators.{a.name}.device")
    for g in m.gates.values():
        if g.path in paths:
            v.err("R3", f"gate path '{g.path}' is already used by {paths[g.path]}", ("gates", g.name, "path"))
        paths.setdefault(g.path, f"gates.{g.name}.path")

    # uids
    gate_uids = {g.uid: g.name for g in m.gates.values()}
    for g in m.gates.values():
        if g.uid < MIN_UID or g.uid > MAX_UID:
            v.err("R3", f"gate '{g.name}' uid {g.uid} must be >= {MIN_UID}", ("gates", g.name, "uid"))
        if g.gid != g.uid and (g.gid < MIN_UID or g.gid > MAX_UID):
            v.err("R3", f"gate '{g.name}' gid {g.gid} must be >= {MIN_UID}", ("gates", g.name, "gid"))
    if len(gate_uids) != len(m.gates):
        dup = sorted({g.uid for g in m.gates.values() if [x.uid for x in m.gates.values()].count(g.uid) > 1})
        v.err("R3", f"gates share uid(s) {dup}", ("gates",))
    by_uid: dict[int, str] = {}
    for ag in m.agents.values():
        p = ("agents", ag.name, "uid")
        if ag.uid < MIN_UID or ag.uid > MAX_UID:
            v.err("R3", f"agent '{ag.name}' uid {ag.uid} must be >= {MIN_UID} (no system/root uids for agents)", p)
        if ag.gid != ag.uid and (ag.gid < MIN_UID or ag.gid > MAX_UID):
            v.err("R3", f"agent '{ag.name}' gid {ag.gid} must be >= {MIN_UID}", ("agents", ag.name, "gid"))
        if ag.uid in gate_uids:
            v.err("R3", f"agent '{ag.name}' uid {ag.uid} collides with gate '{gate_uids[ag.uid]}' uid", p,
                  hint="an agent running as the gate uid could open the raw device directly")
        if ag.uid in by_uid:
            v.err("R3", f"agent '{ag.name}' uid {ag.uid} duplicates agent '{by_uid[ag.uid]}'", p,
                  hint="the gate identifies callers by uid; two agents sharing one are indistinguishable")
        else:
            by_uid[ag.uid] = ag.name

    # agent references
    for ag in m.agents.values():
        for who in ag.accepts_from:
            if who not in m.agents:
                v.issues.append(Issue("R3", f"agent '{ag.name}' accepts_from undeclared agent '{who}'",
                                      f"agents.{ag.name}.accepts_from", ag.accepts_lines.get(who)))
            elif who == ag.name:
                v.issues.append(Issue("R3", f"agent '{ag.name}' lists itself in accepts_from",
                                      f"agents.{ag.name}.accepts_from", ag.accepts_lines.get(who)))
        for c in ag.capabilities:
            if c.kind == "send":
                if c.target not in m.agents:
                    m.issues.append(Issue("R3", f"capability '{c.raw}' names undeclared agent '{c.target}'",
                                          c.where, c.line))
                elif c.target == ag.name:
                    m.issues.append(Issue("R3", f"capability '{c.raw}': an agent cannot send to itself",
                                          c.where, c.line))
                elif ag.name not in m.agents[c.target].accepts_from:
                    m.issues.append(Issue("W", f"'{c.raw}' declared but '{c.target}' does not accept_from "
                                               f"'{ag.name}' (the receiver will drop these messages; no edge)",
                                          c.where, c.line))
            elif c.kind == "actuate":
                if c.target not in m.actuators:
                    m.issues.append(Issue("R3", f"capability '{c.raw}' names undeclared actuator '{c.target}'",
                                          c.where, c.line))
            elif c.kind == "dev":
                if not DEV_RE.match(c.target):
                    m.issues.append(Issue("SCHEMA", f"capability '{c.raw}' must name a /dev/ path", c.where, c.line))
                elif m.gate_by_path(c.target) is not None:
                    g = m.gate_by_path(c.target)
                    m.issues.append(Issue("R3", f"capability '{c.raw}' opens gate '{g.name}' directly; declare "
                                                f"'{g.guards}.move' instead so the allow table and the check agree",
                                          c.where, c.line))
        if ag.relays and not ag.accepts_from:
            m.issues.append(Issue("W", f"agent '{ag.name}' offers relay but accepts_from is empty (nobody can use it)",
                                  f"agents.{ag.name}.services", ag.line))
