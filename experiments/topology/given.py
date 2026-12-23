"""What the maker is given: a board with no copper of its own, and its topology.

``strip`` takes every track, via and pour off a board, and ``told`` writes its topology. In that,
each signal via and each loose end is a corner of the triangles, as in a plan of part B: a file
that has it only in a triangle does not say on which side of it another strand goes.

``set_out`` finds a place for each such corner, where every triangle that it is of is the right
way up. Then it lays the strands out over the board, each from side to side of the triangles in
the order the file has. No two cross then, but nothing has room yet: ``grow.py`` gives it that.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np
import shapely
from check import with_vias
from copper import NM, Copper, Groups, frame
from nets import nets
from plane import turn
from shapely.geometry import LineString
from shapely.geometry.base import BaseGeometry
from topology import Layer, Thread, Topology, _names, dump, topology

from pkidl.sexpr import Node

COPPER = {"segment", "arc", "via", "zone"}
HELD = "held"  # what the name of a passage for a pour begins with: it is a strand that is not drawn
OCTAGON = np.array([(math.cos(a), math.sin(a)) for a in np.pi * (np.arange(8) / 4 + 1 / 8)]
                   ) / math.cos(math.pi / 8)  # fmt: skip
ROOM = 0.002  # millimetres: more than is asked for, for what is rounded
SHORT = 0.25  # of the way to the next thing on a rim: how far in a strand that ends there goes
TURNS = 1500  # how often the corners that have no place are moved, at the most
TRIES = 24  # from how many different places
PASSES = 25  # and how often each is looked at again
FLAT = 0.02  # millimetres: the least height of a triangle that one of them is of


def strip(board: Node) -> Node:
    """*board* with none of its copper but the parts' own. An area kept clear is a rule."""
    return [n for n in board if not (isinstance(n, list) and str(n[0]) in COPPER and not any(
        isinstance(k, list) and str(k[0]) == "keepout" for k in n))]  # type: ignore[return-value]  # fmt: skip


def pinned(copper: Copper) -> Copper:
    """*copper* with its signal vias and loose ends as corners."""
    found = nets(copper)
    names = _names(copper, found)
    signal = {j[1]: names.get(j, f"{net.name}:via:{n}")
              for net in found.values() for n, j in enumerate(sorted(net.signal()))}  # fmt: skip
    return with_vias(copper, signal)


def told(copper: Copper) -> str:
    """The topology of *copper*, with those as corners."""
    return dump(topology(pinned(copper)))


@dataclass
class Spot:
    """A via, a branch point or a loose end: what the maker finds a place for. *at* has where it
    is on each layer; a via is in one place once it has grown."""

    name: str
    net: str
    kind: str  # via, branch (a neck is one), or end, or fixed: it is in its place
    at: dict[str, np.ndarray] = field(default_factory=dict)
    still: bool = False  # it is kept where it is
    within: BaseGeometry | None = None  # where it has to stay, in millimetres


@dataclass
class Run:
    """A strand: its ends by name, and its middle line in millimetres from one to the other."""

    name: str
    net: str
    layer: str
    width: float
    ends: tuple[str, str]
    way: np.ndarray
    still: bool = False  # it is kept as it is
    _line: tuple[np.ndarray, LineString] | None = None

    @property
    def line(self) -> LineString:
        if self._line is None or self._line[0] is not self.way:
            self._line = self.way, LineString(self.way)
        return self._line[1]


