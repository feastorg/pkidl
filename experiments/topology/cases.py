"""Boards with one thing changed in each, and whether that makes another topology.

``python experiments/topology/cases.py make [BOARD ...]`` writes copies of the finished boards
under ``build/topology/cases/<board>/``, and ``cases.json`` beside them with the answer expected
of each, the reason, and how that was found. ``... check`` proves again the ones that KiCad has
filled. ``... run`` puts the program that reads and compares topology to all of them, at most six
at a time, and counts what it misses apart from its false alarms.

**The truth is worked out here,** and nothing of the program under test is used for it:

- A track sent another way: the old way and the new one make a closed curve. What it winds round
  was passed on the other side.
- A pour: which pads and vias each piece of the fill touches, before and after.
- A change that is none: the area between the old copper and the new holds nothing of any other
  net, no hole, and no pad that the track did not touch already.
- A legal board: no track, via, pad or hole of two nets is nearer than 0.2 mm, nor any track to
  the edge than 0.5 mm, that was not so before. No fill is near another net's copper.

**How the pours are filled.** Where copper is laid in a pour, the old fill is cut back here from
the new copper by the pour's own clearance, slivers thinner than its least width go, and so does a
piece that touches nothing. It is not grown again where the old copper was. The few with
``"fill": "kicad"`` in ``cases.json`` are filled and saved by KiCad after ``make``, one by one:

    kicad-cli pcb drc --refill-zones --save-board --severity-all --format json \\
      -o build/topology/cases/BOARD/CASE-drc.json build/topology/cases/BOARD/CASE.kicad_pcb

``check`` then proves each again on KiCad's fill, and that KiCad finds no new kind of error.
"""

from __future__ import annotations

import argparse
import heapq
import json
import math
import random
import subprocess
import sys
import time
import uuid
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Iterator, Sequence, Set
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from dataclasses import dataclass, field
from functools import cached_property
from itertools import pairwise, product
from pathlib import Path

import numpy as np
import shapely
from shapely import STRtree
from shapely.geometry import LineString, MultiLineString, MultiPoint, Point, Polygon, box
from shapely.geometry.base import BaseGeometry
from shapely.ops import polygonize, substring, unary_union

from pkidl.fill import _layers, _net, _pad_shape
from pkidl.importer import _property
from pkidl.measure import filled
from pkidl.sexpr import Node, Sym, dumps, find, find_all, num, parse

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "build" / "topology" / "cases"
PROGRAM = ROOT / "experiments" / "topology" / "topology.py"
BOARDS = {
    "solar-charger": ROOT / "build/start/solar-charger-revised/before.kicad_pcb",
    "usb-parallel": ROOT / "build/start/usb-parallel-revised/before.kicad_pcb",
    "motor-driver": ROOT / "build/start/motor-driver-revised/before.kicad_pcb",
    "motor-driver-free": ROOT / "build/attempts/motor-driver-free-1/check/finished.kicad_pcb",
    "usb-parallel-free": ROOT / "build/attempts/usb-parallel-free-1/check/finished.kicad_pcb",
}
DEEP = {"solar-charger", "usb-parallel"}
FACES = ("F.Cu", "B.Cu")
CLEARANCE, EDGE = 0.2, 0.5  # millimetres: the rules of all five boards
NEAR = 1e-3  # millimetres: copper this near is joined
SPARE = 0.01  # millimetres: how much more than the rules what is laid here is given
VIA, DRILL, HOLES = 0.8, 0.4, 0.25  # millimetres: a new via, and between two drilled holes
STEP = 0.1  # millimetres: the grid that a way is sought on
PROCESSES = 6

Pt = tuple[float, float]


# Reading


@dataclass(frozen=True)
class Thing:
    """A pad, a via or a bare hole."""

    name: str
    ref: str
    net: str
    layers: tuple[str, ...]
    shape: BaseGeometry
    drill: float

    @property
    def at(self) -> Pt:
        c = self.shape.centroid
        return c.x, c.y


@dataclass(frozen=True)
class Track:
    node: Node = field(repr=False, compare=False)
    net: str
    layer: str
    a: Pt
    b: Pt
    width: float

    @cached_property
    def line(self) -> LineString:
        return LineString([self.a, self.b])

    @cached_property
    def shape(self) -> BaseGeometry:
        return self.line.buffer(self.width / 2)

    @property
    def name(self) -> str:
        return f"{self.net} {self.layer} {sorted([self.a, self.b])}"


def _pt(at: Sequence[float]) -> Pt:
    return float(at[0]), float(at[1])


def _of(node: Node, key: str) -> Node:
    found = find(node, key)
    assert found is not None, key
    return found


def _xy(node: Node, key: str = "at") -> Pt:
    at = _of(node, key)
    return float(at[1]), float(at[2])


def _drill(node: Node) -> float:
    drill = find(node, "drill")
    return (
        max((float(v) for v in drill[1:] if isinstance(v, Sym) and v != "oval"), default=0.0)
        if drill
        else 0.0
    )


class Layout:
    """What this file needs to know of one board."""

    def __init__(self, tree: Node) -> None:
        self.tree = tree
        self.known: dict[tuple, BaseGeometry] = {}
        self.tracks = [
            Track(
                s,
                _net(s),
                str(_of(s, "layer")[1]),
                _xy(s, "start"),
                _xy(s, "end"),
                float(_of(s, "width")[1]),
            )
            for s in find_all(tree, "segment")
        ]
        self.things: list[Thing] = []
        for fp in find_all(tree, "footprint"):
            ref = _property(fp, "Reference")
            for i, pad in enumerate(find_all(fp, "pad")):
                hole = str(pad[2]) == "np_thru_hole"
                layers = FACES if hole else tuple(x for x in _layers(pad) if x in FACES)
                if layers:
                    name = f"{ref}.{pad[1]}#{i}"
                    net = _net(pad) or f"none {ref}.{pad[1]}"
                    self.things.append(
                        Thing(name, ref, net, layers, _pad_shape(fp, pad), _drill(pad))
                    )
        for via in find_all(tree, "via"):
            shape = Point(_xy(via)).buffer(float(_of(via, "size")[1]) / 2, quad_segs=16)
            name = f"via {_of(via, 'uuid')[1]}"
            self.things.append(Thing(name, "", _net(via), FACES, shape, _drill(via)))

    @cached_property
    def inside(self) -> Polygon:
        lines = []
        for item in (*find_all(self.tree, "gr_line"), *find_all(self.tree, "gr_arc")):
            if _of(item, "layer")[1] == "Edge.Cuts":
                a, b = _xy(item, "start"), _xy(item, "end")
                mid = [_xy(item, "mid")] if item[0] == "gr_arc" else []
                lines.append(LineString(_arc(a, mid[0], b) if mid else [a, b]))
        rings = polygonize(unary_union([shapely.set_precision(x, 1e-4) for x in lines]))
        return max(rings, key=lambda p: p.area)

    @cached_property
    def bodies(self) -> dict[str, BaseGeometry]:
        """Each part's courtyard, by its hull."""
        out = {}
        for fp in find_all(self.tree, "footprint"):
            at = _of(fp, "at")
            turn = math.radians(float(at[3])) if len(at) > 3 else 0.0
            cos, sin = math.cos(turn), math.sin(turn)
            points = [
                _pt(c[1:3])
                for item in fp
                if isinstance(item, list)
                and find(item, "layer")
                and str(_of(item, "layer")[-1]).endswith(".CrtYd")
                for c in item
                if isinstance(c, list) and c[0] in ("start", "mid", "end")
            ]
            if points:
                x0, y0 = _xy(fp)
                out[_property(fp, "Reference")] = MultiPoint(
                    [(x0 + x * cos + y * sin, y0 - x * sin + y * cos) for x, y in points]
                ).convex_hull
        return out

    @cached_property
    def pieces(self) -> dict[tuple[str, str], list[BaseGeometry]]:
        """The fill, by net and layer, each piece that is one in the copper as one."""
        found = defaultdict(list)
        for zone in find_all(self.tree, "zone"):
            for layer, ring in filled(zone):
                found[_net(zone), layer].append(ring.buffer(0))
        return {k: list(shapely.get_parts(unary_union(v))) for k, v in found.items()}

    @cached_property
    def poured(self) -> set[str]:
        return {net for net, _ in self.pieces}

    def joins(self, without: str = "") -> Counter[tuple[str, str, frozenset[str]]]:
        """What each piece of each pour touches."""
        out: Counter = Counter()
        for (net, layer), pieces in self.pieces.items():
            mine = [
                t for t in self.things if t.net == net and layer in t.layers and t.name != without
            ]
            for piece in pieces:
                shapely.prepare(piece)
                touch = frozenset(t.name for t in mine if piece.dwithin(t.shape, NEAR))
                out[net, layer, touch] += 1
        return out

    def parted(self, net: str, without: str = "") -> frozenset[frozenset[str]]:
        """The pads of *net* in the groups that its copper makes of them."""
        shapes: list[tuple[str, str, BaseGeometry]] = []
        for t in self.things:
            if t.net == net and t.name != without:
                shapes += [(t.name, x, t.shape) for x in t.layers]
        shapes += [
            (f"track {i}", t.layer, t.shape) for i, t in enumerate(self.tracks) if t.net == net
        ]
        for (n, layer), pieces in self.pieces.items():
            if n == net:
                shapes += [(f"piece {layer} {i}", layer, p) for i, p in enumerate(pieces)]
        up = {name: name for name, _, _ in shapes}

        def top(x: str) -> str:
            while up[x] != x:
                x = up[x]
            return x

        for face in FACES:
            here = [(name, s) for name, x, s in shapes if x == face]
            tree = STRtree([s for _, s in here])
            for i, (name, s) in enumerate(here):
                for j in tree.query(s, predicate="dwithin", distance=NEAR):
                    if j > i:
                        up[top(name)] = top(here[j][0])
        groups = defaultdict(set)
        for t in self.things:
            if t.net == net and t.ref:
                groups[top(t.name)].add(t.name)
        return frozenset(frozenset(g) for g in groups.values())

    def faults(self) -> set[str]:
        """Every place where two nets, a hole or the edge are nearer than the rules allow."""
        out = set()
        for face in FACES:
            items = [(t.net, t.name, t.shape) for t in self.things if face in t.layers]
            items += [(t.net, t.name, t.shape) for t in self.tracks if t.layer == face]
            tree = STRtree([s for _, _, s in items])
            for i, (net, name, s) in enumerate(items):
                for j in tree.query(s, predicate="dwithin", distance=CLEARANCE - 0.002):
                    if j > i and items[j][0] != net:
                        out.add(" | ".join(sorted((name, items[j][1]))))
                if self.inside.exterior.distance(s) < EDGE - 0.002 or not self.inside.contains(s):
                    out.add(f"{name} | edge")
            for (net, layer), pieces in self.pieces.items():
                if layer == face:
                    for piece in pieces:
                        for j in tree.query(piece, predicate="dwithin", distance=CLEARANCE - 0.01):
                            if items[j][0] != net:
                                out.add(f"pour {net} | {items[j][1]}")
        holes = [t for t in self.things if t.drill]
        for i, a in enumerate(holes):
            for b in holes[i + 1 :]:
                if math.dist(a.at, b.at) < (a.drill + b.drill) / 2 + HOLES - NEAR:
                    out.add("hole " + " | ".join(sorted((a.name, b.name))))
        return out


