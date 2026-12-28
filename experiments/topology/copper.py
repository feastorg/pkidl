"""What is on a finished board: its corners, vias, pours and strands, in whole nanometres.

A *corner* is a pad, or the pads of one number that touch, or a hole, or a corner of the
outline. A *strand* is a track from one of its net's pads, vias or branch points to the next, or
to where it gets wider or narrower: so each has one width, and a track may be of several.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import math
from collections import defaultdict
from collections.abc import Hashable, Iterable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import shapely
from shapely.geometry import LineString, MultiPoint, Point, Polygon, box
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union

from pkidl.edge import _arc
from pkidl.fill import _layers, _net, _num, _pad_shape, _relief, _turned
from pkidl.importer import _property
from pkidl.measure import _pours, filled
from pkidl.sexpr import Node, find, find_all, parse

XY = tuple[int, int]
Joint = tuple[Any, ...]  # what a strand ends at: ("pad", name), ("via", n), ("point", x, y, layer)
Pair = tuple[Joint, Joint, str]  # two that are joined, and the layer
NM = 1_000_000  # in a millimetre
NEAR = 1_000  # nanometres: things this near each other are joined
GAP = 200_000  # nanometres: a pour's gap round a pad it joins by spokes is part of its way there
ROUND = 300_000  # nanometres: a corner is taken off a rounded edge no further out than this


class Groups:
    """Things that are joined, a pair at a time."""

    def __init__(self, pairs: Iterable[tuple[Hashable, Hashable]] = ()) -> None:
        self.up: dict[Hashable, Hashable] = {}
        for a, b in pairs:
            self.join(a, b)

    def of(self, a: Hashable) -> Hashable:
        while (b := self.up.setdefault(a, a)) != a:
            a = b
        return a

    def join(self, a: Hashable, b: Hashable) -> None:
        self.up[self.of(a)] = self.of(b)

    def split(self, things: Iterable[Hashable]) -> frozenset[frozenset]:
        """*things*, in the groups they are in."""
        out: dict[Hashable, set] = defaultdict(set)
        for a in things:
            out[self.of(a)].add(a)
        return frozenset(frozenset(g) for g in out.values())


@dataclass(frozen=True)
class Corner:
    name: str
    net: str  # its own name where it is on no net
    at: XY
    shapes: dict[str, BaseGeometry]  # by layer
    part: str = ""  # empty for a corner of the outline
    clearance: float = 0.0  # what it asks for itself
    hole: bool = False


@dataclass(frozen=True)
class Via:
    net: str
    at: XY
    shape: BaseGeometry
    layers: tuple[str, ...]


@dataclass(frozen=True)
class Piece:
    """One piece of a net's fill on a layer, and each pad it joins with how: ``solid``, or how
    wide the spokes are in millimetres."""

    net: str
    layer: str
    shape: BaseGeometry
    pads: dict[str, str]


@dataclass(frozen=True)
class Strand:
    net: str
    layer: str
    ends: tuple[Joint, Joint]
    way: tuple[XY, ...]
    width: int
    poured: bool = False  # whether all of it is in a pour of its net


@dataclass
class Copper:
    corners: dict[str, Corner]
    vias: list[Via]
    pieces: list[Piece]
    strands: list[Strand]
    layers: list[str]
    poses: dict[str, tuple[int, int, float, str]]  # each part's place, turn and face
    edges: BaseGeometry
    rest: dict[str, str] = field(default_factory=dict)  # which net has the rest of a layer
    touching: list[tuple[str, str, str]] = field(default_factory=list)  # layer and two nets
    # Every two things of a net that are joined but by a strand, and on which layer. A piece of
    # a pour is ("pour", its number).
    joins: dict[str, list[Pair]] = field(default_factory=dict)
    runs: dict[str, list[Pair]] = field(default_factory=dict)  # tracks that are on a piece
    # From each track that ends in a pour, a way on in that to each pad it is straight on to.
    leads: list[Strand] = field(default_factory=list)
    rules: Rules | None = None


@dataclass(frozen=True)
class Rules:
    """The board's own clearances, in nanometres, from the project beside it."""

    classes: dict[str, float]
    patterns: list[tuple[str, str]]
    least: float
    edge: float
    hole: float

    @classmethod
    def of(cls, board: Path) -> Rules:
        path = board.with_suffix(".kicad_pro")
        said = json.loads(path.read_text()) if path.is_file() else {}
        rules = said.get("board", {}).get("design_settings", {}).get("rules", {})
        nets = said.get("net_settings", {})
        classes = {c["name"]: c.get("clearance", 0.2) * NM for c in nets.get("classes", [])}
        patterns = [(p["pattern"], p["netclass"]) for p in nets.get("netclass_patterns") or []]
        for net, names in (nets.get("netclass_assignments") or {}).items():
            patterns += [(net, n) for n in ([names] if isinstance(names, str) else names)]
        return cls({"Default": 0.2 * NM, **classes}, patterns, rules.get("min_clearance", 0) * NM,
                   rules.get("min_copper_edge_clearance", 0.5) * NM,
                   rules.get("min_hole_clearance", 0.25) * NM)  # fmt: skip

    def clearance(self, net: str) -> float:
        named = [self.classes.get(c, 0.0) for p, c in self.patterns if fnmatch.fnmatch(net, p)]
        return max(self.least, *(named or [self.classes["Default"]]))


