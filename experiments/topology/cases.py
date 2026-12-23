"""Boards with one thing changed in each, and whether that makes another topology.

``python experiments/topology/cases.py make [BOARD ...]`` writes copies of the finished boards
under ``build/topology/cases/<board>/``, and ``cases.json`` beside them with the answers expected
of each, the reason, and how that was found. ``... run`` puts the program that reads and compares
topology to all of them, at most six at a time, and counts what it misses apart from its false
alarms. Boards that are named are run alone, so that they can go side by side.

``--set 2`` is a second set, in ``cases-2/``: other nets, parts, places and vias than the first,
whose ``cases.json`` has to be there, one board more, and the kinds that "What 'the same topology'
means" in ``docs/design/topology-experiment.md`` has settled since.

**The truth is worked out here,** and nothing of the program under test is used for it:

- A track sent another way: the old way and the new one make a closed curve. What it winds round
  was passed on the other side.
- A pour: which pads each piece of the fill touches, before and after. A track of its own net may
  be taken as part of it or not: a case has to come out the same both ways, or it is not asked.
- A change that is none: the area between the old copper and the new holds nothing of any other
  net, no hole, and no pad that the track did not touch already.
- A net left in two parts: its pads, tracks, vias and fill, grouped by what touches. `check` of
  the file read from such a board is to refuse it, which is ``reads`` 1 in ``cases.json``.
- A legal board: no track, via, pad or hole of two nets is nearer than 0.2 mm, nor any track to
  the edge than 0.5 mm, that was not so before. No fill is near another net's copper.

**How the pours are filled.** Where copper is laid in a pour, the old fill is cut back here from
the new copper by the pour's own clearance, slivers thinner than its least width go, and so does a
piece that touches nothing. It is not grown again where the old copper was. The few with
``"fill": "kicad"`` in ``cases.json`` are filled and saved by KiCad after ``make``, one by one:

    kicad-cli pcb drc --refill-zones --save-board --severity-all --format json \\
      -o build/topology/cases/BOARD/CASE-drc.json build/topology/cases/BOARD/CASE.kicad_pcb

``... check`` then proves every case again from its file, on KiCad's fill where there is one, puts
``reads`` right by it, and sees that KiCad finds no new kind of error.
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
    "usb-serial-card": ROOT
    / "build/bench/calibration/usb-serial-card-revised-start/check/finished.kicad_pcb",
}
SETS = {1: tuple(BOARDS)[:5], 2: tuple(BOARDS)}
DEEP = {"solar-charger", "usb-parallel", "usb-serial-card"}
FACES = ("F.Cu", "B.Cu")
OTHER = {"F.Cu": "B.Cu", "B.Cu": "F.Cu"}
CLEARANCE, EDGE = 0.2, 0.5  # millimetres: the rules of every board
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
    said = [v for v in (find(node, "drill") or [])[1:] if isinstance(v, Sym) and v != "oval"]
    return max(map(float, said), default=0.0)


class Layout:
    """What this file needs to know of one board."""

    def __init__(self, tree: Node) -> None:
        self.tree = tree
        self.known: dict[tuple, BaseGeometry] = {}
        self.tracks = []
        for s in find_all(tree, "segment"):
            layer, width = str(_of(s, "layer")[1]), float(_of(s, "width")[1])
            self.tracks.append(Track(s, _net(s), layer, _xy(s, "start"), _xy(s, "end"), width))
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

    def holds(self, tracks: bool) -> Counter[tuple[str, str, frozenset[str]]]:
        """The pads that each piece of each pour has, with the net's own *tracks* taken as part
        of the pour or not. Pieces with no pad are left out."""
        out: Counter = Counter()
        for (net, layer), pieces in self.pieces.items():
            on = [t.shape for t in self.tracks if (t.net, t.layer) == (net, layer) and tracks]
            pads = [t for t in self.things if t.net == net and layer in t.layers and t.ref]
            for piece in shapely.get_parts(unary_union([*pieces, *on])):
                if not any(piece.intersects(p) for p in pieces):
                    continue  # it is a track by itself
                if has := frozenset(t.name for t in pads if piece.dwithin(t.shape, NEAR)):
                    out[net, layer, has] += 1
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


def lay(net: str, width: float, *legs: tuple[str, Sequence[Pt] | BaseGeometry]) -> list[Node]:
    """Segments of *net* along each line on its layer."""
    out = []
    for layer, line in legs:
        points = shapely.get_coordinates(line) if isinstance(line, BaseGeometry) else line
        for a, b in pairwise(points):
            if math.dist(a, b) > 1e-6:
                ends = [[Sym("start"), *map(num, a)], [Sym("end"), *map(num, b)]]
                more = [[Sym("width"), num(width)], [Sym("layer"), layer], [Sym("net"), net], _id()]
                out.append([Sym("segment"), *ends, *more])
    return out


def via(net: str, at: Pt) -> Node:
    size = [[Sym("at"), *map(num, at)], [Sym("size"), num(VIA)], [Sym("drill"), num(DRILL)]]
    return [Sym("via"), *size, [Sym("layers"), *FACES], [Sym("net"), net], _id()]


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
        if best is None:  # it touches the ring to its right: from the nearest corner, then
            i = min(range(len(out)), key=lambda i: math.dist(out[i], (x, y)))
            out = [*out[: i + 1], *hole[k:], *hole[: k + 1], *out[i:]]
            continue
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


def sides(points: Sequence[Pt]) -> list[LineString]:
    """The sides of the triangles between *points*."""
    return [*shapely.get_parts(shapely.delaunay_triangles(MultiPoint(points), only_edges=True))]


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
        other = OTHER[s.layer]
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
    ends = (s.layer, substring(s.line, 0, d.start)), (s.layer, substring(s.line, d.end, 1e9))
    new = lay(s.net, s.width, *ends, *d.legs, *([(s.layer, d.old)] if keep else []))
    new += [via(s.net, line[-1]) for _, line in d.legs[:-1]]
    return cleared(b, swapped(b.tree, [t.node for t in s.tracks], new))


# The cases


@dataclass
class Case:
    kind: str
    differ: bool
    of: tuple[str, str]  # what it is about, and where: a second set takes others
    why: str
    proof: str
    tree: Node
    fill: str = "cut back"  # or "kicad"
    legal: bool = True
    room: int | None = 0  # what `room` is to say; None where it is not asked


@dataclass(frozen=True)
class Frame:
    """Places by how far along a track they are, and how far to its left."""

    a: Pt
    x: float
    y: float

    @classmethod
    def on(cls, t: Track) -> Frame:
        return cls(t.a, *_unit(t.a, t.b))

    def at(self, along: float, across: float) -> Pt:
        x, y = self.x, self.y
        return (
            round(self.a[0] + along * x - across * y, 4),
            round(self.a[1] + along * y + across * x, 4),
        )

    def of(self, p: Pt) -> Pt:
        dx, dy = p[0] - self.a[0], p[1] - self.a[1]
        return dx * self.x + dy * self.y, dy * self.x - dx * self.y


def family(kind: str) -> str:
    """Kinds that are about the same things, and so should not take the same ones."""
    alike = {"nudged": "moved", "too-full": "moved", "repoured": "bare-piece"}
    kind = kind if kind.startswith("swap") else kind.removesuffix("-by-vias")
    return alike.get(kind, kind)


class Maker:
    """The cases of one board. *before* are those of the first set, for a second."""

    def __init__(self, name: str, before: Iterable[dict] = (), first: bool = True) -> None:
        self.name, self.first = name, first
        self.b = Layout(parse(BOARDS[name].read_text()))
        self.deep = name in DEEP
        self.was = self.b.joins()
        self.held = [self.b.holds(tracks) for tracks in (False, True)]
        self.nets = {t.net for t in self.b.things if t.ref}
        self.whole = {net: self.b.parted(net) for net in self.nets | self.b.poured}
        self.faults = self.b.faults()
        self.strands = strands(self.b)
        self.signals = [s for s in self.strands if s.net not in self.b.poured]
        self.parts: dict[str, list[Thing]] = defaultdict(list)
        for t in self.b.things:
            if t.ref:
                self.parts[t.ref].append(t)
        self.vias = {f"via {_of(n, 'uuid')[1]}": n for n in find_all(self.b.tree, "via")}
        self.random = random.Random(name if first else f"{name}, again")
        self.cases: list[Case] = []
        self.missing: list[str] = []
        self.taken = {(family(c["kind"]), *c["of"]) for c in before}
        self.mains = {t[:2] for t in self.taken}
        self.cut_at: list[tuple[str, str, bool, BaseGeometry]] = [
            (*c["of"][0].split("|"), c["kind"] == "pour-thinned", Point(json.loads(c["of"][1])))
            for c in before
            if c["kind"] in ("pour-cut", "pour-thinned")
        ]
        self.pads_out = {c["of"][0] for c in before if c["kind"] == "pad-out"}

    def want(self, kind: str, found: Iterable[Case], most: int = 1) -> None:
        """The first *most* that are as legal as they have to be: of things that the first set
        did not take, or else of the same in other places."""
        start, n = time.monotonic(), 0
        later: list[Case] = []

        def chosen() -> Iterator[Case]:
            for case in found:
                if case.of[0] and (family(case.kind), *case.of) in self.taken:
                    continue
                if not case.of[0] or (family(case.kind), case.of[0]) not in self.mains:
                    yield case
                elif len(later) < 12:
                    later.append(case)
                else:
                    break
            yield from later

        for case in chosen():
            if case.legal and Layout(case.tree).faults() - self.faults:
                continue
            self.cases.append(case)
            if not self.first:
                self.mains.add((family(case.kind), case.of[0]))
            n += 1
            if n == most:
                break
        if n < most:
            self.missing.append(f"{kind}: {n} of {most}")
        print(f"{self.name}: {kind}, {n} of {most}, {time.monotonic() - start:.0f} s", flush=True)

    def change(self, out: Iterable[Track], into: Iterable[Node]) -> Node:
        return cleared(self.b, swapped(self.b.tree, [t.node for t in out], into))

    def pours_same(self, tree: Node) -> str:
        return "the same" if Layout(tree).joins() == self.was else "changed as well"

    def opened(self, now: Layout) -> bool:
        """Whether some net's pads are joined otherwise than they were."""
        return any(now.parted(n) != self.whole[n] for n in self.nets)

    def held_same(self, now: Layout) -> bool:
        """Whether each piece of each pour has the pads it had, its net's tracks counted as part
        of it or not, and no net is parted."""
        return [now.holds(False), now.holds(True)] == self.held and not self.opened(now)

    def carries(self, v: Thing) -> frozenset[frozenset[str]]:
        """The groups of pads that there are only when *v* is gone."""
        return self.b.parted(v.net, without=v.name) - self.whole[v.net]

    # Tracks sent another way

    def targets(self, s: Strand) -> list[list[Thing]]:
        """What *s* might go round: first what no track holds on its layer."""
        out: list[list[Thing]] = []
        for things in self.parts.values():
            here = [t for t in things if s.layer in t.layers]
            near = [t for t in here if t.shape.distance(s.line) < 2.5]
            out += [[t] for t in near]
            out += [here] if near and 1 < len(here) <= 3 else []
        vias = [t for t in self.b.things if not t.ref and t.shape.distance(s.line) < 2]
        out += [[t] for t in vias if t.net not in self.b.poured]
        out = [ts for ts in out if all(t.net != s.net for t in ts)]
        self.random.shuffle(out)
        held = [t for t in self.b.tracks if t.layer == s.layer]

        def fixed(things: list[Thing]) -> bool:
            on = ((t, k) for t in things for k in held if t.net == k.net)
            return any(t.shape.dwithin(k.line, NEAR) for t, k in on)

        out.sort(key=fixed)
        return out if self.first else [*([t] for t in vias if t.net in self.b.poured), *out]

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
        if not self.first:
            said["several"] = "round the other side of several pads"
            said["stitch"] = "round the other side of a via that only stitches"
        for vias in (False, True):
            found: dict[str, list[tuple[float, Detour]]] = defaultdict(list)
            seen, tries = set(), 0
            if vias:
                said.pop("stitch", None)
            for s in self.random.sample(self.signals, len(self.signals)):
                most = (12 if self.deep else 6) if vias else 14 if self.first else 24
                for pads in [*self.targets(s)[:most], *self.through(s)]:
                    if vias and min(len(found[k]) for k in said) >= 4:
                        break
                    tries += 1
                    if not self.first and tries > 250:  # a big board has more than it needs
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
                if self.first:
                    most = 2 if self.deep and not vias and kind != "via" else 1
                else:
                    most = (1 if vias else 2) + (self.deep and kind in ("via", "stitch"))
                self.want(name, self.sent(name, what, found[kind]), most)

    def sent(self, name: str, what: str, found: list[tuple[float, Detour]]) -> Iterator[Case]:
        tried, used, still = [], set(), name == "round-stitch"
        for _, d in sorted(found, key=lambda f: f[0])[: 10 if self.first else 16]:
            tree = laid(self.b, d)
            now = Layout(tree)
            same = "the same" if now.joins() == self.was else "changed as well"
            if self.opened(now):
                same += ", and a pad cut off"
            if not still or self.held_same(now):
                tried.append((len(same), len(tried), d, tree, same))
        for _, _, d, tree, same in sorted(tried, key=lambda x: x[:2]):
            if d.strand.net in used:
                continue
            used.add(d.strand.net)
            names = ", ".join(sorted(t.name for t in d.round))
            why = f"{d.strand.net} goes {what}"
            proof = f"old and new way wind round {names}; {len(d.legs) - 1} new vias; joins of "
            proof += f"the pours {same}; {d.longer:+.1f} mm"
            proof += "; no pad is parted without those vias, nor put in another piece" * still
            yield Case(name, not still, (d.strand.net, names), why, proof, tree)

    def sort(self, d: Detour) -> str:
        pads = [t for t in d.round if t.ref]
        refs = {t.ref for t in pads}
        if not pads:
            if any(t.net not in self.b.poured for t in d.round):
                return "via"
            stitch = not self.first and d.round and not any(self.carries(t) for t in d.round)
            return "stitch" if stitch else ""
        if all(t.ref.rstrip("0123456789") in ("H", "MH") for t in pads):
            return "hole"
        if len(refs) > 1:
            return "" if self.first else "several"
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
        pairs = set()
        for t in part:
            rest = (o for o in part if o is not t)
            pairs.add(frozenset((t, min(rest, key=lambda o: math.dist(o.at, t.at)))))
        for side in sides(list(by)):
            pairs.add(frozenset(by[_pt(p)] for p in side.coords))
        found = set()
        for pair in pairs:
            line, rest = LineString([t.at for t in pair]), (t for t in part if t not in pair)
            if way.crosses(line) and not any(t.shape.intersects(line) for t in rest):
                found.add(frozenset(t.name for t in pair))
        return found

    def under_parts(self) -> Iterator[Case]:
        """A strand that passes differently under pads that are only on the other layer."""
        for s in self.signals:
            other = [t for t in self.b.things if t.ref and s.layer not in t.layers]
            near = sorted((t.shape.distance(s.line), i) for i, t in enumerate(other))
            for _, i in [n for n in near if n[0] < 2][:8]:
                d = detour(self.b, s, [other[i]], 1.2)
                if d is None or any(t.ref or t.net not in self.b.poured for t in d.round):
                    continue
                curve = [*d.old, *reversed(d.new), d.old[0]]
                under = ", ".join(t.name for t in other if winding(curve, t.at))
                tree = laid(self.b, d)
                if under and not any(self.carries(t) for t in d.round) \
                        and self.held_same(Layout(tree)):  # fmt: skip
                    why = f"{s.net} on {s.layer} passes differently under {under}"
                    proof = "nothing on its own layer lies between the two ways but, at most, "
                    proof += "vias that only stitch"
                    yield Case("under-part", False, (s.net, under), why, proof, tree)
                    break

    def loops(self) -> Iterator[Case]:
        """A strand that goes by on both sides: a ring of its own track round a pad."""
        near = []
        for i, t in enumerate(self.b.things):
            on = [k for k in self.b.tracks if k.net == t.net and k.line.dwithin(t.shape, NEAR)]
            for s in self.signals:
                far = t.shape.distance(s.line)
                if t.ref and t.net != s.net and s.layer in t.layers and far < 4:
                    if any(k.layer == s.layer for k in on):
                        continue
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
                why = f"{s.net} makes a full loop round {t.name}"
                proof = f"the ring of its own track winds round {t.name} and no other pad; no "
                proof += f"track had to be crossed; joins of the pours {same}"
                case = Case("loop", True, (s.net, t.name), why, proof, tree)
                if same == "the same":
                    yield case
                else:
                    later.append(case)
                break
        yield from later

    def spirals(self) -> Iterator[Case]:
        """A track that goes once round the pad it ends on before it lands."""
        for s in self.signals:
            for line in (s.line, s.line.reverse()):
                end = _pt(line.coords[-1])
                pads = self.touching(s.net, s.layer, Point(end))
                if len(pads) != 1 or not pads[0].ref:
                    continue
                pad, no = pads[0], blocked(self.b, s.net, s.layer, s.width, but=[pads[0].name])
                if any(k.net == s.net and k.layer == s.layer and k not in s.tracks
                       and k.shape.dwithin(pad.shape, 0.6) for k in self.b.tracks):  # fmt: skip
                    continue
                for gap in (0.35, 0.2):
                    area = pad.shape.buffer(s.width / 2 + gap)
                    ring, cross = area.exterior, line.intersection(area.exterior)
                    if not isinstance(cross, Point) or area.contains(Point(line.coords[0])):
                        continue
                    a = ring.project(cross)
                    round_ = [*shapely.get_coordinates(substring(ring, a, ring.length)),
                              *shapely.get_coordinates(substring(ring, 0, a))]  # fmt: skip
                    turn = LineString(round_)
                    turn = substring(turn, 0, turn.length - s.width - 0.3).simplify(0.01)
                    head = substring(line, 0, line.project(cross))
                    new = LineString([*head.coords, *turn.coords[1:], end])
                    if no.intersects(LineString([*turn.coords, end])) or not new.is_simple:
                        continue
                    if [t for t in self.b.things if s.layer in t.layers and t is not pad
                            and t.shape.intersects(area)]:  # fmt: skip
                        continue
                    tree = self.change(s.tracks, lay(s.net, s.width, (s.layer, new)))
                    if self.held_same(Layout(tree)):
                        why = f"{s.net} winds once round {pad.name}, where it ends"
                        proof = f"nothing else is within the turn, {gap} mm off the pad"
                        yield Case("wound-at-end", False, (s.net, pad.name), why, proof, tree)
                        break

    def too_full(self) -> Iterator[Case]:
        """A part put so near to a track that the gap it runs in no longer has room for it."""
        pads = [t for t in self.b.things if t.ref]
        for t in self.b.tracks:
            by = [(p, p.shape.distance(t.shape)) for p in pads
                  if t.layer in p.layers and p.net != t.net]  # fmt: skip
            near = [p for p in by if p[1] < 2]
            for (a, have), (b, far) in product(near, near):
                if have > 0.3 or b.ref == a.ref or far <= 0.1:
                    continue
                if not shapely.shortest_line(a.shape, b.shape).crosses(t.line):
                    continue
                line = shapely.shortest_line(b.shape, t.shape)
                (x, y), go = _unit(line.coords[0], line.coords[1]), far - 0.05
                tree = self.shoved(b.ref, round(go * x, 4), round(go * y, 4))
                if tree is None:
                    continue
                now = {x.name: x.shape for x in Layout(tree).things}
                gap, need = now[a.name].distance(now[b.name]), t.width + 2 * CLEARANCE
                if gap < need - 0.05:
                    why = f"{b.ref} is moved by {go:.2f} mm, until {t.net} has no room"
                    proof = f"the gap from {a.name} to {b.name} is {gap:.2f} mm, and the track "
                    proof += f"beside {a.name} by {have:.2f} mm needs {need:.2f}"
                    tree = cleared(self.b, tree)
                    for case in self.same("too-full", (b.ref, t.net), why, proof, tree):
                        case.legal, case.room = False, 1
                        yield case

    # Another layer, and another order

    def spot(self, at: Pt, net: str, but: str = "") -> bool:
        """Whether a new via may stand *at*, were the one named *but* not there."""
        p, far = Point(at), VIA / 2 + CLEARANCE + SPARE
        if self.b.inside.exterior.distance(p) < EDGE + VIA / 2 + SPARE:
            return False
        for t in self.b.things:
            if t.name != but and (
                (t.drill and math.dist(at, t.at) < (t.drill + DRILL) / 2 + HOLES + SPARE)
                or t.shape.distance(p) < far
            ):
                return False
        return all(t.net == net or t.shape.distance(p) >= far for t in self.b.tracks)

    def no(self, net: str, layer: str, width: float, but: Iterable[str] = ()) -> BaseGeometry:
        area = blocked(self.b, net, layer, width, but=but)
        shapely.prepare(area)
        return area

    def touching(self, net: str, layer: str, *what: BaseGeometry) -> list[Thing]:
        """The pads and vias of *net* on *layer* that any of *what* touches."""
        mine = (t for t in self.b.things if t.net == net and layer in t.layers)
        return [t for t in mine if any(t.shape.dwithin(w, NEAR) for w in what)]

    def other_layer(self) -> Iterator[Case]:
        for s in sorted(self.signals, key=lambda s: -s.line.length):
            other = OTHER[s.layer]
            no, n = self.no(s.net, other, s.width), s.line.length
            along = np.arange(0.8, n - 0.8, 0.4)
            spots = [x for x in along if self.spot(_pt(s.line.interpolate(x).coords[0]), s.net)]
            pairs = [(q - p, p, q) for p in spots for q in spots if 3 <= q - p <= 12]
            for _, p, q in sorted(pairs, reverse=True)[:60]:
                mid = substring(s.line, p, q)
                if no.intersects(mid):
                    continue
                ends = (s.layer, substring(s.line, 0, p)), (s.layer, substring(s.line, q, n))
                into = lay(s.net, s.width, ends[0], (other, mid), ends[1])
                into += [via(s.net, _pt(mid.coords[k])) for k in (0, -1)]
                tree = self.change(s.tracks, into)
                why = f"{s.net} goes on {other} for {q - p:.1f} mm, by two new vias"
                proof = "the stretch lies over its old place, on the other layer; joins "
                proof += f"of the pours {self.pours_same(tree)}"
                yield Case("other-layer", True, (s.net, ""), why, proof, tree)
                break

    def through_pads(self) -> Iterator[Case]:
        """From a drilled pad to a drilled pad: the other layer, and no via to show for it."""
        for s in sorted(self.signals, key=lambda s: s.line.length):
            ends = []
            for p in (s.points[0], s.points[-1]):
                on = self.touching(s.net, s.layer, Point(p))
                ends += [t for t in on if t.ref and t.drill][:1]
            if len(ends) < 2 or ends[0] is ends[1]:
                continue
            other, names = OTHER[s.layer], [t.name for t in ends]
            no = blocked(self.b, s.net, other, s.width, but=names, own=self.b.tracks)
            legs: list[Leg] | None = [(other, list(s.points))]
            if no.intersects(s.line):
                legs = way({other: no}, None, s.points[0], s.points[-1], other)
            if legs is None:
                continue
            tree = self.change(s.tracks, lay(s.net, s.width, *legs))
            why = f"{s.net} from {names[0]} to {names[1]} goes on {other}"
            proof = "both ends are drilled pads, so no via is new; joins of the pours "
            proof += self.pours_same(tree)
            yield Case("other-layer-no-via", True, (s.net, names[0]), why, proof, tree)

    def links(
        self, layer: str, without: str, stitches: bool
    ) -> list[tuple[list[Thing], LineString]]:
        """The sides of the triangles between the pads, holes and vias of a layer and the corners
        of the outline, each with what is at its ends."""
        by = {_pt(p): None for p in self.b.inside.exterior.simplify(0.05).coords[:-1]}
        by |= {t.at: t for t in self.b.things if layer in t.layers and t.name != without
               and (stitches or t.ref or t.net not in self.b.poured)}  # fmt: skip
        return [([t for p in side.coords if (t := by[_pt(p)])], side) for side in sides(list(by))]

    def slides(self, past: bool) -> Iterator[Case]:
        """A signal's via put further along one of its tracks: the other layer's follows it."""
        for name, node in self.vias.items():
            net, at = _net(node), _xy(node)
            ends = [
                (s, s.line if s.points[0] == at else s.line.reverse())
                for s in self.signals
                if s.net == net and at in (s.points[0], s.points[-1])
            ]
            if len(ends) != 2 or ends[0][0].layer == ends[1][0].layer:
                continue
            links = {(x, k): self.links(x, name, k) for x in FACES for k in (False, True)}
            every = np.array([side for some in links.values() for _, side in some])
            for (s, line), (o, oline) in (ends, ends[::-1]):
                no = self.no(net, o.layer, o.width, but=[name])
                gaps = [k for k in links[s.layer, True]
                        if k[1].crosses(line) and self.narrow(net, s.layer, name, *k)]  # fmt: skip
                if past and not gaps:
                    continue
                best = None
                for d in np.arange(0.4, min(line.length - 0.8, 9), 0.2):
                    cut = LineString(shapely.get_coordinates(substring(line, 0, d)))
                    rest = substring(line, d, line.length)
                    new = _pt(cut.coords[-1])
                    if no.intersects(cut):
                        break
                    if not self.spot(new, net, name):
                        continue
                    if oline.length > 0.5 and d > 0.5 and substring(cut, 0.5, d).distance(
                            substring(oline, 0.3, oline.length)) < s.width + 0.1:  # fmt: skip
                        break
                    by = [k for k in gaps if k[1].crosses(cut) and k[1].distance(rest) > 0.4]
                    if past and by:
                        best = d, cut, rest, new, by
                        break
                    if not past:
                        if shapely.intersects(every, cut.buffer(0.15)).any():
                            break
                        best = d, cut, rest, new, []
                if best is None:
                    continue
                d, cut, rest, new, by = best
                into = lay(net, o.width, (o.layer, cut.reverse()), (o.layer, oline))
                into += [*lay(net, s.width, (s.layer, rest)), with_(node, "at", *map(num, new))]
                tree = cleared(
                    self.b,
                    swapped(self.b.tree, [node, *(t.node for t in s.tracks + o.tracks)], into),
                )
                if not self.held_same(Layout(tree)):
                    continue
                why = f"the via of {net} at {at[0]:.1f}, {at[1]:.1f} is {d:.1f} mm further on"
                if past:
                    names = " and ".join(t.name for t in by[0][0])
                    proof = f"on {s.layer} the track went between {names}, next to each other, "
                    proof += "and no longer does"
                else:
                    proof = "it crosses no side of the triangles between the pads, holes, vias and "
                    proof += "corners of either layer"
                kind = "via-slid-past" if past else "via-slid"
                yield Case(kind, past, (net, name), why, proof, tree)
                break

    def narrow(self, net: str, layer: str, without: str, ends: list[Thing], side: LineString
               ) -> bool:  # fmt: skip
        """Whether *side* is a gap between two pads or signal vias that any triangles would have:
        there is nothing else in the circle on it."""
        if len(ends) != 2 or any(
            t.net == net or not t.ref and t.net in self.b.poured for t in ends
        ):
            return False
        mid, half = side.interpolate(0.5, normalized=True), side.length / 2 + 0.05
        rest = (t for t in self.b.things if layer in t.layers and t.name != without)
        return ends[0].shape.distance(ends[1].shape) < 3.5 and not any(
            t not in ends and mid.distance(Point(t.at)) < half for t in rest
        )

    def neighbours(self, long: float) -> Iterator[tuple[Strand, Track, Strand, Track, float]]:
        """Straight stretches of two signals side by side with nothing between, and how far
        apart: to the left of the first as it runs is less than 0."""
        runs = [(s, t) for s in self.signals for t in s.tracks if t.line.length >= long]
        found = []
        for (s, t), (o, u) in product(runs, runs):
            if o.net == s.net or o.layer != s.layer:
                continue
            (p, apart), (q, too) = (Frame.on(t).of(e) for e in (u.a, u.b))
            over = min(t.line.length, max(p, q)) - max(0.0, min(p, q))
            if abs(too - apart) < 0.02 and 0.3 < abs(apart) < 3 and over >= long:
                found.append((abs(apart), len(found), s, t, o, u, apart))
        for _, _, *two in sorted(found, key=lambda f: f[:2]):
            yield tuple(two)

    def over_and_back(self) -> Iterator[Case]:
        """Legal: one of two neighbours goes under the other, runs on its far side, and comes
        back under it."""
        for s, t, o, _, apart in self.neighbours(4.0):
            f, side, other = Frame.on(t), math.copysign(1, apart), OTHER[s.layer]
            off = VIA / 2 + CLEARANCE + o.width / 2 + 2 * SPARE
            near, far = side * min(0.0, abs(apart) - off), side * (abs(apart) + off)
            no = {x: self.no(s.net, x, s.width) for x in (s.layer, other)}
            jog, n = abs(near), t.line.length

            def legs(p: float, q: float, f: Frame = f, near: float = near, far: float = far,
                     jog: float = jog, s: Strand = s, other: str = other) -> list[Leg]:  # fmt: skip
                a, b, c, d = f.at(p, near), f.at(p, far), f.at(q, far), f.at(q, near)
                first, last = [f.at(p - jog, 0), a], [d, f.at(q + jog, 0)]
                home = s.layer
                return [
                    (home, first),
                    (other, [a, b]),
                    (home, [b, c]),
                    (other, [c, d]),
                    (home, last),
                ]

            for p in np.arange(jog + 0.1, n, 0.3):
                found = None
                for q in np.arange(n - jog - 0.1, p + 1.5, -0.3):
                    way = legs(p, q)
                    vias = [line[0] for _, line in way[1:]]
                    if all(self.spot(v, s.net) for v in vias) and not any(
                        no[x].intersects(LineString(line)) for x, line in way if line[0] != line[1]
                    ):
                        found = way, vias, q
                        break
                if found is None:
                    continue
                way, vias, q = found
                ends = (s.layer, [t.a, way[0][1][0]]), (s.layer, [way[-1][1][1], t.b])
                into = lay(s.net, s.width, ends[0], *way, ends[1]) + [via(s.net, v) for v in vias]
                tree = self.change([t], into)
                order = self.order(tree, s.layer, f, (p + q) / 2, (s.net, o.net))
                why = f"{s.net} and {o.net} change places for {q - p:.1f} mm, under and back"
                proof = f"across the middle {order}; joins of the pours {self.pours_same(tree)}"
                yield Case("swap-by-vias", True, (_both(s.net, o.net), ""), why, proof, tree)
                break

    def order(self, tree: Node, layer: str, f: Frame, along: float, nets: tuple[str, str]) -> str:
        """Which of two nets comes first across a line at right angles to them, then and now."""
        cut = LineString([f.at(along, -5), f.at(along, 5)])

        def one(b: Layout) -> list[str]:
            hits = defaultdict(list)
            for t in b.tracks:
                if t.net in nets and t.layer == layer and (hit := t.line.intersection(cut)):
                    hits[t.net].append(cut.project(hit.centroid))
            near = {net: min(hits[net], key=lambda h: abs(h - 5)) for net in nets}
            return sorted(nets, key=lambda net: near[net])

        old, new = one(self.b), one(Layout(tree))
        assert old != new, "the two did not change places"
        return f"{' then '.join(old)} is now {' then '.join(new)}"

    def crossed(self) -> Iterator[Case]:
        """The two change places on one layer. They have to cross twice, so it is not legal."""
        for s, t, o, u, apart in (*self.neighbours(4.0), *self.neighbours(2.4)):
            f, d = Frame.on(t), abs(apart)
            first, last = sorted((u.a, u.b), key=lambda p: f.of(p)[0])
            lo, hi = max(0.0, f.of(first)[0]) + 0.4, min(t.line.length, f.of(last)[0]) - 0.4
            if hi - lo < 2 * d + 1:
                continue
            lane = Polygon([f.at(lo, 0), f.at(hi, 0), f.at(hi, apart), f.at(lo, apart)])
            if self.crowd(lane, s.layer, {id(t), id(u)}):
                continue

            def swap(a: Pt, home: float, away: float, c: Pt, f: Frame = f, lo: float = lo,
                     hi: float = hi, d: float = d) -> list[Pt]:  # fmt: skip
                mid = f.at(lo, home), f.at(lo + d, away), f.at(hi - d, away), f.at(hi, home)
                return [a, *mid, c]

            into = lay(s.net, s.width, (s.layer, swap(t.a, 0.0, apart, t.b)))
            into += lay(o.net, o.width, (s.layer, swap(first, apart, 0.0, last)))
            tree = self.change([t, u], into)
            order = self.order(tree, s.layer, f, (lo + hi) / 2, (s.net, o.net))
            why = f"{s.net} and {o.net} change places for {hi - lo:.1f} mm on one layer"
            proof = f"across the middle {order}, and nothing lay between them; they cross "
            proof += "twice, so it is not a legal board"
            of = _both(s.net, o.net), ""
            yield Case("swap-crossed", True, of, why, proof, tree, legal=False, room=None)

    def reordered(self) -> Iterator[Case]:
        """A net whose pads A, B and C were joined A to B to C, and now B to A to C."""
        ends: dict[str, list[tuple[Strand, Thing, Thing]]] = defaultdict(list)
        for s in self.signals:
            on = [self.touching(s.net, s.layer, Point(p)) for p in (s.points[0], s.points[-1])]
            if all(len(x) == 1 and x[0].ref for x in on) and on[0] != on[1]:
                ends[s.net] += [(s, on[0][0], on[1][0]), (s, on[1][0], on[0][0])]
        tries = []
        for net, runs in ends.items():
            joined = {frozenset((b.name, c.name)) for _, b, c in runs}
            for (x, b, c), (y, b2, a) in product(runs, runs):
                apart = frozenset((a.name, c.name)) not in joined and a is not c
                if x is not y and b is b2 and apart and x.layer in a.layers:
                    tries.append((math.dist(a.at, c.at), len(tries), net, x, y, a, b, c))
        found = []
        for _, i, net, x, y, a, b, c in sorted(tries, key=lambda t: t[:2])[:24]:
            no = blocked(self.b, net, x.layer, x.width, but=[a.name, c.name])
            own = [t.shape.buffer(x.width / 2 + 0.1) for t in self.b.tracks
                   if t.net == net and t.layer == x.layer and t not in x.tracks]  # fmt: skip
            no = no.union(unary_union(own).difference(a.shape.buffer(0.3)))
            legs = way({x.layer: no}, None, a.at, c.at, x.layer)
            if legs is None:
                continue
            tree = self.change(x.tracks, lay(net, x.width, *legs))
            if self.opened(Layout(tree)):
                continue

            def run(s: Strand, start: Thing) -> list[Pt]:
                near = Point(s.points[0]).distance(Point(start.at))
                far = Point(s.points[-1]).distance(Point(start.at))
                return [*s.points] if near < far else [*s.points[::-1]]

            curve = [a.at, *run(y, a), *run(x, b), c.at, *reversed(legs[0][1])]
            within = [
                t.name
                for t in self.b.things
                if x.layer in t.layers
                and t.net != net
                and (t.ref or t.net not in self.b.poured)
                and winding(curve, t.at)
            ]
            why = f"{c.name} of {net} is joined to {a.name}, and no longer to {b.name}"
            proof = f"{a.name} is still joined to {b.name}: another pair of pads has a track "
            proof += f"of its own; between the two ways lie {', '.join(within) or 'no pads'}"
            case = Case("reordered", True, (net, c.name), why, proof, tree)
            found.append((len(within), i, case))
        yield from (case for _, _, case in sorted(found, key=lambda f: f[:2]))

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
        things = (t for t in self.b.things if layer in t.layers and t.name not in skip)
        tracks = (
            t for t in self.b.tracks if t.layer == layer and id(t) not in but and t.net != net
        )
        return [t.name for t in (*things, *tracks) if t.shape.intersects(area)]

    # Pours

    @cached_property
    def across(self) -> list[tuple]:
        """Lines tried at random across the pours, clear of what the pours join, shortest first."""
        found = []
        for (net, layer), pieces in self.b.pieces.items():
            mine = [t for t in self.b.things if t.net == net and layer in t.layers]
            for piece in pieces:
                on = [t for t in mine if piece.dwithin(t.shape, NEAR)]
                if len({t.ref for t in on if t.ref}) < 2:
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
                    parts = shapely.get_parts(line.intersection(solid))
                    for chord in [c for c in parts if c.distance(p) < NEAR][:1]:
                        near = things.query(chord, predicate="dwithin", distance=0.5)
                        if 1 < chord.length < 25 and not len(near):
                            found.append((chord.length, len(found), net, layer, piece, chord, on))
        return sorted(found, key=lambda f: f[:2])

    def cut(self, net: str, layer: str, strip: BaseGeometry) -> Node:
        """The board with a strip that KiCad is told to keep pours out of."""

        def away(zone: Node, on: str) -> BaseGeometry | None:
            return strip.buffer(0.002) if (_net(zone), on) == (net, layer) else None

        ring = " ".join(f"(xy {num(x)} {num(y)})" for x, y in shapely.get_coordinates(strip)[:-1])
        rule = parse(
            f'(zone (layer "{layer}") (hatch edge 0.5) (connect_pads (clearance 0))'
            " (min_thickness 0.25) (keepout (tracks allowed) (vias allowed) (pads allowed)"
            f" (copperpour not_allowed) (footprints allowed)) (polygon (pts {ring})))"
        )
        return swapped(refill(self.b.tree, away), [], [[*rule[:2], _id(), *rule[2:]]])

    def cuts(self, kind: str, fill: str = "cut back", bridged: bool | None = None
             ) -> Iterator[Case]:  # fmt: skip
        """A pour cut in two, *bridged* by other copper or not; or by the same cut stopped short
        of the far side; or cut where only vias are on one side, which is no change either."""
        thin, bare = kind == "pour-thinned", kind in ("bare-piece", "repoured")
        for again, (_, _, net, layer, piece, chord, on) in product((False, True), self.across):
            halves = shapely.get_parts(piece.difference(_strip(chord, 0.5)))
            two = [
                {t.name for t in on if h.dwithin(t.shape, NEAR)}
                for h in halves
                if h.area > 2 * bare
            ]
            two = [s for s in two if s]
            pads = [sorted(n for n in s if "via" not in n)[:3] for s in two]
            if len(two) != 2 or all(pads) == bare:
                continue
            before = [c for n, x, was, c in self.cut_at if (n, x, was) == (net, layer, thin)]
            # First a pour not yet cut, then a place far from the cuts.
            if before and not (again and all(c.distance(chord) > 8 for c in before)):
                continue
            if thin and chord.length < 1.5:
                continue
            line = chord if not thin else substring(chord, 0, chord.length - 0.6)
            ends = _past(line, 0.3)[0], _past(line, -0.3 if thin else 0.3)[1]
            tree = self.cut(net, layer, _strip(LineString(ends), 0.3))
            now = Layout(tree)
            still = self.whole[net] == now.parted(net)
            if thin:
                good = now.joins() == self.was and still
                why = f"{net} on {layer} is cut to a neck and not through"
                proof = "each piece touches the pads and vias it did"
            elif bare:
                good = now.joins() != self.was and self.held_same(now)
                why = f"a piece with vias and no pad is cut off {net} on {layer}"
                proof = "the pads are in the pieces they were in, and the vias in others"
            else:
                good = now.joins() != self.was and bridged in (None, still)
                if not self.first:  # neither is it to be bridged by a track in the pour
                    good = good and not any(now.holds(t) == self.held[t] for t in (False, True))
                why = f"{net} on {layer} is cut in two"
                proof = f"{pads[0]} and {pads[1]} are in two pieces, of one before; the net "
                proof += "is still joined another way" if still else "is parted"
            if good:
                self.cut_at.append((net, layer, thin, chord))
                mid = chord.interpolate(0.5, normalized=True)
                of = f"{net}|{layer}", f"[{mid.x:.2f}, {mid.y:.2f}]"
                yield Case(kind, not (thin or bare), of, why, proof, tree, fill)

    def pad_out(self, fill: str = "cut back") -> Iterator[Case]:
        """A pad that its pour no longer touches."""
        for (net, layer), pieces in sorted(self.b.pieces.items()):
            mine = [t for t in self.b.things if t.net == net and layer in t.layers]
            tracks = [t for t in self.b.tracks if t.net == net]
            for pad in mine:
                if not pad.ref or pad.name in self.pads_out:
                    continue
                if (
                    any(o is not pad and o.shape.distance(pad.shape) < 0.5 for o in mine)
                    or any(t.shape.distance(pad.shape) < 0.3 for t in tracks)
                    or not any(p.dwithin(pad.shape, NEAR) for p in pieces)
                ):
                    continue
                ring = pad.shape.buffer(0.25, join_style="mitre")

                def away(zone: Node, on: str, net: str = net, ring: BaseGeometry = ring
                         ) -> BaseGeometry | None:  # fmt: skip
                    return ring if _net(zone) == net and on in FACES else None

                tree = self.apart(refill(self.b.tree, away), pad)
                now = Layout(tree).joins()
                gone, new = self.was - now, now - self.was
                lost = [sorted(n for *_, names in x for n in names) for x in (gone, new)]
                each = len(pad.layers)
                if len(gone) == len(new) == each and lost[0] == sorted(lost[1] + [pad.name] * each):
                    self.pads_out.add(pad.name)
                    why = f"{pad.name} is not joined to its pour, {net}"
                    proof = "the fill touches all that it did but this pad"
                    yield Case("pad-out", True, (pad.name, ""), why, proof, tree, fill)

    def footprint(self, tree: Node, ref: str) -> Node:
        return next(f for f in find_all(tree, "footprint") if _property(f, "Reference") == ref)

    def apart(self, tree: Node, pad: Thing) -> Node:
        """*tree* with *pad* told to join no pour."""
        fp = self.footprint(tree, pad.ref)
        node = find_all(fp, "pad")[int(pad.name.rsplit("#", 1)[1])]
        rest = [c for c in node if not (isinstance(c, list) and c and c[0] == "zone_connect")]
        now = replaced(fp, {id(node): [*rest, [Sym("zone_connect"), num(0)]]})
        return replaced(tree, {id(fp): now})

    def via_out(self, carrying: bool) -> Iterator[Case]:
        """A via of a pour taken out: one that some pad needs, or one that nothing does."""
        vias = [t for t in self.b.things if not t.ref and t.net in self.b.poured]
        copper = [t for t in (*self.b.things, *self.b.tracks) if not t.name.startswith("via ")]

        def alone(v: Thing) -> float:
            return -min(t.shape.distance(v.shape) for t in copper if t.net == v.net)

        for v in sorted(vias, key=alone):
            if not carrying and alone(v) > -1.5:
                break
            split, where = self.carries(v), f"{v.net} at {v.at[0]:.1f}, {v.at[1]:.1f}"
            tree = swapped(self.b.tree, [self.vias[v.name]], [])
            if carrying and split:
                why = f"the via of {where} is gone, and carried current"
                lost = min((sorted(g) for g in split), key=len)
                proof = f"without it {lost} is joined to nothing else"
                yield Case("via-out", True, (v.name, ""), why, proof, tree)
            if not carrying and not split and self.elsewhere(v):
                why = f"a via of {where} that only stitches is gone"
                proof = f"no pad or track of the net within {-alone(v):.1f} mm; every piece it "
                proof += "touched has pads and other vias; no pad is parted"
                yield Case("stitch-out", False, (v.name, ""), why, proof, tree)

    def elsewhere(self, v: Thing) -> bool:
        """Whether both pieces that *v* joins are joined by two other vias at the least."""
        on = [set(names) for net, _, names in self.was if net == v.net and v.name in names]
        if len(on) != 2 or not all(any("via" not in n for n in s) for s in on):
            return False
        return len([n for n in on[0] & on[1] if n != v.name and "via" in n]) >= 2

    def signal_via_out(self) -> Iterator[Case]:
        for name, node in self.vias.items():
            net, at = _net(node), _xy(node)
            ends = {t.layer for t in self.b.tracks if t.net == net and at in (t.a, t.b)}
            if net not in self.b.poured and len(ends) == 2:
                why = f"a via of {net} is gone, and its tracks stay"
                proof = "tracks end there on both layers, and nothing joins them now"
                tree = swapped(self.b.tree, [node], [])
                yield Case("signal-via-out", True, (net, name), why, proof, tree, room=None)

    def in_pour(self, more: bool) -> Iterator[Case]:
        """A track of a pour's own net that lies all in the pour: one *more*, or one taken out."""
        for (net, layer), pieces in sorted(self.b.pieces.items()):
            mine = [t for t in self.b.things if t.net == net and layer in t.layers]
            for i, piece in enumerate(pieces):
                on = [t for t in mine if piece.dwithin(t.shape, NEAR)]
                solid = unary_union([piece, *(t.shape for t in on)]).buffer(NEAR)
                if more:
                    pads = [t for t in on if t.ref]
                    lines = [LineString([a.at, b.at]) for a, b in product(pads, pads) if a is not b]
                    lines.sort(key=lambda x: -x.length)
                    good = (x for x in lines if x.length > 2 and solid.covers(x.buffer(0.1)))
                    for line in list(good)[:1]:
                        tree = self.change([], lay(net, 0.2, (layer, line)))
                        why = f"a track of {net}, {line.length:.1f} mm, is laid in its own pour"
                        ends = ", ".join(t.name for t in self.touching(net, layer, line))
                        proof = f"it lies in one piece, and touches {ends}"
                        yield from self.same("track-in-pour", (net, f"{i}"), why, proof, tree)
                    continue
                for s in sorted(self.strands, key=lambda s: -s.line.length):
                    if (s.net, s.layer) == (net, layer) and solid.covers(s.line):
                        tree = swapped(self.b.tree, [t.node for t in s.tracks], [])
                        why = f"a track of {net}, {s.line.length:.1f} mm, is taken out of its pour"
                        proof = "it lay in one piece, and so did both its ends"
                        of = net, f"{s.points[0]}"
                        yield from self.same("track-out-of-pour", of, why, proof, tree)

    # What is no change

    def same(self, kind: str, of: tuple[str, str], why: str, proof: str, tree: Node,
             fill: str = "cut back") -> Iterator[Case]:  # fmt: skip
        """A case, if the pours join what they did and no net is parted or joined."""
        now = Layout(tree)
        if now.joins() == self.was and not self.opened(now) and (self.first or self.held_same(now)):
            proof += "; joins of the pours and nets the same"
            yield Case(kind, False, of, why, proof, tree, fill)

    def moved(self, kind: str, lo: float, hi: float, fill: str = "cut back") -> Iterator[Case]:
        """One part put elsewhere with the ends of its tracks."""
        tracked = {
            t.ref
            for k in self.b.tracks
            for p in (k.a, k.b)
            for t in self.b.things
            if t.net == k.net and t.shape.dwithin(Point(p), NEAR)
        }
        refs = [r for r in self.parts if r in tracked]
        self.random.shuffle(refs)
        if kind == "nudged":  # the parts with the most pads are the hardest
            refs.sort(key=lambda r: -len(self.parts[r]))
        for ref in refs:
            for _ in range(8):
                far, a = self.random.uniform(lo, hi), self.random.randrange(8) * math.pi / 4
                dx, dy = round(far * math.cos(a), 3), round(far * math.sin(a), 3)
                tree = self.shoved(ref, dx, dy)
                if tree is None:
                    continue
                why = f"{ref} is moved by {far:.2f} mm, with its tracks' ends"
                proof = "nothing lies where its pads and tracks went over"
                cases = list(self.same(kind, (ref, ""), why, proof, cleared(self.b, tree), fill))
                if cases:
                    yield from cases
                    break

    def shoved(self, ref: str, dx: float, dy: float) -> Node | None:
        pads, fp, bodies = self.parts[ref], self.footprint(self.b.tree, ref), self.b.bodies
        if ref in bodies:
            body = shapely.affinity.translate(bodies[ref], dx, dy)
            new = (o for o, b in bodies.items() if o != ref and body.intersects(b))
            if any(not bodies[o].intersects(bodies[ref]) for o in new):
                return None
        at = _of(fp, "at")
        by = {id(fp): with_(fp, "at", num(float(at[1]) + dx), num(float(at[2]) + dy), *at[3:])}
        ends = {(t.net, t.layer, p) for t in self.b.tracks for p in (t.a, t.b)
                if any(x.ref == ref for x in self.touching(t.net, t.layer, Point(p)))}  # fmt: skip
        carried = [t for t in self.b.tracks if any((t.net, t.layer, p) in ends for p in (t.a, t.b))]
        for pad in pads:
            swept = unary_union([pad.shape, shapely.affinity.translate(pad.shape, dx, dy)])
            for layer in pad.layers:
                mine = [t for t in self.b.things if t.net == pad.net]
                touching = [t for t in mine if t.ref == ref or t.shape.intersects(pad.shape)]
                but = {id(t) for t in carried}
                if self.crowd(swept.convex_hull, layer, but, [*pads, *touching]):
                    return None
        for t in carried:
            new = [(p[0] + dx, p[1] + dy) if (t.net, t.layer, p) in ends else p for p in (t.a, t.b)]
            swept = MultiPoint([t.a, t.b, *new]).convex_hull
            if self.crowd(swept, t.layer, set(), self.touching(t.net, t.layer, t.line), t.net):
                return None
            node = with_(t.node, "start", *map(num, new[0]))
            by[id(t.node)] = with_(node, "end", *map(num, new[1]))
        return replaced(self.b.tree, by)

    def redrawn(self, kind: str, of: Pt, why: str, out: Sequence[Track], area: Sequence[Pt],
                *into: Sequence[Pt], at: BaseGeometry | None = None) -> Iterator[Case]:  # fmt: skip
        """The tracks *out* of one net and layer drawn as the lines *into*, if nothing lies in the
        *area* between but the pads and vias that *out* touches, or that *at* does."""
        t = out[0]
        touch = self.touching(t.net, t.layer, *([at] if at else (k.line for k in out)))
        room = Polygon(area).buffer(t.width / 2 + CLEARANCE)
        if self.crowd(room, t.layer, set(), touch, t.net):
            return
        tree = self.change(out, lay(t.net, t.width, *((t.layer, line) for line in into)))
        proof = "nothing lies between the old way and the new"
        yield from self.same(kind, (t.net, f"{of[0]:.2f}, {of[1]:.2f}"), why, proof, tree)

    def longest(self) -> Iterator[Track]:
        for s in self.random.sample(self.strands, len(self.strands)):
            yield max(s.tracks, key=lambda t: t.line.length)

    def shifted(self) -> Iterator[Case]:
        for t in self.longest():
            if (n := t.line.length) < 4:
                continue
            for off in (0.4, -0.4, 0.2, -0.2, 0.1, -0.1):
                d, f = abs(off), Frame.on(t)
                mid = f.at(0.8, 0), f.at(0.8 + d, off), f.at(n - 0.8 - d, off), f.at(n - 0.8, 0)
                pts, why = [t.a, *mid, t.b], f"{t.net} runs {d} mm to one side"
                if cases := list(self.redrawn("shifted", t.a, why, [t], pts, pts)):
                    yield from cases
                    break

    def cornered(self) -> Iterator[Case]:
        for t in self.longest():
            for off in (0.7, -0.7, 0.4, -0.4) if t.line.length > 2 else ():
                pts = [t.a, Frame.on(t).at(t.line.length / 2, off), t.b]
                why = f"{t.net} has a corner more"
                if cases := list(self.redrawn("corner-added", t.a, why, [t], pts, pts)):
                    yield from cases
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
                why, area = f"a corner of {s.net} is cut off by {d:.1f} mm", [a, corner, c]
                yield from self.redrawn("corner-cut", corner, why, [one, two], area, [p, a, c, q])

    def branches(self) -> Iterator[tuple[str, str, Pt, list[Track]]]:
        """Where three tracks of a net meet on no pad and no via."""
        at = defaultdict(list)
        for t in self.b.tracks:
            for p in (t.a, t.b):
                at[t.net, t.layer, p].append(t)
        for (net, layer, p), arms in at.items():
            if len(arms) == 3 and not self.touching(net, layer, Point(p).buffer(0.099)):
                yield net, layer, p, arms

    def slid(self) -> Iterator[Case]:
        """A branch point put further along one of its arms."""
        for net, _, p, arms in self.branches():
            for arm, branch in product(arms, arms):
                if branch is arm or arm.line.length < 0.9 or branch.line.length < 0.5:
                    continue
                end, far = (o.b if o.a == p else o.a for o in (arm, branch))
                (x, y), d = _unit(p, end), min(1.0, arm.line.length / 2)
                new = (round(p[0] + d * x, 4), round(p[1] + d * y, 4))
                why = f"a branch of {net} is {d:.1f} mm further on"
                into = [p, new, end], [new, far]
                yield from self.redrawn(
                    "branch-slid", p, why, [arm, branch], [p, new, far], *into, at=Point(far)
                )

    def onto_pad(self) -> Iterator[Case]:
        """A branch point slid along an arm as far as the pad that the arm ends on."""
        for net, layer, p, arms in sorted(self.branches(), key=lambda b: b[0] in self.b.poured):
            ends = [s for s in self.strands if (s.net, s.layer) == (net, layer)
                    and p in (s.points[0], s.points[-1])]  # fmt: skip
            for s, branch in product(ends, arms):
                run = s.points if s.points[0] == p else s.points[::-1]
                pads = [t for t in self.touching(net, layer, Point(run[-1])) if t.ref]
                if branch in s.tracks or not pads:
                    continue
                far = branch.b if branch.a == p else branch.a
                but = [t.name for t in self.touching(net, layer, Point(far), Point(run[-1]))]
                own = [t.shape.buffer(branch.width / 2 + 0.1) for t in self.b.tracks
                       if (t.net, t.layer) == (net, layer) and t is not branch]  # fmt: skip
                free = pads[0].shape.buffer(0.3).union(Point(far).buffer(0.4))
                no = blocked(self.b, net, layer, branch.width, but=but)
                no = no.union(unary_union(own).difference(free))
                legs = way({layer: no}, None, run[-1], far, layer)
                if legs is None:
                    continue
                curve = [*run, *legs[0][1][::-1], p]
                if any(winding(curve, t.at) for t in self.b.things
                       if layer in t.layers and t.name not in but):  # fmt: skip
                    continue
                why = f"a branch of {net} is slid onto {pads[0].name}"
                proof = "the old way by the arm and the new one go round no pad, hole or via"
                tree = self.change([branch], lay(net, branch.width, *legs))
                of = net, f"{p[0]:.2f}, {p[1]:.2f}"
                yield from self.same("branch-on-pad", of, why, proof, tree)

    def rewritten(self) -> Iterator[Case]:
        """The same copper, said in other segments."""
        halves, part = [], 0.5 if self.first else 0.3
        for t in self.b.tracks:
            m = [round(a + part * (b - a), 6) for a, b in zip(t.a, t.b, strict=True)]
            halves += lay(t.net, t.width, (t.layer, [t.a, _pt(m), t.b]))
        nodes = [t.node for t in self.b.tracks]
        tree = swapped(self.b.tree, nodes, halves)
        yield Case("split", False, ("", ""), "every segment is two", "the same lines", tree)
        back = [n for t in self.b.tracks for n in lay(t.net, t.width, (t.layer, [t.b, t.a]))]
        self.random.shuffle(back)
        vias = find_all(self.b.tree, "via")
        tree = swapped(self.b.tree, [*nodes, *vias], [*back, *reversed(vias)])
        why = "segments are reversed, and listed in another order with the vias"
        yield Case("reversed", False, ("", ""), why, "the same lines", tree)

    def merged(self) -> Iterator[Case]:
        for s in self.random.sample(self.strands, len(self.strands)):
            line = s.line.simplify(1e-4)
            if len(line.coords) < len(s.points):
                into = lay(s.net, s.width, (s.layer, line))
                tree = swapped(self.b.tree, [t.node for t in s.tracks], into)
                why = f"segments of {s.net} in one line are one"
                yield Case("merged", False, (s.net, ""), why, "the same line", tree)

    def whole_board(self, kind: str) -> Iterator[Case]:
        if kind == "itself":
            why, proof = "the board itself", "nothing is changed"
            yield Case(kind, False, ("", ""), why, proof, self.b.tree)
        elif kind == "refilled":
            why, proof = "filled again by KiCad", "no copper is changed"
            yield Case(kind, False, ("", ""), why, proof, self.b.tree, "kicad")
        else:
            by = (10.0, 10.0) if self.first else (-7.3, 4.1)
            why = f"the whole board is moved by {by[0]:g} and {by[1]:g} mm"
            yield Case(kind, False, ("", ""), why, "all goes as one", self.put_at(*by))

    def put_at(self, dx: float, dy: float) -> Node:
        def go(node: Node) -> Node:
            if node and node[0] in ("at", "start", "mid", "end", "center", "xy") and len(node) > 2:
                return [node[0], num(float(node[1]) + dx), num(float(node[2]) + dy), *node[3:]]
            if node and node[0] == "footprint":
                return with_(node, "at", *go(_of(node, "at"))[1:])
            return [go(c) if isinstance(c, list) else c for c in node]

        keep = ("setup", "general", "paper", "layers")
        return [c if not isinstance(c, list) or c[0] in keep else go(c) for c in self.b.tree]

    def make(self) -> None:
        """Each kind, and how many of it: on a board gone into in depth, and on another."""
        k = "kicad"
        self.detours()
        kinds: list[tuple[str, Iterable[Case], int, int]] = [
            ("loop", self.loops(), 1, 1),
            ("other-layer", self.other_layer(), 1, 1),
            ("other-layer-no-via", self.through_pads(), 1, 1),
            ("swap-crossed", self.crossed(), 1, 1),
            ("swap-by-vias", self.over_and_back(), 1, 1),
            ("too-full", self.too_full(), 1, 1),
        ]
        if self.first:
            kinds += [
                ("pour-cut", self.cuts("pour-cut"), 3, 1),
                ("pad-out", self.pad_out(), 2, 1),
                ("via-out", self.via_out(True), 2, 1),
                ("signal-via-out", self.signal_via_out(), 1, 1),
                ("pour-cut, by KiCad", self.cuts("pour-cut", k), 1, 0),
                ("pad-out, by KiCad", self.pad_out(k), 1, 0),
                ("itself", self.whole_board("itself"), 1, 1),
                ("refilled", self.whole_board("refilled"), 1, 1),
            ]
        else:
            new = self.name not in SETS[1]
            kinds += [
                ("under-part", self.under_parts(), 2, 1),
                ("wound-at-end", self.spirals(), 2, 1),
                ("via-slid", self.slides(False), 2, 1),
                ("via-slid-past", self.slides(True), 2, 1),
                ("reordered", self.reordered(), 2, 1),
                ("branch-on-pad", self.onto_pad(), 2, 1),
                ("track-in-pour", self.in_pour(True), 1, 1),
                ("track-out-of-pour", self.in_pour(False), 1, 1),
                ("pour-cut", self.cuts("pour-cut", bridged=False), 1, 1),
                ("pour-cut, bridged, by KiCad", self.cuts("pour-cut", k, True), 1, 1),
                ("pour-cut, bridged", self.cuts("pour-cut", bridged=True), 1, 1),
                ("bare-piece", self.cuts("bare-piece"), 1, 1),
                ("repoured", self.cuts("repoured", k), 1, 1),
                ("pad-out", self.pad_out(), 1, 1),
                ("pad-out, by KiCad", self.pad_out(k), int(new), 0),
                ("via-out", self.via_out(True), 2, 1),
                ("signal-via-out", self.signal_via_out(), 1, 1),
                ("refilled", self.whole_board("refilled"), int(new), 0),
            ]
        kinds += [
            ("nudged", self.moved("nudged", 0.05, 0.05), 3, 1),
            ("moved", self.moved("moved", 0.5, 1.0), 3, 1),
            ("moved, by KiCad", self.moved("moved", 0.5, 1.0, k), int(self.first), 0),
            ("shifted", self.shifted(), 2, 1),
            ("corner-added", self.cornered(), 1, 1),
            ("corner-cut", self.chamfered(), 1, 1),
            ("branch-slid", self.slid(), 1, 1),
            ("rewritten", self.rewritten(), 2, 2),
            ("merged", self.merged(), 1, 1),
            ("board-moved", self.whole_board("board-moved"), 1, 1),
            ("stitch-out", self.via_out(False), 2, 1),
            ("pour-thinned", self.cuts("pour-thinned"), 2, 1),
        ]
        for kind, found, deep, other in kinds:
            if most := deep if self.deep else other:
                self.want(kind, found, most)


