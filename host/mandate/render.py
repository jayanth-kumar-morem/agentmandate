"""Render a CheckResult: ASCII for the terminal, SVG, and one self-contained HTML
page (inline CSS + inline SVG, no scripts, no external fetches) with every
witness path drawn in red. When the manifest passes, the authorised actuation
paths (allow-table agent -> gate -> actuator) are drawn in green.
"""
from __future__ import annotations

import html as _html
import json
from dataclasses import dataclass

from .reach import CheckResult, Edge

NODE_W = 244
NODE_H = 62
COL_PITCH = 404
ROW_PITCH = 104
MARGIN_X = 40
TOP = 92

RED = "#dc2626"
GREEN = "#059669"
DASH = "\u2014"
GREY = "#6b7280"


def esc(s: object) -> str:
    return _html.escape(str(s), quote=True)


# --------------------------------------------------------------------------- #
# ASCII
# --------------------------------------------------------------------------- #

def _node_desc(res: CheckResult, kind: str, name: str) -> str:
    m = res.manifest
    if kind == "agent":
        a = m.agents[name]
        bits = [f"uid {a.uid}", a.trust]
        if a.ingests:
            bits.append("ingests " + ",".join(a.ingests))
        if a.relays:
            bits.append("relay")
        return f"{name} ({', '.join(bits)})"
    if kind == "gate":
        g = m.gates[name]
        return f"{name} (gate {g.path}, uid {g.uid})"
    a = m.actuators[name]
    return f"{name} (actuator {a.device})"


def drawn_edges(res: CheckResult) -> list[Edge]:
    """Edges as drawn: agent roles collapsed, relay edges folded onto the agent's own edge."""
    seen: dict[tuple, Edge] = {}
    for e in res.graph.edges():
        if e.src.role == "recv":
            continue
        seen.setdefault(e.logical, e)
    return sorted(seen.values(), key=lambda e: (e.src.kind != "agent", e.src.name, e.dst.name))


def authorised_edges(res: CheckResult) -> set[tuple]:
    """Drawn edges on an authorised actuation path: agent in a gate's allow table
    --arm.move--> gate, and that gate --> its actuator."""
    out: set[tuple] = set()
    table = res.allow_table()
    for e in drawn_edges(res):
        if e.kind == "cap" and e.src.kind == "agent" and e.dst.kind == "gate":
            if any(a == e.src.name for a, _ in table.get(e.dst.name, [])):
                out.add(e.logical)
        elif e.kind == "guards" and table.get(e.src.name):
            out.add(e.logical)
    return out


def rejected_sends(res: CheckResult) -> list[tuple[str, str]]:
    m = res.manifest
    out = []
    for ag in m.agents.values():
        for c in ag.caps("send"):
            t = m.agents.get(c.target)
            if t is not None and ag.name not in t.accepts_from and t.name != ag.name:
                out.append((ag.name, t.name))
    return sorted(out)


def ascii_graph(res: CheckResult) -> str:
    m = res.manifest
    lines = [f"cell {m.cell}  ({m.filename})"]
    edges = drawn_edges(res)
    srcs = sorted({(e.src.kind, e.src.name) for e in edges} |
                  {("agent", a) for a in m.agents},
                  key=lambda kn: ({"agent": 0, "gate": 1, "actuator": 2}[kn[0]],
                                  m.agents[kn[1]].uid if kn[0] == "agent" else 0, kn[1]))
    descs = {kn: _node_desc(res, *kn) for kn in srcs}
    w = max(len(d) for d in descs.values())
    for kn in srcs:
        outs = [e for e in edges if (e.src.kind, e.src.name) == kn]
        if not outs:
            lines.append(f"  {descs[kn]:<{w}}  (no outgoing edges)")
        for i, e in enumerate(outs):
            arrow = f"--{e.label}-->" if e.label else "-->"
            left = descs[kn] if i == 0 else ""
            lines.append(f"  {left:<{w}}  {arrow} {e.dst.name}")
    for a, b in rejected_sends(res):
        lines.append(f"  (declared send:{b} from {a} is not accepted by {b}: no edge)")
    ws = res.witnesses
    if ws:
        lines.append("witness paths:")
        for wi in ws:
            lines.append(f"  [{wi.rule}] {wi.ascii()}")
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# Layout
# --------------------------------------------------------------------------- #

@dataclass
class Box:
    kind: str
    name: str
    col: int
    x: float = 0
    y: float = 0


