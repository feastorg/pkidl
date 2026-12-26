"""One layer of a board as a sketch: its things in their places, and each strand as a way
through the triangles over them. It is what part B moves, and sends round another way.

A strand here is only which sides it goes over, in what order with the others. It is held as a
line through a point on each of those sides, so that a thing put among the strands lands on one
hand or the other of each. The points say nothing of where copper would be.
"""

from __future__ import annotations

import heapq
import math
from collections import defaultdict
from collections.abc import Callable, Container, Iterable, Sequence
from dataclasses import dataclass, replace
from functools import cmp_to_key
from itertools import accumulate, pairwise
from typing import Any, Protocol

import numpy as np
import shapely
from copper import NM, XY, Copper, Strand, aside
from plane import STEPS, Carried, Over, Plane, Side, Way, crossed, reduced, side, tidied, turn
from room import SLACK, Thing, _but, _needs, _unblocked, _winds
from shapely.geometry import LineString, Point
from shapely.geometry.base import BaseGeometry

from pkidl.circuit import natural

Mark = tuple[int, int]  # a strand by number, and which of its crossings
Node = tuple[Side, int]  # a side, and how many strands are nearer to its lower corner
Face = tuple[int, ...]  # a triangle, by its corners in order of number
GIVES = 10 * NM  # what it costs a way, as length, to have another strand sent elsewhere
POURED = 1 * NM  # and one that its net's pour does as well as
FINE = NM // 20  # to which the width of a neck is rounded down


@dataclass(frozen=True)
class Spot:
    """A corner of the triangles: a pad, a hole, a via that is kept, a corner of the outline, or
    a point where strands of a net meet or end, which has no shape."""

    name: str
    net: str
    at: XY
    shape: BaseGeometry | None = None
    clearance: float = 0.0
    part: str = ""
    kind: str = "pad"

    def thing(self) -> Thing:
        return Thing(self.name, self.net, self.shape or Point(self.at), self.at, self.clearance,
                     self.part, self.kind)  # fmt: skip


@dataclass(frozen=True)
class Line:
    net: str
    width: int
    ends: tuple[str, str]
    way: tuple[XY, ...]
    poured: bool = False  # it is all in a pour of its net, which does as well
    held: bool = False  # it is no strand, but a way that a pour of its net has to keep
    said: int = 0  # the row of the change that has it: then it is never sent another way
    fresh: bool = False  # it is not as the old board had it
    necks: tuple[tuple[XY, float, int], ...] = ()  # about a place, how far, a new one is how wide

    def at(self, p: XY) -> Line:
        """A new strand as wide as it is at *p*."""
        some = [w for q, far, w in self.necks if math.dist(p, q) <= far]
        return replace(self, width=min(some)) if some else self


@dataclass(frozen=True)
class Gap:
    """What a cut from *a* to *b* has and needs, in nanometres, and the strands through it."""

    layer: str
    a: Thing
    b: Thing
    has: float
    needs: float
    lines: tuple[int, ...]
    nets: tuple[str, ...]
    ends: tuple[XY, XY]

    @property
    def full(self) -> bool:
        return self.has + SLACK < self.needs

    def __str__(self) -> str:
        return (f"{self.layer}: {self.a.name} to {self.b.name} has {self.has / NM:.2f} mm and "
                f"needs {self.needs / NM:.2f}, for {', '.join(self.nets) or 'nothing between'}"
                )  # fmt: skip


@dataclass(frozen=True)
class Found:
    """A way for a new strand: from a corner, over the sides at *nodes*, to a corner or onto a
    strand in a triangle. *cuts* has the strands that have to give way to it."""

    far: float
    start: str
    nodes: tuple[Node, ...]
    to: str | tuple[int, Face]
    cuts: frozenset[int]


class Follow(Protocol):
    """What a new strand is to pass. How far it has come with that is what the methods take and
    give, and None is where it may not go."""

    begin: Any

    def over(self, past: Any, at: XY, to: XY, c: Side, t: Face) -> Any: ...
    def done(self, past: Any, at: XY, to: XY, t: Face) -> bool: ...