def _arc(a: Pt, m: Pt, b: Pt) -> list[Pt]:
    """An arc through three points, as points."""
    d = 2 * (a[0] * (m[1] - b[1]) + m[0] * (b[1] - a[1]) + b[0] * (a[1] - m[1]))
    sa, sm, sb = (p[0] ** 2 + p[1] ** 2 for p in (a, m, b))
    x = (sa * (m[1] - b[1]) + sm * (b[1] - a[1]) + sb * (a[1] - m[1])) / d
    y = (sa * (b[0] - m[0]) + sm * (a[0] - b[0]) + sb * (m[0] - a[0])) / d
    r = math.dist((x, y), a)
    t0, tm, t1 = (math.atan2(p[1] - y, p[0] - x) for p in (a, m, b))
    span = (t1 - t0) % math.tau
    if (tm - t0) % math.tau > span:
        span -= math.tau
    steps = [t0 + span * i / 16 for i in range(1, 16)]
    return [a, *((x + r * math.cos(t), y + r * math.sin(t)) for t in steps), b]


# Writing


_ids = random.Random(1)


def _id() -> Node:
    return [Sym("uuid"), str(uuid.UUID(int=_ids.getrandbits(128), version=4))]


def segment(net: str, layer: str, width: float, a: Pt, b: Pt) -> Node:
    return [
        Sym("segment"),
        [Sym("start"), num(a[0]), num(a[1])],
        [Sym("end"), num(b[0]), num(b[1])],
        [Sym("width"), num(width)],
        [Sym("layer"), layer],
        [Sym("net"), net],
        _id(),
    ]


def via(net: str, at: Pt) -> Node:
    return [
        Sym("via"),
        [Sym("at"), num(at[0]), num(at[1])],
        [Sym("size"), num(VIA)],
        [Sym("drill"), num(DRILL)],
        [Sym("layers"), *FACES],
        [Sym("net"), net],
        _id(),
    ]


def swapped(tree: Node, out: Iterable[Node], into: Iterable[Node]) -> Node:
    """*tree* without the nodes *out* and with those *into* added."""
    gone = {id(n) for n in out}
    return [n for n in tree if id(n) not in gone] + list(into)


def replaced(tree: Node, by: dict[int, Node]) -> Node:
    """*tree* with each child whose id is in *by* put there in its place."""
    return [by.get(id(n), n) for n in tree]


def with_(node: Node, key: str, *values: object) -> Node:
    """*node* with its child *key* saying *values*."""
    return [[Sym(key), *values] if isinstance(c, list) and c and c[0] == key else c for c in node]


def slit(piece: Polygon) -> list[Pt]:
    """A piece with holes as the one ring KiCad writes: each hole reached by a slit."""

    def ring(r: BaseGeometry) -> list[Pt]:
        return [(round(x, 6), round(y, 6)) for x, y in shapely.get_coordinates(r)[:-1]]

    out = ring(piece.exterior)
    for hole in sorted((ring(h) for h in piece.interiors), key=lambda h: -max(h)[0]):
        k = max(range(len(hole)), key=lambda i: hole[i])
        x, y = hole[k]
        best: tuple[float, int] | None = None
        for i, (p, q) in enumerate(pairwise([*out, out[0]])):
            if (p[1] > y) != (q[1] > y):
                at = p[0] + (y - p[1]) * (q[0] - p[0]) / (q[1] - p[1])
                if at >= x - 1e-6 and (best is None or at < best[0]):
                    best = at, i
        assert best is not None
        door = (round(best[0], 6), y)
        i = best[1] + 1
        out = [*out[:i], door, *hole[k:], *hole[: k + 1], door, *out[i:]]
    return out


def refill(tree: Node, cut: Callable[[Node, str], BaseGeometry | None]) -> Node:
    """*tree* with what *cut* says of a zone on a layer taken out of its fill."""
    now = Layout(tree)
    by = {}
    for zone in find_all(tree, "zone"):
        if not find_all(zone, "filled_polygon"):
            continue
        net, new, changed = _net(zone), [], False
        for node in zone:
            if not (isinstance(node, list) and node and node[0] == "filled_polygon"):
                new.append(node)
                continue
            layer = str(_of(node, "layer")[1])
            piece = Polygon([(float(p[1]), float(p[2])) for p in _of(node, "pts")[1:]]).buffer(0)
            away = cut(zone, layer)
            if away is None or not away.intersects(piece):
                new.append(node)
                continue
            changed = True
            left = piece.difference(away)
            half = float(_of(zone, "min_thickness")[1]) / 2 - NEAR
            thin = left.difference(left.buffer(-half).buffer(half + 0.002))
            left = left.difference(thin.intersection(away.buffer(0.4)))
            own = unary_union([t.shape for t in now.things if t.net == net and layer in t.layers])
            for part in shapely.get_parts(left):
                if part.area > 0.01 and part.dwithin(own, NEAR):
                    pts = [[Sym("xy"), num(x), num(y)] for x, y in slit(part)]
                    new.append([Sym("filled_polygon"), [Sym("layer"), layer], [Sym("pts"), *pts]])
        if changed:
            by[id(zone)] = new
    return replaced(tree, by)


def cleared(old: Layout, tree: Node) -> Node:
    """*tree* with its fill cut back from the copper that *old* did not have."""
    now = Layout(tree)
    had = {t.name for t in old.tracks} | {(t.name, t.at) for t in old.things}
    new = [(t.net, (t.layer,), t.shape) for t in now.tracks if t.name not in had]
    new += [(t.net, t.layers, t.shape) for t in now.things if (t.name, t.at) not in had]

    def cut(zone: Node, layer: str) -> BaseGeometry | None:
        gap = max(CLEARANCE, float(_of(_of(zone, "connect_pads"), "clearance")[1])) + 0.002
        near = [s.buffer(gap) for net, on, s in new if net != _net(zone) and layer in on]
        return unary_union(near) if near else None

    return refill(tree, cut)


# Strands, and another way for one


@dataclass(frozen=True)
class Strand:
    """Track on one layer from a pad, a via or a branch to the next."""

    net: str
    layer: str
    width: float
    points: tuple[Pt, ...]
    tracks: tuple[Track, ...]

    @cached_property
    def line(self) -> LineString:
        return LineString(self.points)


def strands(b: Layout) -> list[Strand]:
    at: dict[tuple[str, str], dict[Pt, list[Track]]] = defaultdict(lambda: defaultdict(list))
    for t in b.tracks:
        for p in (t.a, t.b):
            at[t.net, t.layer][p].append(t)
    out = []
    for (net, layer), nodes in at.items():
        mine = [t for t in b.things if t.net == net and layer in t.layers]
        lines = {id(t): t for on in nodes.values() for t in on}
        ends = {
            p
            for p, on in nodes.items()
            if len(on) != 2 or any(m.shape.dwithin(Point(p), NEAR) for m in mine)
        }
        used: set[int] = set()
        for start in ends:
            for first in nodes[start]:
                if id(first) in used:
                    continue
                points, chain, p, t = [start], [], start, first
                while True:
                    used.add(id(t))
                    chain.append(t)
                    p = t.b if t.a == p else t.a
                    points.append(p)
                    if p in ends:
                        break
                    t = next(o for o in nodes[p] if o is not t)
                line = LineString(points)
                # A strand that some other track ends on midway is two, and is left alone.
                midway = any(line.distance(Point(q)) < NEAR for q in nodes if q not in points)
                if (
                    len({t.width for t in chain}) == 1
                    and line.is_simple
                    and not midway
                    and len(lines) >= len(chain)
                ):
                    out.append(Strand(net, layer, chain[0].width, tuple(points), tuple(chain)))
    return sorted(out, key=lambda s: (s.net, s.layer, s.points))


def blocked(
    b: Layout,
    net: str,
    layer: str,
    width: float,
    *,
    gap: float = CLEARANCE + SPARE,
    own: Iterable[Track] = (),
    but: Iterable[str] = (),
) -> BaseGeometry:
    """Where the middle of a track of *net* may not be. *own* are tracks of the net itself that
    it may not touch; it may touch the net's things in *but*."""
    half, but, own = width / 2, frozenset(but), list(own)
    key = net, layer, width, gap, but, len(own)
    if key in b.known:
        return b.known[key]
    no = [t.shape.buffer(half + gap) for t in b.things if layer in t.layers and t.name not in but]
    no += [t.shape.buffer(half + gap) for t in b.tracks if t.layer == layer and t.net != net]
    for zone in find_all(b.tree, "zone"):
        if find(zone, "keepout") is not None:
            no.append(
                Polygon(
                    [(float(p[1]), float(p[2])) for p in _of(_of(zone, "polygon"), "pts")[1:]]
                ).buffer(half)
            )
    no += [t.shape.buffer(half + 0.1) for t in own if t.layer == layer and t.net == net]
    x0, y0, x1, y1 = b.inside.bounds
    room = b.inside.buffer(-(EDGE + SPARE + half))
    b.known[key] = unary_union([*no, box(x0 - 5, y0 - 5, x1 + 5, y1 + 5).difference(room)])
    return b.known[key]