def read(path: Path) -> Node:
    return parse(path.read_text())


def middle(item: Node) -> LineString:
    """The middle line of a track, straight or an arc, in millimetres."""
    points = [(float(at[1]), float(at[2])) for key in ("start", "mid", "end")
              if (at := find(item, key)) is not None]  # fmt: skip
    return LineString(_arc(*points) if len(points) == 3 else points)


def nm(shape: BaseGeometry) -> BaseGeometry:
    return shapely.transform(shape, lambda c: c * NM)


def xy(node: Node, key: str) -> XY:
    at = find(node, key)
    assert at is not None
    return round(float(at[1]) * NM), round(float(at[2]) * NM)


def _shape(fp: Node, pad: Node) -> BaseGeometry:
    if str(pad[3]) != "roundrect":
        return nm(_pad_shape(fp, pad))
    size = find(pad, "size")
    assert size is not None
    w, h = float(size[1]) / 2, float(size[2]) / 2
    r = _num(pad, "roundrect_rratio", default=0.25) * 2 * min(w, h)
    inner = box(r - w, r - h, w - r, h - r) if r < min(w, h) else (
        LineString([(r - w, r - h), (w - r, h - r)]) if w != h else Point(0, 0))  # fmt: skip
    return nm(_turned(inner.buffer(r), fp, pad))


def aside(name: str) -> XY:
    """Up to a micrometre each way, by *name*. Any point in a pad's copper stands for it as
    well as any other, and so no three are in line, and none goes straight through another."""
    d = hashlib.sha256(name.encode()).digest()
    return int.from_bytes(d[:4]) % 2001 - 1000, int.from_bytes(d[4:8]) % 2001 - 1000


def turned(p: tuple[float, float], degrees: float) -> tuple[float, float]:
    """*p* turned about the origin by KiCad's angle: anticlockwise as seen, with y down."""
    r = math.radians(degrees)
    c, s = math.cos(r), math.sin(r)
    return p[0] * c + p[1] * s, p[1] * c - p[0] * s


def _corners(board: Node, layers: list[str]) -> tuple[dict[str, Corner], dict[str, list], dict]:
    """The pads and holes of *board*, the KiCad nodes of each, and each part's pose."""
    corners: dict[str, Corner] = {}
    nodes: dict[str, list[tuple[Node, Node]]] = {}
    poses: dict[str, tuple[int, int, float, str]] = {}
    for fp in find_all(board, "footprint"):
        ref = _property(fp, "Reference")
        at, on = find(fp, "at"), find(fp, "layer")
        assert at is not None and on is not None
        angle = float(at[3]) if len(at) > 3 else 0.0
        origin = xy(fp, "at")
        if ref in poses:
            raise ValueError(f"two parts are called {ref}")
        poses[ref] = (*origin, angle, str(on[1]))
        pads = []
        for pad in find_all(fp, "pad"):
            here = [n for n in layers if n in _layers(pad) or "hole" in str(pad[2])]
            if here and find(pad, "size") is not None:
                pads.append((pad, _shape(fp, pad), set(here)))
        joined = Groups((i, i) for i in range(len(pads)))
        for i, (p, s, on_) in enumerate(pads):
            for j, (q, r, on2) in enumerate(pads[:i]):
                if p[1] == q[1] and _net(p) == _net(q) and on_ & on2 and s.distance(r) < NEAR:
                    joined.join(i, j)
        found = []
        for group in joined.split(range(len(pads))):
            some = [pads[i] for i in sorted(group)]
            # A drilled pad stands for the rest, being on every layer, or else the largest.
            main = max(some, key=lambda p: ("hole" in str(p[0][2]), p[1].area))
            c = main[1].centroid
            local = turned((c.x - origin[0], c.y - origin[1]), -angle)
            found.append((round(local[0], -3), round(local[1], -3), local, some))
        seen: dict[str, int] = defaultdict(int)
        for *_, local, some in sorted(found, key=lambda f: f[:2]):
            pad = some[0][0]
            name = f"{ref}.{pad[1] or 'hole'}"
            seen[name] += 1
            name += f"~{seen[name]}" if seen[name] > 1 else ""
            off = aside(name)
            p = turned((local[0] + off[0], local[1] + off[1]), angle)
            bare = all(str(q[2]) == "np_thru_hole" for q, *_ in some)
            corners[name] = Corner(
                name, "" if bare else _net(pad), (round(origin[0] + p[0]), round(origin[1] + p[1])),
                {n: unary_union([s for _, s, on in some if n in on]) for n in layers
                 if any(n in on for *_, on in some)}, ref,
                NM * max(_num(q, "clearance") or _num(fp, "clearance") for q, *_ in some),
                bare)  # fmt: skip
            nodes[name] = [(fp, q) for q, *_ in some]
    return corners, nodes, poses