class Sheet:
    """The things and strands of one layer. *walls* are the outline, by its corners, and *inside*
    is the board."""

    def __init__(self, copper: Copper, layer: str, spots: dict[str, Spot], lines: Iterable[Line],
                 walls: list[tuple[str, str]], inside: BaseGeometry, like: Sheet | None = None
                 ) -> None:  # fmt: skip
        """With *like*, a sheet of the same things, its triangles do."""
        self.copper, self.layer, self.spots, self.lines = copper, layer, spots, list(lines)
        self.walls, self.inside = walls, inside
        self.laid: tuple[int, ...] = ()  # the stretches of the strand that was last put in
        if like is not None:
            self.names, self.number, self.words = like.names, like.number, like.words
            self.plane, self.wall = like.plane, like.wall
            self._read()
            return
        self.names = sorted(spots, key=natural)
        self.number = {n: i for i, n in enumerate(self.names)}
        self.words: dict[tuple[XY, ...], list[Over]] = {}  # of each way over the triangles
        self.plane = Plane.over(self.names, np.array([spots[n].at for n in self.names], np.int64))
        self.wall = {side(self.number[a], self.number[b]) for a, b in walls}
        for c in sorted(self.wall):
            _put_in(self.plane, *c)
        self._read()

    def again(self, *, spots: dict[str, Spot] | None = None, lines: Iterable[Line] | None = None
              ) -> Sheet:  # fmt: skip
        return Sheet(self.copper, self.layer, self.spots if spots is None else spots,
                     self.lines if lines is None else lines, self.walls, self.inside,
                     self if spots is None and self.whole else None)  # fmt: skip

    whole = True  # its triangles are Delaunay's, but for the walls: they were not carried

    def _ends(self, x: Line) -> tuple[int, int]:
        return self.number[x.ends[0]], self.number[x.ends[1]]

    def _read(self) -> None:
        """Read the lines over the triangles, and draw each again from side to side."""
        ends = [self._ends(x) for x in self.lines]
        for x in self.lines:
            if x.way not in self.words:
                self.words[x.way] = self.plane.word(x.way)
        words = [self.words[x.way] for x in self.lines]
        faces = [self.plane.faces(x.way, e, w)
                 for x, e, w in zip(self.lines, ends, words, strict=True)]  # fmt: skip
        self.marks, self.sides = tidied(words, ends, faces)
        along = {(n, m): float(words[n][m].along)
                 for n, word in enumerate(self.marks) for _, m in word}  # fmt: skip
        self._draw(along)
        self.faces: list[list[Face]] = []  # the triangles that each line goes through
        chords: dict[Face, list[tuple[int, Any, Any]]] = defaultdict(list)
        for n, word in enumerate(self.marks):
            now = tuple(sorted(faces[n][0]))
            some = [now]
            for c, _ in word:
                now = self.beyond(c, now)
                some.append(now)
            self.faces.append(some)
            items = [("corner", ends[n][0]), *(("mark", c, (n, m)) for c, m in word),
                     ("corner", ends[n][1])]  # fmt: skip
            for t, a, b in zip(some, items[:-1], items[1:], strict=True):
                chords[t].append((n, a, b))
        self.chords = chords
        self.rims: dict[Face, Rim] = {}

    def _draw(self, along: dict[Mark, float]) -> None:
        self.along: dict[Mark, float] = {}
        for c, some in self.sides.items():
            at = _spread([along.get(mark) for mark in some], *self.span(c))
            self.along |= dict(zip(some, at, strict=True))
        for n, x in enumerate(self.lines):
            by = [self.point(c, self.along[n, m]) for c, m in self.marks[n]]
            a, b = (self.spots[e].at for e in x.ends)
            self.lines[n] = replace(x, way=(a, *by, b))

    def beyond(self, c: Side, t: Face) -> Face:
        a, b = c
        some = {self.plane.third.get((a, b)), self.plane.third.get((b, a))} - {*t}
        return tuple(sorted((a, b, *(z for z in some if z is not None))))

    def point(self, c: Side, t: float) -> XY:
        p, q = self.plane.at[c[0]], self.plane.at[c[1]]
        return round(p[0] + t * int(q[0] - p[0])), round(p[1] + t * int(q[1] - p[1]))

    def span(self, c: Side) -> tuple[float, float]:
        """Where along the side *c* the shapes at its two corners end."""
        p, q = (self.spots[self.names[i]] for i in c)
        key = (self.layer, p.name, p.at, q.name, q.at)
        if key in _SPANS:
            return _SPANS[key]
        line = LineString([p.at, q.at])
        lo, hi = 0.0, 1.0
        for s in (p, q):
            if s.shape is not None and s.kind != "edge":
                on = [line.project(Point(x)) / line.length
                      for x in shapely.get_coordinates(line.intersection(s.shape))]  # fmt: skip
                lo, hi = (max([lo, *on]), hi) if s is p else (lo, min([hi, *on]))
        _SPANS[key] = (lo, hi) if lo < hi else (0.45, 0.55)
        return _SPANS[key]

    # Moving

    def carried(self, to: dict[str, Spot], walls_in: BaseGeometry) -> Sheet:
        """The sheet with the spots of *to* gone in a straight line to where they are there, the
        strands pushed along before them. ``Stuck`` is raised where two things meet."""
        a = self.plane.at.astype(float)
        spots = {**self.spots, **to}
        b = np.array([spots[n].at for n in self.names], float)
        ways = [Way(self._ends(x), reduced((c for c, _ in word), self._ends(x)))
                for x, word in zip(self.lines, self.marks, strict=True)]  # fmt: skip
        plane = Plane(self.names, self.plane.at, dict(self.plane.third))
        Carried(plane, ways, lambda t: np.round(a + (b - a) * (t / STEPS)).astype(np.int64)).run()
        out = object.__new__(Sheet)
        out.whole = False
        out.copper, out.layer, out.spots, out.lines = self.copper, self.layer, spots, []
        out.walls, out.inside, out.names, out.laid = self.walls, walls_in, self.names, ()
        out.number, out.plane, out.wall = self.number, plane, self.wall
        # Two strands of a net that go one way are one.
        seen: dict[Any, int] = {}
        words = []
        for x, way in zip(self.lines, ways, strict=True):
            key = min((x.ends, tuple(way.word)), (x.ends[::-1], tuple(way.word[::-1])))
            if (x.net, key) not in seen and (way.word or x.ends[0] != x.ends[1]):
                seen[x.net, key] = len(words)
                ends = tuple(spots[e].at for e in x.ends)
                out.lines.append(replace(x, way=(ends[0], *x.way[1:-1], ends[1])))
                words.append(way.word)
        out.marks = [[(c, m) for m, c in enumerate(word)] for word in words]
        out.sides = _ordered(plane, words, [out._ends(x) for x in out.lines])
        # A strand that nothing pushed stays on each side where it was.
        along: dict[Mark, float] = {}
        for n, x in enumerate(out.lines):
            over = plane.word(x.way)
            if [c.side for c in over] == words[n]:
                along |= {(n, m): float(c.along) for m, c in enumerate(over)}
        out._draw(along)
        return out.again()

    # A new strand

    def rim(self, t: Face) -> Rim:
        if t not in self.rims:
            self.rims[t] = Rim(self, t)
        return self.rims[t]

    def within(self, t: Face) -> bool:
        x, y = np.mean([self.plane.at[i] for i in t], axis=0)
        return self.inside.contains(Point(x, y))

    def _room(self, a: int, b: int | None, wall: Side = (0, 0)) -> float:
        """From the shape of the corner *a* to that of *b*, or to the *wall*."""
        ends = [self.spots[self.names[i]] for i in ((a, *wall) if b is None else (a, b))]
        key = (self.layer, *((s.name, s.at) for s in ends))
        if key not in _HAS:
            p = self.spots[self.names[a]].thing().shape
            q = (self.spots[self.names[b]].thing().shape if b is not None else
                 LineString([self.plane.at[i] for i in wall]))  # fmt: skip
            _HAS[key] = p.distance(q)
        return _HAS[key]

    def _over(self, a: int, b: int | None, row: list[int | None], new: Line, wall: Side = (0, 0)
              ) -> bool:  # fmt: skip
        """Whether the strands in *row*, None for the *new* one, are too many between the corner
        *a* and *b*, or the *wall*."""
        ends = [self.spots[self.names[i]] for i in (a, b) if i is not None]
        if any(s.shape is None for s in ends):
            return False
        far = ends[1].thing() if b is not None else self.edge()
        some = [new if n is None else self.lines[n] for n in row]
        needs = needed(self.copper, ends[0].thing(), far, some)
        return self._room(a, b, wall) + SLACK < needs

    def edge(self) -> Thing:
        assert self.copper.rules is not None
        return Thing("the edge", "", Point(0, 0), None, self.copper.rules.edge, kind="edge")

    def way(self, new: Line, start: Iterable[str], corners: Container[str], strands: Container[int],
            price: Callable[[int], float], banned: Container[frozenset] = (), *,
            over_own: bool = False, follow: Follow | None = None, roomy: bool = True,
            seen: set[Face] | None = None) -> Found | None:  # fmt: skip
        """The shortest way for the *new* strand from a corner of *start* to one of *corners* or
        onto one of *strands* with room on every side it goes over. *price* says what it costs
        to have a strand give way; one of the new strand's own net never does, but with
        *over_own* it is no obstacle, as to a pour. It passes what *follow* says, and if it is not
        to be *roomy* nothing is asked of the sides. *seen* gets each triangle it comes to."""
        own = 0 if over_own else math.inf

        def give(some: Iterable[int]) -> float:
            return sum(own if self.lines[n].net == new.net else price(n) for n in some)

        heap: list[tuple[float, int, XY, Face, Any, tuple[Node, ...], str, frozenset[int], Any]]
        heap = []
        count = 0

        def push(far: float, at: XY, t: Face, item: Any, nodes: tuple[Node, ...], begun: str,
                 cuts: frozenset[int], come: Any) -> None:  # fmt: skip
            nonlocal count
            if math.isfinite(far):
                count += 1
                heapq.heappush(heap, (far, count, at, t, item, nodes, begun, cuts, come))

        def ends(come: Any, at: XY, to: XY, t: Face) -> bool:
            return follow is None or follow.done(come, at, to, t)

        every = [tuple(sorted(t)) for t in self.plane.triangles()]
        for name in sorted(start, key=natural):
            if name in self.number:
                i = self.number[name]
                for t in every:
                    if i in t and self.within(t):
                        push(0, self.spots[name].at, t, ("corner", i), (), name, frozenset(),
                             follow and follow.begin)  # fmt: skip
        done: set[Any] = set()
        while heap:
            far, _, at, t, item, nodes, begun, cuts, come = heapq.heappop(heap)
            if item == "end":
                to = nodes[-1]
                return Found(far, begun, nodes[:-1], to, cuts)  # type: ignore[arg-type]
            if (item, t, come) in done:
                continue
            done.add((item, t, come))
            if seen is not None:
                seen.add(t)
            rim = self.rim(t)
            for i in t:
                name = self.names[i]
                if name in corners and name != begun and ends(come, at, self.spots[name].at, t):
                    more = rim.between(item, ("corner", i))
                    push(far + math.dist(at, self.spots[name].at) + give(more - cuts), at, t,
                         "end", (*nodes, name), begun, cuts | more, come)  # type: ignore[arg-type]  # fmt: skip
            for chord in rim.chords:
                if chord[0] in strands:
                    more = rim.onto(item, chord)
                    x = self._on(chord[0], t, at)
                    if not ends(come, at, x, t):
                        continue
                    push(far + math.dist(at, x) + give(more - cuts), at, t, "end",
                         (*nodes, (chord[0], t)), begun, cuts | more, come)  # type: ignore[arg-type]  # fmt: skip
            for c, g in rim.gaps:
                if c == item[0] or c in self.wall or frozenset((item[0], c)) in banned:
                    continue
                gone = set(cuts | rim.between(item, (c, g)))
                p = self.point(c, self._middle(c, g))
                here = new.at(p) if new.necks else new
                rows: list[tuple[int, int | None, list[int | None], Side]] = [
                    (*c, self._row((c, g)), (0, 0))]  # fmt: skip
                if item[0] != "corner" and (past := self._past_wall(item, (c, g), t)):
                    rows.append(past)
                for a, b, row, wall in rows:
                    row = [n for n in row if n not in gone]
                    if roomy and self._over(a, b, row, here, wall):
                        fit = [n for n in dict.fromkeys(row) if n is not None and not self._over(
                            a, b, [x for x in row if x != n], here, wall)]  # fmt: skip
                        if not fit:
                            break
                        gone.add(min(fit, key=lambda n: (give([n]), n)))
                else:
                    now = come if follow is None else follow.over(come, at, p, c, t)
                    if follow is not None and now is None:
                        continue
                    push(far + math.dist(at, p) + give(gone - cuts), p, self.beyond(c, t), (c, g),
                         (*nodes, (c, g)), begun, frozenset(gone), now)  # fmt: skip
        return None

    def reach(self, new: Line, start: str) -> set[Face]:
        """The triangles that the *new* strand has a way to from *start*."""
        out: set[Face] = set()
        self.way(new, {start}, (), (), lambda n: math.inf, seen=out)
        return out

    def _row(self, a: Node) -> list[int | None]:
        """The strands over a side, with None where a new one would be."""
        some: list[int | None] = [n for n, _ in self.sides.get(a[0], [])]
        some.insert(a[1], None)
        return some

    def _past_wall(self, a: Node, b: Node, t: Face
                   ) -> tuple[int, None, list[int | None], Side] | None:  # fmt: skip
        """If a way from *a* to *b* goes between a corner and the outline: the corner, the
        strands that do, None for this one, in order from it, and the wall."""
        (z,) = {*a[0]} & {*b[0]}
        wall = side(*({*t} - {z}))
        if wall not in self.wall:
            return None
        through = {n for n, x, y in self.chords.get(t, []) if x[0] == y[0] == "mark"
                   and {x[1], y[1]} == {a[0], b[0]}}  # fmt: skip
        row = self._row(a)
        return z, None, [n for n in (row if z == a[0][0] else row[::-1])
                         if n is None or n in through], wall  # fmt: skip

    def _middle(self, c: Side, g: int) -> float:
        some = self.sides.get(c, [])
        lo, hi = self.span(c)
        a = self.along[some[g - 1]] if g else lo
        b = self.along[some[g]] if g < len(some) else hi
        return (a + b) / 2

    def _on(self, n: int, t: Face, at: XY) -> XY:
        """The nearest point to *at* of the strand *n* in the triangle *t*, off its ends."""
        k = self.faces[n].index(t)
        piece = LineString(self.lines[n].way[k : k + 2])
        d = min(max(piece.project(Point(at)), piece.length * 0.1), piece.length * 0.9)
        x, y = piece.interpolate(d).coords[0]
        return round(x), round(y)

    def with_(self, new: Line, found: Found, name: str) -> Sheet:
        """The sheet with the *new* strand by the way *found*, less those that give way. A strand
        that it ends on is parted there by a point called *name*."""
        spots, lines = dict(self.spots), dict(enumerate(self.lines))
        way = [spots[found.start].at, *(self.point(c, self._middle(c, g)) for c, g in found.nodes)]
        if isinstance(found.to, str):
            to = found.to
        else:
            to, (n, t) = name, found.to
            at, old = self._on(n, t, way[-1]), lines.pop(n)
            spots[to] = Spot(to, new.net, at, kind="point")
            k = self.faces[n].index(t) + 1
            lines[-2] = replace(old, ends=(old.ends[0], to), way=(*old.way[:k], at))
            lines[-1] = replace(old, ends=(to, old.ends[1]), way=(at, *old.way[k:]))
        laid = _necked(replace(new, ends=(found.start, to), way=(*way, spots[to].at)), name, spots)
        kept = [x for n, x in lines.items() if n not in found.cuts]
        out = self.again(spots=spots if len(spots) > len(self.spots) else None,
                         lines=[*kept, *laid])  # fmt: skip
        out.laid = tuple(range(len(kept), len(kept) + len(laid)))
        return out

    def fitted(self, new: Line, names: Iterable[str], least: int) -> Line:
        """The *new* strand, narrower at each pad of *names* beside which it has no room at its
        full width: as wide as it can be there, but no less than *least*."""
        gap, necks = self.copper.rules.clearance(new.net), []  # type: ignore[union-attr]
        for s in (self.spots[n] for n in names if n in self.spots):
            if s.kind != "pad" or s.shape is None or new.width <= least:
                continue
            at, near = Point(s.at), []
            for o in self.spots.values():
                if o.shape is not None and o.kind != "edge" and o.net != new.net:
                    room = o.shape.distance(at) - max(o.clearance, gap)
                    if room < new.width / 2:
                        near.append((room, float(at.hausdorff_distance(o.shape))))
            if near:
                wide = max(int(2 * min(near)[0] // FINE) * FINE, least)
                far = max(d for _, d in near) + new.width / 2 + gap
                if wide < new.width:
                    necks.append((s.at, far, wide))
        return replace(new, necks=tuple(necks))

    # Whether there is room

    def gaps(self, near: Container[str] | None = None, of: Container[int] = ()) -> list[Gap]:
        """Every cut between two things of the layer that see each other, with what it has and
        needs. With *near*, only those from a thing it names, or that a strand in *of* goes
        through."""
        cuts, over = self._cut()
        return [self._gap(cuts, k, over[k], self.lines) for k, (a, b, *_) in enumerate(cuts[0])
                if near is None or a.name in near or b.name in near
                or any(s in of for s in over[k])]  # fmt: skip

    def gaps_of(self, new: Line, found: Found) -> list[Gap]:
        """The gaps that the *new* strand would go through by the way *found*, to a corner, as if
        nothing gave way to it."""
        cuts, over = self._cut()
        way = (self.spots[found.start].at, *(self.point(c, self._middle(c, g))
               for c, g in found.nodes), self.spots[str(found.to)].at)  # fmt: skip
        lines = [*self.lines, replace(new, ends=(found.start, str(found.to)), way=way)]
        some = sorted(map(int, cuts[1].query(LineString(way), predicate="intersects")))
        out = [self._gap(cuts, k, {*over[k], len(self.lines)}, lines) for k in some]
        return [g for g in out if len(self.lines) in g.lines]

    def _cut(self) -> tuple[tuple, dict[int, set[int]]]:
        """Every cut of the layer, and the strands that go over each."""
        some = [s for s in self.spots.values() if s.shape is not None and s.kind != "edge"]
        key = (self.layer, tuple((s.name, s.at) for s in some),
               tuple(self.spots[n].at for pair in self.walls for n in pair))  # fmt: skip
        if key not in _SEEN:
            if len(_SEEN) >= SEEN:
                del _SEEN[next(iter(_SEEN))]
            walls = [LineString([self.spots[n].at for n in pair]) for pair in self.walls]
            # With a via more than another, or less, there is not much that is not as it was.
            mine = {*key[1]}
            near = min((k for k in _SEEN if (k[0], k[2]) == (key[0], key[2])), key=lambda k: (
                4 * len({*k[1]} - mine) + len(mine - {*k[1]})), default=None)  # fmt: skip
            old = None
            if near and len(mine ^ {*near[1]}) <= FEW:
                old = _SEEN[near] = _SEEN.pop(near)  # what is of use stays longest
            _SEEN[key] = _cuts(some, self.edge(), walls, old)
        if self._through is None:
            self._through = defaultdict(set)
            if _SEEN[key][0] and self.lines:
                for s, k in _SEEN[key][1].query([LineString(x.way) for x in self.lines],
                                                predicate="intersects").T:  # fmt: skip
                    self._through[int(k)].add(int(s))
        return _SEEN[key], self._through

    _through: dict[int, set[int]] | None = None

    def _gap(self, cuts: tuple, k: int, over: Iterable[int], lines: list[Line]) -> Gap:
        found, _, points, times, _ = cuts
        a, b, arc, has, _ = found[k]
        row = []
        for s in sorted(over):
            x = lines[s]
            if (one := (a.name, b.name, arc.tobytes(), x.way, x.ends)) not in times:
                times[one] = _times(x, arc, (a, b), points)
            row += [(d, s) for d in times[one][0]]
        row = [s for _, s in sorted(row)]
        needs = needed(self.copper, a, b, [lines[s] for s in row])
        p, q = ((int(x), int(y)) for x, y in arc[1:3])
        return Gap(self.layer, a, b, has, needs, tuple(row), tuple(lines[s].net for s in row),
                   (p, q))  # fmt: skip


def _necked(x: Line, name: str, spots: dict[str, Spot]) -> list[Line]:
    """The new strand *x* in stretches of one width each, parted by points that are called after
    *name* and put in among the *spots*."""
    out, left = [], replace(x, necks=())
    for k in (0, -1):
        neck = next((n for n in x.necks if n[0] == left.way[k]), None)
        if neck is None:
            continue
        at, far, wide = neck
        way = left.way if k == 0 else left.way[::-1]
        i = next((i for i, p in enumerate(way) if math.dist(p, at) > far), None)
        if i is None:
            return [*out, replace(left, width=wide)]
        a, b = way[i - 1], way[i]
        t = next((t for t in (0.1, 0.2, 0.4, 0.6, 0.8) if math.dist(at, (
            a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]))) >= far), 0.9)  # fmt: skip
        p = round(a[0] + t * (b[0] - a[0])), round(a[1] + t * (b[1] - a[1]))
        point = f"{name} neck {k + 1}"
        spots[point] = Spot(point, x.net, p, kind="point")
        parts = (*way[:i], p), (p, *way[i:])
        if k == 0:
            out.append(replace(left, width=wide, ends=(left.ends[0], point), way=parts[0]))
            left = replace(left, ends=(point, left.ends[1]), way=parts[1])
        else:
            last = replace(left, width=wide, ends=(point, left.ends[1]), way=parts[0][::-1])
            return [*out, replace(left, ends=(left.ends[0], point), way=parts[1][::-1]), last]
    return [*out, left]