Leg = tuple[str, list[Pt]]


def way(
    no: dict[str, BaseGeometry],
    vias: BaseGeometry | None,
    a: Pt,
    b: Pt,
    home: str,
    margin: float = 7.0,
) -> list[Leg] | None:
    """A short way from *a* to *b*, both on the layer *home*, clear of *no* on each layer: on a
    grid, then pulled straight. It changes layer where *vias* allows, or never."""
    faces = [home, *(x for x in no if x != home)]
    for shape in no.values():
        shapely.prepare(shape)
    x0, x1 = min(a[0], b[0]) - margin, max(a[0], b[0]) + margin
    y0, y1 = min(a[1], b[1]) - margin, max(a[1], b[1]) + margin
    xs, ys = np.arange(x0, x1, STEP), np.arange(y0, y1, STEP)
    grid = np.meshgrid(xs, ys, indexing="ij")
    free = np.array([~shapely.intersects_xy(no[x], *grid) for x in faces])
    change = None if vias is None else ~shapely.intersects_xy(vias, *grid)

    def clear(k: int, p: Pt, q: Pt) -> bool:
        return p == q or not no[faces[k]].intersects(LineString([p, q]))

    def nearest(p: Pt) -> tuple[int, int, int] | None:
        i, j = round((p[0] - x0) / STEP), round((p[1] - y0) / STEP)
        around = sorted(
            ((di, dj) for di in range(-3, 4) for dj in range(-3, 4)),
            key=lambda d: d[0] ** 2 + d[1] ** 2,
        )
        for di, dj in around:
            c = 0, i + di, j + dj
            if (
                0 <= c[1] < len(xs)
                and 0 <= c[2] < len(ys)
                and free[c]
                and clear(0, p, (float(xs[c[1]]), float(ys[c[2]])))
            ):
                return c
        return None

    s, g = nearest(a), nearest(b)
    if s is None or g is None:
        return None
    cost, came, heap, done = {s: 0.0}, {s: s}, [(0.0, s)], set()
    while heap:
        _, c = heapq.heappop(heap)
        if c == g:
            break
        if c in done:
            continue
        done.add(c)
        dear = 1 if c[0] == 0 else 3  # the other layer costs more, and a via 2 mm
        near = [
            ((c[0], c[1] + di, c[2] + dj), dear * math.hypot(di, dj))
            for di in (-1, 0, 1)
            for dj in (-1, 0, 1)
            if di or dj
        ]
        if change is not None and change[c[1], c[2]]:
            near.append(((1 - c[0], c[1], c[2]), 2 / STEP))
        for n, more in near:
            if not (0 <= n[1] < len(xs) and 0 <= n[2] < len(ys)) or not free[n]:
                continue
            new = cost[c] + more
            if new < cost.get(n, math.inf):
                cost[n], came[n] = new, c
                heapq.heappush(heap, (new + math.dist(n[1:], g[1:]), n))
    if g not in came:
        return None
    cells = [g]
    while cells[-1] != s:
        cells.append(came[cells[-1]])
    legs: list[tuple[int, list[Pt]]] = [(0, [a])]
    for k, i, j in reversed(cells):
        p = round(float(xs[i]), 4), round(float(ys[j]), 4)
        if k != legs[-1][0]:
            legs.append((k, []))
        legs[-1][1].append(p)
    legs[-1][1].append(b)
    out = []
    for k, path in legs:
        line, i = [path[0]], 0
        while i < len(path) - 1:
            i = next(
                j for j in range(len(path) - 1, i, -1) if j == i + 1 or clear(k, path[i], path[j])
            )
            line.append(path[i])
        if not all(clear(k, p, q) for p, q in pairwise(line)):
            return None
        out.append((faces[k], line))
    return out


def winding(curve: Sequence[Pt], at: Pt) -> int:
    """How many times the closed *curve* goes round *at*."""
    v = np.asarray(curve) - np.asarray(at)
    turn = np.diff(np.arctan2(v[:, 1], v[:, 0]))
    return round(float(np.sum((turn + np.pi) % (2 * np.pi) - np.pi)) / (2 * math.pi))


@dataclass
class Detour:
    strand: Strand
    start: float
    end: float
    old: list[Pt]
    legs: list[Leg]
    round: list[Thing]  # what the old way and the new one go round between them

    @property
    def new(self) -> list[Pt]:
        return [p for _, line in self.legs for p in line]

    @property
    def front(self) -> list[list[Pt]]:
        """What of the new way is on the strand's own layer."""
        return [line for layer, line in self.legs if layer == self.strand.layer]

    @property
    def longer(self) -> float:
        return LineString(self.new).length - LineString(self.old).length


def detour(
    b: Layout,
    s: Strand,
    pads: Sequence[Thing],
    reach: float,
    *,
    keep: bool = False,
    gap: float = CLEARANCE + SPARE,
    vias: bool = False,
) -> Detour | None:
    """A stretch of *s* sent round the other side of *pads*, on its own layer or with *vias*
    allowed. With *keep* the old one stays."""
    target = Point(np.mean([t.at for t in pads], axis=0))
    along = s.line.project(target)
    q = s.line.interpolate(along)
    size = max(target.distance(Point(p)) for t in pads for p in shapely.get_coordinates(t.shape))
    ends = Point(s.points[0]), Point(s.points[-1])
    but = [
        t.name
        for t in b.things
        if t.net == s.net and s.layer in t.layers and any(t.shape.dwithin(e, NEAR) for e in ends)
    ]
    if any(t.name in but for t in pads):
        return None
    base = blocked(b, s.net, s.layer, s.width, but=but, gap=gap)
    no = {s.layer: base}
    if vias:
        other = FACES[s.layer == FACES[0]]
        no[other] = blocked(b, s.net, other, s.width, own=b.tracks, gap=gap)
    shapely.prepare(base)

    def clear(at: float, way: float) -> float:
        """The first place on the strand from *at* on that a track can leave by."""
        while 0 < at < s.line.length and base.intersects(s.line.interpolate(at)):
            at += way
        return min(max(at, 0.0), s.line.length)

    lo, hi = clear(along - size - reach, -STEP), clear(along + size + reach, STEP)
    old = [(float(x), float(y)) for x, y in shapely.get_coordinates(substring(s.line, lo, hi))]
    if len(old) < 2 or q.distance(target) < NEAR:
        return None
    mine = [t for t in b.tracks if t.net == s.net and t not in s.tracks]
    rest = [substring(s.line, 0, lo), substring(s.line, hi, s.line.length)]
    rest += [LineString(old)] if keep else []
    for part in rest:
        if part.length > NEAR:
            mine += [
                Track([], s.net, s.layer, tuple(p), tuple(r), s.width)
                for p, r in pairwise(shapely.get_coordinates(part).tolist())
            ]
    free = unary_union([Point(p).buffer(0.5) for p in (old[0], old[-1])])
    own = unary_union([t.shape.buffer(s.width / 2 + 0.1) for t in mine if t.layer == s.layer])
    no[s.layer] = base.union(own.difference(free))
    # A wall across the old way, from the pads to the next thing past it.
    dx, dy = (q.x - target.x) / q.distance(target), (q.y - target.y) / q.distance(target)
    ray = LineString([(q.x + dx * 0.05, q.y + dy * 0.05), (q.x + dx * 9, q.y + dy * 9)])
    hit = ray.intersection(base)
    far = q.distance(hit) if not hit.is_empty else 9.0
    through = [LineString([target, t.at]) for t in pads if target.distance(Point(t.at)) > 0]

    def wall(past: float) -> BaseGeometry:
        tip = (q.x + dx * past, q.y + dy * past)
        return unary_union([LineString([target, tip]), *through]).buffer(STEP)

    # On the other layer that next thing may be no hindrance, so there the wall is long.
    walled = {x: shape.union(wall(far + 0.2 if x == s.layer else 9)) for x, shape in no.items()}
    spots = unary_union([blocked(b, s.net, x, VIA) for x in FACES]) if vias else None
    legs = way(walled, spots, old[0], old[-1], s.layer, 6 + 2 * size)
    if legs is None:
        return None
    new = [p for _, line in legs for p in line]
    curve = [*old, *reversed(new)]
    curve += [] if curve[-1] == curve[0] else [curve[0]]
    inside = [t for t in b.things if s.layer in t.layers and winding(curve, t.at)]
    if any(t.net == s.net for t in inside):
        return None
    return Detour(s, lo, hi, old, legs, inside)


def laid(b: Layout, d: Detour, *, keep: bool = False) -> Node:
    s = d.strand
    whole = [
        (s.layer, substring(s.line, 0, d.start)),
        (s.layer, substring(s.line, d.end, s.line.length)),
        *((layer, LineString(line)) for layer, line in d.legs if len(line) > 1),
    ]
    whole += [(s.layer, LineString(d.old))] if keep else []
    new = [
        segment(s.net, layer, s.width, tuple(p), tuple(q))
        for layer, part in whole
        if part.length > NEAR
        for p, q in pairwise(shapely.get_coordinates(part).tolist())
    ]
    new += [via(s.net, line[-1]) for _, line in d.legs[:-1]]
    return cleared(b, swapped(b.tree, [t.node for t in s.tracks], new))


# The cases


@dataclass
class Case:
    kind: str
    differ: bool
    why: str
    proof: str
    tree: Node
    fill: str = "cut back"  # or "kicad"
    legal: bool = True
    room: int | None = 0  # what `room` is to say; None where it is not asked


