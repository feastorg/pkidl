"""A floor to put parts on: what a placement costs, and the best place for a part or a group.

A placement is where each part's origin is and how it is turned. ``Floor.cost`` is what is wrong
with one, in points: parts that are in each other's way and musts that do not hold first, then the
wishes given up, then the length and the crossings of what has to be joined, and the room that is
missing between parts for tracks.

``Floor.best`` looks for the place of a group of parts, everything else as it is. It costs a whole
grid of places at once. The grid is no even one: it has the places every wish aims at, and those
where the group just clears each thing beside it, so a coarse one finds a tight fit. What is in the
way costs, and is not forbidden: a part may take its place from another, which then has to move.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from functools import cached_property
from typing import Any

import kinds
import numpy as np
from kinds import FRONT, AtEdge, Clear, Cool, Kind, Room, Screws
from shapely import intersects_xy, prepare
from strength import marked
from wishes import HOLDS, MM, At, Body, Said, Wish, closest, faced

from pkidl import Board
from pkidl.circuit import Pin
from pkidl.intent import Edge, Path, Place, Pour, Statement
from pkidl.placement import Box, _moved, _off, _overlap, _Solver, _swung, _turned
from pkidl.routing import Job

CLASH, MUST, GIVEN = 2000.0, 3000.0, 200.0  # points: two parts in one place, a must, a wish
FAR_MUST, FAR = 60.0, 12.0  # and for each millimetre that a must, or a wish, is short
WIRE, CROSS, ROOM = 0.15, 0.8, 3.0  # a millimetre of net, two nets crossing, a millimetre of room
LIGHT = {"line": 0.6, "turned": 0.6, "facing": 1.5}  # what a wish of a kind weighs, if not 1
VIA = 0.8  # millimetres across
HOLE = round(Job.hole_clearance * MM)  # nanometres from a hole to copper, as KiCad asks
HARD = -1000.0  # what a place costs that two parts cannot both have, before it is weighed
COARSE, FINE = 40, 500_000  # steps of the grid over the whole board, and nanometres near an aim
PIXEL = 100_000  # nanometres: the grid a board that is no plain box is looked up on
MOST = 190  # places a way, at the most
TRIES = 60  # places looked at closely before a group is said to have none

Spot = tuple[int, int, int]  # x, y, turn
Spots = dict[str, Spot]


@dataclass(frozen=True)
class Way:
    """A group as it could be put down: each part's origin about the group's, and its turn."""

    parts: tuple[tuple[str, int, int, int], ...]


@dataclass(frozen=True)
class Net:
    name: str
    weight: float
    on: tuple[str, ...]


class Floor:
    def __init__(self, k: _Solver, statements: Sequence[Statement]) -> None:
        self.k = k
        self.said = Said(k, list(statements))
        self.refs = self.said.refs
        self.steps = 0
        poured = {s.net.name for s in statements if isinstance(s, Pour) and not s.around}
        self.poured = poured
        amps: dict[str, float] = {}
        self.pulls = [p for w in self.said.wishes for p in w.pull]
        for s in statements:
            if isinstance(s, Path):
                for stretch in s.stretches(k.circuit)[0]:
                    net, a = stretch.net.name, s.current.ua / 1e6
                    amps[net] = max(amps.get(net, 0.0), a)
                    if net in poured:
                        continue
                    ends = [{p.part.ref: frozenset(q.number for q in end if q.part == p.part)
                             for p in end} for end in stretch.ends]  # fmt: skip
                    self.pulls += [(a_, b_, pa, pb, 0.35 * math.sqrt(a))
                                   for a_, pa in ends[0].items() for b_, pb in ends[1].items()
                                   if a_ != b_]  # fmt: skip
        # A part that a current comes to is by the next one for a reason.
        for w in self.said.wishes:
            if w.kind == "near" and isinstance(w.said, Place) and isinstance(w.said.near, Pin):
                net = w.said.near.net
                w.weight = 1 + math.sqrt(amps.get(net.name, 0.0)) if net is not None else 1.0
        on: dict[str, dict[str, None]] = {}
        for ref, nets in k.nets.items():
            for net in nets.values():
                on.setdefault(net, {}).setdefault(ref)
        self.nets = [Net(n, (0.02 if n in poured else WIRE * (1 + math.sqrt(amps.get(n, 0.0)))),
                         tuple(refs)) for n, refs in on.items() if len(refs) > 1]  # fmt: skip
        self.nets_of: dict[str, list[Net]] = {ref: [] for ref in k.shapes}
        for net in self.nets:
            for ref in net.on:
                self.nets_of[ref].append(net)
        self.joined = {n.name for n in self.nets}
        self.pulls_of: dict[str, list[tuple]] = {ref: [] for ref in k.shapes}
        for p in self.pulls:
            self.pulls_of[p[0]].append(p)
            self.pulls_of[p[1]].append(p)
        self.held: Spots = {r: (f.x.nm, f.y.nm, f.rot) for r, f in k.held.items()}  # type: ignore[misc]
        self.near_ones = {frozenset(p[:2]) for p in self.said_pulls}
        size = {r: self._area(r) for r in self.refs}
        self.size = size
        board = k.board
        self.full = sum(size.values()) / ((board[2] - board[0]) * (board[3] - board[1]) / MM**2)
        self.ease = min(max(0.55 / max(self.full, 0.01), 0.6), 1.5)
        self.keeps: dict[str, list[tuple[Box, bool]]] = {}
        for s, area in k.keeps:
            self.keeps.setdefault(s.area.part.ref, []).append((area, s.both_sides))  # type: ignore[union-attr]
        self._needed(statements)
        self._pair: dict[tuple, np.ndarray] = {}
        self._solid: dict[tuple, bool] = {}
        self._alone: dict[tuple, bool] = {}
        self._fixed: dict[tuple[str, int], np.ndarray] = {}
        self.weights: dict[frozenset[str], float] = {}

    def _needed(self, statements: Sequence[Statement]) -> None:
        """What is said in the kinds of ``kinds.py`` that is never given up."""
        k = self.k
        self.kinds = [s for s in statements if isinstance(s, Kind)]
        self.far: dict[frozenset[str], int] = {}  # how far apart two outlines are kept
        self.over: dict[str, AtEdge] = {}  # what may be past the edge it opens over
        self.heads: list[tuple[int, int]] = []  # the middles of the holes for screws
        self.head = 0  # and how far parts and copper are kept from those
        for s in self.kinds:
            if isinstance(s, Clear):
                for a in s.parts:
                    for b in s.others:
                        if a != b:
                            pair = frozenset((a.ref, b.ref))
                            self.far[pair] = max(self.far.get(pair, 0), s.by.nm)
            elif isinstance(s, Room):
                self._keep(s.part.ref, before(k.shapes[s.part.ref].box, s.side, s.deep.nm),
                           s.both_sides)  # fmt: skip
            elif isinstance(s, AtEdge) and s.opens is not None:
                ref = s.part.ref
                if marked(s):
                    self._keep(ref, before(k.shapes[ref].box, s.opens, FRONT.nm), False)
                if s.past is not None and ref not in k.held:
                    self.over[ref] = s
            elif isinstance(s, Cool):
                for number, c in k.shapes[s.pin.part.ref].copper:
                    if number == s.pin.number:
                        self._keep(s.pin.part.ref, c, True)
            elif isinstance(s, Screws):
                self.head = max(self.head, s.clear.nm)
        if self.head:
            self.heads = [(f.x.nm, f.y.nm) for f in kinds.holed(self.k.things)]

    def _keep(self, ref: str, area: Box, both: bool) -> None:
        self.keeps.setdefault(ref, []).append((area, both))

    def about(self, refs: Sequence[str]) -> list[Statement]:
        """What is never given up and is about *refs*, and is no wish."""
        some, found = set(refs), []
        for s in self.kinds:
            here = len(some & {p.ref for p in s.mentions()})
            if (isinstance(s, Screws) and self.heads) or (isinstance(s, Room) and here) or (
                    isinstance(s, Clear) and here > 1):  # fmt: skip
                found.append(s)
        return found

    def turned(self, ref: str, rot: int) -> None:
        """Have pkidl's checks let a part that opens over an edge past the one it is turned to."""
        if (s := self.over.get(ref)) is not None and s.opens is not None:
            self.k.past[ref] = {faced(s.opens, rot, self.said.back[ref]): s}  # type: ignore[dict-item]

    @property
    def said_pulls(self) -> list[tuple]:
        return [p for w in self.said.wishes if w.kind == "near" for p in w.pull]

    def _area(self, ref: str) -> float:
        b = self.k.shapes[ref].box
        return (b[2] - b[0]) * (b[3] - b[1]) / MM**2

    def body(self, ref: str, rot: int) -> Body:
        if ref in self.k.held:
            key = (ref, rot)
            if key not in self.said.bodies:
                shape = _turned(self.k.shapes[ref], rot, self.said.back[ref])
                self.said.bodies[key] = Body(shape, self.k.nets[ref])
            return self.said.bodies[key]
        return self.said.body(ref, rot)

    def at(self, spots: Spots, ref: str) -> At:
        x, y, rot = spots[ref] if ref in spots else self.held[ref]
        return At(self.body(ref, rot), rot, x, y)

    def shares(self, a: str, b: str) -> bool:
        k = self.k
        return (k.shapes[a].through or k.shapes[b].through
                or self.said.back[a] == self.said.back[b])  # fmt: skip

    @cached_property
    def roomy(self) -> np.ndarray:
        """Whether each point of a grid over the board is on it, by a hair: for sifting."""
        assert self.k.edge is not None
        rough = self.k.edge.buffer(PIXEL)
        prepare(rough)
        x0, y0, x1, y1 = self.k.board
        X, Y = np.meshgrid(
            np.arange(x0, x1 + 2 * PIXEL, PIXEL), np.arange(y0, y1 + 2 * PIXEL, PIXEL)
        )
        return intersects_xy(rough, X, Y)

    # Two parts

    def _areas(self, ref: str, rot: int) -> list[tuple[Box, bool]]:
        out = []
        for (x0, y0, x1, y1), both in self.keeps.get(ref, ()):
            ax, ay = _swung(x0, y0, rot, self.said.back[ref])
            bx, by = _swung(x1, y1, rot, self.said.back[ref])
            out.append(((min(ax, bx), min(ay, by), max(ax, bx), max(ay, by)), both))
        return out

    def _kept(self, owner: str, other: str, both: bool) -> bool:
        return (both or self.k.shapes[other].through
                or self.said.back[owner] == self.said.back[other])  # fmt: skip

    def solid(self, a: str, sa: Spot, b: str, sb: Spot) -> bool:
        """Whether two parts are in each other's way, by pkidl's measure of it."""
        key = (a, sa[2], b, sb[2], sb[0] - sa[0], sb[1] - sa[1])
        if key not in self._solid:
            self._solid[key] = self._clash(a, sa, b, sb)
        return self._solid[key]

    def _clash(self, a: str, sa: Spot, b: str, sb: Spot) -> bool:
        k = self.k
        one, two = self.body(a, sa[2]), self.body(b, sb[2])
        boxa, boxb = _moved(one.box, *sa[:2]), _moved(two.box, *sb[:2])
        held = a in k.held or b in k.held
        for o, so, p, box in ((a, sa, b, boxb), (b, sb, a, boxa)):
            for area, both in self._areas(o, so[2]):
                if self._kept(o, p, both) and _overlap(_moved(area, *so[:2]), box):
                    return True
        if self.far and _off(boxa, boxb) < self.far.get(frozenset((a, b)), 0):
            return True
        if not self.shares(a, b):
            return False
        if not held:
            if _overlap(boxa, boxb):
                return True
            if k.bodies_apart and _off(boxa, boxb) < k.bodies_apart and not k._pitched(a, b):
                return True
        reach = max(k.gap, k.pads_apart)
        if not reach or _off(boxa, boxb) >= reach:
            return False
        for net, c in zip(one.nets, one.copper, strict=True):
            c = _moved(c, *sa[:2])
            for other, d in zip(two.nets, two.copper, strict=True):
                gap = k._kept_apart(net, other)[0]
                if gap and _off(c, _moved(d, *sb[:2])) < gap:
                    return True
        return False

    @cached_property
    def pitch(self) -> float:
        """A track and its clearance, in millimetres."""
        rules = self.k.rules
        return (rules[0].track.mm + rules[0].clearance.mm) if rules else 0.4

    def needs(self, ref: str, rot: int) -> tuple[float, float, float, float]:
        """How much room, in millimetres, the tracks that leave a part on each side want."""
        key = (ref, rot)
        if key not in self._needs:
            body = self.body(ref, rot)
            b, sides = body.box, [set(), set(), set(), set()]
            for net, c in zip(body.nets, body.copper, strict=True):
                if net in self.joined:
                    far = (c[0] - b[0], c[1] - b[1], b[2] - c[2], b[3] - c[3])
                    sides[far.index(min(far))].add((net, net in self.poured))
            out = []
            for on in sides:
                n = sum(not poured for _, poured in on)
                need = self.pitch * (0.6 * bool(on) + min(n, 12) / 5)
                out.append((need + (VIA if n > 2 and not body.through else 0)) * self.ease)
            self._needs[key] = (out[0], out[1], out[2], out[3])
        return self._needs[key]

    @cached_property
    def _needs(self) -> dict[tuple[str, int], tuple[float, float, float, float]]:
        return {}

    def pair(self, a: str, ra: int, b: str, rb: int) -> np.ndarray:
        """Where *a*'s origin may not be, or had better not, about *b*'s: rows of a box that is
        open on every side, and what being in it costs, ``HARD`` for two parts in one place."""
        key = (a, ra, b, rb)
        if key in self._pair:
            return self._pair[key]
        k, one, two = self.k, self.body(a, ra), self.body(b, rb)
        A, B = one.box, two.box
        rows: list[tuple[float, float, float, float, float]] = []

        def put(p: Box, q: Box, gap: float, cost: float) -> None:
            rows.append((q[0] - p[2] - gap, q[1] - p[3] - gap, q[2] - p[0] + gap,
                         q[3] - p[1] + gap, cost))  # fmt: skip

        for area, both in self._areas(b, rb):
            if self._kept(b, a, both):
                put(A, area, 0, HARD)
        for area, both in self._areas(a, ra):
            if self._kept(a, b, both):
                put(area, B, 0, HARD)
        for x, y in rounded(self.far.get(frozenset((a, b)), 0)):
            rows.append((B[0] - A[2] - x, B[1] - A[3] - y, B[2] - A[0] + x,
                         B[3] - A[1] + y, HARD))  # fmt: skip
        held = a in k.held or b in k.held
        if self.shares(a, b):
            gap = 0 if k._pitched(a, b) else k.bodies_apart
            if not held:
                put(A, B, gap, HARD)
            if max(k.gap, k.pads_apart):
                inner = rows[-1] if not held else (0.0, 0.0, 0.0, 0.0, 0.0)
                many = len(one.copper) * len(two.copper) > 400
                pads = [(None, one.hold)] if many else zip(one.nets, one.copper, strict=True)
                theirs = [(None, two.hold)] if many else [*zip(two.nets, two.copper, strict=True)]
                seen = set()
                for net, c in pads:
                    for other, d in theirs:
                        g = k._kept_apart(net, other)[0]
                        r = (d[0] - c[2] - g, d[1] - c[3] - g, d[2] - c[0] + g, d[3] - c[1] + g)
                        if (
                            g
                            and r not in seen
                            and not (
                                r[0] >= inner[0]
                                and r[1] >= inner[1]
                                and r[2] <= inner[2]
                                and r[3] <= inner[3]
                            )
                        ):
                            seen.add(r)
                            rows.append((*r, HARD))
            if not held:
                na, nb = self.needs(a, ra), self.needs(b, rb)
                part = 0.25 if frozenset((a, b)) in self.near_ones else 1.0
                want = [
                    max(p, q) + 0.4 * min(p, q)
                    for p, q in ((na[2], nb[0]), (na[3], nb[1]), (na[0], nb[2]), (na[1], nb[3]))
                ]
                for share in (0.34, 0.67, 1.0):
                    g = [w * part * share * MM for w in want]
                    rows.append((B[0] - A[2] - g[0], B[1] - A[3] - g[1], B[2] - A[0] + g[2],
                                 B[3] - A[1] + g[3], ROOM * part * sum(want) / 12))  # fmt: skip
        self._pair[key] = out = np.array(rows, dtype=np.float64).reshape(-1, 5)
        return out

    # One part by itself

    def alone(self, ref: str, spot: Spot) -> bool:
        """Whether a part is on the board there and clear of what is fixed on it, by pkidl's
        own checks."""
        key = (ref, *spot)
        if key not in self._alone:
            k, x, y = self.k, spot[0], spot[1]
            body, back = self.body(ref, spot[2]), self.said.back[ref]
            box = _moved(body.box, x, y)
            self.turned(ref, spot[2])
            self._alone[key] = (
                k._fits(ref, box) and k._over(box, back, body.through, ref) is None
                and not k._close(box, back, body.through, ref)
                and k._shy(body.shape, x, y, ref) is None
                and self._off_holes(ref, body, x, y)
                and all(_off(box, (hx, hy, hx, hy)) >= self.head for hx, hy in self.heads)
            )  # fmt: skip
        return self._alone[key]

    def _off_holes(self, ref: str, body: Body, x: int, y: int) -> bool:
        """Whether its pads are as far from what is fixed on the board as KiCad keeps copper from
        a hole: pkidl's own check holds the outline to it, and a pad may reach to that."""
        on = {s.on for s in self.k.asks.get(ref, [])}
        return all(_off(_moved(c, x, y), taken) >= HOLE
                   for f, taken, _ in self.k.fixed if f not in on for c in body.copper)  # fmt: skip

    def fixed(self, ref: str, rot: int) -> np.ndarray:
        """The boxes that *ref*'s origin may not be in for what is fixed on the board."""
        key = (ref, rot)
        if key not in self._fixed:
            k, body, rows = self.k, self.body(ref, rot), []
            on = {s.on for s in k.asks.get(ref, [])}
            for f, taken, holed in k.fixed:
                shares = body.through or holed or f.back == self.said.back[ref]
                room = k._room(ref, f, shares)
                if f in on or room is None:
                    continue
                b, p = body.box, taken
                # By a corner the distance is round, and a box is too much: less than all of it.
                rows.append((p[0] - b[2] - room, p[1] - b[3] - room, p[2] - b[0] + room,
                             p[3] - b[1] + room))  # fmt: skip
                if body.copper:  # KiCad keeps copper from a hole, and pkidl's check does not say so
                    b, room = body.hold, HOLE
                    rows.append((p[0] - b[2] - room, p[1] - b[3] - room, p[2] - b[0] + room,
                                 p[3] - b[1] + room))  # fmt: skip
            for hx, hy in self.heads:
                b = body.box
                rows += [(hx - b[2] - x, hy - b[3] - y, hx - b[0] + x, hy - b[1] + y)
                         for x, y in rounded(self.head)]  # fmt: skip
            self._fixed[key] = np.array(rows, dtype=np.float64).reshape(-1, 4)
        return self._fixed[key]

    def reach(self, ref: str, rot: int) -> tuple[float, float, float, float]:
        """Between what its origin may be for the part to be on the box round the board."""
        k, body = self.k, self.body(ref, rot)
        self.turned(ref, rot)
        past = {("left", "top", "right", "bottom").index(e.value) for e in k.past.get(ref, ())}
        b, h, m, on = body.box, body.hold, k.margin, k.board
        span = [-1e15, -1e15, 1e15, 1e15]
        for i, tighter in enumerate((max, max, min, min)):
            if i not in past:
                span[i] = tighter(span[i], on[i] - b[i])
            if body.copper:
                span[i] = tighter(span[i], on[i] + (m if i < 2 else -m) - h[i])
        return span[0], span[1], span[2], span[3]

    # The whole

    def points(self, w: Wish, short: Any) -> Any:
        """What a wish that falls so far *short* costs, for a number or for a grid of them."""
        at_all, each = (MUST, FAR_MUST) if w.must else (
            w.weight * GIVEN * LIGHT.get(w.kind, 1.0), w.weight * FAR)  # fmt: skip
        return np.where(np.asarray(short) > HOLDS, at_all + each * short, 0.0)

    def clashes(self, spots: Spots) -> list[tuple[str, str]]:
        """Each two parts that are in each other's way."""
        some = [*spots, *self.held]
        out = []
        for i, a in enumerate(some):
            if a in self.held:
                break
            for b in some[i + 1 :]:
                sb = spots[b] if b in spots else self.held[b]
                if self.solid(a, spots[a], b, sb):
                    out.append((a, b))
        return out

    def broken(self, spots: Spots) -> list[tuple[Wish, float]]:
        """Each wish that does not hold, and how far short it is."""
        out = []
        for w in self.said.wishes:
            if all(r in spots or r in self.held for r in w.refs):
                short = float(w.short(lambda r: self.at(spots, r)))
                if short > HOLDS:
                    out.append((w, short))
        return out

    def quality(self, spots: Spots) -> float:
        """What is left once everything holds: length, crossings and room."""
        ats = {r: self.at(spots, r) for r in (*spots, *self.held)}
        total = 0.0
        ends, of = [], []
        for n, net in enumerate(self.nets):
            on = [ats[r] for r in net.on if r in ats]
            if len(on) < 2:
                continue
            s = [(a.x + (b := a.body.spans[net.name])[0], a.y + b[1], a.x + b[2], a.y + b[3])
                 for a in on]  # fmt: skip
            total += net.weight * (max(b[2] for b in s) - min(b[0] for b in s)
                                   + max(b[3] for b in s) - min(b[1] for b in s)) / MM  # fmt: skip
            if net.name not in self.poured:
                for p, q in tree([(a.x + x, a.y + y) for a in on
                                  for (_, x, y), m in zip(a.body.pads, a.body.nets, strict=True)
                                  if m == net.name]):  # fmt: skip
                    ends.append((*p, *q))
                    of.append(n)
        total += CROSS * crossings(np.array(ends, dtype=float).reshape(-1, 4), np.array(of))
        for a, b, pa, pb, w in self.pulls:
            if a in ats and b in ats:
                total += w * math.sqrt(float(closest(ats[a], ats[b], pa, pb))) / MM
        some = list(spots)
        for i, a in enumerate(some):
            xa, ya, ra = spots[a]
            for b in some[i + 1 :]:
                xb, yb, rb = spots[b]
                for x0, y0, x1, y1, c in self.pair(a, ra, b, rb)[-3:].tolist():
                    if c > HARD and x0 < xa - xb < x1 and y0 < ya - yb < y1:
                        total += c
        return total

    def cost(self, spots: Spots) -> tuple[int, float]:
        """How many things must not be as they are, and the points of all of it."""
        clashes, broken = self.clashes(spots), self.broken(spots)
        bad = len(clashes) + (len(self.refs) - len(spots))
        total = CLASH * len(clashes) + 2 * MUST * (len(self.refs) - len(spots))
        for w, short in broken:
            bad += w.must
            total += float(self.points(w, short))
        return bad, total + self.quality(spots)

    # The best place

    def best(self, ways: Iterable[Way], spots: Spots) -> tuple[float, Spots] | None:
        """The cheapest place for a group in one of its *ways*, with the parts of *spots* where
        they are, and what it costs: None where the group has no place on the board at all."""
        best: tuple[float, Spots] | None = None
        for way in ways:
            self.steps += 1
            found = self._look(way, spots, best[0] if best else math.inf)
            if found is not None and (best is None or found[0] < best[0] - 1e-6):
                best = found
        return best

    def _look(self, way: Way, spots: Spots, under: float
              ) -> tuple[float, Spots] | None:  # fmt: skip
        group = {p[0] for p in way.parts}
        others = [r for r in spots if r not in group]
        rel = {ref: (x, y, rot) for ref, x, y, rot in way.parts}
        lo, hi = [-1e15, -1e15], [1e15, 1e15]
        for ref, (x, y, rot) in rel.items():
            r = self.reach(ref, rot)
            lo = [max(lo[0], r[0] - x), max(lo[1], r[1] - y)]
            hi = [min(hi[0], r[2] - x), min(hi[1], r[3] - y)]
        if lo[0] > hi[0] or lo[1] > hi[1]:
            return None

        still: dict[str, At] = {}

        def there(ref: str) -> At:
            if ref not in still:
                still[ref] = self.at(spots, ref)
            return still[ref]

        # What is in the way, about the group's origin.
        blocks, stops = [], []
        for ref, (x, y, rot) in rel.items():
            shift = np.array([x, y, x, y], dtype=np.float64)
            stops.append(self.fixed(ref, rot) - shift)
            for o in (*others, *self.held):
                ox, oy, orot = spots[o] if o in spots else self.held[o]
                rows = self.pair(ref, rot, o, orot)
                if len(rows):
                    rows = rows + np.array([ox - x, oy - y, ox - x, oy - y, 0.0])
                    if self.weights:
                        w = self.weights.get(frozenset((ref, o)), 1.0)
                        if w != 1.0:
                            rows[rows[:, 4] <= HARD, 4] *= w
                    blocks.append(rows)
        block = np.concatenate(blocks) if blocks else np.zeros((0, 5))
        stop = np.concatenate(stops) if stops else np.zeros((0, 4))

        wishes = list(dict.fromkeys(w for r in rel for w in self.said.of[r]
                                    if all(q in rel or q in spots or q in self.held
                                           for q in w.refs)))  # fmt: skip
        axes = self._axes(rel, spots, wishes, block, stop, lo, hi, there)
        xs, ys = axes
        X, Y = xs[None, :], ys[:, None]
        ats = {r: At(self.body(r, rot), rot, X + x, Y + y) for r, (x, y, rot) in rel.items()}

        def get(ref: str) -> At:
            return ats[ref] if ref in ats else there(ref)

        shape = (len(ys), len(xs))
        cost = np.zeros(shape)
        for w in wishes:
            cost += self.points(w, w.short(get))
        for p in dict.fromkeys(p for r in rel for p in self.pulls_of[r]):
            a, b, pa, pb, weight = p
            if all(q in rel or q in spots or q in self.held for q in (a, b)):
                cost += weight * np.sqrt(closest(get(a), get(b), pa, pb)) / MM
        cost += self._wires(rel, spots, xs, ys)
        if len(block):
            block = block.copy()
            block[block[:, 4] <= HARD, 4] *= CLASH / HARD
            cost += painted(block, xs, ys)
        if len(stop):
            cost[painted(np.column_stack([stop, np.ones(len(stop))]), xs, ys) > 0.5] = np.inf
        self._cut(rel, xs, ys, cost)
        for _ in range(TRIES):
            i = int(np.argmin(cost))
            j, i = divmod(i, len(xs))
            c = float(cost[j, i])
            if not c < under:
                return None
            x, y = int(xs[i]), int(ys[j])
            put = {r: (x + dx, y + dy, rot) for r, (dx, dy, rot) in rel.items()}
            if all(self.alone(r, s) for r, s in put.items()):
                return c, put
            cost[j, i] = np.inf
        return None

    def _axes(self, rel: Spots, spots: Spots, wishes: list[Wish], block: np.ndarray,
              stop: np.ndarray, lo: list[float], hi: list[float], there: Callable[[str], At],
              ) -> tuple[np.ndarray, np.ndarray]:  # fmt: skip
        """The places to look at, across and down: an even grid over the board, a finer one near
        what the wishes aim at, the aims, and where the group just clears what is by it."""
        aims: tuple[list[float], list[float]] = ([], [])

        def get(ref: str) -> At:
            if ref in rel:
                x, y, rot = rel[ref]
                return At(self.body(ref, rot), rot, x, y)
            return there(ref)

        for w in wishes:
            for r in w.refs:
                if r in rel and (len(w.refs) == 1 or any(q not in rel for q in w.refs)):
                    x, y, rot = rel[r]
                    at = At(self.body(r, rot), rot, 0, 0)
                    for i, off in enumerate((x, y)):
                        aims[i].extend(float(v) - off for v in w.aim(r, at, get)[i])
        out = []
        hard = block[block[:, 4] <= HARD]
        for i in (0, 1):
            a, b = lo[i], hi[i]
            exact = np.array([v for v in aims[i] if a <= v <= b])
            even = np.linspace(a, b, COARSE)
            edge = np.concatenate([hard[:, i], hard[:, i + 2], stop[:, i], stop[:, i + 2]])
            edge = edge[(edge >= a) & (edge <= b)]
            fine = even[:0]
            if len(exact):
                mid = float(np.median(exact))
                fine = mid + np.arange(-14, 15) * FINE
                fine = fine[(fine >= a) & (fine <= b)]
                edge = edge[np.argsort(np.abs(edge - mid), kind="stable")]
            room = max(MOST - len(even) - len(fine) - min(len(exact), 60), 40)
            edge = np.unique(edge)[:: max(1, math.ceil(len(np.unique(edge)) / room))] if (
                len(edge) > 4 * room) else np.unique(edge[:room])  # fmt: skip
            old = [spots[r][i] - rel[r][i] for r in rel if r in spots][:1]
            old += [0.0] if a <= 0 <= b else []  # where a whole row is drawn
            some = np.concatenate([exact, even, fine, edge, np.array(old, dtype=float), [a, b]])
            out.append(np.unique(np.round(some)))
        return out[0], out[1]

    def _wires(self, rel: Spots, spots: Spots, xs: np.ndarray, ys: np.ndarray) -> np.ndarray:
        """How long the nets of a group are, by the box round each, over the grid."""
        across, down = np.zeros(len(xs)), np.zeros(len(ys))
        for net in dict.fromkeys(n for r in rel for n in self.nets_of[r]):
            mine, rest = [], []
            for r in net.on:
                if r in rel:
                    b, (x, y, _) = self.body(r, rel[r][2]).spans[net.name], rel[r]
                    mine.append((b[0] + x, b[1] + y, b[2] + x, b[3] + y))
                elif r in spots or r in self.held:
                    a = self.at(spots, r)
                    b = a.body.spans[net.name]
                    rest.append((b[0] + a.x, b[1] + a.y, b[2] + a.x, b[3] + a.y))
            if not rest:
                continue
            for i, (axis, line) in enumerate(((xs, across), (ys, down))):
                a, b = min(m[i] for m in mine), max(m[i + 2] for m in mine)
                c, d = min(m[i] for m in rest), max(m[i + 2] for m in rest)
                line += net.weight / MM * (np.maximum(axis + b, d) - np.minimum(axis + a, c))
        return across[None, :] + down[:, None]

    def _cut(self, rel: Spots, xs: np.ndarray, ys: np.ndarray, cost: np.ndarray) -> None:
        """Rule out what is over a corner cut from the board or a notch in its side."""
        k = self.k
        if k.edge is None:
            return
        for ref, (x, y, rot) in rel.items():
            body, m = self.body(ref, rot), k.margin
            self.turned(ref, rot)
            past = {("left", "top", "right", "bottom").index(e.value) for e in k.past.get(ref, ())}
            boxes = [body.box] if not past else []
            if body.copper:
                h = body.hold
                boxes.append((h[0] - m, h[1] - m, h[2] + m, h[3] + m))
            for b in boxes:
                near = np.zeros(cost.shape, dtype=bool)
                for c in k.cuts:
                    i0 = np.searchsorted(xs, c[0] - b[2] - x, "right")
                    i1 = np.searchsorted(xs, c[2] - b[0] - x, "left")
                    j0 = np.searchsorted(ys, c[1] - b[3] - y, "right")
                    j1 = np.searchsorted(ys, c[3] - b[1] - y, "left")
                    near[j0:j1, i0:i1] = True
                near &= np.isfinite(cost)
                j, i = np.nonzero(near)
                if len(j):
                    x0, y0 = k.board[:2]
                    on = np.ones(len(j), dtype=bool)
                    for cx in (b[0], b[2]):
                        for cy in (b[1], b[3]):
                            u = np.rint((xs[i] + x + cx - x0) / PIXEL).astype(int)
                            v = np.rint((ys[j] + y + cy - y0) / PIXEL).astype(int)
                            on &= self.roomy[np.clip(v, 0, self.roomy.shape[0] - 1),
                                             np.clip(u, 0, self.roomy.shape[1] - 1)]  # fmt: skip
                    cost[j[~on], i[~on]] = np.inf