def _begun(ring: BaseGeometry) -> LineString:
    """*ring* from its corner furthest to the left, the upper one of two, and clockwise."""
    pts = shapely.get_coordinates(ring)[:-1].tolist()
    if not shapely.is_ccw(ring):  # with y down, that is anticlockwise as seen
        pts.reverse()
    k = pts.index(min(pts))
    return LineString([*pts[k:], *pts[: k + 1]])


def _outline(board: Node, layers: list[str]) -> tuple[list[Corner], BaseGeometry]:
    """The corners of the board's edge and of its cutouts, and the edge itself."""
    lines: list[BaseGeometry] = []
    for kind in ("gr_line", "gr_arc", "gr_rect", "gr_circle", "gr_poly"):
        for item in find_all(board, kind):
            on = find(item, "layer")
            if on is None or on[1] != "Edge.Cuts":
                continue
            if kind in ("gr_line", "gr_arc"):
                lines.append(nm(middle(item)))
            elif kind == "gr_rect":
                lines.append(box(*xy(item, "start"), *xy(item, "end")).exterior)
            elif kind == "gr_circle":
                c, e = xy(item, "center"), xy(item, "end")
                lines.append(Point(c).buffer(math.dist(c, e), quad_segs=2).exterior)
            else:
                pts = find(item, "pts")
                assert pts is not None
                lines.append(nm(Polygon([(float(p[1]), float(p[2])) for p in pts[1:]]).exterior))
    edges = unary_union(lines)
    some = shapely.polygonize(list(getattr(edges, "geoms", [edges]))).geoms
    areas = [p for p in some if isinstance(p, Polygon)]
    if not areas:
        raise ValueError("the board has no closed outline")
    whole = max(areas, key=lambda p: Polygon(p.exterior).area)
    out = []
    for n, ring in enumerate((whole.exterior, *whole.interiors)):
        pts = [(round(x), round(y)) for x, y in shapely.simplify(_begun(ring), ROUND).coords]
        for k, (x, y) in enumerate(pts[:-1], 1):
            name = f"edge.{k}" if n == 0 else f"cutout{n}.{k}"
            dx, dy = aside(name)
            out.append(Corner(name, "", (x + dx, y + dy), {n: Point(x, y) for n in layers}))
    return out, edges


def _pieces(board: Node, corners: dict[str, Corner], nodes: dict[str, list]) -> list[Piece]:
    zones = [z for z in _pours(board) if find_all(z, "filled_polygon")]
    if _pours(board) and not zones:
        raise ValueError("no pour of the board is filled: have KiCad fill and save it first")
    fills: dict[tuple[str, str], list[tuple[Node, BaseGeometry]]] = defaultdict(list)
    for zone in zones:
        for layer, ring in filled(zone):
            # A piece with holes is written as one ring, slit to each: `buffer` mends it.
            fills[_net(zone), layer].append((zone, nm(ring.buffer(0)).buffer(NEAR)))
    out = []
    for (net, layer), drawn in sorted(fills.items(), key=lambda f: f[0]):
        whole = unary_union([s for _, s in drawn])
        pads = [c for c in corners.values() if c.net == net and layer in c.shapes and not c.hole]
        for shape in getattr(whole, "geoms", [whole]):
            shapely.prepare(shape)
            joined = {}
            for c in (c for c in pads if shape.intersects(c.shapes[layer])):
                hows = []
                for zone in {id(z): z for z, s in drawn if s.intersects(c.shapes[layer])}.values():
                    for fp, pad in nodes[c.name]:
                        spoke = _num(pad, "thermal_bridge_width", default=_num(
                            zone, "fill", "thermal_bridge_width", 0.5))  # fmt: skip
                        solid = _relief(zone, fp, pad) != "thermal"
                        hows.append((solid, spoke))
                solid, spoke = max(hows)
                joined[c.name] = "solid" if solid else f"{spoke:g}"
            out.append(Piece(net, layer, shape, joined))
    return out