SEEN = 16  # how many placements' cuts are remembered
FEW = 6  # by how many things two may differ for the one to be made from the other
_SEEN: dict[Any, tuple] = {}
_SPANS: dict[Any, tuple[float, float]] = {}
_HAS: dict[Any, float] = {}


def _cuts(some: list[Spot], edge: Thing, walls: list[LineString], old: tuple | None = None
          ) -> tuple:  # fmt: skip
    """Each two things that see each other, with the line from the middle of one by its rim and
    the other's to that one's middle, and how far apart they are. *old* is what came of nearly
    the same things: what they have in common is taken from that."""
    things = [s.thing() for s in some]
    things += [Thing(edge.name, "", w, None, edge.clearance, kind="edge") for w in walls]
    shapes = np.array([t.shape for t in things])
    shapely.prepare(shapes)
    i, j = np.triu_indices(len(things), 1)
    kept, times = [], {}
    if old is not None:
        was, now = old[4], [(t.name, t.at) for t in things[: len(some)]]
        new = [n for n, t in enumerate(now) if t not in was]
        gone = [was[t] for t in was.keys() - {*now}]
        # What is new, or was behind what is gone, is looked at afresh; and of the rest what is
        # behind something new is no more.
        far = np.zeros(len(things), bool)
        far[new] = True
        look = far[i] | far[j]
        if gone:
            look |= shapely.intersects(shapely.shortest_line(shapes[i], shapes[j])[:, None],
                                       np.array([g.shape for g in gone])).any(1)  # fmt: skip
        i, j = i[look], j[look]
        there = {*was} & {*now}
        kept = [c for c in old[0] if (c[0].name, c[0].at) in there and (
            c[1].at is None or (c[1].name, c[1].at) in there)]  # fmt: skip
        if new and kept:
            ends = shapely.linestrings(np.array([c[2][1:3] for c in kept]))
            hit = shapely.intersects(ends[:, None], shapes[new]).any(1)
            kept = [c for c, behind in zip(kept, hit, strict=True) if not behind]
        times = {k: v for k, v in old[3].items() if v[1]}
    i, j, lines = _unblocked(shapes, i[i < len(some)], j[i < len(some)])
    hit, n = shapely.STRtree(lines).query(shapes, predicate="intersects")
    blocked = np.bincount(n[(hit != i[n]) & (hit != j[n])], minlength=len(lines)) > 0
    out = kept
    done = {(a.name, a.at, b.name, arc[1:3].tobytes()) for a, b, arc, *_ in kept}
    for k in np.flatnonzero(~blocked & (shapely.length(lines) > 0)):
        p, q = np.round(shapely.get_coordinates(lines[k])).astype(np.int64)
        a, b = things[i[k]], things[j[k]]
        arc = np.array([a.at, p, q, *([b.at] if b.at is not None else [])], np.int64)
        if (a.name, a.at, b.name, arc[1:3].tobytes()) not in done:
            out.append((a, b, arc, float(lines[k].length), LineString(arc)))
    out.sort(key=lambda c: (c[0].name, c[1].name, c[2].tolist()))
    tree = shapely.STRtree([line for *_, line in out])
    named = {(s.name, s.at): t for s, t in zip(some, things, strict=False)}
    return out, tree, np.array([s.at for s in some], np.int64), times, named


