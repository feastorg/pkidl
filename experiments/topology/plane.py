"""One layer cut into triangles, and the way of a strand as the sides it goes over.

Every point is in whole nanometres, so which side of a line a point is on is exact. Points are
in KiCad's sense, y down, and a triangle's corners go clockwise as seen from the front.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from fractions import Fraction

import numpy as np
import shapely

Side = tuple[int, int]  # two corners by number, the lower first
XY = tuple[int, int]
End = int | None  # the corner a way starts or ends at, or None for a via or a branch
STEPS = 1 << 24  # the finest that a motion is cut
COARSE = 1 << 16  # and the coarsest


class Stuck(Exception):
    """The triangles cannot be carried along: things meet."""


def side(a: int, b: int) -> Side:
    return (a, b) if a < b else (b, a)


def turn(a: Sequence[int], b: Sequence[int], c: Sequence[int]) -> int:
    """More than 0 where c is to the right of the line from a to b, as seen from the front."""
    return (int(b[0]) - int(a[0])) * (int(c[1]) - int(a[1])) - (int(b[1]) - int(a[1])) * (
        int(c[0]) - int(a[0])
    )


def crossings(way: np.ndarray, p: np.ndarray, q: np.ndarray) -> list[tuple[int, Fraction, int]]:
    """Where the line *way* goes over each straight line from p[n] to q[n]: (piece of the way,
    how far along that piece, n), in order. A point that is on a line counts as left of it,
    and so does a corner that is on the way, so that one touch is never two crossings."""
    a, b = way[:-1, None, :], way[1:, None, :]

    def turns(o: np.ndarray, d: np.ndarray, x: np.ndarray) -> np.ndarray:
        return (d[..., 0] - o[..., 0]) * (x[..., 1] - o[..., 1]) - (d[..., 1] - o[..., 1]) * (
            x[..., 0] - o[..., 0]
        )

    from_a, from_b = turns(p, q, a), turns(p, q, b)
    over = ((from_a > 0) != (from_b > 0)) & ((turns(a, b, p) > 0) != (turns(a, b, q) > 0))
    found = [(int(i), Fraction(int(from_a[i, n]), int(from_a[i, n]) - int(from_b[i, n])), int(n))
             for i, n in np.argwhere(over)]  # fmt: skip
    return sorted(found)


@dataclass
class Plane:
    """The triangles over *names*. ``third[i, j]`` is the corner that is with i and j, in
    that turn, in one triangle."""

    names: list[str]
    at: np.ndarray
    third: dict[tuple[int, int], int] = field(default_factory=dict)

    @classmethod
    def over(cls, names: list[str], at: np.ndarray) -> Plane:
        """Delaunay's triangles over the points *at*, which are not to have three in line."""
        out = cls(names, at)
        number = {(int(x), int(y)): i for i, (x, y) in enumerate(at)}
        if len(number) != len(names):
            raise ValueError("two corners are in one place")
        for t in shapely.delaunay_triangles(shapely.MultiPoint(at.astype(float))).geoms:
            a, b, c = (number[int(x), int(y)] for x, y in shapely.get_coordinates(t)[:3])
            out._add(*((a, b, c) if turn(at[a], at[b], at[c]) > 0 else (a, c, b)))
        if len({i for s in out.third for i in s}) != len(names):
            raise ValueError("a corner is in no triangle")
        return out

    def _add(self, a: int, b: int, c: int) -> None:
        self.third[a, b], self.third[b, c], self.third[c, a] = c, a, b

    def triangles(self) -> list[tuple[int, int, int]]:
        return [(a, b, c) for (a, b), c in self.third.items() if a < b and a < c]

    def sides(self) -> list[Side]:
        return sorted({side(*s) for s in self.third})

    def triangle_at(self, p: Sequence[int]) -> tuple[int, int, int]:
        """The triangle that the point *p* is in."""
        t = np.array(self.triangles())
        a, b, c = (self.at[t[:, n]] for n in range(3))
        x = np.array(p, np.int64)

        def right(o: np.ndarray, d: np.ndarray) -> np.ndarray:
            return (d[:, 0] - o[:, 0]) * (x[1] - o[:, 1]) - (d[:, 1] - o[:, 1]) * (x[0] - o[:, 0])

        inside = np.flatnonzero((right(a, b) >= 0) & (right(b, c) >= 0) & (right(c, a) >= 0))
        if not len(inside):
            raise ValueError(f"{p} is outside every triangle")
        i, j, k = t[inside[0]]
        return int(i), int(j), int(k)

    def word(self, way: Sequence[XY] | np.ndarray) -> list[Over]:
        """Each side that *way* goes over, in order."""
        sides = self.sides()
        ij = np.array(sides)
        line = np.array(way, np.int64)
        out = []
        for i, _, n in crossings(line, self.at[ij[:, 0]], self.at[ij[:, 1]]):
            a, b = sides[n]
            p, q = (turn(line[i], line[i + 1], self.at[k]) for k in (a, b))
            # A triangle's corners go clockwise, so it is on the right of its own a, b.
            right, left = self.third.get((a, b), -1), self.third.get((b, a), -1)
            behind, beyond = (left, right) if p > 0 else (right, left)
            out.append(Over((a, b), Fraction(p, p - q), behind, beyond))
        return out


