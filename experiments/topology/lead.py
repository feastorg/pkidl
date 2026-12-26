"""A written strand, laid: the shortest way that passes what is said of it, in order, and what it
is that stands in the way if there is none.

To pass a thing is to go over a line from it to another that it sees, which is a gap; the hand it
is on, or the side of it that this is on, is as was said. A thing that is said to be on one hand is
never passed on the other.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Container, Iterable
from dataclasses import dataclass, replace
from itertools import pairwise
from typing import Any

from change import AWAY, Pass
from copper import NM, XY
from plan import pulled
from plane import Side, turn
from readable import OTHER
from shapely.geometry import LineString
from sketch import Face, Found, Line, Sheet, needed

TRIES = 8  # how often another way is looked for, where a gap has too little room
CROSS = 50 * NM  # what it costs, as length, to go over another strand, to find which that is
Event = tuple[str, str, str, XY]  # a thing, what is across from it, the hand it is on, and where


def _toward(p: XY, q: XY) -> str:
    """Which side of *p* the point *q* is on."""
    dx, dy = q[0] - p[0], q[1] - p[1]
    if abs(dy) >= abs(dx):
        return "above" if dy < 0 else "below"
    return "left of" if dx < 0 else "right of"


class Passing:
    """What a new strand is to pass. If *far*, a thing is also passed where others that are nearer
    are between, as long as it is seen. If not in *order*, any order will do."""

    def __init__(self, sheet: Sheet, some: list[Pass], far: bool = False, order: bool = True
                 ) -> None:  # fmt: skip
        self.sheet, self.some, self.order = sheet, some, order
        self.begin: Any = 0 if order else frozenset()
        self.most = self.begin  # the furthest that any way has come
        self.lines: list[tuple[str, str]] = []
        if far:
            named = {n for p in some for n in (*p.names, *p.others)}
            self.lines = [(a, b) for g in sheet.gaps(near=named) if g.b.kind != "edge"
                          for a, b in ((g.a.name, g.b.name), (g.b.name, g.a.name))
                          if a in named]  # fmt: skip
        said = {(n, p.how) for p in some for n in p.names}
        self.never = {(n, off) for n, how in said for off in [(OTHER | AWAY).get(how)]
                      if off and (n, off) not in said}  # fmt: skip

    def _is(self, p: Pass, e: Event) -> bool:
        name, across, hand, at = e
        if p.how == "between":
            return (name in p.names and across in p.others) or (
                name in p.others and across in p.names)  # fmt: skip
        return name in p.names and p.how in (hand, _toward(self.sheet.spots[name].at, at))

    def _on(self, so_far: Any, events: Iterable[Event]) -> Any:
        for e in events:
            if self.order:
                while so_far < len(self.some) and self._is(self.some[so_far], e):
                    so_far += 1
            else:
                so_far |= {k for k, p in enumerate(self.some) if self._is(p, e)}
        if self._many(so_far) > self._many(self.most):
            self.most = so_far
        return so_far

    @staticmethod
    def _many(so_far: Any) -> int:
        return so_far if isinstance(so_far, int) else len(so_far)

    def _seen(self, a: XY, b: XY) -> list[Event]:
        """The lines to what is further off that the way goes over from *a* to *b*, in order."""
        out = []
        for name, across in self.lines:
            p, q = self.sheet.spots[name].at, self.sheet.spots[across].at
            one, two = turn(p, q, a), turn(p, q, b)
            if (one > 0) != (two > 0) and (turn(a, b, p) > 0) != (turn(a, b, q) > 0):
                k = one / (one - two)
                at = round(a[0] + k * (b[0] - a[0])), round(a[1] + k * (b[1] - a[1]))
                out.append((k, (name, across, "right" if turn(a, b, p) > 0 else "left", at)))
        return [e for _, e in sorted(out)]

    def over(self, past: Any, at: XY, to: XY, c: Side, t: Face) -> Any:
        names, plane = self.sheet.names, self.sheet.plane
        # Out of a triangle whose corners go clockwise the first of a side is on the left.
        a, b = c if plane.third.get(c) in t else c[::-1]
        two = [(names[a], names[b], "left", to), (names[b], names[a], "right", to)]
        for name, _, hand, x in two:
            if {(name, hand), (name, _toward(self.sheet.spots[name].at, x))} & self.never:
                return None
        return self._on(past, [*self._seen(at, to), *two])

    def done(self, past: Any, at: XY, to: XY, t: Face) -> bool:
        beside = []
        for n in (self.sheet.names[i] for i in t):
            by = turn(at, to, p) if (p := self.sheet.spots[n].at) not in (at, to) else 0
            if by:
                middle = (at[0] + to[0]) // 2, (at[1] + to[1]) // 2
                beside.append((n, "", "right" if by > 0 else "left", middle))
        return self._many(self._on(past, [*self._seen(at, to), *beside])) == len(self.some)

    def holds(self, way: list[XY]) -> bool:
        """Whether what is further off is passed too by a way that is pulled straight."""
        named = {n for p in self.some for n in (*p.names, *p.others)}
        old, self.lines = self.lines, [
            (n, m) for n in named for m in self.sheet.names if n != m and (
                (n, m) in {*self.lines} or (n, m) in self._sides())]  # fmt: skip
        try:
            so_far = self.begin
            for a, b in pairwise(way):
                so_far = self._on(so_far, self._seen(a, b))
            return self._many(so_far) == len(self.some)
        finally:
            self.lines = old

    def _sides(self) -> set[tuple[str, str]]:
        names = self.sheet.names
        return {(names[a], names[b]) for a, b in self.sheet.plane.third}


@dataclass
class Goal:
    """Where a strand may end: at *corners*, or on one of the *strands*, by number."""

    corners: Container[str]
    strands: Container[int] = ()


def lead(sheet: Sheet, new: Line, start: set[str], goal: Goal, by: list[Pass], sure: bool = True,
         price: Callable[[int], float] = lambda n: math.inf) -> Found | None:  # fmt: skip
    """The shortest way with room that goes over nothing and passes what is said. If not *sure*
    only the sides that it goes over are asked for room, which is much faster. At a *price* it may
    go over others."""
    for far in (False, True) if by else (False,):
        follow = Passing(sheet, by, far) if by else None
        banned: set[frozenset] = set()
        for _ in range(TRIES):
            found = sheet.way(new, start, goal.corners, goal.strands, price, banned,
                              follow=follow)  # fmt: skip
            if found is None:
                break
            if not sure and not far:
                return found
            laid = sheet.with_(new, found, "an end")
            if follow and far:
                way = [(round(x), round(y)) for n in laid.laid for x, y in pulled(laid, n)]
                if not follow.holds(way):
                    break
            if not sure:
                return found
            # Its sides have room, and a gap that is none of them may still have too little.
            full = [LineString(g.ends) for g in laid.gaps(near=(), of=laid.laid) if g.full]
            if not full:
                return found
            more = {c for n in laid.laid for c in _over(laid, n, full)} - banned
            if not more:
                break
            banned |= more
    return None


def _over(sheet: Sheet, n: int, full: list[LineString]) -> set[frozenset]:
    """The sides, two by two, between which the strand *n* goes over a gap of those in *full*."""
    way, marks = sheet.lines[n].way, [c for c, _ in sheet.marks[n]]
    return {frozenset((a, b)) for k, (a, b) in enumerate(pairwise(marks), 1)
            if any(LineString(way[k : k + 2]).intersects(g) for g in full)}  # fmt: skip


def why_not(sheet: Sheet, new: Line, start: set[str], goal: Goal, by: list[Pass],
            called: dict[str, str]) -> str:  # fmt: skip
    """What stands in the way of a strand that ``lead`` finds no way for. *called* has what the
    writer knows a via by."""

    def name(n: str) -> str:
        return called.get(n, "the edge" if n.startswith(("edge.", "cutout")) else n)

    def strand(n: int) -> str:
        x = sheet.lines[n]
        return f"{x.net} from {name(x.ends[0])} to {name(x.ends[1])}"

    def crossed(found: Found) -> str:
        return ", and ".join(f"{strand(n)}, {_where(sheet, found, n, name)}"
                             for n in sorted(found.cuts))  # fmt: skip

    def way(some: list[Pass], price: float, roomy: bool, order: bool = True) -> Found | None:
        for far in (False, True) if some else (False,):
            follow = Passing(sheet, some, far, order) if some else None
            found = sheet.way(new, start, goal.corners, goal.strands, lambda n: price,
                              follow=follow, roomy=roomy)  # fmt: skip
            if found:
                return found
        return None

    if found := way(by, math.inf, False):
        full = _full(sheet, new, found)
        some = [f"{name(a)} to {name(b)} has {has / NM:.2f} mm and needs {needs / NM:.2f}, "
                f"for {what}"
                for a, b, has, needs, what in full]  # fmt: skip
        said = "; ".join(dict.fromkeys(some))
        out = "there is too little room on its way" + (f": {said}" if said else "")
        other = lead(sheet, new, start, goal, by, price=lambda n: CROSS)
        if other and other.cuts:
            out += f". Any way with more room has to cross {crossed(other)}"
        return out
    if found := way(by, CROSS, False):
        return f"that way it has to cross {crossed(found)}"
    if by and (found := way(by, CROSS, False, order=False)):
        return ("what it passes does not come in that order on any way. It can come so: "
                + told(sheet, new, found, by, name))  # fmt: skip
    for p in by:
        if way([p], CROSS, False) is None:
            return (
                f"'{p.text}' is so of no way from {' or '.join(sorted(map(name, start)))} "
                "to its end: something else is between, or it is the other hand"
            )
    if by:
        return "no one way passes all that is said: each alone could be"
    return "it has no way at all on that layer"


def told(sheet: Sheet, new: Line, found: Found, by: list[Pass], name: Any) -> str:
    """The order in which *found* passes what is said."""
    follow, begun, out = Passing(sheet, by, True, False), frozenset(), []
    way = [sheet.spots[found.start].at,
           *(sheet.point(c, sheet._middle(c, g)) for c, g in found.nodes)]  # fmt: skip
    t = _first(sheet, found)
    for (a, b), (c, _) in zip(pairwise(way), found.nodes, strict=True):
        now = follow.over(begun, a, b, c, t)
        if now is None:
            break
        out += [by[k].text for k in sorted(now - begun)]
        begun, t = now, sheet.beyond(c, t)
    return "; ".join(out + [p.text for k, p in enumerate(by) if k not in begun])


def _full(sheet: Sheet, new: Line, found: Found) -> list[tuple[str, str, float, float, str]]:
    """Each side that the way *found* goes over that has too little room, and for what."""
    out = []
    for c, g in found.nodes:
        row, here = sheet._row((c, g)), new.at(sheet.point(c, sheet._middle(c, g)))
        if sheet._over(*c, row, here):
            some = [here if n is None else sheet.lines[n] for n in row]
            a, b = (sheet.spots[sheet.names[i]] for i in c)
            needs = needed(sheet.copper, a.thing(), b.thing(), some)
            out.append((a.name, b.name, sheet._room(*c), needs, ", ".join(x.net for x in some)))
    if not out:  # it is the gap that such a way comes to later
        laid = sheet.with_(new, replace(found, cuts=frozenset()), "an end")
        out = [(g.a.name, g.b.name, g.has, g.needs, ", ".join(g.nets))
               for g in laid.gaps(near=(), of=laid.laid) if g.full]  # fmt: skip
    return out


def _first(sheet: Sheet, found: Found) -> Face:
    """The triangle that the way *found* sets out in."""
    start = {sheet.number[found.start], *(found.nodes[0][0] if found.nodes else ())}
    return next(t for t in (tuple(sorted(t)) for t in sheet.plane.triangles()) if start <= {*t})


def _where(sheet: Sheet, found: Found, n: int, name: Any) -> str:
    """Where the way *found* goes over the strand *n*: the triangle, by its corners."""
    t = _first(sheet, found)
    for c, _ in [*found.nodes, (None, 0)]:
        if t in sheet.faces[n]:
            corners = sorted({name(sheet.names[i]) for i in t})
            return "between " + " and ".join(
                [", ".join(corners[:-1]), corners[-1]] if len(corners) > 1 else corners
            )
        if c is not None:
            t = sheet.beyond(c, t)
    return "on its way"