class Maker:
    """The cases of one board."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.b = Layout(parse(BOARDS[name].read_text()))
        self.deep = name in DEEP
        self.was = self.b.joins()
        self.faults = self.b.faults()
        self.strands = strands(self.b)
        self.signals = [s for s in self.strands if s.net not in self.b.poured]
        self.parts: dict[str, list[Thing]] = defaultdict(list)
        for t in self.b.things:
            if t.ref:
                self.parts[t.ref].append(t)
        self.random = random.Random(name)
        self.cases: list[Case] = []
        self.missing: list[str] = []
        self.cut_at: list[tuple[str, str, bool, LineString]] = []
        self.pads_out: set[str] = set()

    def want(self, kind: str, found: Iterator[Case], most: int = 1) -> None:
        """The first *most* that are found, but for one that is not as legal as it has to be."""
        start, n = time.monotonic(), 0
        for case in found:
            new = Layout(case.tree).faults() - self.faults if case.legal else set()
            if new:
                continue
            self.cases.append(case)
            n += 1
            if n == most:
                break
        if n < most:
            self.missing.append(f"{kind}: {n} of {most}")
        print(f"{self.name}: {kind}, {n} of {most}, {time.monotonic() - start:.0f} s", flush=True)

    def pours_same(self, tree: Node) -> str:
        return "the same" if Layout(tree).joins() == self.was else "changed as well"

    # Tracks sent another way

    def targets(self, s: Strand) -> list[list[Thing]]:
        """What *s* might go round: first what no track holds on its layer."""
        out: list[list[Thing]] = []
        for things in self.parts.values():
            here = [t for t in things if s.layer in t.layers]
            near = [t for t in here if t.shape.distance(s.line) < 2.5]
            out += [[t] for t in near]
            out += [here] if near and 1 < len(here) <= 3 else []
        out += [
            [t]
            for t in self.b.things
            if not t.ref and t.net not in self.b.poured and t.shape.distance(s.line) < 2
        ]
        out = [ts for ts in out if all(t.net != s.net for t in ts)]
        self.random.shuffle(out)
        held = [t for t in self.b.tracks if t.layer == s.layer]
        return sorted(
            out,
            key=lambda ts: any(
                t.net == k.net and t.shape.dwithin(k.line, NEAR) for t in ts for k in held
            ),
        )

    def through(self, s: Strand) -> list[list[Thing]]:
        """The pads nearest to *s* of each big part that it goes between two pads of."""
        out = []
        for things in self.parts.values():
            part = [t for t in things if s.layer in t.layers]
            if len(part) >= 6 and self.between(part, [s.points]):
                near = [t for t in part if t.net != s.net and t.shape.distance(s.line) < 2.5]
                out += [[t] for t in sorted(near, key=lambda t: t.shape.distance(s.line))[:4]]
        return out

    def detours(self) -> None:
        """On the strand's own layer where that can be, since then no new via gives it away; with
        vias where some track is in the way. The shortest that leave the pours be come first."""
        said = {
            "part": "round the other side of a small part",
            "pad": "round the other side of one pad",
            "hole": "round the other side of a hole",
            "chip": "between two other pads of the same part",
            "via": "round the other side of another signal's via",
        }
        for vias in (False, True):
            found: dict[str, list[tuple[float, Detour]]] = defaultdict(list)
            seen = set()
            for s in self.random.sample(self.signals, len(self.signals)):
                for pads in [
                    *self.targets(s)[: (12 if self.deep else 6) if vias else 14],
                    *self.through(s),
                ]:
                    if vias and min(len(found[k]) for k in said) >= 4:
                        break
                    d = detour(self.b, s, pads, 1.2, vias=vias)
                    if d is None or vias != (len(d.legs) > 1):
                        continue
                    kind = self.sort(d)
                    key = kind, s.net, frozenset(t.name for t in d.round)
                    if kind and key not in seen:
                        seen.add(key)
                        found[kind].append((d.longer, d))
            for kind, what in said.items():
                name = f"round-{kind}" + ("-by-vias" if vias else "")
                most = 2 if self.deep and not vias and kind != "via" else 1
                self.want(name, self.sent(name, what, found[kind]), most)

    def sent(self, name: str, what: str, found: list[tuple[float, Detour]]) -> Iterator[Case]:
        tried, used = [], set()
        for _, d in sorted(found, key=lambda f: f[0])[:10]:
            tree = laid(self.b, d)
            now = Layout(tree)
            same = "the same" if now.joins() == self.was else "changed as well"
            if self.opened(now):
                same += ", and a pad cut off"
            tried.append((len(same), len(tried), d, tree, same))
        for _, _, d, tree, same in sorted(tried, key=lambda x: x[:2]):
            if d.strand.net in used:
                continue
            used.add(d.strand.net)
            names = ", ".join(sorted(t.name for t in d.round))
            yield Case(
                name,
                True,
                f"{d.strand.net} goes {what}",
                f"old and new way wind round {names}; {len(d.legs) - 1} new vias; joins of "
                f"the pours {same}; {d.longer:+.1f} mm",
                tree,
            )

    def opened(self, now: Layout) -> bool:
        """Whether some net's pads are joined otherwise than they were."""
        return any(
            now.parted(n) != self.b.parted(n) for n in {t.net for t in self.b.things if t.ref}
        )

    def sort(self, d: Detour) -> str:
        pads = [t for t in d.round if t.ref]
        refs = {t.ref for t in pads}
        if not pads:
            foreign = [t for t in d.round if t.net not in self.b.poured]
            return "via" if foreign else ""
        if all(t.ref.rstrip("0123456789") in ("H", "MH") for t in pads):
            return "hole"
        if len(refs) > 1:
            return ""
        part = [t for t in self.parts[pads[0].ref] if d.strand.layer in t.layers]
        if len(part) >= 6:
            old, new = self.between(part, [d.old]), self.between(part, d.front)
            if old and new and old != new:
                return "chip"
        if len(pads) == 1:
            return "pad"
        return "part" if len(part) <= 3 and len(pads) == len(part) else ""

    def between(self, part: Sequence[Thing], lines: Sequence[Sequence[Pt]]) -> set[frozenset[str]]:
        """The pairs of neighbouring pads that *lines* go between."""
        way = MultiLineString([x for x in lines if len(x) > 1])
        by = {t.at: t for t in part}
        pairs = {
            frozenset(
                (t, min((o for o in part if o is not t), key=lambda o: math.dist(o.at, t.at)))
            )
            for t in part
        }
        for side in shapely.get_parts(
            shapely.delaunay_triangles(MultiPoint(list(by)), only_edges=True)
        ):
            pairs.add(frozenset(by[p] for p in side.coords))
        found = set()
        for pair in pairs:
            line = LineString([t.at for t in pair])
            if way.crosses(line) and not any(
                t.shape.intersects(line) for t in part if t not in pair
            ):
                found.add(frozenset(t.name for t in pair))
        return found

    def loops(self) -> Iterator[Case]:
        """A strand that goes by on both sides: a ring of its own track round a pad."""
        near = []
        for i, t in enumerate(self.b.things):
            for s in self.signals:
                far = t.shape.distance(s.line)
                if (
                    t.ref
                    and t.net != s.net
                    and s.layer in t.layers
                    and far < 4
                    and not any(
                        k.net == t.net and k.layer == s.layer and k.line.dwithin(t.shape, NEAR)
                        for k in self.b.tracks
                    )
                ):
                    near.append((far, i, s, t))
        later = []
        for _, _, s, t in sorted(near, key=lambda n: n[:2]):
            for reach in (1.5, 0.5):
                d = detour(self.b, s, [t], reach, keep=True)
                if d is None or t not in d.round:
                    continue
                if any(math.dist(x.at, t.at) > NEAR for x in d.round if x.ref):
                    continue
                tree = laid(self.b, d, keep=True)
                same = self.pours_same(tree)
                case = Case(
                    "loop",
                    True,
                    f"{s.net} makes a full loop round {t.name}",
                    f"the ring of its own track winds round {t.name} and no other pad; no "
                    f"track had to be crossed; joins of the pours {same}",
                    tree,
                )
                if same == "the same":
                    yield case
                else:
                    later.append(case)
                break
        yield from later

    def too_full(self) -> Iterator[Case]:
        """A part put so near to a track that the gap it runs in no longer has room for it."""
        pads = [t for t in self.b.things if t.ref]
        for t in self.b.tracks:
            by = [p for p in pads if t.layer in p.layers and p.net != t.net]
            for a in by:
                if (have := a.shape.distance(t.shape)) > 0.3:
                    continue
                for b in by:
                    far = b.shape.distance(t.shape)
                    across = shapely.shortest_line(a.shape, b.shape)
                    if b.ref == a.ref or not 0.1 < far < 2 or not across.crosses(t.line):
                        continue
                    line = shapely.shortest_line(b.shape, t.shape)
                    (x, y), go = _unit(line.coords[0], line.coords[1]), far - 0.05
                    tree = self.shoved(b.ref, round(go * x, 4), round(go * y, 4))
                    if tree is None:
                        continue
                    now = {x.name: x.shape for x in Layout(tree).things}
                    gap = now[a.name].distance(now[b.name])
                    need = t.width + 2 * CLEARANCE
                    if gap < need - 0.05:
                        case = self.same(
                            "too-full",
                            f"{b.ref} is moved by {go:.2f} mm, until {t.net} has no room",
                            f"the gap from {a.name} to {b.name} is {gap:.2f} mm, and the track "
                            f"beside {a.name} by {have:.2f} mm needs {need:.2f}",
                            cleared(self.b, tree),
                        )
                        if case is not None:
                            case.legal, case.room = False, 1
                            yield case

    # Another layer, and another order

    def spot(self, at: Pt, net: str) -> bool:
        """Whether a new via may stand *at*."""
        p = Point(at)
        if self.b.inside.exterior.distance(p) < EDGE + VIA / 2 + SPARE:
            return False
        for t in self.b.things:
            if math.dist(at, t.at) < (t.drill + DRILL) / 2 + HOLES + SPARE and t.drill:
                return False
            if t.shape.distance(p) < VIA / 2 + CLEARANCE + SPARE:
                return False
        return all(
            t.net == net or t.shape.distance(p) >= VIA / 2 + CLEARANCE + SPARE
            for t in self.b.tracks
        )

    def no(self, net: str, layer: str, width: float) -> BaseGeometry:
        area = blocked(self.b, net, layer, width)
        shapely.prepare(area)
        return area

    def other_layer(self) -> Iterator[Case]:
        for s in sorted(self.signals, key=lambda s: -s.line.length):
            other = FACES[s.layer == FACES[0]]
            no, n = self.no(s.net, other, s.width), s.line.length
            spots = [
                x
                for x in np.arange(0.8, n - 0.8, 0.4)
                if self.spot(_pt(s.line.interpolate(x).coords[0]), s.net)
            ]
            pairs = sorted(
                ((q - p, p, q) for p in spots for q in spots if 3 <= q - p <= 12), reverse=True
            )
            for _, p, q in pairs[:60]:
                mid = substring(s.line, p, q)
                if no.intersects(mid):
                    continue
                into: list[Node] = []
                for layer, part in (
                    (s.layer, substring(s.line, 0, p)),
                    (other, mid),
                    (s.layer, substring(s.line, q, n)),
                ):
                    into += [
                        segment(s.net, layer, s.width, tuple(a), tuple(c))
                        for a, c in pairwise(shapely.get_coordinates(part).tolist())
                    ]
                into += [via(s.net, _pt(mid.coords[k])) for k in (0, -1)]
                tree = cleared(self.b, swapped(self.b.tree, [t.node for t in s.tracks], into))
                yield Case(
                    "other-layer",
                    True,
                    f"{s.net} goes on {other} for {q - p:.1f} mm, by two new vias",
                    "the stretch lies over its old place, on the other layer; joins "
                    f"of the pours {self.pours_same(tree)}",
                    tree,
                )
                break

    def through_pads(self) -> Iterator[Case]:
        """From a drilled pad to a drilled pad: the other layer, and no via to show for it."""
        holes = [t for t in self.b.things if t.ref and t.drill]
        for s in sorted(self.signals, key=lambda s: s.line.length):
            ends = [
                [t for t in holes if t.net == s.net and t.shape.dwithin(Point(p), NEAR)]
                for p in (s.points[0], s.points[-1])
            ]
            if not all(ends) or ends[0][0] is ends[1][0]:
                continue
            other = FACES[s.layer == FACES[0]]
            no = blocked(
                self.b,
                s.net,
                other,
                s.width,
                but=[ends[0][0].name, ends[1][0].name],
                own=[t for t in self.b.tracks if t.net == s.net],
            )
            pts = (
                list(s.points)
                if not no.intersects(s.line)
                else self.over(no, s.points[0], s.points[-1], other)
            )
            if pts is None:
                continue
            into = [segment(s.net, other, s.width, p, q) for p, q in pairwise(pts)]
            tree = cleared(self.b, swapped(self.b.tree, [t.node for t in s.tracks], into))
            yield Case(
                "other-layer-no-via",
                True,
                f"{s.net} from {ends[0][0].name} to {ends[1][0].name} goes on {other}",
                "both ends are drilled pads, so no via is new; joins of the pours "
                f"{self.pours_same(tree)}",
                tree,
            )

    def over(self, no: BaseGeometry, a: Pt, b: Pt, layer: str) -> list[Pt] | None:
        legs = way({layer: no}, None, a, b, layer)
        return legs[0][1] if legs else None

    def neighbours(self, long: float) -> Iterator[tuple[Strand, Track, Strand, Track, float]]:
        """Straight stretches of two signals side by side with nothing between, and how far
        apart: to the left of the first as it runs is less than 0."""
        runs = [(s, t) for s in self.signals for t in s.tracks if t.line.length >= long]
        found = []
        for s, t in runs:
            (x, y), n = _unit(t.a, t.b), t.line.length
            for o, u in runs:
                if o.net == s.net or o.layer != s.layer:
                    continue
                ends = [
                    (
                        (p[0] - t.a[0]) * x + (p[1] - t.a[1]) * y,
                        (p[1] - t.a[1]) * x - (p[0] - t.a[0]) * y,
                    )
                    for p in (u.a, u.b)
                ]
                apart = ends[0][1]
                over = min(n, max(e[0] for e in ends)) - max(0.0, min(e[0] for e in ends))
                if abs(ends[1][1] - apart) < 0.02 and 0.3 < abs(apart) < 3 and over >= long:
                    found.append((abs(apart), len(found), s, t, o, u, apart))
        for _, _, s, t, o, u, apart in sorted(found, key=lambda f: f[:2]):
            yield s, t, o, u, apart

    def over_and_back(self) -> Iterator[Case]:
        """Legal: one of two neighbours goes under the other, runs on its far side, and comes
        back under it."""
        for s, t, o, _, apart in self.neighbours(4.0):
            (x, y), side = _unit(t.a, t.b), math.copysign(1, apart)
            off = VIA / 2 + CLEARANCE + o.width / 2 + 2 * SPARE
            near, far = side * min(0.0, abs(apart) - off), side * (abs(apart) + off)
            front = self.no(s.net, s.layer, s.width)
            other = FACES[s.layer == FACES[0]]
            back = self.no(s.net, other, s.width)

            def at(along: float, across: float, t: Track = t, x: float = x, y: float = y) -> Pt:
                return (
                    round(t.a[0] + along * x - across * y, 4),
                    round(t.a[1] + along * y + across * x, 4),
                )

            jog, n = abs(near), t.line.length
            for p in np.arange(jog + 0.1, n, 0.3):
                corners = None
                for q in np.arange(n - jog - 0.1, p + 1.5, -0.3):
                    vias = [at(p, near), at(p, far), at(q, far), at(q, near)]
                    if all(self.spot(v, s.net) for v in vias):
                        on = [
                            LineString([at(p - jog, 0), vias[0]]),
                            LineString(vias[1:3]),
                            LineString([vias[3], at(q + jog, 0)]),
                        ]
                        under = [LineString(vias[:2]), LineString(vias[2:])]
                        if not any(front.intersects(w) for w in on if w.length) and not any(
                            back.intersects(w) for w in under
                        ):
                            corners = vias, q
                            break
                if corners is None:
                    continue
                vias, q = corners
                ways = [
                    (s.layer, t.a, at(p - jog, 0)),
                    (s.layer, at(p - jog, 0), vias[0]),
                    (other, vias[0], vias[1]),
                    (s.layer, vias[1], vias[2]),
                    (other, vias[2], vias[3]),
                    (s.layer, vias[3], at(q + jog, 0)),
                    (s.layer, at(q + jog, 0), t.b),
                ]
                into = [
                    segment(s.net, layer, s.width, a, c)
                    for layer, a, c in ways
                    if math.dist(a, c) > NEAR
                ]
                into += [via(s.net, v) for v in vias]
                tree = cleared(self.b, swapped(self.b.tree, [t.node], into))
                order = self.order(tree, s.layer, at((p + q) / 2, 0), (x, y), (s.net, o.net))
                yield Case(
                    "swap-by-vias",
                    True,
                    f"{s.net} and {o.net} change places for {q - p:.1f} mm, under and back",
                    f"across the middle {order}; joins of the pours {self.pours_same(tree)}",
                    tree,
                )
                break

    def order(self, tree: Node, layer: str, at: Pt, along: Pt, nets: tuple[str, str]) -> str:
        """Which of two nets comes first across a line at right angles to them, then and now."""
        cut = LineString([(at[0] - along[1] * d, at[1] + along[0] * d) for d in (-5, 5)])

        def one(b: Layout) -> list[str]:
            hits = []
            for net in nets:
                for t in b.tracks:
                    if t.net == net and t.layer == layer and (hit := t.line.intersection(cut)):
                        hits.append(
                            (abs(cut.project(hit.centroid) - 5), cut.project(hit.centroid), net)
                        )
            near = {net: min(h for h in hits if h[2] == net)[1] for net in nets}
            return sorted(nets, key=lambda net: near[net])

        old, new = one(self.b), one(Layout(tree))
        assert old != new, "the two did not change places"
        return f"{' then '.join(old)} is now {' then '.join(new)}"

    def crossed(self) -> Iterator[Case]:
        """The two change places on one layer. They have to cross twice, so it is not legal."""
        for s, t, o, u, apart in (*self.neighbours(4.0), *self.neighbours(2.4)):
            (x, y), d = _unit(t.a, t.b), abs(apart)
            ends = sorted((p[0] - t.a[0]) * x + (p[1] - t.a[1]) * y for p in (u.a, u.b))
            lo, hi = max(0.0, ends[0]) + 0.4, min(t.line.length, ends[1]) - 0.4
            if hi - lo < 2 * d + 1:
                continue

            def at(along: float, across: float, t: Track = t, x: float = x, y: float = y) -> Pt:
                return (
                    round(t.a[0] + along * x - across * y, 4),
                    round(t.a[1] + along * y + across * x, 4),
                )

            lane = Polygon([at(lo, 0), at(hi, 0), at(hi, apart), at(lo, apart)])
            if self.crowd(lane, s.layer, {id(t), id(u)}):
                continue
            turned = (u.b[0] - u.a[0]) * x + (u.b[1] - u.a[1]) * y < 0
            first, last = (u.b, u.a) if turned else (u.a, u.b)
            into = []
            for net, w, a, c, home, away in (
                (s.net, s.width, t.a, t.b, 0.0, apart),
                (o.net, o.width, first, last, apart, 0.0),
            ):
                pts = [a, at(lo, home), at(lo + d, away), at(hi - d, away), at(hi, home), c]
                into += [segment(net, s.layer, w, p, q) for p, q in pairwise(pts)]
            tree = cleared(self.b, swapped(self.b.tree, [t.node, u.node], into))
            order = self.order(tree, s.layer, at((lo + hi) / 2, 0), (x, y), (s.net, o.net))
            yield Case(
                "swap-crossed",
                True,
                f"{s.net} and {o.net} change places for {hi - lo:.1f} mm on one layer",
                f"across the middle {order}, and nothing lay between them; they cross "
                "twice, so it is not a legal board",
                tree,
                legal=False,
                room=None,
            )

    def crowd(
        self,
        area: BaseGeometry,
        layer: str,
        but: Set[int] = frozenset(),
        ends: Iterable[Thing] = (),
        net: str = "",
    ) -> list[str]:
        """What of the board is in *area*, but for the tracks *but*, the things *ends* and the
        tracks of *net*."""
        skip = {t.name for t in ends}
        out = [
            t.name
            for t in self.b.things
            if layer in t.layers and t.name not in skip and t.shape.intersects(area)
        ]
        return out + [
            t.name
            for t in self.b.tracks
            if t.layer == layer and id(t) not in but and t.net != net and t.shape.intersects(area)
        ]

    # Pours

    def chords(self) -> Iterator[tuple[str, str, BaseGeometry, LineString, set[str], set[str]]]:
        """Short straight cuts right across a piece of a pour, with a pad on each side."""
        for _, _, net, layer, piece, chord, on in self.across:
            halves = shapely.get_parts(piece.difference(_strip(chord, 0.5)))
            sides = [{t.name for t in on if h.dwithin(t.shape, NEAR)} for h in halves]
            sides = [s for s in sides if s]
            if len(sides) == 2 and all(any("via" not in n for n in s) for s in sides):
                yield net, layer, piece, chord, sides[0], sides[1]

    @cached_property
    def across(self) -> list[tuple]:
        """Lines tried at random across the pours, clear of what the pours join, shortest first."""
        found = []
        for (net, layer), pieces in self.b.pieces.items():
            mine = [t for t in self.b.things if t.net == net and layer in t.layers]
            for piece in pieces:
                on = [t for t in mine if piece.dwithin(t.shape, NEAR)]
                pads = [t for t in on if t.ref]
                if len({t.ref for t in pads}) < 2:
                    continue
                solid = unary_union([piece, *(t.shape for t in on)])
                things = STRtree([t.shape for t in on])
                x0, y0, x1, y1 = piece.bounds
                for _ in range(900 if self.deep else 500):
                    p = Point(self.random.uniform(x0, x1), self.random.uniform(y0, y1))
                    if not piece.contains(p):
                        continue
                    a = self.random.uniform(0, math.pi)
                    dx, dy = 40 * math.cos(a), 40 * math.sin(a)
                    line = LineString([(p.x - dx, p.y - dy), (p.x + dx, p.y + dy)])
                    chord = next(
                        (
                            c
                            for c in shapely.get_parts(line.intersection(solid))
                            if c.distance(p) < NEAR
                        ),
                        None,
                    )
                    if (
                        chord is None
                        or not 1 < chord.length < 25
                        or len(things.query(chord, predicate="dwithin", distance=0.5))
                    ):
                        continue
                    found.append((chord.length, len(found), net, layer, piece, chord, on))
        return sorted(found, key=lambda f: f[:2])

    def cut(self, net: str, layer: str, strip: BaseGeometry) -> Node:
        """The board with a strip that KiCad is told to keep pours out of."""

        def away(zone: Node, on: str) -> BaseGeometry | None:
            return strip.buffer(0.002) if (_net(zone), on) == (net, layer) else None

        ring = [[Sym("xy"), num(x), num(y)] for x, y in shapely.get_coordinates(strip)[:-1]]
        no = [[Sym(k), Sym("allowed")] for k in ("tracks", "vias", "pads")]
        rule = [
            Sym("zone"),
            [Sym("layer"), layer],
            _id(),
            [Sym("hatch"), Sym("edge"), num(0.5)],
            [Sym("connect_pads"), [Sym("clearance"), num(0)]],
            [Sym("min_thickness"), num(0.25)],
            [
                Sym("keepout"),
                *no,
                [Sym("copperpour"), Sym("not_allowed")],
                [Sym("footprints"), Sym("allowed")],
            ],
            [Sym("polygon"), [Sym("pts"), *ring]],
        ]
        return swapped(refill(self.b.tree, away), [], [rule])

    def cuts(self, thin: bool, fill: str = "cut back") -> Iterator[Case]:
        """A pour cut in two, or by the same cut stopped short of the far side."""

        for again, (net, layer, _, chord, one, two) in product((False, True), self.chords()):
            before = [c for n, x, was, c in self.cut_at if (n, x, was) == (net, layer, thin)]
            # First a pour not yet cut, then a place far from the cuts.
            if before and not (again and all(c.distance(chord) > 8 for c in before)):
                continue
            if thin and chord.length < 1.5:
                continue
            line = chord if not thin else substring(chord, 0, chord.length - 0.6)
            back = -0.3 if thin else 0.3
            strip = _strip(LineString([_past(line, 0.3)[0], _past(line, back)[1]]), 0.3)
            tree = self.cut(net, layer, strip)
            now = Layout(tree)
            groups = (self.b.parted(net), now.parted(net))
            if thin:
                if now.joins() == self.was and groups[0] == groups[1]:
                    self.cut_at.append((net, layer, thin, chord))
                    yield Case(
                        "pour-thinned",
                        False,
                        f"{net} on {layer} is cut to a neck and not through",
                        "each piece touches the pads and vias it did",
                        tree,
                        fill,
                    )
            elif now.joins() != self.was:
                self.cut_at.append((net, layer, thin, chord))
                still = "still joined another way" if groups[0] == groups[1] else "parted"
                sides = [sorted(n for n in s if "via" not in n)[:3] for s in (one, two)]
                yield Case(
                    "pour-cut",
                    True,
                    f"{net} on {layer} is cut in two",
                    f"{sides[0]} and {sides[1]} are in two pieces, of one before; the net "
                    f"is {still}",
                    tree,
                    fill,
                )

    def pad_out(self, fill: str = "cut back") -> Iterator[Case]:
        """A pad that its pour no longer touches."""
        touched = [t for t in self.b.tracks if t.net in self.b.poured]
        for (net, layer), pieces in sorted(self.b.pieces.items()):
            for pad in self.b.things:
                if (
                    not pad.ref
                    or pad.net != net
                    or layer not in pad.layers
                    or pad.name in self.pads_out
                ):
                    continue
                if (
                    any(
                        o is not pad
                        and o.net == net
                        and layer in o.layers
                        and o.shape.distance(pad.shape) < 0.5
                        for o in self.b.things
                    )
                    or any(t.net == net and t.shape.distance(pad.shape) < 0.3 for t in touched)
                    or not any(p.dwithin(pad.shape, NEAR) for p in pieces)
                ):
                    continue
                ring = pad.shape.buffer(0.25, join_style="mitre")

                def away(
                    zone: Node, on: str, key: str = net, ring: BaseGeometry = ring
                ) -> BaseGeometry | None:
                    return ring if _net(zone) == key and on in FACES else None

                tree = self.apart(refill(self.b.tree, away), pad)
                now = Layout(tree).joins()
                gone, new = self.was - now, now - self.was
                lost = [sorted(n for *_, names in x for n in names) for x in (gone, new)]
                if len(gone) == len(new) == len(pad.layers) and lost[0] == sorted(
                    [*lost[1], *[pad.name] * len(pad.layers)]
                ):
                    self.pads_out.add(pad.name)
                    yield Case(
                        "pad-out",
                        True,
                        f"{pad.name} is not joined to its pour, {net}",
                        "the fill touches all that it did but this pad",
                        tree,
                        fill,
                    )

    def apart(self, tree: Node, pad: Thing) -> Node:
        """*tree* with *pad* told to join no pour."""
        fp = next(f for f in find_all(tree, "footprint") if _property(f, "Reference") == pad.ref)
        node = find_all(fp, "pad")[int(pad.name.rsplit("#", 1)[1])]
        rest = [c for c in node if not (isinstance(c, list) and c and c[0] == "zone_connect")]
        return replaced(
            tree, {id(fp): replaced(fp, {id(node): [*rest, [Sym("zone_connect"), num(0)]]})}
        )

    def via_out(self, carrying: bool, fill: str = "cut back") -> Iterator[Case]:
        """A via of a pour taken out: one that some pad needs, or one that nothing does."""
        vias = [t for t in self.b.things if not t.ref and t.net in self.b.poured]
        copper = [t for t in self.b.things if t.ref]

        def alone(v: Thing) -> float:
            own = [t.shape.distance(v.shape) for t in copper if t.net == v.net]
            own += [t.shape.distance(v.shape) for t in self.b.tracks if t.net == v.net]
            return -min(own)

        whole = {net: self.b.parted(net) for net in self.b.poured}
        nodes = {f"via {_of(n, 'uuid')[1]}": n for n in find_all(self.b.tree, "via")}
        for v in sorted(vias, key=alone):
            if not carrying and alone(v) > -1.5:
                break
            split = self.b.parted(v.net, without=v.name) - whole[v.net]
            tree = swapped(self.b.tree, [nodes[v.name]], [])
            if carrying and split:
                lost = min((sorted(g) for g in split), key=len)
                yield Case(
                    "via-out",
                    True,
                    f"the via of {v.net} at {v.at[0]:.1f}, {v.at[1]:.1f} "
                    "is gone, and carried current",
                    f"without it {lost} is joined to nothing else",
                    tree,
                    fill,
                )
            if not carrying and not split and self.elsewhere(v):
                yield Case(
                    "stitch-out",
                    False,
                    f"a via of {v.net} at {v.at[0]:.1f}, {v.at[1]:.1f} that only stitches is gone",
                    f"no pad or track of the net within {-alone(v):.1f} mm; every piece it "
                    "touched has pads and other vias; no pad is parted",
                    tree,
                    fill,
                )

    def signal_via_out(self) -> Iterator[Case]:
        for node in find_all(self.b.tree, "via"):
            net, at = _net(node), _xy(node)
            ends = {t.layer for t in self.b.tracks if t.net == net and at in (t.a, t.b)}
            if net not in self.b.poured and len(ends) == 2:
                yield Case(
                    "signal-via-out",
                    True,
                    f"a via of {net} is gone, and its tracks stay",
                    "tracks end there on both layers, and nothing joins them now",
                    swapped(self.b.tree, [node], []),
                    room=None,
                )

    def elsewhere(self, v: Thing) -> bool:
        """Whether both pieces that *v* joins are joined by two other vias at the least."""
        on = [set(names) for net, _, names in self.was if net == v.net and v.name in names]
        return (
            len(on) == 2
            and all(any("via" not in n for n in s) for s in on)
            and len([n for n in on[0] & on[1] if n != v.name and "via" in n]) >= 2
        )

    # What is no change

    def same(
        self, kind: str, why: str, proof: str, tree: Node, fill: str = "cut back"
    ) -> Case | None:
        """A case, if the pours join what they did and no net is parted or joined."""
        now = Layout(tree)
        if now.joins() != self.was or self.opened(now):
            return None
        return Case(kind, False, why, proof + "; joins of the pours and nets the same", tree, fill)

    def moved(self, lo: float, hi: float, fill: str = "cut back") -> Iterator[Case]:
        """One part put elsewhere with the ends of its tracks."""
        refs = [
            r
            for r, ts in self.parts.items()
            if any(
                t.shape.dwithin(Point(p), NEAR)
                for t in ts
                for k in self.b.tracks
                if k.net == t.net
                for p in (k.a, k.b)
            )
        ]
        self.random.shuffle(refs)
        if hi < 0.1:  # a nudge: the parts with the most pads are the hardest
            refs.sort(key=lambda r: -len(self.parts[r]))
        for ref in refs:
            for _ in range(8):
                far, a = self.random.uniform(lo, hi), self.random.randrange(8) * math.pi / 4
                dx, dy = round(far * math.cos(a), 3), round(far * math.sin(a), 3)
                tree = self.shoved(ref, dx, dy)
                if tree is None:
                    continue
                kind = "nudged" if hi < 0.1 else "moved"
                case = self.same(
                    kind,
                    f"{ref} is moved by {far:.2f} mm, with its tracks' ends",
                    "nothing lies where its pads and tracks went over",
                    cleared(self.b, tree),
                    fill,
                )
                if case is not None:
                    yield case
                    break

    def shoved(self, ref: str, dx: float, dy: float) -> Node | None:
        pads = self.parts[ref]
        fp = next(f for f in find_all(self.b.tree, "footprint") if _property(f, "Reference") == ref)
        if ref in self.b.bodies:
            body = shapely.affinity.translate(self.b.bodies[ref], dx, dy)
            if any(
                o != ref and body.intersects(b) and not b.intersects(self.b.bodies[ref])
                for o, b in self.b.bodies.items()
            ):
                return None
        at = _of(fp, "at")
        by = {id(fp): with_(fp, "at", num(float(at[1]) + dx), num(float(at[2]) + dy), *at[3:])}
        ends = {
            (t.net, t.layer, p)
            for t in self.b.tracks
            for p in (t.a, t.b)
            for pad in pads
            if pad.net == t.net and t.layer in pad.layers and pad.shape.dwithin(Point(p), NEAR)
        }
        carried = {
            id(t)
            for t in self.b.tracks
            if (t.net, t.layer, t.a) in ends or (t.net, t.layer, t.b) in ends
        }
        for pad in pads:
            swept = unary_union([pad.shape, shapely.affinity.translate(pad.shape, dx, dy)])
            for layer in pad.layers:
                mine = [t for t in self.b.things if t.net == pad.net]
                touching = [t for t in mine if t.ref == ref or t.shape.intersects(pad.shape)]
                if self.crowd(swept.convex_hull, layer, carried, [*pads, *touching]):
                    return None
        for t in self.b.tracks:
            if id(t) not in carried:
                continue
            new = [(p[0] + dx, p[1] + dy) if (t.net, t.layer, p) in ends else p for p in (t.a, t.b)]
            swept = MultiPoint([t.a, t.b, *new]).convex_hull
            touch = [x for x in self.b.things if x.net == t.net and x.shape.intersects(t.line)]
            if self.crowd(swept, t.layer, set(), touch, t.net):
                return None
            by[id(t.node)] = with_(
                with_(t.node, "start", num(new[0][0]), num(new[0][1])),
                "end",
                num(new[1][0]),
                num(new[1][1]),
            )
        return replaced(self.b.tree, by)

    def bent(self, kind: str, why: str, t: Track, pts: Sequence[Pt]) -> Case | None:
        """The track *t* gone through *pts* from end to end, if nothing lies between."""
        area = Polygon([*pts]) if len(pts) > 2 else t.shape
        touch = [x for x in self.b.things if x.net == t.net and x.shape.intersects(t.line)]
        if self.crowd(area.buffer(t.width / 2 + CLEARANCE), t.layer, set(), touch, t.net):
            return None
        pts = [t.a, *((round(p[0], 4), round(p[1], 4)) for p in pts[1:-1]), t.b]
        into = [segment(t.net, t.layer, t.width, p, q) for p, q in pairwise(pts)]
        return self.same(
            kind,
            f"{t.net} {why}",
            "nothing lies between the old way and the new",
            cleared(self.b, swapped(self.b.tree, [t.node], into)),
        )

    def shifted(self) -> Iterator[Case]:
        for s in self.random.sample(self.strands, len(self.strands)):
            t = max(s.tracks, key=lambda t: t.line.length)
            if (n := t.line.length) < 4:
                continue
            x, y = _unit(t.a, t.b)
            for off in (0.4, -0.4, 0.2, -0.2, 0.1, -0.1):
                pts = [
                    t.a,
                    *(
                        (t.a[0] + u * x - v * y, t.a[1] + u * y + v * x)
                        for u, v in (
                            (0.8, 0),
                            (0.8 + abs(off), off),
                            (n - 0.8 - abs(off), off),
                            (n - 0.8, 0),
                        )
                    ),
                    t.b,
                ]
                case = self.bent("shifted", f"runs {abs(off)} mm to one side", t, pts)
                if case is not None:
                    yield case
                    break

    def cornered(self) -> Iterator[Case]:
        for s in self.random.sample(self.strands, len(self.strands)):
            t = max(s.tracks, key=lambda t: t.line.length)
            x, y = _unit(t.a, t.b)
            for off in (0.7, -0.7, 0.4, -0.4):
                mid = ((t.a[0] + t.b[0]) / 2 - off * y, (t.a[1] + t.b[1]) / 2 + off * x)
                if t.line.length > 2:
                    case = self.bent("corner-added", "has a corner more", t, [t.a, mid, t.b])
                    if case is not None:
                        yield case
                        break

    def chamfered(self) -> Iterator[Case]:
        for s in self.random.sample(self.strands, len(self.strands)):
            for one, two, corner in zip(s.tracks, s.tracks[1:], s.points[1:], strict=False):
                d = min(1.0, one.line.length / 2, two.line.length / 2)
                p, q = (o.b if o.a == corner else o.a for o in (one, two))
                (x, y), (u, v) = _unit(corner, p), _unit(corner, q)
                if d < 0.4 or abs(x * v - y * u) < 0.3:
                    continue
                a = (round(corner[0] + d * x, 4), round(corner[1] + d * y, 4))
                c = (round(corner[0] + d * u, 4), round(corner[1] + d * v, 4))
                touch = [
                    x
                    for x in self.b.things
                    if x.net == s.net
                    and (x.shape.intersects(one.line) or x.shape.intersects(two.line))
                ]
                area = Polygon([a, corner, c]).buffer(s.width / 2 + CLEARANCE)
                if self.crowd(area, s.layer, set(), touch, s.net):
                    continue
                into = [segment(s.net, s.layer, s.width, *e) for e in ((p, a), (a, c), (c, q))]
                tree = cleared(self.b, swapped(self.b.tree, [one.node, two.node], into))
                case = self.same(
                    "corner-cut",
                    f"a corner of {s.net} is cut off by {d:.1f} mm",
                    "nothing lies in the corner cut off",
                    tree,
                )
                if case is not None:
                    yield case

    def slid(self) -> Iterator[Case]:
        """A branch point, on no pad and no via, put further along one of its arms."""
        at = defaultdict(list)
        for t in self.b.tracks:
            for p in (t.a, t.b):
                at[t.net, t.layer, p].append(t)
        for (net, layer, p), arms in at.items():
            if len(arms) != 3 or any(
                t.net == net and layer in t.layers and t.shape.dwithin(Point(p), 0.1)
                for t in self.b.things
            ):
                continue
            for arm in arms:
                for branch in arms:
                    if branch is arm or arm.line.length < 0.9 or branch.line.length < 0.5:
                        continue
                    end, far = (o.b if o.a == p else o.a for o in (arm, branch))
                    x, y = _unit(p, end)
                    d = min(1.0, arm.line.length / 2)
                    new = (round(p[0] + d * x, 4), round(p[1] + d * y, 4))
                    area = Polygon([p, new, far]).buffer(arm.width / 2 + CLEARANCE)
                    touch = [
                        t
                        for t in self.b.things
                        if t.net == net and t.shape.dwithin(Point(far), NEAR)
                    ]
                    if self.crowd(area, layer, set(), touch, net):
                        continue
                    into = [
                        segment(net, layer, arm.width, p, new),
                        segment(net, layer, arm.width, new, end),
                        segment(net, layer, branch.width, new, far),
                    ]
                    tree = cleared(self.b, swapped(self.b.tree, [arm.node, branch.node], into))
                    case = self.same(
                        "branch-slid",
                        f"a branch of {net} is {d:.1f} mm further on",
                        "nothing lies between the old branch and the new",
                        tree,
                    )
                    if case is not None:
                        yield case

    def rewritten(self) -> Iterator[Case]:
        """The same copper, said in other segments."""
        halves = []
        for t in self.b.tracks:
            m = ((t.a[0] + t.b[0]) / 2, (t.a[1] + t.b[1]) / 2)
            m = (round(m[0], 6), round(m[1], 6))
            halves += [segment(t.net, t.layer, t.width, *e) for e in ((t.a, m), (m, t.b))]
        nodes = [t.node for t in self.b.tracks]
        yield Case(
            "split",
            False,
            "every segment is two",
            "the same lines",
            swapped(self.b.tree, nodes, halves),
        )
        back = [segment(t.net, t.layer, t.width, t.b, t.a) for t in self.b.tracks]
        self.random.shuffle(back)
        vias = find_all(self.b.tree, "via")
        yield Case(
            "reversed",
            False,
            "segments are reversed, and listed in another order with the vias",
            "the same lines",
            swapped(self.b.tree, [*nodes, *vias], [*back, *reversed(vias)]),
        )

    def merged(self) -> Iterator[Case]:
        for s in self.random.sample(self.strands, len(self.strands)):
            line = list(shapely.get_coordinates(s.line.simplify(1e-4)))
            if len(line) < len(s.points):
                into = [
                    segment(s.net, s.layer, s.width, tuple(p), tuple(q)) for p, q in pairwise(line)
                ]
                yield Case(
                    "merged",
                    False,
                    f"segments of {s.net} in one line are one",
                    "the same line",
                    swapped(self.b.tree, [t.node for t in s.tracks], into),
                )

    def elsewhere_whole(self, by: float) -> Node:
        def go(node: Node) -> Node:
            if node and node[0] in ("at", "start", "mid", "end", "center", "xy") and len(node) > 2:
                return [node[0], num(float(node[1]) + by), num(float(node[2]) + by), *node[3:]]
            if node and node[0] == "footprint":
                at = _of(node, "at")
                return with_(node, "at", num(float(at[1]) + by), num(float(at[2]) + by), *at[3:])
            return [go(c) if isinstance(c, list) else c for c in node]

        keep = ("setup", "general", "paper", "layers")
        return [c if not isinstance(c, list) or c[0] in keep else go(c) for c in self.b.tree]

    def make(self) -> None:
        deep = self.deep
        self.detours()
        self.want("loop", self.loops())
        self.want("other-layer", self.other_layer())
        self.want("other-layer-no-via", self.through_pads())
        self.want("swap-crossed", self.crossed())
        self.want("swap-by-vias", self.over_and_back())
        self.want("too-full", self.too_full())
        self.want("pour-cut", self.cuts(thin=False), 3 if deep else 1)
        self.want("pad-out", self.pad_out(), 2 if deep else 1)
        self.want("via-out", self.via_out(carrying=True), 2 if deep else 1)
        self.want("signal-via-out", self.signal_via_out())
        if deep:
            self.want("pour-cut, by KiCad", self.cuts(thin=False, fill="kicad"))
            self.want("pad-out, by KiCad", self.pad_out(fill="kicad"))

        self.cases.append(
            Case("itself", False, "the board itself", "nothing is changed", self.b.tree)
        )
        self.cases.append(
            Case(
                "refilled",
                False,
                "filled again by KiCad",
                "no copper is changed",
                self.b.tree,
                "kicad",
            )
        )
        self.want("nudged", self.moved(0.05, 0.05), 3 if deep else 1)
        self.want("moved", self.moved(0.5, 1.0), 3 if deep else 1)
        if deep:
            self.want("moved, by KiCad", self.moved(0.5, 1.0, "kicad"))
        self.want("shifted", self.shifted(), 2 if deep else 1)
        self.want("corner-added", self.cornered())
        self.want("corner-cut", self.chamfered())
        self.want("branch-slid", self.slid())
        self.want("rewritten", self.rewritten(), 2)
        self.want("merged", self.merged())
        self.cases.append(
            Case(
                "board-moved",
                False,
                "the whole board is moved by 10 mm each way",
                "all goes as one",
                self.elsewhere_whole(10),
            )
        )
        self.want("stitch-out", self.via_out(carrying=False), 2 if deep else 1)
        self.want("pour-thinned", self.cuts(thin=True), 2 if deep else 1)