def needed(copper: Copper, a: Thing, b: Thing, some: Sequence[Line]) -> float:
    return _needs(copper, a, b, [Strand(x.net, "", ((), ()), (), x.width) for x in some])


def _times(x: Line, arc: np.ndarray, ends: tuple[Thing, Thing], points: np.ndarray
           ) -> tuple[list[float], bool]:  # fmt: skip
    """How far along the *arc*, which goes from the middle of one thing to that of the other,
    the strand *x* has to go over it, each time; and whether that is so whatever else there is."""
    points_ = arc.tolist()
    if not (over := crossed(x.way, points_)):
        return [], True
    steps = [0.0, *accumulate(math.dist(p, q) for p, q in pairwise(points_))]
    if len(over) == 1 and not {ends[0].name, ends[1].name} & {*x.ends}:
        ((i, along, n),) = over
        (a, b), (c, d) = x.way[i], x.way[i + 1]
        return [steps[n] + math.dist((round(a + along * (c - a)), round(b + along * (d - b))),
                                     points_[n])], True  # fmt: skip
    way = np.array(x.way, np.int64)
    kept: list[tuple[int, tuple[int, int], int, float]] = []

    def loop(i: int, at: tuple[int, int], n: int, j: int, to: tuple[int, int], m: int
             ) -> list[tuple[int, int]]:  # fmt: skip
        """Along the way from *at* on to *to*, and back along the arc."""
        back = arc[m + 1 : n + 1] if m < n else arc[n + 1 : m + 1][::-1]
        return [at, *map(tuple, way[i + 1 : j + 1].tolist()), to, *map(tuple, back.tolist())]

    begun = [t for t, k in ((ends[0], 0), (ends[1], 1)) if t.name == x.ends[0]]
    ended = [t for t, k in ((ends[0], 0), (ends[1], 1)) if t.name == x.ends[1]]
    last, sure = len(arc) - 2, not (begun or ended)

    def end(t: Thing) -> tuple[tuple[int, int], int]:
        return tuple(t.at or (0, 0)), 0 if t is ends[0] else last  # type: ignore[return-value]

    for i, along, n in over:
        d = way[i + 1] - way[i]
        at = (round(way[i][0] + along * int(d[0])), round(way[i][1] + along * int(d[1])))
        if kept:
            sure = False
            j, before, m, _ = kept[-1]
            if not _winds(loop(j, before, m, i, at, n), points):
                kept.pop()
                continue
        elif begun and begun[0].at is not None:
            home, m = end(begun[0])
            if not _winds(loop(0, home, m, i, at, n), _but(points, begun[0])):
                continue
        kept.append((i, at, n, math.dist(at, arc[n].tolist())))
    while kept and ended and ended[0].at is not None:
        i, at, n, _ = kept[-1]
        home, m = end(ended[0])
        if _winds(loop(i, at, n, len(way) - 1, home, m), _but(points, ended[0])):
            break
        kept.pop()
    return [steps[n] + d for *_, n, d in kept], sure