def layout(res: CheckResult) -> dict[tuple[str, str], Box]:
    m = res.manifest
    edges = drawn_edges(res)
    agents = sorted(m.agents.values(), key=lambda a: (a.untrusted, a.uid))
    sends = [(e.src.name, e.dst.name) for e in edges if e.kind == "send"]
    incoming = {a.name: 0 for a in agents}
    for _, d in sends:
        incoming[d] = incoming.get(d, 0) + 1
    layer: dict[str, int] = {}

    def bfs(starts: list[str]) -> None:
        q = list(starts)
        for s in starts:
            layer.setdefault(s, 0)
        while q:
            n = q.pop(0)
            for s, d in sends:
                if s == n and d not in layer:
                    layer[d] = layer[n] + 1
                    q.append(d)

    bfs([a.name for a in agents if incoming[a.name] == 0])
    for a in agents:                      # pure cycles with no source
        if a.name not in layer:
            bfs([a.name])
    last = max(layer.values(), default=0)
    boxes: dict[tuple[str, str], Box] = {}
    for a in agents:
        boxes[("agent", a.name)] = Box("agent", a.name, layer[a.name])
    for g in sorted(m.gates.values(), key=lambda g: g.name):
        boxes[("gate", g.name)] = Box("gate", g.name, last + 1)
    for a in sorted(m.actuators.values(), key=lambda a: a.name):
        boxes[("actuator", a.name)] = Box("actuator", a.name, last + 2)

    preds: dict[tuple[str, str], list[tuple[str, str]]] = {}
    for e in edges:
        preds.setdefault((e.dst.kind, e.dst.name), []).append((e.src.kind, e.src.name))

    ncols = last + 3
    order = [k for k in boxes]           # stable original order
    for col in range(ncols):
        members = [k for k in order if boxes[k].col == col]
        if col == 0:
            desired = {k: TOP + i * ROW_PITCH for i, k in enumerate(members)}
        else:
            desired = {}
            for i, k in enumerate(members):
                ys = [boxes[p].y for p in preds.get(k, []) if boxes[p].col < col]
                desired[k] = sum(ys) / len(ys) if ys else float("inf")
        members.sort(key=lambda k: (desired[k], order.index(k)))
        y_next = TOP
        for k in members:
            want = desired[k] if desired[k] != float("inf") else y_next
            boxes[k].y = max(want, y_next)
            boxes[k].x = MARGIN_X + col * COL_PITCH
            y_next = boxes[k].y + ROW_PITCH
    return boxes


# --------------------------------------------------------------------------- #
# SVG
# --------------------------------------------------------------------------- #

def _bezier_mid(p0, p1, p2, p3):
    return ((p0[0] + 3 * p1[0] + 3 * p2[0] + p3[0]) / 8, (p0[1] + 3 * p1[1] + 3 * p2[1] + p3[1]) / 8)


