"""A first way for a strand whose topology is known, amid copper that is already there.

The topology says which sides of the triangles the strand goes over, in order. What is free for it
is cut into triangles of its own, and a way is looked for from door to door of those. How it has
come so far is held with it, as the sides it has gone over less each that it went back over: it is
there once that is what the topology has. So what is already there needs no words of its own, and
a strand is never sent round the other side of a thing to get by.
"""

from __future__ import annotations

import heapq
import math

import numpy as np
import shapely
from copper import NM
from plane import Plane, Side, reduced, side
from shapely.geometry import Point
from shapely.geometry.base import BaseGeometry
from taut import Free
from topology import Layer

APART = 1.0  # millimetres: how far apart the places on a door are that a way may go through
MOST = 6  # and how many there are at the most
ASTRAY = 4  # sides: how far a way may leave its topology before it is given up

Word = tuple[Side, ...]


class Ways:
    """The *layer* of a topology with its corners *at* their places, in millimetres."""

    def __init__(self, layer: Layer, at: dict[str, np.ndarray]) -> None:
        names = [*layer.corners]
        self.number = {n: i for i, n in enumerate(names)}
        self.at = np.array([at[n] for n in names])
        self.plane = Plane(names, np.round(self.at * NM).astype(np.int64))
        for t in layer.triangles:
            self.plane._add(*(self.number[n] for n in t))
        self.sides = sorted({side(*s) for s in self.plane.third})
        ij = np.array(self.sides)
        self.p, self.q = self.at[ij[:, 0]], self.at[ij[:, 1]]
        self.tree = shapely.STRtree(shapely.linestrings(np.stack([self.p, self.q], 1)))

    def word(self, some: list[tuple[str, str]], ends: tuple[str, str]) -> Word:
        """The sides that a strand goes over by the file."""
        on = self.number
        return tuple(reduced((side(on[a], on[b]) for a, b in some), self.ends(ends)))

    def ends(self, ends: tuple[str, str]) -> tuple[int | None, int | None]:
        return self.number.get(ends[0]), self.number.get(ends[1])

    def of(self, way: np.ndarray, ends: tuple[str, str]) -> Word:
        """The sides that *way* goes over."""
        over = self.over(way[:-1], way[1:])
        return tuple(reduced((c for some in over for c in some), self.ends(ends)))

    def over(self, a: np.ndarray, b: np.ndarray) -> list[list[Side]]:
        """The sides that each straight line from *a* to *b* goes over, in order."""
        found: list[list[tuple[float, Side]]] = [[] for _ in a]
        i, n = self.tree.query(shapely.linestrings(np.stack([a, b], 1)), predicate="intersects")
        e, d, p = b[i] - a[i], self.q[n] - self.p[n], self.p[n] - a[i]
        det = e[:, 0] * d[:, 1] - e[:, 1] * d[:, 0]
        t = (p[:, 0] * d[:, 1] - p[:, 1] * d[:, 0]) / np.where(det == 0, np.inf, det)
        for k, m, by in zip(i.tolist(), n.tolist(), t.tolist(), strict=True):
            found[k].append((by, self.sides[m]))
        return [[c for _, c in sorted(some)] for some in found]

    def find(self, free: BaseGeometry, a: np.ndarray, b: np.ndarray, ends: tuple[str, str],
             word: Word) -> np.ndarray | None:  # fmt: skip
        """The shortest way from *a* to *b* in what is *free* that goes over the sides of *word*;
        None if there is none."""
        some = [p for p in shapely.get_parts(free) if p.dwithin(Point(a), 1e-6)]
        part = next((p for p in some if p.dwithin(Point(b), 1e-6)), None)
        if part is None:
            return None
        cut = Free(shapely.segmentize(part, APART))
        doors: dict[frozenset, list[int]] = {}
        places = [np.asarray(a, float), np.asarray(b, float)]
        by: list[list[int]] = [[] for _ in cut.rings]  # the places on the rim of each triangle
        for n, to in enumerate(cut.next):
            for _, pair in to:
                if pair not in doors:
                    p, q = map(np.array, sorted(pair))
                    many = min(math.ceil(math.dist(p, q) / APART), MOST)
                    doors[pair] = [*range(len(places), len(places) + many)]
                    places += [p + (q - p) * ((k + 0.5) / many) for k in range(many)]
                by[n] += doors[pair]
        by[cut.at(a)].append(0)
        by[cut.at(b)].append(1)
        pairs = sorted({(i, j) for row in by for i in row for j in row if i < j})
        if not pairs:
            return None
        at = np.array(places)
        i, j = np.array(pairs).T
        long, over = np.hypot(*(at[j] - at[i]).T), self.over(at[i], at[j])
        on: list[list[tuple[int, float, list[Side]]]] = [[] for _ in places]
        for (x, y), far, c in zip(pairs, long.tolist(), over, strict=True):
            on[x].append((y, far, c))
            on[y].append((x, far, c[::-1]))
        return self._through(cut, at, on, self.ends(ends), word)

    def _through(self, cut: Free, at: np.ndarray, on: list, ends: tuple[int | None, int | None],
                 word: Word) -> np.ndarray | None:  # fmt: skip
        heap: list[tuple[float, float, int, Word]] = [(0.0, 0.0, 0, ())]
        back: dict[tuple[int, Word], tuple[int, Word] | None] = {}
        best: dict[tuple[int, Word], tuple[float, tuple[int, Word] | None]] = {
            (0, ()): (0.0, None)}  # fmt: skip
        while heap:
            _, far, n, now = heapq.heappop(heap)
            if (n, now) in back:
                continue
            back[n, now] = best[n, now][1]
            if n == 1:
                if tuple(reduced(now, ends)) != word:
                    continue
                state: tuple[int, Word] | None = (n, now)
                way = []
                while state is not None:
                    way.append(at[state[0]])
                    state = back[state]
                return cut.tightened(np.array(way[::-1]))
            for m, more, over in on[n]:
                new = [*now]
                for c in over:
                    if new and new[-1] == c:
                        new.pop()
                    elif new or ends[0] is None or ends[0] not in c:
                        new.append(c)
                to = m, tuple(new)
                round_: list[Side] = []  # what it goes over about the corner it is to end at
                while new and ends[1] is not None and ends[1] in new[-1]:
                    round_.append(new.pop())
                same = next((k for k, (x, y) in enumerate(zip(new, word, strict=False)) if x != y),
                            min(len(new), len(word)))  # fmt: skip
                if len(new) - same > ASTRAY or to in back or len({*round_}) < len(round_):
                    continue
                if to not in best or far + more < best[to][0]:
                    best[to] = far + more, (n, now)
                    ahead = math.dist(at[m], at[1])
                    heapq.heappush(heap, (far + more + ahead, far + more, *to))
        return None