def _rest(board: Node, edges: BaseGeometry) -> dict[str, str]:
    """The net that has what is left of each layer: the pour that gives way to every other
    one there, if it is drawn over at least half of the board."""
    out: dict[str, tuple[float, str]] = {}
    inside = shapely.convex_hull(edges)
    for zone in _pours(board):
        poly = find(zone, "polygon")
        pts = find(poly, "pts") if poly is not None else None
        if pts is None:
            continue
        drawn = nm(Polygon([(float(p[1]), float(p[2])) for p in find_all(pts, "xy")]).buffer(0))
        for layer in _layers(zone):
            rank = (_num(zone, "priority"), _net(zone))
            if drawn.intersection(inside).area >= inside.area / 2:
                out[layer] = min(out.get(layer, rank), rank)
    return {layer: net for layer, (_, net) in sorted(out.items())}


def _within(shape: BaseGeometry, a: XY, b: XY) -> list[XY]:
    """The shortest way from *a* to *b* in *shape*: pads that touch may leave a notch between
    them, where another net's track can be."""
    room = shape.buffer(NEAR)
    if room.covers(LineString([a, b])):
        return [a, b]
    bends = shapely.get_coordinates(shapely.simplify(shape, NEAR / 2)).round().astype(int)
    points = [a, b, *((int(x), int(y)) for x, y in bends)]
    best: dict[int, tuple[float, list[XY]]] = {0: (0.0, [a])}
    done: set[int] = set()
    while todo := [n for n in best if n not in done]:
        n = min(todo, key=lambda n: best[n][0])
        done.add(n)
        far, way = best[n]
        for k, p in enumerate(points):
            on = far + math.dist(points[n], p)
            nearer = k not in done and p != points[n] and on < best.get(k, (math.inf,))[0]
            if nearer and room.covers(LineString([points[n], p])):
                best[k] = (on, [*way, p])
    return best[1][1] if 1 in best else [a, b]