@dataclass
class Scene:
    copper: Copper  # the bare board
    topology: Topology
    spots: dict[str, Spot]
    runs: list[Run]
    via: tuple[float, float]  # how wide a via is, and its drill
    inside: BaseGeometry  # the board, in millimetres
    spent: float = 0.0  # work done on it, in steps that take about as long on one machine
    _rooms: dict[tuple[str, bool], BaseGeometry] = field(default_factory=dict)

    @classmethod
    def of(cls, copper: Copper, topology: Topology, via: tuple[float, float]) -> Scene:
        rings = shapely.polygonize(list(getattr(copper.edges, "geoms", [copper.edges]))).geoms
        whole = max(rings, key=lambda p: p.area)  # its cutouts are holes in it
        return cls(copper, topology, {}, [], via, shapely.transform(whole, lambda c: c / NM))

    def tied(self) -> dict[str, set[str]]:
        """The pads that each strand may touch: those that it, or one that meets it at a branch
        point, ends at, and all of the pour that it ends in."""
        joined = Groups()
        for r in self.runs:
            for e in r.ends:
                if e in self.spots and self.spots[e].kind != "via":
                    joined.join((r.layer, r.name), e)
        out: dict[object, set[str]] = defaultdict(set)
        for r in self.runs:
            out[joined.of((r.layer, r.name))] |= {*r.ends}
        for *_, pads, points in self.topology.pours:
            for p in (*(p for p, _ in pads), *points):
                if p in self.spots and self.spots[p].kind == "end":
                    out[joined.of(p)] |= {q for q, _ in pads}
        return {f"{r.layer} {r.name}": out[joined.of((r.layer, r.name))] for r in self.runs}

    def clearance(self, net: str) -> float:
        assert self.copper.rules is not None
        return self.copper.rules.clearance(net) / NM

    def room_for_via(self, net: str, close: bool = False) -> BaseGeometry:
        """Where the middle of a via of *net* may be for the pads and the edge, on every layer. It
        is not put in a pad of its own net either, and if not *close* it is as far from that as
        from others."""
        key = net, close
        if key not in self._rooms:
            rules = self.copper.rules
            assert rules is not None
            r = self.via[0] / 2 + ROOM
            taken = [
                grown(
                    shapely.transform(s, lambda c: c / NM),
                    r
                    if close and c.net == net
                    else r
                    + max(
                        self.clearance(net),
                        (rules.hole if c.hole else c.clearance) / NM,
                        self.clearance(c.net),
                    ),
                )
                for c in self.copper.corners.values()
                if c.part
                for s in c.shapes.values()
            ]
            room = self.inside.buffer(-r - rules.edge / NM).difference(shapely.union_all(taken))
            shapely.prepare(room)
            self._rooms[key] = room
        return self._rooms[key]

    def room_of(self, spot: Spot) -> BaseGeometry:
        """Where the middle of the via *spot* may be: there, and where it is said to stay."""
        room = self.room_for_via(spot.net, close=spot.within is not None)
        both = room.intersection(spot.within) if spot.within is not None else room
        return room if both.is_empty else both


def grown(shape: BaseGeometry, by: float, sides: int = 8) -> BaseGeometry:
    """*shape* grown by *by*, its round corners drawn outside of where they are: with 8 *sides*
    to a quarter by half a percent. With 0 they are inside, by a ten thousandth of a millimetre at
    the most: what is far enough off is never in there. With 2 they are octagons, of which a side
    faces each way that a track at a multiple of 45 degrees may go: what is outside of one is *by*
    off in the measure for such tracks, up to 8 % more than the true distance."""
    if not sides:
        return shape.buffer(by, quad_segs=64)
    if sides > 2:
        return shape.buffer(by / math.cos(math.pi / 4 / sides), quad_segs=sides)
    if shape.geom_type in ("LineString", "Point"):
        way = shapely.get_coordinates(shape)
        parts = np.stack([way[:-1], way[1:]], 1) if len(way) > 1 else way[None]
    elif shapely.convex_hull(shape).area < shape.area * 1.001:
        parts = shapely.get_coordinates(shape)[None]
    else:
        some = shapely.get_parts(shapely.constrained_delaunay_triangles(shape))
        parts = shapely.get_coordinates(some).reshape(-1, 4, 2)
    dots = (parts[:, :, None] + OCTAGON * by).reshape(len(parts), -1, 2)
    return shapely.union_all(shapely.convex_hull(shapely.multipoints(list(dots))))