def _both(a: str, b: str) -> str:
    return " and ".join(sorted((a, b)))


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


Job = tuple[int, str]  # a set, and a board of it


def folder(job: Job) -> Path:
    return OUT.with_name("cases" if job[0] == 1 else f"cases-{job[0]}") / job[1]


def read_cases(job: Job) -> list[dict]:
    return json.loads((folder(job) / "cases.json").read_text())


def write_cases(job: Job, cases: list[dict]) -> None:
    (folder(job) / "cases.json").write_text(json.dumps(cases, indent=1) + "\n")


def finished(b: Layout) -> bool:
    """Whether every net's pads are all joined."""
    nets = {t.net for t in b.things if t.ref and not t.net.startswith("none ")}
    return all(len(b.parted(net)) == 1 for net in nets)


def make(job: Job) -> str:
    (which, name), out, board = job, folder(job), BOARDS[job[1]]
    before = read_cases((1, name)) if which > 1 and name in SETS[1] else []
    m = Maker(name, before, which == 1)
    m.make()
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("*"):
        if old.suffix in (".kicad_pcb", ".kicad_pro", ".kicad_prl", ".json"):
            old.unlink()
    project = board.with_suffix(".kicad_pro").read_text()
    said, count = [], Counter()
    for case in m.cases:
        count[case.kind] += 1
        file = f"{case.kind}-{count[case.kind]}"
        (out / f"{file}.kicad_pcb").write_text(dumps(case.tree) + "\n")
        (out / f"{file}.kicad_pro").write_text(project.replace(f"{board.stem}.", f"{file}."))
        row = {k: v for k, v in vars(case).items() if k not in ("tree", "differ")}
        reads = int(not finished(Layout(case.tree)))
        said.append({"case": file, "same": int(case.differ), "reads": reads, **row})
    write_cases(job, said)
    return f"{name}: {len(said)} cases" + "".join(f"\n  could not make {x}" for x in m.missing)


