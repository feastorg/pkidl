"""The shortest path of a given topology, exactly, through what is free.

What is free for the middle line of a strand is a polygon with holes. It is cut into triangles.
Two paths from one point to another have the same topology if they go through the same triangles,
once every step into one and straight back is left out. The shortest path through a row of
triangles is found by the funnel algorithm (Lee and Preparata, 1984), as Gao and others have it.
"""

from __future__ import annotations

import heapq
import math
from collections import defaultdict, deque
from collections.abc import Sequence

import numpy as np
import shapely
from shapely.geometry import LineString, Point
from shapely.geometry.base import BaseGeometry

XY = tuple[float, float]


class Free:
    """One piece of free room, cut into triangles."""

    def __init__(self, area: BaseGeometry) -> None:
        self.area = area
        parts = shapely.get_parts(shapely.constrained_delaunay_triangles(area))
        rings = shapely.get_coordinates(parts).reshape(-1, 4, 2)[:, :3]
        self.rings = [[(float(x), float(y)) for x, y in ring] for ring in rings]
        self.tree = shapely.STRtree(parts)
        by: dict[frozenset[XY], list[int]] = defaultdict(list)
        for n, ring in enumerate(self.rings):
            for k in range(3):
                by[frozenset((ring[k], ring[(k + 1) % 3]))].append(n)
        self.next: list[list[tuple[int, frozenset[XY]]]] = [[] for _ in self.rings]
        for pair, some in by.items():
            if len(some) == 2:
                a, b = some
                self.next[a].append((b, pair))
                self.next[b].append((a, pair))

    def at(self, p: Sequence[float]) -> int:
        return int(self.tree.query_nearest(Point(p))[0])

    def _row(self, way: np.ndarray) -> list[int]:
        """The triangles that *way* goes through, each once in a row."""
        here = self.at(way[0])
        out = [here]
        for a, b in zip(way, way[1:], strict=False):
            to = self.at(b)
            if to == here:
                continue
            line = LineString([a, b])
            back: dict[int, int] = {}
            # A step along a round corner may leave the room by a little.
            for by in (1e-7, 0.01, 0.05):
                some = {*self.tree.query(line, predicate="dwithin", distance=by).tolist(), here, to}
                back = {here: -1}
                todo = deque([here])
                while todo and to not in back:
                    n = todo.popleft()
                    for m, _ in self.next[n]:
                        if m in some and m not in back:
                            back[m] = n
                            todo.append(m)
                if to in back:
                    break
            else:
                raise ValueError(f"no way on at {b[0]:.3f}, {b[1]:.3f}")
            part = [to]
            while (n := back[part[-1]]) >= 0:
                part.append(n)
            out += part[-2::-1]
            here = to
        row: list[int] = []
        for n in out:
            if len(row) > 1 and row[-2] == n:
                row.pop()
            elif not row or row[-1] != n:
                row.append(n)
        return row

    def tightened(self, way: np.ndarray) -> np.ndarray:
        """The shortest path from the start of *way* to its end that has its topology."""
        return self.through(self._row(way), way[0], way[-1])

    def through(self, row: list[int], a: Sequence[float], b: Sequence[float]) -> np.ndarray:
        start, end = (float(a[0]), float(a[1])), (float(b[0]), float(b[1]))
        doors = []
        for n, m in zip(row, row[1:], strict=False):
            pair = next(p for k, p in self.next[n] if k == m)
            p, q = pair
            (x, y) = next(c for c in self.rings[n] if c not in pair)
            right = (p[0] - x) * (q[1] - y) - (p[1] - y) * (q[0] - x) > 0
            doors.append((p, q) if right else (q, p))
        return np.array(_funnel([*doors, (end, end)], start, end))

    def find(self, a: Sequence[float], b: Sequence[float]) -> np.ndarray | None:
        """A short path from *a* to *b*, of whatever topology."""
        return self.reach(a, [b])[0]

    def reach(self, a: Sequence[float], goals: Sequence[Sequence[float]]
              ) -> list[np.ndarray | None]:  # fmt: skip
        """A short path from *a* to each of *goals*."""
        start = self.at(a)
        ends = [self.at(b) for b in goals]
        left = {*ends}
        one = (float(goals[0][0]), float(goals[0][1])) if len(goals) == 1 else None
        heap = [(0.0, 0.0, start, -1, (float(a[0]), float(a[1])))]
        back: dict[int, int] = {}
        while heap and left:
            _, far, n, by, p = heapq.heappop(heap)
            if n in back:
                continue
            back[n] = by
            left.discard(n)
            for m, pair in self.next[n]:
                if m not in back:
                    q = _towards(p, one or p, *pair)
                    on = far + math.dist(p, q)
                    ahead = math.dist(q, one) if one else 0.0
                    heapq.heappush(heap, (on + ahead, on, m, n, q))
        out: list[np.ndarray | None] = []
        for b, n in zip(goals, ends, strict=True):
            row = [n]
            while n in back and (n := back[row[-1]]) >= 0:
                row.append(n)
            out.append(self.through(row[::-1], a, b) if row[-1] == start else None)
        return out


def _towards(p: XY, goal: XY, a: XY, b: XY) -> XY:
    """Where the line from *p* to *goal* goes through the door a-b, or the post nearer to it. With
    no goal but *p*, where the door is nearest."""
    if goal == p:
        dx, dy = b[0] - a[0], b[1] - a[1]
        t = ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / max(dx * dx + dy * dy, 1e-18)
        t = min(max(t, 0.0), 1.0)
        return a[0] + t * dx, a[1] + t * dy
    x, y = _cross(p, goal, a), _cross(p, goal, b)
    t = 0.5 if x == y else min(max(x / (x - y), 0.0), 1.0)
    return a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])


def _cross(o: XY, a: XY, b: XY) -> float:
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])


def _funnel(doors: list[tuple[XY, XY]], start: XY, end: XY) -> list[XY]:
    """The shortest path through the *doors*, each by the post on one hand and on the other."""
    out = [start]
    apex, one, two = start, start, start
    i = j = k = 0
    while k < len(doors):
        p, q = doors[k]
        if _cross(apex, one, p) >= 0:  # the first post has moved in
            if apex == one or _cross(apex, two, p) < 0:
                one, i = p, k
            else:
                out.append(two)
                apex = one = two
                i = k = j
                k += 1
                continue
        if _cross(apex, two, q) <= 0:
            if apex == two or _cross(apex, one, q) > 0:
                two, j = q, k
            else:
                out.append(one)
                apex = two = one
                j = k = i
                k += 1
                continue
        k += 1
    out.append(end)
    return [p for n, p in enumerate(out) if n == 0 or p != out[n - 1]]