def _strands(net: str, layer: str, tracks: list[tuple[LineString, int]], corners: list[Corner],
             vias: list[tuple[int, Via]]) -> list[Strand]:  # fmt: skip
    """The tracks of *net* on *layer* as strands, cut at each pad and via of the net they
    touch, at each point where they branch and at each where their width changes."""
    owned: list[tuple[Joint, BaseGeometry, XY]] = [
        (("pad", c.name), c.shapes[layer], c.at) for c in corners]  # fmt: skip
    pads = unary_union([s for _, s, _ in owned])
    # A via in a pad of its net is no end of its own: `joins` has the two joined.
    owned += [(("via", n), v.shape, v.at) for n, v in vias if not pads.intersects(Point(v.at))]
    lines = unary_union([line for line, _ in tracks])
    ends = {(round(x), round(y)) for t, _ in tracks for x, y in (t.coords[0], t.coords[-1])}
    # An end that only its own round cap joins to a pad, a via or a track is led there.
    leads: list[LineString] = []
    copper = unary_union([s for _, s, _ in owned])
    for x, y in sorted(ends):
        p = Point(x, y)
        here = [(line, w) for line, w in tracks if line.distance(p) < 2]
        lone = len(here) == 1 and here[0][0].line_locate_point(p) in (0, here[0][0].length)
        if lone and copper.distance(p) > 1:
            near = [copper, *(line for line, _ in tracks if line is not here[0][0])]
            reach = here[0][1] / 2 + 1
            to = next((s for s in near if not s.is_empty and s.distance(p) <= reach), None)
            if to is not None:
                leads.append(shapely.shortest_line(p, to))
    if leads:
        lines = unary_union([lines, *leads])
    outside = lines.difference(copper)
    tree = shapely.STRtree([s for _, s, _ in owned])

    def joint(p: tuple[float, float]) -> Joint:
        at = Point(p)
        near = [int(n) for n in tree.query(at.buffer(10)) if owned[n][1].distance(at) < 5]
        return owned[min(near)][0] if near else ("point", round(p[0]), round(p[1]), layer)

    arms: dict[Joint, list[tuple[int, int]]] = defaultdict(list)
    bits = [g for g in getattr(outside, "geoms", [outside]) if g.length > 5]
    joints = []
    for n, bit in enumerate(bits):
        joints.append((joint(bit.coords[0]), joint(bit.coords[-1])))
        for end in (0, 1):
            arms[joints[n][end]].append((n, end))
    wide = []
    for bit in bits:
        middle = bit.interpolate(0.5, normalized=True)
        wide.append(max((w for line, w in tracks if line.distance(middle) < 5), default=0))
    through = {j for j, a in arms.items() if j[0] == "point" and len(a) == 2
               and len({wide[n] for n, _ in a} - {0}) < 2}  # fmt: skip
    at = {j: (p, shape) for j, shape, p in owned}
    out, used = [], set()

    def follow(n: int, end: int) -> Strand:
        """The strand that leaves by the bit *n*, from its end *end*."""
        first, way, most = joints[n][end], [], 0
        while True:
            used.add(n)
            pts = [(round(x), round(y)) for x, y in bits[n].coords]
            way += pts if end == 0 else pts[::-1]
            most = max(most, wide[n])
            last = joints[n][1 - end]
            if last not in through:
                break
            n, end = next(a for a in arms[last] if a != (n, 1 - end))
            if n in used:
                break
        if first in at:
            way = [*_within(at[first][1], at[first][0], way[0]), *way]
        if last in at:
            way += _within(at[last][1], at[last][0], way[-1])[::-1]
        way = [p for i, p in enumerate(way) if i == 0 or p != way[i - 1]]
        return Strand(net, layer, (first, last), tuple(way), most)

    for j in sorted(arms, key=str):
        if j not in through:
            for n, end in arms[j]:
                if n not in used:
                    out.append(follow(n, end))
    return [s for s in out if len(s.way) > 1]  # a ring that joins nothing is no strand


def _in_pours(c: Copper) -> None:
    """Find which strands are all in a pour of their net, but for the gaps round its pads, and
    the *leads* from those that end in one."""
    room = {k: p.shape.buffer(GAP) for k, p in enumerate(c.pieces)}
    for n, s in enumerate(c.strands):
        pads = [c.corners[j[1]].shapes[s.layer] for j in s.ends if j[0] == "pad"]
        ends = sorted({j for j in s.ends if j[0] == "point"})
        for k, piece in enumerate(c.pieces):
            if (piece.net, piece.layer) != (s.net, s.layer):
                continue
            if unary_union([room[k], *pads]).covers(LineString(s.way)):
                c.strands[n] = replace(s, poured=True)
            for j in ends:
                p = Point(j[1:3])
                if sum(j in t.ends for t in c.strands) > 1 or not piece.shape.covers(p):
                    continue
                for name in piece.pads:
                    to = c.corners[name]
                    if room[k].covers(line := shapely.shortest_line(p, to.shapes[s.layer])):
                        x, y = shapely.get_coordinates(line)[-1]
                        way = ((j[1], j[2]), (round(x), round(y)), to.at)
                        c.leads.append(
                            Strand(s.net, s.layer, (j, ("pad", name)), way, s.width, True)
                        )


def load(path: Path) -> Copper:
    board = read(path)
    said = find(board, "layers")
    layers = [str(n[1]) for n in (said or [])[1:] if str(n[1]).endswith(".Cu")]
    corners, nodes, poses = _corners(board, layers)
    outline, edges = _outline(board, layers)
    corners |= {c.name: c for c in outline}
    # A track, via or pad of no net is on one of its own.
    corners = {k: c if c.net else Corner(k, k, c.at, c.shapes, c.part, c.clearance, c.hole)
               for k, c in corners.items()}  # fmt: skip
    vias = []
    for v in find_all(board, "via"):
        at, said = xy(v, "at"), find(v, "layers")
        a, b = (str(said[1]), str(said[-1])) if said else (layers[0], layers[-1])
        some = layers[layers.index(a) : layers.index(b) + 1]
        vias.append(Via(_net(v), at, Point(at).buffer(_num(v, "size") * NM / 2), tuple(some)))
    vias.sort(key=lambda v: (v.net, v.at))
    pieces = _pieces(board, corners, nodes)
    out = Copper(corners, vias, pieces, [], layers, poses, edges, _rest(board, edges),
                 rules=Rules.of(path))  # fmt: skip
    tracks: dict[tuple[str, str], list[tuple[LineString, int]]] = defaultdict(list)
    for t in (*find_all(board, "segment"), *find_all(board, "arc")):
        line = LineString(shapely.get_coordinates(nm(middle(t))).round())
        if line.length:
            tracks[_net(t), _layers(t)[0]].append((line, round(_num(t, "width") * NM)))
    for (net, layer), some in sorted(tracks.items(), key=lambda t: t[0]):
        pads = [c for c in corners.values() if c.net == net and layer in c.shapes and c.part]
        here = [(n, v) for n, v in enumerate(vias) if v.net == net and layer in v.layers]
        out.strands += _strands(net, layer, some, pads, here)
    _in_pours(out)
    out.joins = _joins(out)
    out.touching = _touching(out, tracks)
    return out