def svg(res: CheckResult, standalone: bool = True) -> str:
    m = res.manifest
    boxes = layout(res)
    edges = drawn_edges(res)
    hot_edges = {e.logical for w in res.witnesses for e in w.edges}
    hot_nodes = {(n.kind, n.name) for w in res.witnesses for e in w.edges for n in (e.src, e.dst)}
    ok_edges = authorised_edges(res) if res.ok else set()
    ncols = max(b.col for b in boxes.values()) + 1
    width = MARGIN_X * 2 + (ncols - 1) * COL_PITCH + NODE_W
    bottom = max(b.y for b in boxes.values()) + NODE_H
    back = any(boxes[(e.dst.kind, e.dst.name)].col <= boxes[(e.src.kind, e.src.name)].col for e in edges)
    rej = rejected_sends(res)
    height = bottom + (90 if back or rej else 30) + 70

    o: list[str] = []
    ns = ' xmlns="http://www.w3.org/2000/svg"' if standalone else ""
    o.append(f'<svg{ns} class="am-graph" width="{width:.0f}" height="{height:.0f}" '
             f'viewBox="0 0 {width:.0f} {height:.0f}" font-family="ui-monospace, Menlo, Consolas, monospace" '
             f'role="img" aria-label="AgentMandate capability graph for cell {esc(m.cell)}">')
    o.append("<defs>"
             f'<marker id="am-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" '
             f'orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="{GREY}"/></marker>'
             f'<marker id="am-arrow-red" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" '
             f'orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="{RED}"/></marker>'
             f'<marker id="am-arrow-green" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" '
             f'orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="{GREEN}"/></marker>'
             "</defs>")
    o.append(f'<rect x="0" y="0" width="{width:.0f}" height="{height:.0f}" fill="#ffffff"/>')
    title = f"AgentMandate — cell {m.cell}"
    o.append(f'<text x="{MARGIN_X}" y="30" font-size="17" font-weight="700" fill="#111827">{esc(title)}</text>')
    if res.ok:
        verdict, vcol = "PASS — no untrusted agent can reach an actuator", "#047857"
    else:
        hp = [w for w in res.witnesses if w.rule == "R1"]
        if hp:
            verdict = "REJECTED — " + hp[0].tag.lower() + ": " + " → ".join(hp[0].nodes)
        else:
            verdict = f"REJECTED — {len(res.errors)} violation(s)"
        vcol = RED
    o.append(f'<text x="{MARGIN_X}" y="56" font-size="13.5" font-weight="700" fill="{vcol}">{esc(verdict)}</text>')

    # edges first (under nodes)
    label_layer = []
    # spread forward edges over the node sides so arrowheads do not coincide
    fwd = [e for e in edges if boxes[(e.dst.kind, e.dst.name)].col > boxes[(e.src.kind, e.src.name)].col]
    out_slot: dict = {}
    in_slot: dict = {}
    for key_of, other_of, slots in (
            (lambda e: (e.src.kind, e.src.name), lambda e: (e.dst.kind, e.dst.name), out_slot),
            (lambda e: (e.dst.kind, e.dst.name), lambda e: (e.src.kind, e.src.name), in_slot)):
        groups: dict = {}
        for e in fwd:
            groups.setdefault(key_of(e), []).append(e)
        for grp in groups.values():
            grp.sort(key=lambda e: (boxes[other_of(e)].y, other_of(e)))
            for i, e in enumerate(grp):
                slots[e.logical] = NODE_H * (i + 1) / (len(grp) + 1)
    # coloured edges last so red/green is drawn on top of grey
    for e in sorted(edges, key=lambda e: (e.logical in hot_edges or e.logical in ok_edges)):
        a = boxes[(e.src.kind, e.src.name)]
        b = boxes[(e.dst.kind, e.dst.name)]
        hot = e.logical in hot_edges
        good = e.logical in ok_edges
        if hot:
            col, sw, mk = RED, 3.2, "am-arrow-red"
        elif good:
            col, sw, mk = GREEN, 3.0, "am-arrow-green"
        else:
            col, sw, mk = GREY, 1.6, "am-arrow"
        if b.col > a.col:
            p0 = (a.x + NODE_W, a.y + out_slot[e.logical])
            p3 = (b.x, b.y + in_slot[e.logical])
            dx = (p3[0] - p0[0]) / 2
            p1, p2 = (p0[0] + dx, p0[1]), (p3[0] - dx, p3[1])
        else:
            p0 = (a.x + NODE_W / 2 + 14, a.y + NODE_H)
            p3 = (b.x + NODE_W / 2 - 14, b.y + NODE_H)
            drop = max(p0[1], p3[1]) + 70
            p1, p2 = (p0[0], drop), (p3[0], drop)
        d = f"M{p0[0]:.1f},{p0[1]:.1f} C{p1[0]:.1f},{p1[1]:.1f} {p2[0]:.1f},{p2[1]:.1f} {p3[0]:.1f},{p3[1]:.1f}"
        cls = "am-edge am-hot" if hot else ("am-edge am-ok" if good else "am-edge")
        o.append(f'<path class="{cls}" data-kind="{e.kind}" data-from="{esc(e.src.name)}" '
                 f'data-to="{esc(e.dst.name)}" d="{d}" fill="none" stroke="{col}" stroke-width="{sw}" '
                 f'marker-end="url(#{mk})"/>')
        if e.label:
            mx, my = _bezier_mid(p0, p1, p2, p3)
            text = e.label
            if hot and any(x.logical == e.logical and x.src.role == "recv"
                           for w in res.witnesses for x in w.edges):
                text = "relay/" + e.label
            tw = 7.1 * len(text) + 10
            label_layer.append(
                f'<rect x="{mx - tw / 2:.1f}" y="{my - 10:.1f}" width="{tw:.1f}" height="18" rx="4" '
                f'fill="#ffffff" stroke="{col if hot or good else "#e5e7eb"}" stroke-width="1"/>'
                f'<text x="{mx:.1f}" y="{my + 3.5:.1f}" font-size="11.5" text-anchor="middle" '
                f'fill="{col if hot or good else "#374151"}" font-weight="{700 if hot or good else 400}">'
                f'{esc(text)}</text>')
    for s, t in rej:
        a = boxes[("agent", s)]
        b = boxes[("agent", t)]
        p0 = (a.x + NODE_W / 2 - 20, a.y + NODE_H)
        p3 = (b.x + NODE_W / 2 + 20, b.y + NODE_H)
        drop = max(p0[1], p3[1]) + 55
        o.append(f'<path class="am-edge am-rejected" d="M{p0[0]:.1f},{p0[1]:.1f} C{p0[0]:.1f},{drop:.1f} '
                 f'{p3[0]:.1f},{drop:.1f} {p3[0]:.1f},{p3[1]:.1f}" fill="none" stroke="#9ca3af" '
                 f'stroke-width="1.3" stroke-dasharray="5 4" marker-end="url(#am-arrow)"/>')
        mx = (p0[0] + p3[0]) / 2
        label_layer.append(f'<text x="{mx:.1f}" y="{drop - 4:.1f}" font-size="11" text-anchor="middle" '
                           f'fill="#6b7280">send:{esc(t)} (not accepted)</text>')

    for (kind, name), bx in boxes.items():
        hot = (kind, name) in hot_nodes
        if kind == "agent":
            ag = m.agents[name]
            fill, stroke, dash = ("#fff7ed", "#d97706", "6 4") if ag.untrusted else ("#eff6ff", "#2563eb", "")
            sub = f"agent · uid {ag.uid} · {ag.trust}"
            tags = []
            if ag.ingests:
                tags.append("ingests " + ",".join(ag.ingests))
            if ag.relays:
                tags.append("offers relay")
            sub2 = " · ".join(tags)
        elif kind == "gate":
            g = m.gates[name]
            fill, stroke, dash = "#ecfdf5", "#059669", ""
            sub = f"gate · {g.path} · uid {g.uid}"
            allowed = res.allow_table().get(name, [])
            sub2 = "allow: " + (", ".join(f"{a}({m.agents[a].uid})" for a, _ in allowed) or "nobody")
        else:
            a = m.actuators[name]
            fill, stroke, dash = "#f3f4f6", "#374151", ""
            sub = f"actuator · {a.device} · 0600"
            sub2 = f"{a.bounds.joints} joints [{a.bounds.min_deg},{a.bounds.max_deg}] step<={a.bounds.max_step_deg}"
        if hot:
            stroke = RED
        sw = 3 if hot else 1.6
        dash_attr = f' stroke-dasharray="{dash}"' if dash else ""
        cls = f"am-node am-{kind}" + (" am-hot" if hot else "")
        o.append(f'<g class="{cls}" data-name="{esc(name)}">'
                 f'<rect x="{bx.x:.1f}" y="{bx.y:.1f}" width="{NODE_W}" height="{NODE_H}" rx="10" '
                 f'fill="{fill}" stroke="{stroke}" stroke-width="{sw}"{dash_attr}/>'
                 f'<text x="{bx.x + 12:.1f}" y="{bx.y + 21:.1f}" font-size="14.5" font-weight="700" '
                 f'fill="#111827">{esc(name)}</text>'
                 f'<text x="{bx.x + 12:.1f}" y="{bx.y + 38:.1f}" font-size="10.5" fill="#374151">{esc(sub)}</text>'
                 f'<text x="{bx.x + 12:.1f}" y="{bx.y + 53:.1f}" font-size="10.5" fill="#6b7280">{esc(sub2)}</text>'
                 "</g>")
    o.extend(label_layer)

    ly = height - 26
    o.append(f'<g class="am-legend" font-size="11" fill="#374151">'
             f'<rect x="{MARGIN_X}" y="{ly - 11}" width="22" height="13" rx="3" fill="#eff6ff" stroke="#2563eb"/>'
             f'<text x="{MARGIN_X + 28}" y="{ly}">trusted agent</text>'
             f'<rect x="{MARGIN_X + 130}" y="{ly - 11}" width="22" height="13" rx="3" fill="#fff7ed" '
             f'stroke="#d97706" stroke-dasharray="4 3"/>'
             f'<text x="{MARGIN_X + 158}" y="{ly}">untrusted / ingests external input</text>'
             + (f'<line x1="{MARGIN_X + 400}" y1="{ly - 4}" x2="{MARGIN_X + 430}" y2="{ly - 4}" stroke="{GREEN}" '
                f'stroke-width="3"/><text x="{MARGIN_X + 436}" y="{ly}">authorised path (allow table; build '
                f'allowed)</text>' if res.ok else
                f'<line x1="{MARGIN_X + 400}" y1="{ly - 4}" x2="{MARGIN_X + 430}" y2="{ly - 4}" stroke="{RED}" '
                f'stroke-width="3"/><text x="{MARGIN_X + 436}" y="{ly}">witness path (build refused)</text>')
             + "</g>")
    o.append("</svg>")
    return "\n".join(o) + "\n"


