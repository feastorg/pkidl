"""The pours as they will fill, held to the pieces that the topology has.

What the topology says of a pour is which pads each piece of it joins. ``fill`` works out the
pieces as KiCad would. Two pads that are to be in one piece and are not get a *passage*: a strand
of the pour's own net from one to the other, as wide as the least that a pour fills, that the
others have to leave room for and nobody draws. Two pads that are in one piece and are not to be
get a *bar*, a narrow strip across the narrowest place between them that no pour fills.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from itertools import combinations

import numpy as np
import shapely
from copper import NM, Groups
from given import HELD, Run, Scene, Spot, grown
from room import Thing
from shapely.geometry import LineString, Point
from shapely.geometry.base import BaseGeometry
from sketch import Line, needed
from taut import Free

from pkidl.fill import _spokes
from pkidl.importer import _property
from pkidl.sexpr import Node, Sym, find_all, num

THIN = 0.25  # millimetres: the least width of a pour
OVER = 0.03  # millimetres: a passage is this much wider, since KiCad's rounding is not ours
BESIDE = ", and joined by the other side"  # what makes it no fault that a pour is parted
BAR = 0.1  # millimetres: how wide a bar is
WIDEST = 6.0  # millimetres: a gap wider than this has room


@dataclass
class Fill:
    """One piece of a pour, and the pads that it joins."""

    net: str
    layer: str
    shape: BaseGeometry
    pads: frozenset[str]


@dataclass
class Bar:
    layer: str
    net: str
    shape: BaseGeometry


class Holder:
    """*areas* has the outlines of the pours that are not the rest of a layer, by net and layer,
    and *hows* how each pad joins the pours of its net, by layer. Without *bars* two pieces that
    are to be apart may come together, and what has a way to the other side may come apart."""

    def __init__(self, scene: Scene, board: Node, areas: dict[tuple[str, str], BaseGeometry],
                 bars: bool = True) -> None:  # fmt: skip
        self.scene, self.areas, self.may_bar = scene, areas, bars
        t = scene.topology
        self.wanted: dict[tuple[str, str], list[frozenset[str]]] = defaultdict(list)
        self.hows: dict[tuple[str, str], dict[str, str]] = defaultdict(dict)
        for _, net, layer, pads, _ in t.pours:
            some = {p: how for p, how in pads if p in scene.copper.corners}
            self.wanted[net, layer].append(frozenset(some))
            self.hows[net, layer] |= some
        # Pads that were in no pour, and may come to be where strands go: by spokes, as others.
        self.maybe: dict[tuple[str, str], dict[str, str]] = {}
        for (net, layer), some in self.hows.items() if not bars else ():
            how = Counter(h for h in some.values() if h != "solid").most_common(1)
            pads = [n for n, c in scene.copper.corners.items()
                    if c.part and c.net == net and layer in c.shapes and n not in some]  # fmt: skip
            self.maybe[net, layer] = {n: how[0][0] for n in pads if how}
        self.bars: list[Bar] = []
        self.stubs: list[tuple[str, str, BaseGeometry]] = []  # by net and layer
        self.failed: Counter[tuple] = Counter()  # by pour and pads: ways that did not fit
        self.last: list[tuple] = []  # the passages that the last ``amend`` added
        self.gaps: dict[str, list[tuple[BaseGeometry, Thing, Thing]]] = {}
        self.shapes = {layer: {n: shapely.transform(c.shapes[layer], lambda c: c / NM)
                               for n, c in scene.copper.corners.items()
                               if c.part and layer in c.shapes}
                       for layer in scene.copper.layers}  # fmt: skip
        self.nodes: dict[str, list[tuple[Node, Node]]] = defaultdict(list)
        for fp in find_all(board, "footprint"):
            for pad in find_all(fp, "pad"):
                self.nodes[f"{_property(fp, 'Reference')}.{pad[1]}"].append((fp, pad))

    # What fills

    def cut(self, net: str, layer: str, area: BaseGeometry) -> BaseGeometry:
        """What the passages of other nets leave of the *area* of a pour."""
        gap = self.scene.clearance(net)
        ways = [grown(r.line, r.width / 2 + max(gap, self.scene.clearance(r.net)))
                for r in self.scene.runs
                if r.name.startswith(HELD) and r.layer == layer and r.net != net]  # fmt: skip
        ways += [grown(s, max(gap, self.scene.clearance(other)))
                 for other, on, s in self.stubs if on == layer and other != net]  # fmt: skip
        return area.difference(shapely.union_all(ways)) if ways else area

    def room(self, net: str, layer: str, others: bool = True, part: float = 1.0, half: float = 0.0
             ) -> BaseGeometry:  # fmt: skip
        """Where *net* may be poured on *layer* for the pads of others and, but for where it is
        not to give way to *others*, for the other pours. It is what the middle of something
        reaches that is *half* a width to each side, and keeps only *part* of its distance from
        the pads."""
        scene = self.scene
        rules = scene.copper.rules
        assert rules is not None
        area = self.areas.get((net, layer))
        area = scene.inside if area is None else self.cut(net, layer, area)
        gap = scene.clearance(net)
        taken = [grown(s, part * (half + max(gap, rules.hole / NM if c.hole else
                                             c.clearance / NM, scene.clearance(c.net))))
                 for n, s in self.shapes[layer].items()
                 for c in [scene.copper.corners[n]] if c.net != net]  # fmt: skip
        if others and scene.topology.rest.get(layer) == net:
            taken += [
                grown(self.cut(other, on, a), half + max(gap, scene.clearance(other)))
                for (other, on), a in self.areas.items()
                if on == layer and other != net
            ]
        taken += [b.shape for b in self.bars if (b.layer, b.net) == (layer, net)]
        return area.intersection(scene.inside.buffer(-half - rules.edge / NM)).difference(
            shapely.union_all(taken))  # fmt: skip

    def fillable(self, net: str, layer: str, others: bool = True) -> BaseGeometry:
        """What of ``room`` the strands and vias of other nets leave."""
        scene, gap = self.scene, self.scene.clearance(net)
        taken = [grown(r.line, r.width / 2 + max(gap, scene.clearance(r.net)))
                 for r in scene.runs if r.layer == layer and r.net != net]  # fmt: skip
        taken += [grown(Point(s.at[layer]), scene.via[0] / 2 + max(gap, scene.clearance(s.net)))
                  for s in scene.spots.values() if s.kind == "via" and s.net != net]  # fmt: skip
        return self.room(net, layer, others).difference(shapely.union_all(taken))

    def fill(self, net: str, layer: str) -> list[Fill]:
        scene, gap = self.scene, self.scene.clearance(net)
        base = self.fillable(net, layer, others=False)
        if scene.topology.rest.get(layer) == net:
            # The others fill first, and it is what they fill that this one keeps from.
            some = [
                grown(f.shape, max(gap, scene.clearance(other)))
                for other, on in self.areas
                if on == layer and other != net
                for f in self.fill(other, on)
                if f.pads
            ]
            base = base.difference(shapely.union_all(some))
        hows = self.maybe.get((net, layer), {}) | self.hows[net, layer]
        mine = {n: s for n, s in self.shapes[layer].items() if scene.copper.corners[n].net == net}
        apart = [grown(s, gap) for n, s in mine.items() if hows.get(n) != "solid"]
        area = base.difference(shapely.union_all(apart)).buffer(-THIN / 2).buffer(THIN / 2)
        parts = [p for p in shapely.get_parts(area) if p.area > 1e-3]
        joins: dict[int, set[str]] = defaultdict(set)
        tree = shapely.STRtree(parts)
        within: list[Fill] = []
        for n, s in mine.items():
            spokes = self._spokes(n, float(hows[n]), gap) if hows.get(n, "solid") != "solid" else []
            if len(self.nodes[n.partition("~")[0]]) > 1 and any(s.covers(k) for k in spokes):
                # Of a pad that is made up of several, one may be joined in the middle of it.
                within.append(Fill(net, layer, s, frozenset([n])))
            if hows.get(n) == "solid":
                touch = [s]
            elif n in hows:
                touch = [
                    p
                    for p in (self._end(k, s, gap) for k in spokes)
                    if not p.is_empty and base.covers(shapely.shortest_line(s, p))
                ]
            else:
                continue
            for k in touch:
                for m in tree.query(k, predicate="intersects"):
                    joins[int(m)].add(n)
        return [Fill(net, layer, p, frozenset(joins[m])) for m, p in enumerate(parts)] + within

    def _spokes(self, pad: str, wide: float, gap: float) -> list[BaseGeometry]:
        zone: Node = [
            Sym("zone"),
            [Sym("min_thickness"), num(THIN)],
            [
                Sym("fill"),
                Sym("yes"),
                [Sym("thermal_gap"), num(gap)],
                [Sym("thermal_bridge_width"), num(wide)],
            ],
        ]
        return [s for fp, node in self.nodes[pad.partition("~")[0]]
                for s in _spokes(fp, node, zone)]  # fmt: skip

    @staticmethod
    def _end(spoke: BaseGeometry, pad: BaseGeometry, gap: float) -> BaseGeometry:
        """The middle of where a *spoke* comes to the pour. KiCad draws it if that is filled."""
        return spoke.difference(pad.buffer(gap)).centroid

    # What is to be done

    def withdraw(self) -> None:
        """Take out the passages that were last put in, and have others tried in their place."""
        self.failed.update(self.last)
        self.scene.runs = [r for r in self.scene.runs if not r.name.startswith(HELD)]
        self.last = []

    def amend(self) -> tuple[list[str], int]:
        """Add a passage or a bar for each two pads that are not as they should be, until all are
        or there is a passage, which the strands have to make room for first. What is wrong then,
        and how many passages were added."""
        self.last = []
        while True:
            said, added, barred = self._amend()
            if added or not barred:
                return said, added

    def _amend(self) -> tuple[list[str], int, int]:
        said: list[str] = []
        added = barred = 0
        for (net, layer), wanted in self.wanted.items():
            found = self.fill(net, layer)
            for pads in wanted:
                groups = Groups((a, b) for f in found for a, b in combinations(sorted(f.pads), 2))
                parts = sorted(groups.split(pads), key=lambda g: (-len(g), sorted(g)))
                for other in map(sorted, parts[1:]):
                    what = f"{net} on {layer}: {_list(parts[0])} and {_list(other)} are parted"
                    if not self.may_bar and self.failed[net, layer, *other] and self._led(other):
                        said.append(f"{what}{BESIDE}")
                        continue
                    said.append(what)
                    added += self._passage(net, layer, sorted(parts[0]), other)
            for f in found:
                groups_ = {frozenset(p & f.pads) for p in wanted if p & f.pads}
                joined = Groups((a, b) for g in groups_ for a, b in combinations(sorted(g), 2))
                parts = sorted(joined.split(f.pads), key=lambda g: (-len(g), sorted(g)))
                if len(parts) > 1:
                    said.append(f"{net} on {layer}: {' / '.join(map(_list, parts))} are joined")
                    barred += self.may_bar and self._bar(f, parts)
            for pad in sorted(self.hows[net, layer].keys() - {n for f in found for n in f.pads}):
                said.append(f"{net} on {layer}: {pad} is not joined")
                barred += self._stub(net, layer, pad)
        return said, added, barred

    def _led(self, pads: Iterable[str]) -> bool:
        """Whether one of *pads* is on every layer, or has a via."""
        scene = self.scene
        vias = {n for n, s in scene.spots.items() if s.kind == "via"}
        return any(len(scene.copper.corners[n].shapes) > 1 for n in pads) or any(
            {*r.ends} & {*pads} and {*r.ends} & vias for r in scene.runs)  # fmt: skip

    def _passage(self, net: str, layer: str, one: Iterable[str], two: Iterable[str]) -> bool:
        """A strand from a pad of *one* to a pad of *two*: of the ways between, one that the gaps
        between the pads have room for, with all the strands through them, and of these the
        shortest."""
        scene, gap = self.scene, self.scene.clearance(net)
        corners = scene.copper.corners
        at = {n: np.array(corners[n].at) / NM for n in (*one, *two)}  # type: ignore[misc]
        width = THIN + OVER

        shapes = self.shapes[layer]
        both = shapely.union_all([shapes[n] for n in at])
        # Through what is the others' pours only if there is no other way: those give way then.
        for others in (True, False):
            ways: dict[tuple[str, str, float], tuple[float, float, np.ndarray]] = {}
            for part in (1.0, 0.8, 0.5, 0.3, 0.1):
                still = self.room(net, layer, others, part, width / 2).difference(
                    shapely.union_all([
                        s.buffer(part * (gap + width / 2)) for n, s in shapes.items()
                        if corners[n].net == net and n not in at
                        and self.hows[net, layer].get(n) != "solid"])).union(both)  # fmt: skip
                taken = shapely.union_all(
                    [
                        r.line.buffer(part * ((r.width + width) / 2 + gap))
                        for r in scene.runs
                        if r.layer == layer and r.net != net
                    ]
                    + [
                        Point(s.at[layer]).buffer(part * ((scene.via[0] + width) / 2 + gap))
                        for s in scene.spots.values()
                        if s.kind == "via" and s.net != net
                    ]
                )
                for free in shapely.get_parts(still.difference(taken)):
                    here = [[n for n in some if free.dwithin(Point(at[n]), 1e-3)]
                            for some in (one, two)]  # fmt: skip
                    cut = Free(free) if all(here) else None
                    for b in here[1] if cut else ():
                        assert cut is not None
                        for way in cut.reach(at[b], [at[a] for a in here[0]]):
                            if way is not None:
                                pair, way = self._between(layer, way, at, one, two)
                                line = LineString(way)
                                key = (*pair, round(line.length, 1))
                                if key not in ways:
                                    over = round(self._over(net, layer, width, line), 2)
                                    ways[key] = over, line.length, way
            who = net, layer, *sorted(two)
            if len(ways) > (skip := self.failed[who]):
                key = sorted(ways, key=lambda k: ways[k][:2])[skip]
                self.last.append(who)
                self._keep(net, layer, width, key[:2], ways[key][2])
                return True
        return False

    def _keep(self, net: str, layer: str, width: float, pair: tuple[str, str], way: np.ndarray
              ) -> None:  # fmt: skip
        """Have the *way* between two pads kept open. A pad that is joined by spokes is come to by
        the end of one, or else the pour would be there and the spoke not."""
        scene, gap = self.scene, self.scene.clearance(net)
        room = self.room(net, layer, others=False, half=width / 2).buffer(1e-3)
        ends, line = list(pair), LineString(way)
        count = sum(r.name.startswith(HELD) for r in scene.runs)
        for k, pad in enumerate(pair):
            how = self.hows[net, layer][pad]
            shape = self.shapes[layer][pad]
            some = [] if how == "solid" else [
                p for p in (self._end(s, shape, gap) for s in self._spokes(pad, float(how), gap))
                if not p.is_empty and room.covers(p)]  # fmt: skip
            if some:
                p = min(some, key=line.distance)
                name = f"{pad}:spoke:{count}"
                at = shapely.get_coordinates(p)[0]
                scene.spots[name] = Spot(name, net, "fixed", {layer: at})
                here = way[0 if k == 0 else -1]
                scene.runs.append(Run(f"{HELD}{count}", net, layer, width, (pad, name),
                                      np.array([here, at])))  # fmt: skip
                count += 1
                # The way goes there first, and from there on as it did.
                ends[k] = name
                rest = shapely.get_coordinates(
                    shapely.ops.substring(
                        line, *((line.project(p), line.length) if k == 0 else (0, line.project(p)))
                    )
                )
                way = np.vstack([at, rest] if k == 0 else [rest, at])
                line = LineString(way)
        scene.runs.append(Run(f"{HELD}{count}", net, layer, width, (ends[0], ends[1]), way))

    def _between(self, layer: str, way: np.ndarray, at: dict[str, np.ndarray], one: Iterable[str],
                 two: Iterable[str]) -> tuple[tuple[str, str], np.ndarray]:  # fmt: skip
        """What of *way* is between the last pad of *two* that it is on and the first of *one*."""
        line = LineString(way)
        marks = []
        for some in (one, two):
            for n in some:
                on = line.intersection(self.shapes[layer][n])
                if not on.is_empty:
                    d = [line.project(Point(p)) for p in shapely.get_coordinates(on)]
                    marks.append((min(d), max(d), n, some is one))
        first = min(m for m in marks if m[3])
        last = max((m for m in marks if not m[3] and m[0] < first[0]), key=lambda m: m[1])
        inner = shapely.get_coordinates(shapely.ops.substring(line, last[1], first[0]))
        return (last[2], first[2]), np.vstack([at[last[2]], inner, at[first[2]]])

    def _stub(self, net: str, layer: str, pad: str) -> bool:
        """Have the other pours give way to one spoke of *pad*, where they lose the least by it."""
        gap, how = self.scene.clearance(net), self.hows[net, layer][pad]
        if how == "solid":
            return False
        # As far beyond the end of the spoke as a pour is wide at the least.
        spokes = [k.buffer(THIN / 2, join_style="mitre")
                  for k in self._spokes(pad, float(how), gap)]  # fmt: skip
        other = [a for (n, on), a in self.areas.items() if on == layer and n != net]
        pours = shapely.union_all([self.cut(net, layer, a) for a in other])
        free = self.fillable(net, layer, others=False)
        shape = self.shapes[layer][pad]
        some = [k for k in spokes if free.buffer(1e-3).covers(
            self._end(k, shape, gap).buffer(THIN / 2))]  # fmt: skip
        had = [s for n, on, s in self.stubs if (n, on) == (net, layer)]
        some = [k for k in some if not any(k.equals(s) for s in had)]
        if not some:
            return False
        ways = shapely.union_all([r.line.buffer(r.width / 2 + gap) for r in self.scene.runs
                                  if (r.net, r.layer) == (net, layer)])  # fmt: skip
        self.stubs.append((net, layer, min(some, key=lambda k: k.buffer(gap).intersection(
            pours).difference(ways).area)))  # fmt: skip
        return True

    def _over(self, net: str, layer: str, width: float, line: LineString) -> float:
        """By how much the fullest gap between two pads that *line* goes through is too full, with
        a strand of *net* there and the others that go through it."""
        copper = self.scene.copper
        if layer not in self.gaps:
            names = [*self.shapes[layer]]
            some = np.array([self.shapes[layer][n] for n in names])
            tree = shapely.STRtree(some)
            i, j = tree.query(some, predicate="dwithin", distance=WIDEST)
            i, j = i[i < j], j[i < j]
            cuts = shapely.shortest_line(some[i], some[j])
            hit, by = tree.query(cuts, predicate="intersects")
            blocked = np.bincount(hit[(by != i[hit]) & (by != j[hit])], minlength=len(cuts)) > 0
            clear = np.flatnonzero(~blocked & (shapely.length(cuts) > 0))
            corners = [copper.corners[n] for n in names]
            things = [Thing(c.name, c.net, Point(c.at), c.at, max(
                c.clearance, copper.rules.clearance(c.net)), c.part) for c in corners]  # type: ignore[union-attr]  # fmt: skip
            self.gaps[layer] = [(cuts[k], things[i[k]], things[j[k]]) for k in clear]
            # And between a pad and the edge.
            walls = [LineString(two) for ring in shapely.get_parts(self.scene.inside.boundary)
                     for two in zip(ring.coords, ring.coords[1:], strict=False)]  # fmt: skip
            edge = Thing("the edge", "", self.scene.inside.boundary, None,
                         copper.rules.edge, kind="edge")  # type: ignore[union-attr]  # fmt: skip
            for thing, shape in zip(things, some, strict=True):
                for cut in (shapely.shortest_line(shape, w) for w in walls):
                    if 0 < cut.length < WIDEST and len(tree.query(cut, predicate="intersects")) < 2:
                        self.gaps[layer].append((cut, thing, edge))
        runs = [r for r in self.scene.runs if r.layer == layer]
        worst = 0.0
        for cut, a, b in self.gaps[layer]:
            if cut.intersects(line):
                through = [(cut.project(r.line.intersection(cut).centroid), k, r.net, r.width)
                           for k, r in enumerate(runs) if r.line.intersects(cut)]  # fmt: skip
                through.append((cut.project(line.intersection(cut).centroid), -1, net, width))
                row = [Line(n, round(w * NM), ("", ""), ()) for *_, n, w in sorted(through)]
                worst = max(worst, needed(copper, a, b, row) / NM - cut.length)
        return worst

    def _bar(self, f: Fill, parts: Sequence[frozenset]) -> bool:
        """Bar *f* where it is narrowest between the pads of the first of *parts* and the rest."""
        shapes = self.shapes[f.layer]
        one = shapely.union_all([shapes[n] for n in sorted(map(str, parts[0]))])
        two = shapely.union_all([shapes[n] for n in sorted(str(n) for p in parts[1:] for n in p)])
        gap = self.scene.clearance(f.net) + 0.05

        def split(by: float) -> tuple[BaseGeometry, BaseGeometry] | None:
            """The two sides, if with *by* less all round no piece has pads of both."""
            some = shapely.get_parts(f.shape.buffer(-by))
            sides = [[p for p in some if p.dwithin(pads, by + gap)] for pads in (one, two)]
            if any(p is q for p in sides[0] for q in sides[1]) or not all(sides):
                return None
            return shapely.union_all(sides[0]), shapely.union_all(sides[1])

        lo, hi = 0.0, 0.0
        for k in range(1, 60):
            hi = 0.05 * k
            if split(hi) is not None:
                break
            lo = hi
        for _ in range(8):
            mid = (lo + hi) / 2
            lo, hi = (lo, mid) if split(mid) is not None else (mid, hi)
        # Across the narrowest place, or, where the piece is too small for that to be told, across
        # the way between the pads: the first of these places that does part them.
        ways = []
        if (sides := split(hi)) is not None:
            a, b = shapely.get_coordinates(shapely.shortest_line(*sides))
            ways.append(((a + b) / 2, b - a, 2 * hi + 0.6))
        a, b = shapely.get_coordinates(shapely.shortest_line(one, two))
        ways += [(a + (b - a) * t, b - a, 2.0) for t in (0.5, 0.35, 0.65, 0.2, 0.8, 0.1, 0.9)]
        for mid, d, wide in ways:
            if math.hypot(*d) < 1e-6:
                continue
            across = np.array([-d[1], d[0]]) / math.hypot(*d) * wide
            cut = LineString([mid - across, mid + across]).intersection(f.shape.buffer(0.05))
            line = min(shapely.get_parts(cut), key=lambda p: p.distance(Point(mid)))
            if line.is_empty or not line.length:
                continue
            bar = line.buffer(BAR / 2, cap_style="square")
            left = shapely.get_parts(f.shape.difference(bar))
            if not any(p.dwithin(one, gap) and p.dwithin(two, gap) for p in left):
                self.bars.append(Bar(f.layer, f.net, bar))
                return True
        return False


def _list(pads: Iterable) -> str:
    return " ".join(sorted(map(str, pads)))