class Rim:
    """What is on the rim of one triangle, going round it: its corners, the strands over its
    sides and the gaps between those; and the strands within, each from one of these to another."""

    def __init__(self, sheet: Sheet, t: Face) -> None:
        self.at: dict[Any, int] = {}
        for i in range(3):
            a, b = t[i], t[(i + 1) % 3]
            c = side(a, b)
            some = sheet.sides.get(c, [])
            row: list[Any] = [(c, 0)]
            for g, mark in enumerate(some, 1):
                row += [("mark", c, mark), (c, g)]
            for item in (("corner", a), *(row if a < b else row[::-1])):
                self.at[item] = len(self.at)
        self.gaps = [k for k in self.at if k[0] not in ("corner", "mark")]
        self.chords = [(n, self.at[a], self.at[b]) for n, a, b in sheet.chords.get(t, [])]

    def between(self, x: Any, y: Any) -> frozenset[int]:
        """The strands that part *x* from *y* in this triangle."""
        i, j = self.at[x], self.at[y]
        return frozenset(n for n, a, b in self.chords if _parts((a, b), i, j))

    def onto(self, x: Any, chord: tuple[int, int, int]) -> frozenset[int]:
        """The strands that part *x* from the strand *chord*."""
        i = self.at[x]
        return frozenset(n for n, a, b in self.chords if (n, a, b) != chord
                         and any(_parts((a, b), i, e) for e in chord[1:]))  # fmt: skip