def _joins(c: Copper) -> dict[str, list[Pair]]:
    """What touches what in each net: pads, vias, pieces of pour and the ends of strands."""
    out: dict[str, list[Pair]] = defaultdict(list)
    pads = [p for p in c.corners.values() if p.part and not p.hole]
    for layer in c.layers:
        for net in sorted({p.net for p in pads} | {v.net for v in c.vias}):
            mine = [p for p in pads if p.net == net and layer in p.shapes]
            vias = [(n, v) for n, v in enumerate(c.vias) if v.net == net and layer in v.layers]
            for i, p in enumerate(mine):
                for q in mine[:i]:
                    if p.shapes[layer].distance(q.shapes[layer]) < NEAR:
                        out[net].append((("pad", p.name), ("pad", q.name), layer))
                for n, v in vias:
                    if p.shapes[layer].distance(v.shape) < NEAR:
                        out[net].append((("pad", p.name), ("via", n), layer))
            for i, (n, v) in enumerate(vias):
                for m, w in vias[:i]:
                    if v.shape.distance(w.shape) < NEAR:
                        out[net].append((("via", n), ("via", m), layer))
    for k, piece in enumerate(c.pieces):
        me = ("pour", k)
        out[piece.net] += [(("pad", name), me, piece.layer) for name in piece.pads]
        out[piece.net] += [(("via", n), me, piece.layer) for n, v in enumerate(c.vias)
                           if v.net == piece.net and piece.layer in v.layers
                           and piece.shape.intersects(v.shape)]  # fmt: skip
        for s in c.strands:
            if (s.net, s.layer) == (piece.net, piece.layer) and piece.shape.intersects(
                LineString(s.way).buffer(s.width / 2)):  # fmt: skip
                # It is told of an end that is itself on the piece, if there is one.
                on = [j for j in s.ends if j[0] == "point" and piece.shape.covers(Point(j[1:3]))]
                j = on[0] if on else s.ends[0]
                c.runs.setdefault(piece.net, []).append((j, me, piece.layer))
    return dict(out)


def _touching(c: Copper, tracks: dict) -> list[tuple[str, str, str]]:
    """Tracks and vias whose copper is on another net's, by layer and the two nets."""
    out = set()
    for layer in c.layers:
        loose = [(net, line.buffer(w / 2 - NEAR)) for (net, on), some in tracks.items()
                 if on == layer for line, w in some]  # fmt: skip
        loose += [(v.net, v.shape.buffer(-NEAR)) for v in c.vias if layer in v.layers]
        still = [(p.net, p.shapes[layer]) for p in c.corners.values()
                 if p.part and layer in p.shapes]  # fmt: skip
        every = loose + still
        if loose:
            tree = shapely.STRtree([s for _, s in every])
            for i, j in tree.query([s for _, s in loose], predicate="intersects").T:
                a, b = loose[i][0], every[j][0]
                if a != b:
                    out.add((layer, *sorted((a, b))))
    return sorted(out)


def frame(points: list[XY]) -> dict[str, XY]:
    """Four corners far outside all of *points*, so that the outline is never the rim of the
    triangles and can move as freely as a part."""
    b = MultiPoint(points).bounds
    size = max(b[2] - b[0], b[3] - b[1])
    x0, y0, x1, y1 = (round(v) for v in (b[0] - size, b[1] - size, b[2] + size, b[3] + size))
    some = {"far.1": (x0, y0), "far.2": (x1, y0), "far.3": (x1, y1), "far.4": (x0, y1)}
    return {k: (p[0] + aside(k)[0], p[1] + aside(k)[1]) for k, p in some.items()}