@dataclass(frozen=True)
class Over:
    """One time that a way goes over *side*: how far along it from its lower corner, and the
    third corners of the triangle it comes from and of the one it goes to."""

    side: Side
    along: Fraction
    behind: int
    beyond: int


def tidied(words: list[list[Over]], ends: Sequence[tuple[End, ...]]
           ) -> tuple[list[list[tuple[Side, int]]], dict[Side, list[tuple[int, int]]]]:  # fmt: skip
    """*words* less each crossing that is at once undone, and each that only goes round the
    corner its strand ends at, but for those that something else lies between: a strand that
    goes round another's via still does. What is left of each word, each crossing with its
    number, and the crossings of each side in order from its lower corner, as (word, number)."""
    left = [[(c.side, m) for m, c in enumerate(word)] for word in words]
    sides: dict[Side, list[tuple[int, int]]] = {}
    for n, word in enumerate(words):
        for m, c in enumerate(word):
            sides.setdefault(c.side, []).append((n, m))
    for some in sides.values():
        some.sort(key=lambda at: words[at[0]][at[1]].along)

    def drop(n: int, *some: tuple[Side, int]) -> None:
        for c, m in some:
            left[n].remove((c, m))
            sides[c].remove((n, m))

    def once(n: int, word: list[tuple[Side, int]]) -> bool:
        for (c, m), (d, k) in zip(word, word[1:], strict=False):
            if c == d and abs(sides[c].index((n, m)) - sides[c].index((n, k))) == 1:
                drop(n, (c, m), (d, k))
                return True
        for end, at in ((ends[n][0], 0), (ends[n][1], -1)):
            if word and end in word[at][0]:
                c, m = word[at]
                if sides[c][0 if end == c[0] else -1] == (n, m):
                    drop(n, (c, m))
                    return True
        return False

    while any([once(n, word) for n, word in enumerate(left)]):
        pass
    return left, {c: some for c, some in sides.items() if some}


def reduced(word: Iterable[Side], ends: tuple[End, End]) -> list[Side]:
    """*word* less each crossing that is at once undone, and each that only goes round the
    corner the way itself ends at: one word for each way there is round the corners."""
    out: list[Side] = []
    for c in word:
        if out and out[-1] == c:
            out.pop()
        elif out or ends[0] not in c:
            out.append(c)
    while out and ends[1] in out[-1]:
        out.pop()
    return out


@dataclass
class Way:
    """A way from corner to corner that is carried along with the triangles."""

    ends: tuple[int, int]
    word: list[Side]