def set_out(scene: Scene, rooms: dict[str, BaseGeometry]) -> None:
    """Put every strand on the board. *rooms* has where the loose ends may be."""
    corners = {n: c.at for n, c in scene.copper.corners.items()}
    at = {n: np.array(p) / NM for n, p in (corners | frame([*corners.values()])).items()}
    _corners(scene, at, rooms)
    vias = {v[0] for v in scene.topology.vias}
    for layer in scene.topology.layers:
        if any(turn(*(np.round(at[n] * NM) for n in t)) <= 0 for t in layer.triangles):
            raise ValueError(f"the triangles on {layer.name} are not of this board as it is")
        ends = Counter(e for s in layer.strands.values() for e in s.ends)
        for name, (net, _) in layer.points.items():
            kind = "via" if name in vias else "branch" if ends[name] > 1 else "end"
            scene.spots.setdefault(name, Spot(name, net, kind))
        places, inner = _set_out(scene, layer, at)
        runs = []
        seen = set()
        for s in layer.strands.values():
            word = tuple(s.word)
            key = min((s.ends, word), (s.ends[::-1], word[::-1]))
            if key in seen:
                continue  # two of a net with nothing between them are one
            seen.add(key)
            a, b = (inner.get(e, at.get(e)) for e in s.ends)
            way = [a, *(places[s.name, k] for k in range(1, len(s.word) + 1)), b]
            if s.first and not s.word:
                way[1:1] = _bulge(layer, s, at, places)
            runs.append(Run(s.name, s.net, layer.name, float(s.width), s.ends, np.array(way)))
        _off_the_pads(scene, layer, at, inner, runs)
        for name, p in inner.items():
            scene.spots[name].at[layer.name] = p
        scene.runs += runs
    for s in scene.spots.values():  # a via is on every layer, whether a strand is or not
        for other in scene.copper.layers if s.kind == "via" else ():
            s.at.setdefault(other, next(iter(s.at.values())).copy())


def _corners(scene: Scene, at: dict[str, np.ndarray], rooms: dict[str, BaseGeometry]) -> None:
    """Find a place for each corner that the board has none for: a via or a loose end. Every
    triangle that it is of has to be the right way up, on every layer, and a via needs room."""
    layers = scene.topology.layers
    nets = {n: net for layer in layers for n, net in layer.corners.items() if n not in at}
    if not nets:
        return
    on = Counter(n for layer in layers for n in layer.corners)
    for n, net in nets.items():
        scene.spots[n] = Spot(n, net, "via" if on[n] == len(layers) else "end")
    triangles = [t for layer in layers for t in layer.triangles if not nets.keys().isdisjoint(t)]

    def wrong() -> bool:
        return any(turn(*(np.round(at[n] * NM) for n in t)) <= 0 for t in triangles)

    sides: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for a, b, c in triangles:
        for n, p, q in ((a, b, c), (b, c, a), (c, a, b)):
            if n in nets:
                sides[n].append((p, q))
    vias = [n for n in nets if scene.spots[n].kind == "via"]
    reach = scene.via[0] + max(map(scene.clearance, nets.values())) + ROOM

    def room(n: str) -> BaseGeometry:
        return scene.room_for_via(nets[n]) if n in vias else rooms.get(n, scene.inside)

    def lacking() -> float:
        """How far all of them together are from where they have room."""
        apart = [math.dist(at[n], at[o]) for i, n in enumerate(vias) for o in vias[:i]]
        return sum(room(n).distance(shapely.Point(at[n])) for n in nets) + sum(
            reach - d for d in apart if d < reach - 0.01
        )

    # From one start after another, until there is one from which all have what they need.
    best: tuple[float, dict[str, np.ndarray]] = math.inf, {}
    for seed in range(TRIES):
        _right_way_up([*nets], at, triangles, seed)
        if wrong():
            continue
        best = min(best, (lacking(), {n: at[n] for n in nets}), key=lambda b: b[0])
        _to_their_rooms(scene, at, [*nets], sides, vias, reach, room)
        if not wrong():
            best = min(best, (lacking(), {n: at[n] for n in nets}), key=lambda b: b[0])
        if best[0] < 0.01:
            break
    at |= best[1]
    for n in nets:
        at[n] = np.round(at[n], 6)
        for layer in layers:
            if n in layer.corners:
                scene.spots[n].at[layer.name] = at[n]