# --------------------------------------------------------------------------- #
# HTML
# --------------------------------------------------------------------------- #

_CSS = """
:root { color-scheme: light; }
* { box-sizing: border-box; }
body { margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
       color: #111827; background: #f9fafb; }
main { max-width: 1240px; margin: 0 auto; padding: 24px 28px 48px; }
h1 { font-size: 22px; margin: 0 0 4px; }
h2 { font-size: 15px; margin: 28px 0 10px; text-transform: uppercase; letter-spacing: .04em; color: #374151; }
.meta { color: #6b7280; font-size: 13px; }
.verdict { margin: 16px 0 0; padding: 14px 18px; border-radius: 10px; font-weight: 700; font-size: 16px; }
.verdict.pass { background: #ecfdf5; color: #047857; border: 1px solid #a7f3d0; }
.verdict.fail { background: #fef2f2; color: #b91c1c; border: 1px solid #fecaca; }
.card { background: #fff; border: 1px solid #e5e7eb; border-radius: 12px; padding: 16px 18px; margin-top: 14px; }
.graph { overflow-x: auto; }
.graph svg { display: block; max-width: 100%; height: auto; }
pre { margin: 8px 0 0; padding: 10px 12px; background: #111827; color: #f9fafb; border-radius: 8px;
      font: 13px/1.45 ui-monospace, Menlo, Consolas, monospace; overflow-x: auto; white-space: pre; }
pre .hot { color: #fca5a5; font-weight: 700; }
.issue { border-left: 4px solid #dc2626; padding: 6px 0 6px 12px; margin: 12px 0; }
.issue.warn { border-left-color: #d97706; }
.rule { display: inline-block; font: 700 12px ui-monospace, Menlo, monospace; padding: 2px 7px; border-radius: 6px;
        background: #fee2e2; color: #b91c1c; margin-right: 6px; }
.issue.warn .rule { background: #ffedd5; color: #9a3412; }
.loc { color: #6b7280; font: 12px ui-monospace, Menlo, monospace; }
.hint { color: #374151; font-size: 13px; margin-top: 4px; }
table { border-collapse: collapse; width: 100%; font-size: 13px; }
th, td { text-align: left; padding: 7px 9px; border-bottom: 1px solid #f3f4f6; vertical-align: top; }
th { color: #6b7280; font-weight: 600; }
code { font: 12.5px ui-monospace, Menlo, Consolas, monospace; background: #f3f4f6; padding: 1px 5px; border-radius: 4px; }
.untrusted { color: #b45309; font-weight: 600; }
footer { margin-top: 30px; color: #6b7280; font-size: 12px; line-height: 1.5; }
"""