def before(box: Box, side: Edge, deep: int) -> Box:
    """What is before a side of a box, as wide as it is."""
    x0, y0, x1, y1 = box
    return {
        Edge.LEFT: (x0 - deep, y0, x0, y1),
        Edge.RIGHT: (x1, y0, x1 + deep, y1),
        Edge.TOP: (x0, y0 - deep, x1, y0),
        Edge.BOTTOM: (x0, y1, x1, y1 + deep),
    }[side]


def rounded(by: int) -> list[tuple[int, int]]:
    """How far to grow a box each way, for boxes that are no nearer to it than *by* anywhere: by a
    corner the distance is round."""
    return [(by, 0), (0, by), (math.isqrt(by * by // 2),) * 2] if by else []


def painted(boxes: np.ndarray, xs: np.ndarray, ys: np.ndarray) -> np.ndarray:
    """The sum at each place of the grid of what every box costs that it is in."""
    i0, i1 = np.searchsorted(xs, boxes[:, 0], "right"), np.searchsorted(xs, boxes[:, 2], "left")
    j0, j1 = np.searchsorted(ys, boxes[:, 1], "right"), np.searchsorted(ys, boxes[:, 3], "left")
    some = (i0 < i1) & (j0 < j1)
    i0, i1, j0, j1, c = i0[some], i1[some], j0[some], j1[some], boxes[some, 4]
    wide = len(xs) + 1
    at = np.concatenate([j0 * wide + i0, j1 * wide + i1, j0 * wide + i1, j1 * wide + i0])
    step = np.bincount(at, np.concatenate([c, c, -c, -c]), (len(ys) + 1) * wide)
    return step.reshape(-1, wide).cumsum(0).cumsum(1)[:-1, :-1]


def tree(points: list[tuple[float, float]]) -> list[tuple[tuple, tuple]]:
    """The shortest lines that join all of *points*."""
    if len(points) < 3:
        return [(points[0], points[1])] if len(points) == 2 else []
    left = dict.fromkeys(points[1:])
    near = {p: (abs(p[0] - points[0][0]) + abs(p[1] - points[0][1]), points[0]) for p in left}
    out = []
    while near:
        p = min(near, key=lambda q: near[q][0])
        out.append((near.pop(p)[1], p))
        for q, (d, _) in near.items():
            if (e := abs(p[0] - q[0]) + abs(p[1] - q[1])) < d:
                near[q] = (e, p)
    return out


def crossings(lines: np.ndarray, of: np.ndarray) -> int:
    """How many of *lines* cross one of another net, *of* being the net of each."""
    if len(lines) < 2:
        return 0
    p, q = lines[:, None, :2], lines[:, None, 2:]
    r, s = lines[None, :, :2], lines[None, :, 2:]

    def side(a: np.ndarray, b: np.ndarray, c: np.ndarray) -> np.ndarray:
        return np.sign((b[..., 0] - a[..., 0]) * (c[..., 1] - a[..., 1])
                       - (b[..., 1] - a[..., 1]) * (c[..., 0] - a[..., 0]))  # fmt: skip

    hit = (side(p, q, r) * side(p, q, s) < 0) & (side(r, s, p) * side(r, s, q) < 0)
    return int((hit & (of[:, None] != of[None, :])).sum()) // 2


def prepared(board: Board, statements: Sequence[Statement]) -> _Solver:
    """pkidl's solver of a board, for its shapes, rules and checks and not for its search."""
    assert board.extent is not None
    k = _Solver(board.circuit, board.library, board.extent, list(statements), board.edge(),
                tuple(board.fixed), board.held)  # fmt: skip
    for s in statements:  # a part that only such a statement speaks of has a place too
        for part in s.mentions() if isinstance(s, Kind) else ():
            if part.ref not in k.held:
                k.asks.setdefault(part.ref, [])
                k.said.setdefault(part.ref, [s])
    return k