def is_filled(job: Job, case: dict) -> bool:
    return case["fill"] != "kicad" or (folder(job) / f"{case['case']}-drc.json").exists()


def check(job: Job) -> str:
    """Every board of a set proved again from its file, and `reads` put right by it."""
    name, board = job[1], BOARDS[job[1]]
    old = Layout(parse(board.read_text()))
    had, held = old.faults(), [old.holds(t) for t in (False, True)]
    lines, cases = [] if finished(old) else [f"{name}: a net is parted before"], read_cases(job)
    for case in cases:
        if not is_filled(job, case):
            lines.append(f"{name} {case['case']}: not filled by KiCad yet")
            continue
        now = Layout(parse((folder(job) / f"{case['case']}.kicad_pcb").read_text()))
        bad, kind = [], case["kind"]
        if kind != "board-moved" and case["legal"] and (new := now.faults() - had):
            bad.append(f"is not legal: {sorted(new)[:3]}")
        same = [now.holds(t) == h for t, h in zip((False, True), held, strict=True)]
        if kind in ("pour-cut", "pad-out") and any(same) and case["same"] is not None:
            # A track of its own net still joins the pieces. Whether that is one pour is open.
            lines.append(f"{name} {case['case']}: `same` is not asked any more")
            case["same"] = None
        if case["same"] == 0 and not all(same):
            bad.append(f"the pours' pads are in other pieces, without tracks or with: {same}")
        reads = int(not finished(now))
        if reads and case["same"] == 0:
            bad.append("a net is parted")
        if case.get("reads", 0) != reads:
            lines.append(f"{name} {case['case']}: `reads` is now {reads}")
        case["reads"] = reads
        if case["fill"] == "kicad":
            files = (
                folder(job) / f"{case['case']}-drc.json",
                board.with_name(f"{board.stem}-drc.json"),
            )
            report, first = (json.loads(f.read_text()) for f in files)
            errors = [Counter(v["type"] for v in r["violations"] if v["severity"] == "error")
                      for r in (report, first)]  # fmt: skip
            if errors[0] - errors[1]:
                bad.append(f"KiCad: {dict(errors[0] - errors[1])}")
            if bool(report["unconnected_items"]) != bool(reads):
                bad.append(f"KiCad: {len(report['unconnected_items'])} unconnected")
        lines += [f"{name} {case['case']}: {x}" for x in bad]
    write_cases(job, cases)
    return "\n".join([*lines, f"{name}: {len(cases)} cases, {len(lines)} complaints"])