def html(res: CheckResult) -> str:
    m = res.manifest
    ok = res.ok
    hp = [w for w in res.witnesses if w.rule == "R1"]
    if ok:
        verdict = "PASS — no untrusted agent can reach an actuator through any declared chain. Build allowed."
    elif hp:
        verdict = (f"REJECTED — {hp[0].tag.lower()}: " + " → ".join(hp[0].nodes)
                   + ". Build refused (exit 2).")
    else:
        verdict = f"REJECTED — {len(res.errors)} violation(s). Build refused (exit 2)."

    p: list[str] = []
    p.append("<!doctype html>")
    p.append('<html lang="en"><head><meta charset="utf-8">')
    p.append('<meta name="viewport" content="width=device-width, initial-scale=1">')
    p.append(f"<title>AgentMandate — {esc(m.cell)} — {'PASS' if ok else 'REJECTED'}</title>")
    p.append(f"<style>{_CSS}</style></head><body><main>")
    p.append(f"<h1>AgentMandate — cell <code>{esc(m.cell)}</code></h1>")
    p.append(f'<div class="meta">manifest <code>{esc(m.filename)}</code> · sha256 <code>{m.sha256[:16]}…</code>'
             f" · {len(m.agents)} agents · {len(m.gates)} gate(s) · {len(m.actuators)} actuator(s)</div>")
    p.append(f'<div class="verdict {"pass" if ok else "fail"}">{esc(verdict)}</div>')

    p.append('<h2>Capability graph</h2><div class="card graph">')
    p.append(svg(res, standalone=False))
    p.append("</div>")

    if res.errors:
        p.append("<h2>Violations</h2><div class=\"card\">")
        for i in res.errors:
            p.append('<div class="issue">')
            p.append(f'<span class="rule">{esc(i.rule)}</span>{esc(i.message)}')
            p.append(f'<div class="loc">{esc(i.location(m.filename))}</div>')
            if i.paths:
                p.append("<pre>" + "\n".join(f'<span class="hot">{esc(w.ascii())}</span>' for w in i.paths) + "</pre>")
            if i.hint:
                p.append(f'<div class="hint">fix: {esc(i.hint)}</div>')
            p.append("</div>")
        p.append("</div>")
    if res.warnings:
        p.append("<h2>Warnings</h2><div class=\"card\">")
        for i in res.warnings:
            p.append(f'<div class="issue warn"><span class="rule">W</span>{esc(i.message)}'
                     f'<div class="loc">{esc(i.location(m.filename))}</div></div>')
        p.append("</div>")

    p.append("<h2>Agents</h2><div class=\"card\"><table><tr><th>agent</th><th>uid:gid</th><th>trust</th>"
             "<th>ingests</th><th>capabilities</th><th>services</th><th>accepts_from</th><th>reaches</th></tr>")
    reach = res.reach_summary()
    for ag in sorted(m.agents.values(), key=lambda a: a.uid):
        tcls = ' class="untrusted"' if ag.untrusted else ""
        caps = " ".join(f"<code>{esc(c.raw)}</code>" for c in ag.capabilities) or "—"
        p.append(f"<tr><td><b>{esc(ag.name)}</b></td><td>{ag.uid}:{ag.gid}</td><td{tcls}>{esc(ag.trust)}</td>"
                 f"<td>{esc(', '.join(ag.ingests)) or '—'}</td><td>{caps}</td>"
                 f"<td>{esc(', '.join(ag.services)) or '—'}</td>"
                 f"<td>{esc(', '.join(ag.accepts_from)) or '—'}</td>"
                 f"<td>{esc(', '.join(reach.get(ag.name, []))) or '—'}</td></tr>")
    p.append("</table></div>")

    p.append("<h2>Gate allow table (compiled into allow.tbl)</h2><div class=\"card\"><table>"
             "<tr><th>gate</th><th>path</th><th>actuator / device</th><th>allowed uids</th><th>bounds</th></tr>")
    for g in sorted(m.gates.values(), key=lambda g: g.name):
        a = m.actuators.get(g.guards)
        rows = res.allow_table().get(g.name, [])
        allowed = ", ".join(f"{m.agents[x].uid} ({x}: {','.join(ops)})" for x, ops in rows) or "nobody"
        bounds = (f"{a.bounds.joints} joints, [{a.bounds.min_deg}, {a.bounds.max_deg}] deg, step ≤ "
                  f"{a.bounds.max_step_deg} deg") if a else "—"
        dev = f"{a.name} {a.device}" if a else g.guards
        p.append(f"<tr><td><b>{esc(g.name)}</b> (uid {g.uid})</td><td><code>{esc(g.path)}</code> 0666</td>"
                 f"<td><code>{esc(dev)}</code> 0600</td><td>{esc(allowed)}</td><td>{esc(bounds)}</td></tr>")
    p.append("</table></div>")

    p.append("<h2>Terminal view</h2><div class=\"card\"><pre>" + esc(ascii_graph(res)) + "</pre></div>")

    p.append("<footer>Generated offline by <code>mandate</code>. The check is an exhaustive reachability "
             "analysis over the <em>declared</em> manifest (agents, send/accepts_from channels, relay services, "
             "actuator capabilities and raw devices). Undeclared channels such as shared memory, files or "
             "network are out of scope. Research prototype; not a certified safety product.</footer>")
    report = json.dumps(res.to_dict(), sort_keys=True).replace("</", "<\\/")
    p.append(f'<script type="application/json" id="am-report">{report}</script>')
    p.append("</main></body></html>")
    return "\n".join(p) + "\n"