def _unit(a: Sequence[float], b: Sequence[float]) -> Pt:
    d = math.dist(a, b)
    return (b[0] - a[0]) / d, (b[1] - a[1]) / d


def _past(line: BaseGeometry, by: float) -> tuple[Pt, Pt]:
    """The ends of a straight *line*, each *by* further out."""
    a, b = line.coords[0], line.coords[-1]
    x, y = _unit(a, b)
    return (a[0] - by * x, a[1] - by * y), (b[0] + by * x, b[1] + by * y)


def _strip(line: LineString, width: float) -> BaseGeometry:
    return line.buffer(width / 2, cap_style="square")


def make(name: str) -> str:
    m = Maker(name)
    m.make()
    out = OUT / name
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("*"):
        if old.suffix in (".kicad_pcb", ".kicad_pro", ".kicad_prl", ".json"):
            old.unlink()
    project = BOARDS[name].with_suffix(".kicad_pro")
    said, count = [], Counter()
    for case in m.cases:
        count[case.kind] += 1
        file = f"{case.kind}-{count[case.kind]}"
        (out / f"{file}.kicad_pcb").write_text(dumps(case.tree) + "\n")
        (out / f"{file}.kicad_pro").write_text(
            project.read_text().replace(f"{BOARDS[name].stem}.", f"{file}.")
        )
        said.append(
            {
                "case": file,
                "kind": case.kind,
                "same": int(case.differ),
                "room": case.room,
                "fill": case.fill,
                "legal": case.legal,
                "why": case.why,
                "proof": case.proof,
            }
        )
    (out / "cases.json").write_text(json.dumps(said, indent=1) + "\n")
    return f"{name}: {len(said)} cases" + "".join(f"\n  could not make {x}" for x in m.missing)


