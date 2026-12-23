"""Whether every gap has room for the strands that go through it.

A gap is the shortest straight line between two things on a layer that see each other: pads,
holes, vias and the board's edge. Yu and Dai proved that these lines are enough, and that the
triangles' own sides are not. A strand that goes through and back with nothing in the loop does
not need the gap, and is not counted.

**The distance is the true one.** The measure for tracks at multiples of 45 degrees is up to
7.6 % less, and is right for tracks still to be laid. On a board that is laid, a bend may be
exactly the clearance from a pad's corner in a direction between those. KiCad measures that with
the true distance and passes it, and the other measure would refuse it.

So on a board that KiCad passes no gap can be too full, unless a strand is read where it is not,
or counted twice. That is what the test is for there. Two tracks that are too near each other in
a gap with room to spare are KiCad's to find.
"""

from __future__ import annotations

import math
from collections import defaultdict
from fractions import Fraction

import numpy as np
import shapely
from copper import NM, Copper, Strand
from plane import crossings
from shapely.geometry import LineString
from shapely.geometry.base import BaseGeometry

CLOSE = 12  # how many things about each are tried first for what is in the way
SLACK = 1_000  # nanometres: circles are drawn with straight sides, and points are rounded


class Thing:
    def __init__(self, name: str, net: str, shape: BaseGeometry, at: tuple[int, int] | None,
                 clearance: float, part: str = "", kind: str = "pad") -> None:  # fmt: skip
        self.name, self.net, self.shape, self.at = name, net, shape, at
        self.clearance, self.part, self.kind = clearance, part, kind


def _things(c: Copper, layer: str) -> list[Thing]:
    rules = c.rules
    assert rules is not None
    out = []
    for p in c.corners.values():
        if p.part and layer in p.shapes:
            own = rules.hole if p.hole else max(p.clearance, rules.clearance(p.net))
            out.append(Thing(p.name, p.net, p.shapes[layer], p.at, own, p.part))
    for n, v in enumerate(c.vias):
        if layer in v.layers:
            out.append(Thing(f"via {n} of {v.net}", v.net, v.shape, v.at, rules.clearance(v.net),
                             kind="via"))  # fmt: skip
    edges = [LineString(pair) for line in getattr(c.edges, "geoms", [c.edges])
             for pair in zip(line.coords, line.coords[1:], strict=False)]  # fmt: skip
    out += [Thing("the edge", "", e, None, rules.edge, kind="edge") for e in edges]
    return out


def _winds(loop: list[tuple[int, int]], points: np.ndarray) -> bool:
    """Whether the closed *loop* goes round any of the *points*."""
    a = np.array(loop, float)
    b = np.roll(a, -1, axis=0)
    x, y = points[:, 0, None].astype(float), points[:, 1, None].astype(float)
    right = (b[:, 0] - a[:, 0]) * (y - a[:, 1]) - (b[:, 1] - a[:, 1]) * (x - a[:, 0]) > 0
    up, down = (a[:, 1] <= y) & (b[:, 1] > y), (a[:, 1] > y) & (b[:, 1] <= y)
    return bool(np.any((up & right).sum(axis=1) != (down & ~right).sum(axis=1)))


def _through(s: Strand, p: np.ndarray, q: np.ndarray, ends: tuple[Thing, Thing],
             tied: tuple[Thing | None, Thing | None], points: np.ndarray
             ) -> list[float]:  # fmt: skip
    """How far along the line from *p* to *q* the strand *s* has to go over it, each time."""
    way = np.array(s.way, np.int64)
    kept: list[tuple[int, Fraction, tuple[int, int]]] = []

    def around(a: int, b: int) -> list[tuple[int, int]]:
        return [(int(x), int(y)) for x, y in way[a:b]]

    for i, along, _ in crossings(way, p[None, :], q[None, :]):
        d = way[i + 1] - way[i]
        at = (round(way[i][0] + along * int(d[0])), round(way[i][1] + along * int(d[1])))
        if kept:
            j, _, before = kept[-1]
            if not _winds([before, *around(j + 1, i + 1), at], points):
                kept.pop()
                continue
        elif tied[0] in ends and not _winds([*around(0, i + 1), at, _end(tied[0], ends, p, q)],
                                            _but(points, tied[0])):  # fmt: skip
            continue
        kept.append((i, along, at))
    while kept and tied[1] in ends:
        i, _, at = kept[-1]
        if _winds([at, *around(i + 1, len(way)), _end(tied[1], ends, p, q)], _but(points, tied[1])):
            break
        kept.pop()
    return [math.dist(at, (int(p[0]), int(p[1]))) for *_, at in kept]


