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

    def word(self, way: Sequence[XY]) -> list[Over]:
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
    """A way that is carried along with the triangles. An end that is a via is the number of
    that via among the loose points, and *ends* has None there."""

    ends: tuple[End, End]
    loose: tuple[int | None, int | None]
    word: list[Side]


@dataclass
class Carried:
    """The triangles of *plane* and the *ways* over them, as everything moves. *at* gives, for
    a time from 0 to ``STEPS``, where the corners and the loose points are."""

    plane: Plane
    ways: list[Way]
    at: Callable[[int], tuple[np.ndarray, np.ndarray]]
    inside: list[tuple[int, int, int]] = field(default_factory=list)  # each loose point's triangle
    flips: list[tuple[Side, Side]] = field(default_factory=list)

    def run(self) -> None:
        _, loose = self.at(0)
        self.inside = [self.plane.triangle_at(p) for p in loose]
        for t in range(0, STEPS, COARSE):
            self._to(t, t + COARSE)

    def _to(self, start: int, end: int) -> None:
        corners, loose = self.at(end)
        last = end - start == 1
        over = self._over(corners)
        if len(over) > 1 and not last:
            return self._halves(start, end)
        flips = [self._way_out(t, corners) for t in over]
        if None in flips and not last:
            return self._halves(start, end)
        if not over and not last and any(self._steps(n, p, corners) > 1
                                         for n, p in enumerate(loose)):  # fmt: skip
            return self._halves(start, end)
        self.plane.at = corners
        for _ in range(10 * len(over)):
            if not (over := self._over(corners)):
                break
            found = [f for t in over if (f := self._way_out(t, corners)) is not None]
            if not found:
                break
            self._flip(found[0], loose)
        if over := self._over(corners):
            names = sorted({self.plane.names[i] for t in over for i in t})
            raise Stuck("these meet on the way: " + ", ".join(names))
        for n, p in enumerate(loose):
            self._walk(n, p)

    def _halves(self, start: int, end: int) -> None:
        middle = (start + end) // 2
        self._to(start, middle)
        self._to(middle, end)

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

    def _flip(self, quad: tuple[int, int, int, int], loose: np.ndarray) -> None:
        a, b, c, d = quad
        old, new = side(a, c), side(b, d)
        faces = ({a, b, c}, {a, c, d})
        at = self.plane.at

        def bank(p: Sequence[int]) -> int:
            return -1 if (turn(at[b], at[d], p) > 0) == (turn(at[b], at[d], at[a]) > 0) else 1

        banks = {n: bank(loose[n]) for n, t in enumerate(self.inside) if set(t) in faces}
        for way in self.ways:
            way.word = self._crossed(way, quad, banks)
        del self.plane.third[a, c], self.plane.third[c, a]
        self.plane._add(a, b, d)
        self.plane._add(b, c, d)
        for n, b_or in banks.items():
            self.inside[n] = (a, b, d) if b_or < 0 else (b, c, d)
        self.flips.append((old, new))

    def _crossed(self, way: Way, quad: tuple[int, int, int, int], banks: dict[int, int]
                 ) -> list[Side]:  # fmt: skip
        """The word of *way* once b-d is there in place of a-c. Within the four sides a way is
        settled by where it comes in and goes out: it is over b-d if those are on two banks of
        it, a's (-1) and c's (1)."""
        a, b, c, d = quad
        old, new = side(a, c), side(b, d)
        within = {old: 0, side(a, b): -1, side(a, d): -1, side(b, c): 1, side(c, d): 1}
        if way.word and not any(s in within for s in way.word):
            return way.word

        def end(n: int) -> int | None:
            """The bank of an end: 0 on b or d, None if it is not here."""
            corner, loose = way.ends[n], way.loose[n]
            if loose is not None:
                return banks.get(loose)
            return {a: -1, c: 1, b: 0, d: 0}.get(corner) if corner is not None else None

        marks: list[tuple[Side | None, int | None]] = [(None, end(0))]
        marks += [(s, within.get(s)) for s in way.word if s != old]
        marks.append((None, end(1)))
        # Between two marks the way is in one triangle, or in both of these if it was over a-c.
        out: list[Side] = []
        for n, ((s0, m0), (s1, m1)) in enumerate(zip(marks, marks[1:], strict=False)):
            here = m0 is not None and m1 is not None and (
                self._together(s0, s1, way, quad) or self._was_over(way.word, old, n))  # fmt: skip
            if here and m0 and m1 and m0 != m1:
                out.append(new)
            if s1 is not None:
                out.append(s1)
        return reduced(out, way.ends)

    def _together(self, s0: Side | None, s1: Side | None, way: Way, quad: tuple[int, ...]) -> bool:
        """Whether what is between two marks was inside one of the two triangles."""
        a, b, c, d = quad
        need: set[int] = set()
        for s, n in ((s0, 0), (s1, 1)):
            if s is not None:
                need |= set(s)
            elif way.ends[n] is not None:
                need.add(way.ends[n])  # type: ignore[arg-type]
        for t in ({a, b, c}, {a, c, d}):
            loose = [way.loose[n] for s, n in ((s0, 0), (s1, 1)) if s is None]
            if need <= t and all(x is None or set(self.inside[x]) == t for x in loose):
                return True
        return False

    @staticmethod
    def _was_over(word: list[Side], old: Side, gap: int) -> bool:
        """Whether a-c was gone over in the *gap*th gap between the other sides."""
        n = 0
        for s in word:
            if s == old:
                if n == gap:
                    return True
            else:
                n += 1
        return False

    def _out_by(self, t: tuple[int, int, int], p: Sequence[int], at: np.ndarray
                ) -> tuple[int, int] | None:  # fmt: skip
        """A side of the triangle *t* that the point *p* is beyond."""
        for i, j in (t[:2], t[1:], (t[2], t[0])):
            if turn(at[i], at[j], p) < 0:
                return i, j
        return None

    def _steps(self, n: int, p: Sequence[int], at: np.ndarray) -> int:
        """How many sides the loose point *n* has to go over to be at *p*; 2 for more than 1."""
        out = self._out_by(self.inside[n], p, at)
        if out is None:
            return 0
        i, j = out
        k = self.plane.third.get((j, i))
        return 1 if k is not None and self._out_by((j, i, k), p, at) is None else 2

    def _walk(self, n: int, p: Sequence[int]) -> None:
        for _ in range(len(self.plane.third)):
            out = self._out_by(self.inside[n], p, self.plane.at)
            if out is None:
                return
            i, j = out
            self.inside[n] = (j, i, self.plane.third[j, i])
            for way in self.ways:
                if way.loose[0] == n:
                    way.word = [side(i, j), *way.word]
                if way.loose[1] == n:
                    way.word = [*way.word, side(i, j)]
                if n in way.loose:
                    way.word = reduced(way.word, way.ends)
        raise Stuck("a via cannot be found among the triangles")