def read_cases(names: Iterable[str]) -> list[tuple[str, dict]]:
    return [(n, c) for n in names for c in json.loads((OUT / n / "cases.json").read_text())]


def is_filled(name: str, case: dict) -> bool:
    return case["fill"] != "kicad" or (OUT / name / f"{case['case']}-drc.json").exists()


def check(name: str) -> str:
    """Every board of *name* proved again from its file."""
    old = Layout(parse(BOARDS[name].read_text()))
    was, had = old.joins(), old.faults()
    lines = []
    for _, case in read_cases([name]):
        if not is_filled(name, case):
            lines.append(f"{name} {case['case']}: not filled by KiCad yet")
            continue
        now = Layout(parse((OUT / name / f"{case['case']}.kicad_pcb").read_text()))
        bad = []
        if case["kind"] != "board-moved" and case["legal"] and (new := now.faults() - had):
            bad.append(f"is not legal: {sorted(new)[:3]}")
        joins = now.joins()
        if case["kind"] in ("pour-cut", "pad-out"):
            bad += ["pours join what they did"] if joins == was else []
        elif case["kind"] in ("stitch-out", "via-out"):
            gone = {t.name for t in old.things} - {t.name for t in now.things}
            left = Counter({(n, x, s - gone): k for (n, x, s), k in was.items()})
            bad += ["pours join other things"] if joins != left else []
        elif not case["same"] and joins != was:
            bad.append(f"pours differ: {sum((joins - was).values())} pieces")
        if case["fill"] == "kicad":
            report = json.loads((OUT / name / f"{case['case']}-drc.json").read_text())
            first = json.loads(BOARDS[name].with_name(f"{BOARDS[name].stem}-drc.json").read_text())
            errors = [
                Counter(v["type"] for v in r["violations"] if v["severity"] == "error")
                for r in (report, first)
            ]
            if errors[0] - errors[1]:
                bad.append(f"KiCad: {dict(errors[0] - errors[1])}")
            opened = len(report["unconnected_items"]) - len(first["unconnected_items"])
            if opened and case["kind"] not in ("pour-cut", "pad-out"):
                bad.append(f"KiCad: {opened} unconnected")
        lines += [f"{name} {case['case']}: {x}" for x in bad]
    return "\n".join([*lines, f"{name}: {len(read_cases([name]))} cases, {len(lines)} complaints"])