# Running


def ask(*args: object) -> tuple[int, str]:
    command = [sys.executable, str(PROGRAM), *map(str, args)]
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=600)
    except subprocess.TimeoutExpired:
        return -1, "ran past 600 s"
    said = (done.stdout.strip() or done.stderr.strip()).splitlines()
    return done.returncode, said[0 if done.returncode == 1 else -1][:150] if said else ""


def put(job: tuple[Job, dict]) -> list[tuple[str, int, int, str]]:
    """Every question that is asked of one case: which, what it should say, and what it did."""
    (where, case), board = job, BOARDS[job[0][1]]
    file = folder(where) / f"{case['case']}.kicad_pcb"
    out = []
    if case["same"] is not None:
        out.append(("same", case["same"], *ask("same", board, file)))
        out.append(("same, turned", case["same"], *ask("same", file, board)))
    if case["room"] is not None:
        out.append(("room", case["room"], *ask("room", file)))
    if case["legal"]:
        there = file.with_suffix(".topology")
        code, said = ask("read", file, "-o", there)
        reads = ask("check", there) if code == 0 else (code or -1, said)
        out.append(("reads back", case["reads"], *reads))
    return out


def run(where: Iterable[Job], kind: str) -> int:
    if not PROGRAM.exists():
        raise SystemExit(f"there is no {PROGRAM}")
    every = [(j, c) for j in where for c in read_cases(j) if c["kind"].startswith(kind)]
    jobs = [(j, c) for j, c in every if is_filled(j, c)]
    total: dict[str, Counter] = defaultdict(Counter)
    verdicts = {(1, 0): "MISS", (0, 1): "FALSE ALARM", (0, 0): "ok", (1, 1): "ok"}
    print(f"{'board':18} {'case':22} {'asked':13} {'right':5} {'said':4} verdict")
    with ThreadPoolExecutor(PROCESSES) as pool:
        for ((_, name), case), rows in zip(jobs, pool.map(put, jobs), strict=True):
            for asked, right, code, said in rows:
                verdict = verdicts.get((right, code), "ERROR")
                total[asked][verdict] += 1
                note = "" if verdict == "ok" else f": {case['why']} [{said}]"
                print(f"{name:18} {case['case']:22} {asked:13} {right:5} {code:4} {verdict}{note}")
    print(f"\n{'asked':13} {'right':>6} {'misses':>7} {'false alarms':>13} {'errors':>7}")
    for asked, n in total.items():
        print(f"{asked:13} {n['ok']:6} {n['MISS']:7} {n['FALSE ALARM']:13} {n['ERROR']:7}")
    for (_, name), case in (x for x in every if x not in jobs):
        print(f"left out, KiCad has not filled it yet: {name} {case['case']}")
    return int(any(n.total() != n["ok"] for n in total.values()))


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("do", choices=("make", "check", "run"))
    parser.add_argument("boards", nargs="*", metavar="BOARD", help=f"of {', '.join(BOARDS)}")
    parser.add_argument("--set", type=int, choices=tuple(SETS), default=1)
    parser.add_argument("--kind", default="", help="run: only the kinds that begin so")
    args = parser.parse_args()
    if unknown := set(args.boards) - set(SETS[args.set]):
        parser.error(f"no board {', '.join(sorted(unknown))} in set {args.set}")
    jobs = [(args.set, name) for name in args.boards or SETS[args.set]]
    if args.do == "run":
        return run(jobs, args.kind)
    with ProcessPoolExecutor(min(PROCESSES, len(jobs))) as pool:
        said = list(pool.map(make if args.do == "make" else check, jobs))
    print(*said, sep="\n")
    return int(args.do == "check" and any(", 0 complaints" not in s for s in said))


if __name__ == "__main__":
    raise SystemExit(main())
