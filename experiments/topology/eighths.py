"""Tracks at multiples of 45 degrees, each strand in turn with the others where they are.

A strand is drawn again on the lines, level, upright and on both diagonals, that go by its ends,
by its corners, and by what stands in its way as near as they may. Of the paths over those lines
that keep its topology it takes the cheapest: a millimetre is a millimetre, a bend costs, and so
does what runs along another layer's track, where the ground is cut. Staepelaere's SURF replaces
each straight piece by two within its parallelogram and then takes out the jogs. Here that is one
search, which can also weigh the ground.

It leans on the same idea as his, and here without a proof: ``grow.py`` and ``pull.py`` leave the
strands apart by the measure for such tracks wherever there is room, so as a rule it fits. One for
which there is no such path yet is tried again once those beside it have been drawn. What is left
at the end stays as it was, at any angle, and is told.
"""

from __future__ import annotations

import heapq
import math
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np
import shapely
from given import HELD, Run
from pull import Puller, within
from shapely.geometry import LineString, Point
from shapely.geometry.base import BaseGeometry
from taut import Free

SAME = 4e-5  # millimetres: two places this near are one
OFF = 1e-5  # millimetres: a line by a thing is this far off it, and not on its rim
BUNCH = 0.00005  # millimetres: lines this near each other are a bunch
BEND = 0.15  # millimetres: what a bend of 45 degrees costs, and one of 90 three times that
BARE = 2.0  # what a millimetre along another layer's track costs more
KEPT = 0.85  # what a millimetre of old track costs: worth a little, and not a jog for a short piece
SHARED = 0.02  # and one along a strand of its net that is there anyway: no copper is added
CROSSED = 2e-4  # millimetres
TIMES = 12  # how often each strand is tried
# What is this near a strand, in millimetres, has lines by it, and of each of the four kinds of
# line so many are looked at: at first, and then.
NEAR = (0.05, 24), (0.12, 48), (0.6, 80)


@dataclass
class Old:
    """The track that a strand may lie on for less than new track costs: what its net *had* there
    and nobody uses now, and what is still *there*, of the strands that it meets at an end."""

    had: BaseGeometry
    there: BaseGeometry
    points: np.ndarray  # the ends of each piece of both, two by two

    @classmethod
    def of(cls, had: BaseGeometry, there: BaseGeometry) -> Old:
        some = [
            np.stack([w[:-1], w[1:]], 1)
            for shape in (had, there)
            for line in shapely.get_parts(shape)
            if len(w := shapely.get_coordinates(line)) > 1
        ]
        pieces = np.concatenate(some) if some else np.zeros((0, 2, 2))
        both = [shape.buffer(SAME, cap_style="flat") for shape in (had, there)]
        for shape in both:
            shapely.prepare(shape)
        return cls(both[0].difference(both[1]), both[1], pieces)

    def saves(self, links: np.ndarray | LineString) -> np.ndarray:
        """By how much less *links* cost, for what of each is on the old track. A line that only
        goes over that is on it for less than ``CROSSED``."""
        out: np.ndarray | float = 0.0
        for shape, less in ((self.had, 1 - KEPT), (self.there, 1 - SHARED)):
            on = shapely.length(shapely.intersection(links, shape))
            out = out + np.where(on > CROSSED, on, 0.0) * less
        return np.asarray(out)


NONE = Old.of(LineString(), LineString())


def drawn(puller: Puller, old: Callable[[Run], Old] = lambda _: NONE) -> list[Run]:
    """Draw every strand at multiples of 45 degrees that can be, and every passage, which would
    be a wall at an angle to the rest; the strands that cannot. With *old* it keeps to that."""
    runs = [r for r in puller.scene.runs if not r.still]
    left = runs
    for _ in range(TIMES):
        before = len(puller.moves)
        for r in sorted(runs, key=lambda r: (r.line.length, r.name)):
            _draw(puller, r, old=old)
        left = [r for r in runs if not at_eighths(r.way) and not r.name.startswith(HELD)]
        if len(puller.moves) == before:
            break
    return left


def spared(puller: Puller) -> list[Run]:
    """With tracks at any angle: only draw again those along a track of another layer, if that is
    the better for it. None is left to be told of."""
    for _ in range(2):
        for r in puller.scene.runs:
            if r.line.intersection(shapely.union_all(_under(puller, r))).length > 2 * r.width:
                _draw(puller, r, anyhow=False)
    return []


def at_eighths(way: np.ndarray) -> bool:
    d = np.abs(np.diff(way, axis=0))
    return bool(((d.min(1) < 2e-6) | (np.abs(d[:, 0] - d[:, 1]) < 2e-6)).all())