# Running


def ask(*args: object) -> tuple[int, str]:
    try:
        done = subprocess.run(
            [sys.executable, str(PROGRAM), *map(str, args)],
            capture_output=True,
            text=True,
            timeout=600,
        )
    except subprocess.TimeoutExpired:
        return -1, "ran past 600 s"
    said = (done.stdout.strip() or done.stderr.strip()).splitlines()
    return done.returncode, said[0 if done.returncode == 1 else -1][:150] if said else ""


def put(job: tuple[str, dict]) -> list[tuple[str, int, int, str]]:
    """Every question that is asked of one case: which, what it should say, and what it did."""
    name, case = job
    board, file = BOARDS[name], OUT / name / f"{case['case']}.kicad_pcb"
    out = [
        ("same", case["same"], *ask("same", board, file)),
        ("same, turned", case["same"], *ask("same", file, board)),
    ]
    if case["room"] is not None:
        out.append(("room", case["room"], *ask("room", file)))
    if case["legal"]:
        there = file.with_suffix(".topology")
        code, said = ask("read", file, "-o", there)
        out.append(("reads back", 0, *(ask("check", there) if code == 0 else (code, said))))
    return out


def run(names: Sequence[str], kind: str) -> int:
    if not PROGRAM.exists():
        raise SystemExit(f"there is no {PROGRAM}")
    jobs = [(n, c) for n, c in read_cases(names) if c["kind"].startswith(kind)]
    late = [(n, c["case"]) for n, c in jobs if not is_filled(n, c)]
    jobs = [(n, c) for n, c in jobs if is_filled(n, c)]
    total: dict[str, Counter] = defaultdict(Counter)
    print(f"{'board':18} {'case':22} {'asked':13} {'right':5} {'said':4} verdict")
    with ThreadPoolExecutor(PROCESSES) as pool:
        for (name, case), rows in zip(jobs, pool.map(put, jobs), strict=True):
            for asked, right, code, said in rows:
                verdict = (
                    "ok"
                    if code == right
                    else "MISS"
                    if (right, code) == (1, 0)
                    else "FALSE ALARM"
                    if (right, code) == (0, 1)
                    else "ERROR"
                )
                total[asked][verdict] += 1
                note = "" if verdict == "ok" else f": {case['why']} [{said}]"
                print(f"{name:18} {case['case']:22} {asked:13} {right:5} {code:4} {verdict}{note}")
    print(f"\n{'asked':13} {'right':>6} {'misses':>7} {'false alarms':>13} {'errors':>7}")
    for asked, n in total.items():
        print(f"{asked:13} {n['ok']:6} {n['MISS']:7} {n['FALSE ALARM']:13} {n['ERROR']:7}")
    for name, case in late:
        print(f"left out, KiCad has not filled it yet: {name} {case}")
    return int(any(n[v] for n in total.values() for v in ("MISS", "FALSE ALARM", "ERROR")))


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("do", choices=("make", "check", "run"))
    parser.add_argument("boards", nargs="*", metavar="BOARD", help=f"of {', '.join(BOARDS)}")
    parser.add_argument("--kind", default="", help="run: only the kinds that begin so")
    args = parser.parse_args()
    names = args.boards or list(BOARDS)
    if unknown := set(names) - set(BOARDS):
        parser.error(f"no board {', '.join(sorted(unknown))}")
    if args.do == "run":
        return run(names, args.kind)
    with ProcessPoolExecutor(min(PROCESSES, len(names))) as pool:
        said = list(pool.map(make if args.do == "make" else check, names))
    print(*said, sep="\n")
    return int(args.do == "check" and any("complaints" in s and ", 0 comp" not in s for s in said))


if __name__ == "__main__":
    raise SystemExit(main())