def _parts(chord: tuple[int, int], i: int, j: int) -> bool:
    a, b = sorted(chord)
    return not {i, j} & {a, b} and (a < i < b) != (a < j < b)


def _spread(known: list[float | None], lo: float, hi: float) -> list[float]:
    """A place for each strand on a side: the known ones where they are, as far as they are in
    order, and the rest evenly between."""
    fixed: list[tuple[int, float]] = [(-1, lo)]
    fixed += [(i, t) for i, t in enumerate(known) if t is not None and lo < t < hi]
    fixed = [f for n, f in enumerate(fixed) if all(f[1] > e[1] for e in fixed[:n])]
    fixed.append((len(known), hi))
    at = [0.0] * (len(known) + 1)
    for (i, s), (j, t) in zip(fixed, fixed[1:], strict=False):
        for k in range(i + 1, j + 1):
            at[k] = s + (t - s) * (k - i) / (j - i)
    return at[:-1]


def _ordered(plane: Plane, words: list[list[Side]], ends: list[tuple[int, int]]
             ) -> dict[Side, list[Mark]]:  # fmt: skip
    """The strands over each side, in order from its lower corner. Two are in the order in which
    they part, followed from triangle to triangle; none may cross."""

    def after(at: Mark, step: int) -> Side | int:
        n, m = at
        k = m + step
        return ends[n][0] if k < 0 else ends[n][1] if k == len(words[n]) else words[n][k]

    def ahead(at: Mark, z: int) -> int:
        """Which way along its word the strand goes to the triangle with the corner *z*."""
        for step in (1, -1):
            to = after(at, step)
            c = words[at[0]][at[1]]
            if (to == z) if isinstance(to, int) else (z in to and to != c):
                return step
        return 0

    def parted(a: Mark, b: Mark, z: int) -> int:
        c = words[a[0]][a[1]]
        low, high = c
        steps = ahead(a, z), ahead(b, z)
        if 0 in steps:
            return 0
        for _ in range(len(words[a[0]]) + 1):
            to = [after(at, s) for at, s in zip((a, b), steps, strict=True)]
            rank = [1 if isinstance(x, int) else 0 if low in x else 2 for x in to]
            if rank[0] != rank[1]:
                return rank[0] - rank[1]
            c = to[0]
            if isinstance(c, int):
                return 0
            a, b = (a[0], a[1] + steps[0]), (b[0], b[1] + steps[1])
            (z,) = {*c} - {low, high}
            low, high = (low, z) if rank[0] == 0 else (z, high)
        return 0

    out: dict[Side, list[Mark]] = defaultdict(list)
    for n, word in enumerate(words):
        for m, c in enumerate(word):
            out[c].append((n, m))
    for c, some in out.items():
        beyond = [plane.third[p] for p in (c, c[::-1]) if p in plane.third]

        def order(a: Mark, b: Mark, beyond: list[int] = beyond) -> int:
            return next((by for z in beyond if (by := parted(a, b, z))), a[0] - b[0])

        some.sort(key=cmp_to_key(order))
    return dict(out)