@dataclass
class Carried:
    """The triangles of *plane* and the *ways* over them, as everything moves. *at* gives where
    the corners are at a time from 0 to ``STEPS``."""

    plane: Plane
    ways: list[Way]
    at: Callable[[int], np.ndarray]
    flips: list[tuple[Side, Side]] = field(default_factory=list)

    def run(self) -> None:
        for t in range(0, STEPS, COARSE):
            self._to(t, t + COARSE)

    def _to(self, start: int, end: int) -> None:
        corners = self.at(end)
        over = self._over(corners)
        if end - start > 1 and (len(over) > 1 or (over and not self._way_out(over[0], corners))):
            middle = (start + end) // 2
            self._to(start, middle)
            self._to(middle, end)
            return
        self.plane.at = corners
        for _ in range(10 * len(over)):
            found = [f for t in over if (f := self._way_out(t, corners)) is not None]
            if not found:
                break
            self._flip(found[0])
            over = self._over(corners)
        if over:
            names = sorted({self.plane.names[i] for t in over for i in t})
            raise Stuck("these meet on the way: " + ", ".join(names))

    def _over(self, at: np.ndarray) -> list[tuple[int, int, int]]:
        """The triangles that are turned over, or flat, with the corners *at*."""
        t = np.array(self.plane.triangles())
        a, b, c = (at[t[:, n]] for n in range(3))
        size = (b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (b[:, 1] - a[:, 1]) * (c[:, 0] - a[:, 0])
        return [(int(i), int(j), int(k)) for i, j, k in t[size <= 0]]

    def _way_out(self, t: tuple[int, int, int], at: np.ndarray) -> tuple[int, int, int, int] | None:
        """The side a-c of the triangle *t* that its corner b has gone through, and the corner
        d beyond it: where a-c gives way to b-d, both triangles are the right way up."""
        for a, b, c in (t, t[1:] + t[:1], t[2:] + t[:2]):
            d = self.plane.third.get((a, c))
            if d is not None and turn(at[a], at[b], at[d]) > 0 and turn(at[b], at[c], at[d]) > 0:
                return a, b, c, d
        return None

    def _flip(self, quad: tuple[int, int, int, int]) -> None:
        a, b, c, d = quad
        for way in self.ways:
            way.word = _crossed(way, quad)
        del self.plane.third[a, c], self.plane.third[c, a]
        self.plane._add(a, b, d)
        self.plane._add(b, c, d)
        self.flips.append((side(a, c), side(b, d)))


def _crossed(way: Way, quad: tuple[int, int, int, int]) -> list[Side]:
    """The word of *way* once b-d is there in place of a-c. Within the four sides a way is
    settled by where it comes in and goes out: it is over b-d if one is on a's bank of that (-1)
    and the other on c's (1)."""
    a, b, c, d = quad
    old, new = side(a, c), side(b, d)
    banks = {side(a, b): -1, side(a, d): -1, side(b, c): 1, side(c, d): 1}
    if way.word and old not in way.word and not any(s in banks for s in way.word):
        return way.word
    at = {a: -1, b: 0, c: 1, d: 0}
    # The ends of the way and the sides it is over but a-c, each by its corners and its bank, if
    # it is one of these; and whether a-c is between it and the next.
    first, last = way.ends
    marks: list[tuple[set[int], int | None]] = [({first}, at.get(first))]
    over = [False]
    for s in way.word:
        if s == old:
            over[-1] = True
        else:
            marks.append(({*s}, banks.get(s)))
            over.append(False)
    marks.append(({last}, at.get(last)))
    out: list[Side] = []
    for n, ((p, m), (q, k)) in enumerate(zip(marks, marks[1:], strict=False)):
        within = over[n] or p | q <= {a, b, c} or p | q <= {a, c, d}
        if within and m and k and m != k:
            out.append(new)
        if n < len(marks) - 2:
            x, y = q
            out.append(side(x, y))
    return reduced(out, way.ends)