def _to_their_rooms(scene: Scene, at: dict[str, np.ndarray], names: list[str],
                    sides: dict[str, list[tuple[str, str]]], vias: list[str], reach: float,
                    room: Callable[[str], BaseGeometry]) -> None:  # fmt: skip
    """Move the corners *names*, one after another, each to the nearest place that has all it
    needs with the rest where they are, or as much of it as can be had."""
    for _ in range(PASSES):
        still = True
        for n in names:
            p, here = shapely.Point(at[n]), room(n)
            whole = scene.inside
            for q in sides[n]:
                whole = whole.intersection(_right_of(at[q[0]], at[q[1]]))
            dots = [shapely.Point(at[o]).buffer(reach) for o in vias if o != n and n in vias]
            off = whole.difference(shapely.union_all(dots))
            for area in (off.intersection(here), whole.intersection(here), off, whole):
                if area.area > 1e-4:
                    less = area.buffer(-min(0.01, 0.1 * math.sqrt(area.area)))
                    area = area.representative_point() if less.is_empty else less
                    if not area.dwithin(p, 1e-6):
                        to = area if area.dwithin(here, 0) else shapely.shortest_line(area, here)
                        at[n] = shapely.get_coordinates(shapely.shortest_line(to, p))[0]
                        still = False
                    break
        if still:
            break


def _right_of(a: np.ndarray, b: np.ndarray) -> BaseGeometry:
    """What is to the right of the line from *a* to *b* as seen from the front, and off it."""
    d = (b - a) / max(float(np.hypot(*(b - a))), 1e-9)
    side = np.array([-d[1], d[0]])
    a, far = a + side * FLAT, 1e3
    return shapely.Polygon([a - d * far, a + d * far, a + (d + side) * far, a + (side - d) * far])