def _end(thing: Thing | None, ends: tuple[Thing, Thing], p: np.ndarray, q: np.ndarray
         ) -> tuple[int, int]:  # fmt: skip
    x, y = p if thing is ends[0] else q
    return int(x), int(y)


def _but(points: np.ndarray, thing: Thing | None) -> np.ndarray:
    return points if thing is None else points[np.any(points != np.array(thing.at), axis=1)]


def _unblocked(shapes: np.ndarray, i: np.ndarray, j: np.ndarray) -> tuple[np.ndarray, ...]:
    """The pairs *i*, *j* and the shortest line between each, less most of those with another
    thing between: what is close to one of the two is nearly always what is in the way."""
    lines = shapely.shortest_line(shapes[i], shapes[j])
    middles = shapely.get_coordinates(shapely.centroid(shapes))
    apart = np.hypot(*(middles[:, None, :] - middles[None, :, :]).transpose(2, 0, 1))
    close = np.argsort(apart, axis=1)[:, 1 : 1 + CLOSE]
    for ends in (0, 1):
        for n in range(close.shape[1]):
            by = close[(i, j)[ends], n]
            open_ = (by == i) | (by == j) | ~shapely.intersects(shapes[by], lines)
            i, j, lines = i[open_], j[open_], lines[open_]
    return i, j, lines


def full(c: Copper) -> tuple[list[str], int]:
    """Each gap that is too full, with what it has and needs, and how many were tested."""
    out: list[str] = []
    tested = 0
    for layer in c.layers:
        things = _things(c, layer)
        shapes = np.array([t.shape for t in things])
        shapely.prepare(shapes)
        points = np.array([t.at for t in things if t.at is not None], np.int64)
        strands = [s for s in c.strands if s.layer == layer]
        tracks = shapely.STRtree([LineString(s.way) for s in strands])
        i, j = np.triu_indices(len(things), 1)
        some = np.array([t.at is not None for t in things])
        i, j = i[some[i]], j[some[i]]  # the edge is last, and is no gap with itself
        i, j, lines = _unblocked(shapes, i, j)
        # Two things see each other if nothing else is on the line between them.
        hit, n = shapely.STRtree(lines).query(shapes, predicate="intersects")
        blocked = np.bincount(n[(hit != i[n]) & (hit != j[n])], minlength=len(lines)) > 0
        clear = np.flatnonzero(~blocked & (shapely.length(lines) > 0))
        over: dict[int, list[int]] = defaultdict(list)
        for k, s in tracks.query(lines[clear], predicate="intersects").T:
            over[int(k)].append(int(s))
        at = {t.at: t for t in things if t.at is not None}
        for k, line in enumerate(lines[clear]):
            a, b = things[i[clear[k]]], things[j[clear[k]]]
            p, q = np.round(shapely.get_coordinates(line)).astype(np.int64)
            tested += 1
            found = []
            for s in (strands[m] for m in over[k]):
                tied = at.get(s.way[0]), at.get(s.way[-1])
                found += [(d, s) for d in _through(s, p, q, (a, b), tied, points)]
            needs = _needs(c, a, b, [s for _, s in sorted(found, key=lambda f: f[0])])
            if line.length + SLACK < needs:
                nets = ", ".join(s.net for _, s in sorted(found, key=lambda f: f[0]))
                out.append(f"{layer}: {a.name} to {b.name} has {line.length / NM:.3f} mm and needs "
                           f"{needs / NM:.3f}, for {nets or 'nothing between'}")  # fmt: skip
    return out, tested


def _needs(c: Copper, a: Thing, b: Thing, strands: list[Strand]) -> float:
    """What the *strands*, in order from *a* to *b*, take up. Those of one net may lie on one
    another, and on a thing of their net."""
    assert c.rules is not None
    if not strands and (b.kind == "edge" or (a.part and a.part == b.part)):
        return 0  # that is how the part was made, or where it was put
    row = [(a.net, a.clearance, 0.0, a.kind == "edge")]
    row += [(s.net, c.rules.clearance(s.net), float(s.width), False) for s in strands]
    row.append((b.net, b.clearance, 0.0, b.kind == "edge"))
    total, last = 0.0, row[0]
    for n, one in enumerate(row[1:], 1):
        ends = n == len(row) - 1
        if one[0] == last[0] and not one[3]:
            first = last[2] == 0 and total == 0  # it is still on the thing it began at
            wide = 0.0 if first or ends else max(one[2] - last[2], 0.0)
            total += wide - (last[2] if ends and not first else 0.0)
            last = (one[0], max(one[1], last[1]), 0.0 if first else max(one[2], last[2]), False)
            continue
        total += (one[1] if one[3] else max(one[1], last[1])) + one[2]
        last = one
    return total