def _put_in(plane: Plane, a: int, b: int) -> None:
    """Flip sides until a-b is one."""
    if (a, b) in plane.third or (b, a) in plane.third:
        return
    at = plane.at

    def over(p: int, q: int) -> bool:
        return (not {p, q} & {a, b}
                and (turn(at[a], at[b], at[p]) > 0) != (turn(at[a], at[b], at[q]) > 0)
                and (turn(at[p], at[q], at[a]) > 0) != (turn(at[p], at[q], at[b]) > 0))  # fmt: skip

    todo = [c for c in plane.sides() if over(*c)]
    for _ in range(50 * len(todo) + 1):
        if not todo:
            return
        p, q = todo.pop(0)
        r, s = plane.third[p, q], plane.third[q, p]
        if turn(at[p], at[s], at[r]) > 0 and turn(at[s], at[q], at[r]) > 0:
            del plane.third[p, q], plane.third[q, p]
            plane._add(p, s, r)
            plane._add(s, q, r)
            todo += [side(r, s)] if over(r, s) else []
        else:
            todo.append((p, q))
    raise ValueError("the outline cannot be put among the triangles")


def spot_of(name: str, net: str, at: XY, shape: BaseGeometry, copper: Copper) -> Spot:
    """A via of *net* as a corner of the triangles."""
    assert copper.rules is not None
    off = aside(name)
    return Spot(name, net, (at[0] + off[0], at[1] + off[1]), shape, copper.rules.clearance(net),
                kind="via")  # fmt: skip