def _right_way_up(names: list[str], at: dict[str, np.ndarray],
                  triangles: list[tuple[str, str, str]], seed: int) -> None:  # fmt: skip
    """Move the corners *names*, a little at a time, till every triangle is the right way up. They
    are set amid what is round them first, with more weight on one thing or another by the
    *seed*, since from some places there is no way on."""
    count = len(names)
    every = [*names, *(n for n in at if n not in names)]
    number = {n: i for i, n in enumerate(every)}
    t = np.array([[number[n] for n in some] for some in triangles])
    x = np.array([at.get(n, (0.0, 0.0)) for n in every], float)
    joined = np.zeros((len(every), len(every)), bool)
    for a, b in ((0, 1), (1, 2), (2, 0)):
        joined[t[:, a], t[:, b]] = joined[t[:, b], t[:, a]] = True
    joined[:, [n.startswith("far.") for n in every]] = False
    pull = joined * np.exp(
        np.random.default_rng(seed).normal(0, 0.0 if not seed else 1.0, joined.shape)
    )
    pull = pull + pull.T * joined
    m = np.diag(pull[:count].sum(1)) - pull[:count, :count]
    x[:count] = np.linalg.solve(m, pull[:count, count:] @ x[count:])
    flat = FLAT / (1 + seed % 4) ** 2
    free = t < count
    for _ in range(TURNS):
        a, b, c = x[t[:, 0]], x[t[:, 1]], x[t[:, 2]]
        long = np.max([np.hypot(*(p - q).T) for p, q in ((a, b), (b, c), (c, a))], 0)
        area = (b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (b[:, 1] - a[:, 1]) * (c[:, 0] - a[:, 0])
        bad = area < flat / 2 * long
        if not bad.any():
            break
        lack = flat * long - area
        sides = [np.stack([p[:, 1] - q[:, 1], q[:, 0] - p[:, 0]], 1) for p, q in (
            (b, c), (c, a), (a, b))]  # fmt: skip
        size = np.sum([(s**2).sum(1) * free[:, k] for k, s in enumerate(sides)], 0)
        move, times = np.zeros((count, 2)), np.zeros(count)
        for k, side in enumerate(sides):
            some = bad & free[:, k]
            by = side[some] * (lack[some] / size[some])[:, None]
            for d in (0, 1):
                move[:, d] += np.bincount(t[some, k], by[:, d], count)
            times += np.bincount(t[some, k], minlength=count)
        x[:count] += 1.2 * move / np.maximum(times, 1)[:, None]
    for i, n in enumerate(names):
        at[n] = x[i]


def _set_out(scene: Scene, layer: Layer, at: dict[str, np.ndarray]
             ) -> tuple[dict[tuple[str, int], np.ndarray], dict[str, np.ndarray]]:  # fmt: skip
    """A place on its side for each time that a strand goes over one, and one for each point."""
    places: dict[tuple[str, int], np.ndarray] = {}
    for (a, b), some in layer.sides.items():
        p, q = at[a], at[b]
        line, lo, hi = LineString([p, q]), 0.0, 1.0
        for n, first in ((a, True), (b, False)):
            c = scene.copper.corners.get(n)
            if c is not None and c.part:
                shape = shapely.transform(c.shapes[layer.name], lambda c: c / NM)
                on = [line.project(shapely.Point(x), normalized=True)
                      for x in shapely.get_coordinates(line.intersection(shape))]  # fmt: skip
                lo, hi = (max([lo, *on]), hi) if first else (lo, min([hi, *on]))
        # A side may go off the board, and no strand does.
        on = [
            sorted(line.project(shapely.Point(x), normalized=True) for x in p.coords)
            for p in shapely.get_parts(line.intersection(scene.inside))
            if p.length > 0
        ]
        if on:
            near, far = max(on, key=lambda r: min(r[1], hi) - max(r[0], lo))
            lo, hi = max(lo, near), min(hi, far)
        lo, hi = (lo, hi) if lo < hi else (0.45, 0.55)
        for k, mark in enumerate(some, 1):
            places[mark] = p + (q - p) * (lo + (hi - lo) * k / (len(some) + 1))
    arms: dict[str, list[tuple[object, np.ndarray | None]]] = defaultdict(list)
    for s in layer.strands.values():
        for end, other, k in ((s.ends[0], s.ends[1], 1), (s.ends[1], s.ends[0], len(s.word))):
            if end in layer.points:
                if s.word:
                    arms[end].append(((s.name, k), places[s.name, k]))
                else:
                    arms[end].append((other, None if other in layer.points else at[other]))
    return places, _points(layer, at, places, arms)


def _points(
    layer: Layer,
    at: dict[str, np.ndarray],
    places: dict[tuple[str, int], np.ndarray],
    arms: dict[str, list[tuple[object, np.ndarray | None]]],
) -> dict[str, np.ndarray]:
    """A place in its triangle for each point: amid what its strands go to there, or, where only
    one strand ends at it, a little way in along that."""
    inner: dict[str, np.ndarray] = {}
    many = sorted(n for n, some in arms.items() if len({k for k, _ in some}) > 1)
    if many:
        # Each is at the mean of what it is joined to, all at once: in a convex cell of the
        # triangle no two strands can cross then.
        number = {n: i for i, n in enumerate(many)}
        m, rhs = np.zeros((len(many),) * 2), np.zeros((len(many), 2))
        for n, i in number.items():
            for other, p in arms[n]:
                if p is None and other not in number:
                    continue
                m[i, i] += 1
                if p is None:
                    m[i, number[other]] -= 1  # type: ignore[index]
                else:
                    rhs[i] += p
            mid = np.mean([at[c] for c in layer.points[n][1]], axis=0)
            m[i, i] += 1e-3
            rhs[i] += 1e-3 * mid
        inner = dict(zip(many, np.linalg.solve(m, rhs), strict=True))
    seen: Counter[object] = Counter()
    for n in sorted(arms.keys() - inner.keys()):
        root, p = arms[n][0]
        p = inner.get(root, p) if p is None else p  # type: ignore[call-overload]
        t = layer.points[n][1]
        mid = np.mean([at[c] for c in t], axis=0)
        p = mid if p is None else p
        near = [q for (a, b), some in layer.sides.items() if {a, b} <= {*t}
                for mark in some for q in [places[mark]] if math.dist(p, q) > 1e-6]  # fmt: skip
        near += [at[c] for c in t if math.dist(p, at[c]) > 1e-6]
        # One that comes from a corner is in the cell of that corner.
        corner = isinstance(root, str) and root in at
        by = _open_way(layer, t, str(root), at, places) if corner else mid
        d = by - p
        step = min(SHORT * min(math.dist(p, q) for q in near), 0.5 * float(np.hypot(*d)))
        seen[root] += 1
        k = seen[root]
        turned = (k // 2) * (-1) ** k * 0.4  # those from one corner fan out
        c, s = math.cos(turned), math.sin(turned)
        d = np.array([d[0] * c - d[1] * s, d[0] * s + d[1] * c])
        inner[n] = p + d / max(float(np.hypot(*d)), 1e-9) * step
    return inner


def _bulge(layer: Layer, s: Thread, at: dict[str, np.ndarray],
           places: dict[tuple[str, int], np.ndarray]) -> list[np.ndarray]:  # fmt: skip
    """For a strand that goes from one corner of a triangle to another, a point off the side
    between them, if others go over that: they end between it and the strand."""
    if not (layer.sides.get(s.ends) or layer.sides.get(s.ends[::-1])):
        return []
    beyond = []
    for e in s.ends:  # the nearest strand to e of those round the third corner
        some = layer.sides.get((e, s.first)) or layer.sides.get((s.first, e), [])[::-1]
        beyond.append(places[some[0]] if some else at[s.first])
    mid = (at[s.ends[0]] + at[s.ends[1]]) / 2
    return [mid + 0.7 * (np.mean(beyond, axis=0) - mid)]


def _open_way(layer: Layer, t: tuple[str, ...], c: str, at: dict[str, np.ndarray],
              places: dict[tuple[str, int], np.ndarray]) -> np.ndarray:  # fmt: skip
    """The middle of what is nearest to the corner *c* on its two sides of the triangle *t*."""
    ends = []
    for o in (n for n in t if n != c):
        some = layer.sides.get((c, o)) or layer.sides.get((o, c), [])[::-1]
        ends.append(places[some[0]] if some else at[o])
    return np.mean(ends, axis=0)


def _off_the_pads(scene: Scene, layer: Layer, at: dict[str, np.ndarray],
                  inner: dict[str, np.ndarray], runs: list[Run]) -> None:  # fmt: skip
    """Move each via that is no corner to where one can be: in its triangle, clear of the pads and
    of the vias before it, and among the strands as they are set out."""
    taken = [shapely.Point(s.at[layer.name]) for s in scene.spots.values()
             if s.kind == "via" and layer.name in s.at]  # fmt: skip
    for name in sorted(n for n in inner if scene.spots[n].kind == "via"):
        spot = scene.spots[name]
        mine = [r for r in runs if name in r.ends]
        # It is in the cell of the triangle that its strand comes from.
        first = mine[0].way[1 if mine[0].ends[0] == name else -2]
        old = shapely.Point(first if len(mine) == 1 else inner[name])
        walls = shapely.union_all([o.line for o in runs if o.net != spot.net]).buffer(1e-4)
        here = shapely.Polygon([at[c] for c in layer.points[name][1]])
        cell = here.difference(walls)
        cell = next((c for c in shapely.get_parts(cell) if c.distance(old) < 1e-3), here)
        reach = scene.via[0] + scene.clearance(spot.net)
        area = cell.intersection(scene.room_for_via(spot.net)).difference(
            shapely.union_all(taken).buffer(reach))  # fmt: skip
        area = area.buffer(-min(0.02, 0.1 * math.sqrt(area.area))) if area.area else area
        if not area.is_empty:
            p = shapely.get_coordinates(shapely.shortest_line(area, old))[0]
            ways = [np.vstack([p, r.way[1:]] if r.ends[0] == name else [r.way[:-1], p])
                    for r in mine]  # fmt: skip
            if not any(LineString(w).intersects(o.line) for w in ways for o in runs
                       if o.net != spot.net):  # fmt: skip
                inner[name] = p
                for r, w in zip(mine, ways, strict=True):
                    r.way = w
        taken.append(shapely.Point(inner[name]))