def _draw(puller: Puller, run: Run, anyhow: bool = True,
          old: Callable[[Run], Old] = lambda _: NONE) -> None:  # fmt: skip
    if run.line.length < 1e-6 or not puller.stirred("eighths", run):
        return
    olds, under = old(run), _under(puller, run)
    halo = shapely.union_all(under)
    shapely.prepare(halo)
    was = _cost(run.way, halo, olds) if at_eighths(run.way) or not anyhow else math.inf
    free, taken = puller.about(run)
    if (found := within(free, run)) is None:
        return
    part, now = found
    cut = Free(part)
    try:
        taut = cut.tightened(now)
    except ValueError:
        return
    # The cheapest way may go round the other side of something. Then it is kept to the triangles
    # that the taut one goes through, and those beside them, or without.
    for room in (lambda: part, lambda: _sleeve(cut, taut, 1), lambda: _sleeve(cut, taut, 0)):
        area = room()
        for near, most in NEAR:
            puller.scene.spent += 1
            way = _path(taut, area, taken, near, most, under, halo, olds)
            if way is not None and _alike(cut, way, taut):
                if _cost(way, halo, olds) < was - 1e-3:
                    puller.move(run, way)
                return
        if at_eighths(run.way) and olds is NONE:
            return


def _sleeve(cut: Free, taut: np.ndarray, more: int) -> BaseGeometry:
    """The triangles of *cut* that *taut* goes through, with so many *more* on each side."""
    some = {*cut._row(taut)}
    for _ in range(more):
        some |= {m for n in some for m, _ in cut.next[n]}
    return shapely.union_all([shapely.Polygon(cut.rings[n]) for n in sorted(some)]).buffer(OFF / 10)


def _alike(cut: Free, way: np.ndarray, taut: np.ndarray) -> bool:
    """Whether *way* has the topology that *taut* is the shortest path of."""
    try:
        other = cut.tightened(way)
    except ValueError:
        return False
    return len(other) == len(taut) and bool(np.allclose(other, taut, atol=1e-5))


def _under(puller: Puller, run: Run) -> list[BaseGeometry]:
    """Where *run* would be over or under the gap that another layer's track makes in ground."""
    scene = puller.scene
    if scene.topology.rest.get(run.layer) == run.net:
        return []
    return [LineString(two).buffer(r.width / 2 + scene.clearance(r.net), cap_style="square")
            for r in scene.runs for two in zip(r.way, r.way[1:], strict=False)
            if r.layer != run.layer and not r.name.startswith(HELD)
            and r.net not in (run.net, *scene.topology.rest.values())]  # fmt: skip


def _cost(way: np.ndarray, halo: BaseGeometry, olds: Old = NONE) -> float:
    d = np.diff(way, axis=0)
    angle = np.arctan2(d[:, 1], d[:, 0])
    turns = np.abs((np.diff(angle) + math.pi) % (2 * math.pi) - math.pi) / (math.pi / 4)
    return float(np.hypot(*d.T).sum() + BEND * (turns**1.58).sum()
                 + BARE * LineString(way).intersection(halo).length
                 - olds.saves(shapely.linestrings(np.stack([way[:-1], way[1:]], 1))).sum()
                 )  # fmt: skip


def _path(taut: np.ndarray, part: BaseGeometry, taken: list[BaseGeometry], near: float, most: int,
          under: list[BaseGeometry], halo: BaseGeometry, olds: Old = NONE
          ) -> np.ndarray | None:  # fmt: skip
    """The cheapest path in *part* over the lines that go by the corners of *taut* and by each of
    what is *taken* that is *near* it. *halo* is all of what it had better not be *under*."""
    line = LineString(taut)
    # Two pieces in place of a straight one go no further off it than a fifth of its length.
    reach = near + 0.3 + 0.21 * float(np.hypot(*np.diff(taut, axis=0).T).max())
    about = [line, *shapely.linestrings(olds.points)] if len(olds.points) else [line]
    area = part.intersection(shapely.union_all(about).buffer(reach))
    area = next((p for p in shapely.get_parts(area) if p.dwithin(Point(taut[0]), 1e-5)), area)
    shapely.prepare(area)
    # The four kinds of line, each by one number: how far off the origin it is.
    kinds = np.array([(0.0, 1.0), (1.0, 0.0), (1.0, -1.0), (1.0, 1.0)])
    marks = [(-1.0, p) for p in (taut[0], taut[-1])] + [(near, p) for p in taut[1:-1]]
    some: list[list[tuple[float, float]]] = [
        [(far, float(k @ p)) for far, p in marks] for k in kinds
    ]
    # And each that a piece of the old track is on.
    for p, q in olds.points:
        k = int(np.argmin(np.abs((q - p) @ kinds.T) / np.hypot(*kinds.T)))
        some[k].append((-1.0, float(kinds[k] @ p)))
    # And those that go by a gap in the ground as near as they may without being over it.
    for shape in (s for s in (*taken, *under) if s.dwithin(line, near)):
        far = shape.distance(line)
        at = shapely.get_coordinates(shape) @ kinds.T
        for k in range(4):
            some[k] += [(far, float(at[:, k].min()) - OFF), (far, float(at[:, k].max()) + OFF)]
    lines = [_few(row, most) for row in some]
    # Where they cross.
    points: dict[tuple[int, int], tuple[float, float]] = {}
    on: dict[tuple[int, int], list[tuple[int, int]]] = defaultdict(list)
    for k in range(4):
        for m in range(k):
            (a, b), (c, d) = kinds[k], kinds[m]
            u, v = np.meshgrid(lines[k], lines[m], indexing="ij")
            det = a * d - b * c
            x, y = (u * d - b * v) / det, (a * v - u * c) / det
            inside = shapely.contains_xy(area, x, y)
            for i, j in np.argwhere(inside):
                p = (float(x[i, j]), float(y[i, j]))
                key = (round(p[0] * 1e5), round(p[1] * 1e5))
                points.setdefault(key, p)
                on[k, int(i)].append(key)
                on[m, int(j)].append(key)
    pairs = []
    for (k, _), keys in on.items():
        by = 1 if k == 1 else 0
        row = sorted(set(keys), key=lambda q: q[by])
        pairs += [(p, q, k) for p, q in zip(row, row[1:], strict=False)]
    if not pairs:
        return None
    links = shapely.linestrings(np.array([[points[p], points[q]] for p, q, _ in pairs]))
    good = shapely.covers(area, links)
    bare = shapely.length(shapely.intersection(links, halo))
    long = shapely.length(links) - olds.saves(links)
    next_: dict[tuple[int, int], list[tuple[tuple[int, int], int, float]]] = defaultdict(list)
    for (p, q, k), ok, cost in zip(pairs, good, long + BARE * bare, strict=True):
        if ok:
            way = (0, 2, 1, 7)[k]  # of the eight, clockwise from the right
            next_[p].append((q, way, float(cost)))
            next_[q].append((p, (way + 4) % 8, float(cost)))
    ends = [(round(p[0] * 1e5), round(p[1] * 1e5)) for p in (taut[0], taut[-1])]
    found = _cheapest(next_, points, *(_nearest(points, e) for e in ends),
                      SHARED if len(olds.points) else 1.0)  # fmt: skip
    if found is None:
        return None
    way = np.array([points[k] for k in found])
    way[0], way[-1] = taut[0], taut[-1]
    return _straight(way)


def _few(some: list[tuple[float, float]], most: int) -> np.ndarray:
    """At the most so many of the lines *some*, each with how far off its thing is and its number:
    those by the ends, which come first, and of each bunch of others, the nearest things' first,
    the first and the last. What is between those does no more than they do."""
    ends = sorted({c for far, c in some if far < 0})
    rows: list[list[float]] = []
    for _, c in sorted({(round(far, 4), c) for far, c in some if far >= 0}):
        row = next((r for r in rows if r[0] - BUNCH < c < r[1] + BUNCH), None)
        if row is not None:
            row[:] = [min(row[0], c), max(row[1], c)]
        elif 2 * len(rows) < most:
            rows.append([c, c])
    out: list[float] = []
    for c in (*ends, *(c for row in rows for c in row)):
        if all(abs(c - o) > SAME / 4 for o in out):
            out.append(c)
    return np.array(out)


def _nearest(points: dict, key: tuple[int, int]) -> tuple[int, int]:
    return key if key in points else min(
        ((key[0] + i, key[1] + j) for i in (-1, 0, 1) for j in (-1, 0, 1)),
        key=lambda k: (k not in points, k))  # fmt: skip


def _cheapest(links: dict, points: dict, start: tuple[int, int], end: tuple[int, int],
              least: float = 1.0) -> list[tuple[int, int]] | None:  # fmt: skip
    if end not in points:
        return None
    ex, ey = points[end]
    heap: list[tuple[float, float, tuple[int, int], int, tuple | None]] = [(0, 0, start, -1, None)]
    back: dict[tuple[tuple[int, int], int], tuple | None] = {}
    while heap:
        _, far, at, way, by = heapq.heappop(heap)
        if (at, way) in back:
            continue
        back[at, way] = by
        if at == end:
            out = [at]
            state = by
            while state is not None:
                out.append(state[0])
                state = back[state]
            return out[::-1]
        for to, on, cost in links.get(at, ()):
            turn = 0 if way < 0 else min((on - way) % 8, (way - on) % 8)
            if turn > 2 or (to, on) in back:
                continue
            x, y = points[to]
            dx, dy = abs(x - ex), abs(y - ey)
            ahead = least * (max(dx, dy) + (math.sqrt(2) - 1) * min(dx, dy))
            on_ = far + cost + BEND * turn**1.58
            heapq.heappush(heap, (on_ + ahead, on_, to, on, (at, way)))
    return None


def _straight(way: np.ndarray) -> np.ndarray:
    """*way* without the points that it goes straight through."""
    out = [way[0]]
    for a, p, b in zip(way, way[1:], way[2:], strict=False):
        u, v = p - a, b - p
        if (
            abs(u[0] * v[1] - u[1] * v[0])
            > 1e-7 * max(float(np.hypot(*u) * np.hypot(*v)), 1e-12) * 100
        ):
            out.append(p)
    return np.array([*out, way[-1]])
