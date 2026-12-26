"""The search: take some parts out, put each back where it costs least, and keep what is better.

It starts from what pkidl's own solver finds, or from nothing. Each step picks some trouble, two
parts in one place or a wish given up, or a neighbourhood in turn. The parts of it and a few by
them are taken off the board and put back one after another, in some order, each at its cheapest
place. A row goes back as one thing, at the pitch it is said to have or closer, and a part with
others by it can go as a block with them. The result is kept if it is better, or a little worse
early on. Two parts that keep getting in each other's way cost more each time, so that one of them
gives way in the end.

Every choice comes from the steps taken and a generator with a fixed seed: no clock, no order of a
set. The same source and outline give the same places.
"""

from __future__ import annotations

import math
from collections.abc import Iterator
from dataclasses import dataclass
from itertools import product

import numpy as np
from floor import HARD, MUST, Floor, Spots, Way
from wishes import TURNS, At, Body, Wish

from pkidl.circuit import natural
from pkidl.intent import Edge, Row
from pkidl.placement import _SIDE, Solution, _lies

STEPS = 8000  # places looked for, in all
LEGS = 3  # searches from other starts, the best of which is carried on
WARM, COLD = 120.0, 2.0  # points a step may be worse by, at first and at last
DEEP, DEAR = 6, 4000.0  # steps after one that is worse, where it is no worse than so much
HARDER = 1.25  # what a clash costs more each time it is still there
SEED = 1
SHAKEN = 0.4  # of the parts, how many are put down afresh for another floorplan like one


@dataclass
class Found:
    """What a search ended with: the places, how many things that must hold do not, the points of
    it, and how many places were looked for."""

    spots: Spots
    bad: int
    cost: float
    steps: int


class Search:
    def __init__(self, floor: Floor, steps: int = STEPS, seed: int = SEED) -> None:
        self.f, self.steps = floor, steps
        self.rng = np.random.default_rng(seed)
        said = floor.said
        self.rows = [r for r in said.rows if all(p.ref in said.turns for p in r.parts)]
        self.row_of: dict[str, Row] = {}
        for row in self.rows:
            for p in row.parts:
                self.row_of.setdefault(p.ref, row)
        # What is by what: the parts that are near a part, or in a row beside it, go with it.
        self.by: dict[str, list[str]] = {}
        placed_by: dict[str, str] = {}
        for w in said.wishes:
            if w.kind in ("near", "beside", "mates"):
                for ref in w.refs[:-1]:
                    if w.refs[-1] in said.turns:
                        placed_by.setdefault(ref, w.refs[-1])
        for ref, (by, _) in said.tied.items():
            if ref in floor.refs and by in floor.refs:
                placed_by[ref] = by
        for ref, by in placed_by.items():
            self.by.setdefault(by, []).append(ref)
        self.placed_by = placed_by
        self.depth = {ref: self._depth(ref) for ref in floor.refs}

    def _depth(self, ref: str) -> int:
        seen = [ref]
        while (up := self.placed_by.get(seen[-1])) is not None and up not in seen:
            seen.append(up)
        return len(seen) - 1

    def family(self, ref: str) -> list[str]:
        """*ref* and every part that is by it, or by one that is."""
        out = [ref]
        for r in out:
            out += [q for q in self.by.get(r, []) if q not in out]
        return out

    # The ways to put things down

    def singles(self, ref: str) -> Iterator[Way]:
        for rot in self.f.said.turns[ref]:
            yield Way(((ref, 0, 0, rot),))

    def tied(self, ref: str, spots: Spots) -> Iterator[Way]:
        """*ref* with each part that is held to where it is and is not placed."""
        f = self.f
        some = [r for r, (by, _) in f.said.tied.items()
                if by == ref and r not in spots and r in f.refs]  # fmt: skip
        for turns in product(f.said.turns[ref], *(f.said.turns[r] for r in some)):
            its = At(f.body(ref, turns[0]), turns[0], 0, 0)
            parts = [(ref, 0, 0, turns[0])]
            for r, rot in zip(some, turns[1:], strict=True):
                x, y = f.said.tied[r][1](At(f.body(r, rot), rot, 0, 0), its)
                parts.append((r, x, y, rot))
            yield Way(tuple(parts))

    def block(self, refs: list[str], spots: Spots) -> Iterator[Way]:
        """*refs* as they are to each other, turned each way."""
        x, y, _ = spots[refs[0]]
        for turn in TURNS:
            parts = []
            for r in refs:
                a, b, rot = spots[r][0] - x, spots[r][1] - y, (spots[r][2] + turn) % 360
                a, b = {0: (a, b), 90: (b, -a), 180: (-a, -b), 270: (-b, a)}[turn]
                parts.append((r, a, b, rot))
            if all(p[3] in self.f.said.turns[p[0]] for p in parts):
                yield Way(tuple(parts))

    def couples(self, ref: str, by: str) -> Iterator[Way]:
        """*ref* on each side of the part it is by, just clear of it, the two turned each way."""
        f = self.f
        aims = [w for w in f.said.of[ref] if w.refs[:2] == (ref, by) and w.kind == "near"]
        for its, mine in product(f.said.turns[by], f.said.turns[ref]):
            a, b = At(f.body(ref, mine), mine, 0, 0), At(f.body(by, its), its, 0, 0)
            rows = [r for r in f.pair(ref, mine, by, its).tolist() if r[4] <= HARD]
            to = [w.aim(ref, a, lambda r, b=b: b) for w in aims[:1]]
            for i in (0, 1):  # along the other way it is level with what it is near
                level = to[0][1 - i][0] if to else b.mid(1 - i) - a.mid(1 - i)
                by_it = [r for r in rows if r[1 - i] < level < r[3 - i]]
                for v in (min((r[i] for r in by_it), default=0),
                          max((r[i + 2] for r in by_it), default=0)):  # fmt: skip
                    x, y = (round(v), round(level)) if i == 0 else (round(level), round(v))
                    yield Way(((by, 0, 0, its), (ref, x, y, mine)))

    def ranks(self, row: Row) -> Iterator[Way]:
        """A row, turned each way it may be, at its pitch and closer."""
        f, k = self.f, self.f.k
        lies, refs = _lies(row), [p.ref for p in row.parts]
        axis = 0 if lies in (Edge.TOP, Edge.BOTTOM) else 1
        natural_turn = {r: k._lie(r, lies) for r in refs}
        i, out = _SIDE[row.along if row.along is not None else row.toward]  # type: ignore[index]
        for turn in (0, 180, 90, 270):
            rots = {}
            for r in refs:
                own = f.said.turns[r]
                rots[r] = own[0] if len(own) == 1 else (natural_turn[r] + turn) % 360
            bodies = [f.body(r, rots[r]) for r in refs]
            lo = [b.box[axis] for b in bodies]
            size = [b.box[axis + 2] - b.box[axis] for b in bodies]
            if row.along is not None:
                across = [f.said.line(r, b, row.along, row.inset, False)
                          for r, b in zip(refs, bodies, strict=True)]  # fmt: skip
            else:
                across = [-b.box[(i + 2) % 4] for b in bodies]
            # The least each part's outline may start past the one's before it.
            least = [0]
            for a, b in zip(refs, refs[1:], strict=False):
                n = refs.index(a)
                rows = f.pair(b, rots[b], a, rots[a])
                d = across[n + 1] - across[n]
                need = [r[axis + 2] for r in rows.tolist()
                        if r[4] <= HARD and r[1 - axis] < d < r[3 - axis]]  # fmt: skip
                need.append(lo[n] + size[n] - lo[n + 1])
                least.append(math.ceil(max(need)) + lo[n + 1] - lo[n])
            for starts in self._pitches(row, axis, lo, size, least):
                parts = []
                for r, start, b, c in zip(refs, starts, bodies, across, strict=True):
                    v = start - b.box[axis]
                    parts.append((r, c, v, rots[r]) if axis else (r, v, c, rots[r]))
                yield Way(tuple(parts))
                if row.along is None and len(refs) > 3:
                    yield self._folded(parts, bodies, axis, i, out)

    def _folded(self, parts: list[tuple[str, int, int, int]], bodies: list[Body], axis: int, i: int,
                out: int) -> Way:  # fmt: skip
        """A row beside a part in two ranks: the second half stands behind the first."""
        half = (len(parts) + 1) // 2
        deep = max(b.box[(i + 2) % 4 if out < 0 else i] - b.box[i if out < 0 else (i + 2) % 4]
                   for b in bodies[:half])  # fmt: skip
        off = [0, 0]
        off[axis] = parts[0][1 + axis] - parts[half][1 + axis]
        off[1 - axis] = out * (deep + round(self.f.k.bodies_apart) + 300_000)
        return Way((*parts[:half], *((r, x + off[0], y + off[1], rot)
                                     for r, x, y, rot in parts[half:])))  # fmt: skip

    def _pitches(self, row: Row, axis: int, lo: list[int], size: list[int],
                 least: list[int]) -> Iterator[list[int]]:  # fmt: skip
        """Where the outline of each part of a row starts, at the pitch said, and closer."""
        n = len(size)
        tight = [0]
        for i in range(1, n):
            tight.append(tight[-1] + least[i])
        if row.pitch == "even":
            a, b = self.f.k._run(row)
            gap = (b - a - sum(size)) // (n + 1)
            wide = [a + gap * (i + 1) + sum(size[:i]) for i in range(n)]
        elif row.pitch is not None:
            step = row.pitch.nm  # type: ignore[union-attr]
            mids = [i * step for i in range(n)]
            wide = [m - s // 2 for m, s in zip(mids, size, strict=True)]
        else:
            step = max((least[i] + (size[i] - size[i - 1]) // 2 for i in range(1, n)), default=0)
            first = [i * step - s // 2 for i, s in enumerate(size)]
            yield first
            for room in (0.3, 0.8):
                yield [v + i * round(room * 1e6) for i, v in enumerate(first)]
            return
        fits = all(wide[i] - wide[i - 1] >= least[i] for i in range(1, n))
        if fits:
            yield wide
        for share in (0.7, 0.4, 0.0) if fits else (0.0,):
            yield [round(tight[i] + share * (wide[i] - wide[0] - tight[i])) for i in range(n)]

    # Putting parts back

    def put(self, refs: list[str], spots: Spots, alone: bool = False) -> Spots:
        """*spots* with *refs* put down after one another, each where it costs least."""
        spots = dict(spots)
        todo = list(refs)
        while todo:
            ref = todo.pop(0)
            row = self.row_of.get(ref)
            if row is not None and not alone:
                mates = [p.ref for p in row.parts]
                if all(m not in spots for m in mates):
                    found = self.f.best(self.ranks(row), spots)
                    if found is not None and found[0] < 2 * MUST:
                        spots.update(found[1])
                        todo = [r for r in todo if r not in mates]
                        continue
            found = self.f.best(self.tied(ref, spots), spots)
            if found is not None:
                spots.update(found[1])
                todo = [r for r in todo if r not in found[1]]
        return spots

    def order(self, refs: list[str], first: list[str] = [], loose: float = 0.0  # noqa: B006
              ) -> list[str]:  # fmt: skip
        """The order parts are put back in: what others are by before those, and large before
        small, with *first* before all and some chance the *loose*r it is."""
        by = {r: self.rng.normal() * loose for r in sorted(refs, key=natural)}

        def key(ref: str) -> tuple:
            size = math.log(self.f.size[ref] + 1)
            return (ref not in first, 1.6 * self.depth[ref] - 0.5 * size + by[ref], natural(ref))

        return sorted(refs, key=key)

    def near(self, refs: list[str], spots: Spots, n: int) -> list[str]:
        """The *n* parts of *spots* whose outlines are nearest any of *refs*."""
        some = [self.f.at(spots, r) for r in refs if r in spots]
        if not some:
            return []

        def far(ref: str) -> float:
            a = self.f.at(spots, ref)
            return min(
                max(a.side(0) - b.side(2), b.side(0) - a.side(2), 0)
                + max(a.side(1) - b.side(3), b.side(1) - a.side(3), 0)
                for b in some
            )

        rest = [r for r in spots if r not in refs]
        return sorted(rest, key=lambda r: (far(r), natural(r)))[:n]

    # The steps

    def start(self) -> Spots:
        """What pkidl's own solver finds, one part after another, and the rest put to it."""
        k = self.f.k
        spots: Spots = {} if self.given is None else {
            r: (p.x.nm, p.y.nm, int(p.rot)) for r, p in self.given.poses.items()
            if r not in k.held and p.rot in self.f.said.turns[r]
            and p.back == self.f.said.back[r]}  # fmt: skip
        for r in [r for r in spots if not self.f.alone(r, spots[r])]:
            del spots[r]
        return self.put(self.order([r for r in self.f.refs if r not in spots]), spots)

    given: Solution | None = None  # what pkidl's own solver finds

    def run(self) -> Found:
        """Several searches, each from another start, and then the best of them carried on."""
        f, each = self.f, self.steps // (LEGS + 1)
        given = self.start() if self.given is not None else None
        found = []
        for n in range(LEGS):
            start = given if given is not None and n == 0 else (
                self.put(self.order(f.refs, loose=0.5 * n), {}))  # fmt: skip
            found.append(self._leg(start, f.steps + each, WARM))
        best = min(range(len(found)), key=lambda n: found[n][1])
        spots, cost = self._leg(found[best][0], max(self.steps, f.steps + each), WARM / 4)
        spots, cost = self._settled(spots, cost)
        return Found(spots, *cost, f.steps)

    def another(self, spots: Spots) -> Found:
        """A floorplan like *spots* and not the same: some of it is taken out and put back."""
        f = self.f
        some = [r for r in f.refs if self.rng.random() < SHAKEN]
        start = self.put(self.order(some, loose=1.5), {r: s for r, s in spots.items()
                                                       if r not in some})  # fmt: skip
        found, cost = self._leg(start, f.steps + self.steps // (LEGS + 1), WARM / 4)
        found, cost = self._settled(found, cost)
        return Found(found, *cost, f.steps)

    def _leg(self, now: Spots, until: int, warm: float) -> tuple[Spots, tuple[int, float]]:
        """The best found from *now* on, by the time so many places have been looked for."""
        f, first = self.f, self.f.steps
        cost = f.cost(now)
        best, best_cost = now, cost
        tried: dict[object, int] = {}
        turn = 0
        while f.steps < until:
            turn += 1
            share = (f.steps - first) / max(until - first, 1)
            heat = warm * (COLD / warm) ** share * self.rng.random()
            fixed: set[str] = set()
            new = self._step(now, turn, tried, fixed)
            if new is None:
                f.steps += 1
                continue
            got = f.cost(new)
            # What is worse at first may be better once what it upset has settled.
            for n in range(DEEP if got[1] < cost[1] + DEAR else 0):
                if got[1] < cost[1] + heat:
                    break
                again = self._step(new, 4 * n, {}, fixed)
                if again is not None and (then := f.cost(again))[1] < got[1]:
                    new, got = again, then
            if got < best_cost:
                best, best_cost = new, got
            if self._weighed(new, got) < self._weighed(now, cost) + heat:
                now, cost = new, got
            for pair in map(frozenset, f.clashes(now)):
                f.weights[pair] = min(f.weights.get(pair, 1.0) * HARDER, 8.0)
            if turn % 60 == 0 and cost > best_cost:
                now, cost = best, best_cost
                f.weights.clear()
        f.weights.clear()
        return best, best_cost

    def _weighed(self, spots: Spots, cost: tuple[int, float]) -> float:
        extra = sum(self.f.weights.get(frozenset(p), 1.0) - 1 for p in self.f.clashes(spots))
        return cost[1] + 2000 * extra

    def _trouble(self, spots: Spots) -> list[tuple[object, list[str], float]]:
        """What is wrong with a placement, worst first: what it is, its parts, its points."""
        f = self.f
        out: list[tuple[object, list[str], float]] = [
            (frozenset(p), [r for r in p if r in spots], 2000.0) for p in f.clashes(spots)
        ]
        out += [(r, [r], 6000.0) for r in f.refs if r not in spots]
        for w, short in f.broken(spots):
            points = float(f.points(w, short))
            out.append((w, [r for r in w.refs if r in f.said.turns], points))
        return out

    def _step(self, now: Spots, turn: int, tried: dict[object, int],
              fixed: set[str]) -> Spots | None:  # fmt: skip
        """*now* with something done about it. *fixed* is what stays, and what this step was
        for is put to it."""
        f, rng = self.f, self.rng
        kind = turn % 6
        trouble = self._trouble(now) if kind < 4 else []
        trouble = [t for t in trouble if not fixed or not fixed.issuperset(t[1])]
        if kind == 5 or (kind == 4 and not self.by):
            # A neighbourhood, whatever is wrong with it.
            seed = f.refs[int(rng.integers(len(f.refs)))]
            some = [seed, *self.near([seed], now, int(rng.integers(2, 7)))]
            return self._again(some, [], now)
        if kind == 4:
            heads = sorted(self.by, key=natural)
            head = heads[int(rng.integers(len(heads)))]
            return self._shift(head, now)
        if not trouble:
            seed = f.refs[int(rng.integers(len(f.refs)))]
            return self._again([seed, *self.near([seed], now, int(rng.integers(1, 5)))], [], now)
        # What costs most, and has been tried the least.
        what, refs, _ = max(trouble, key=lambda t: t[2] / (1 + tried.get(t[0], 0)) ** 1.2)
        n = tried[what] = tried.get(what, 0) + 1
        if kind == 3:
            some = [r for r in refs if r in now and self.placed_by.get(r) in now
                    and self.placed_by[r] not in fixed]  # fmt: skip
            if some:
                ref = some[n % len(some)]
                fixed |= {ref, self.placed_by[ref]}
                return self._moved(list(self.couples(ref, self.placed_by[ref])), now, fixed)
            if refs[0] in self.by:
                return self._shift(refs[0], now)
        if isinstance(what, Wish) and n % 2:
            # What is where it would go, were it alone with what it is placed by.
            rest = {r: s for r, s in now.items() if r in self.wanted(refs)}
            there = self.put(refs, rest)
            hit = [r for p in f.clashes({**now, **there}) for r in p if r in now and r not in refs]
            some = [*hit, *self.near(refs, {**now, **there}, int(rng.integers(0, 2 + min(n, 7))))]
            some = [r for r in some if r not in fixed]
            fixed.update(refs)
            return self._again(list(dict.fromkeys([*refs, *some])), refs, now, whole=True)
        few = [r for r in refs if r in now] or refs
        by = [self.placed_by[r] for r in refs if self.placed_by.get(r) in now]
        refs = [r for r in refs if r not in fixed]
        around = self.near(few + by[:1] if few[0] not in now else few, now,
                           int(rng.integers(0, 3 + min(n, 9))))  # fmt: skip
        around = [r for r in around if r not in fixed]
        return self._again(list(dict.fromkeys([*refs, *around])), refs if n % 3 else [], now)

    def wanted(self, refs: list[str]) -> set[str]:
        """The parts that *refs* are placed by."""
        return {q for r in refs for w in self.f.said.of[r] if w.refs[0] in refs
                for q in w.refs if q not in refs}  # fmt: skip

    def _again(self, refs: list[str], first: list[str], now: Spots, whole: bool = False) -> Spots:
        """*now* with *refs* taken out and put back."""
        out: list[str] = []
        whole = self.rng.random() < 0.7 or whole
        for r in refs:
            row = self.row_of.get(r)
            out += [r] if row is None or not whole else [p.ref for p in row.parts]
            if self.rng.random() < 0.3 and len(self.family(r)) < 9:
                out += self.family(r)
        out = list(dict.fromkeys(out))
        rest = {r: s for r, s in now.items() if r not in out}
        return self.put(self.order(out, first, 1.0), rest, alone=not whole)

    def _shift(self, head: str, now: Spots) -> Spots | None:
        """A part and all that is by it, moved as one, and what it lands on put back."""
        block = [r for r in self.family(head) if r in now]
        if head not in now:
            return None
        return self._moved(list(self.block(block, now)), now, set(block))

    def _moved(self, ways: list[Way], now: Spots, block: set[str]) -> Spots | None:
        """*now* with a group put where it costs least, and what it lands on put back."""
        found = self.f.best(ways, now)
        if found is None:
            return None
        new = {**now, **found[1]}
        hit = [r for p in self.f.clashes(new) for r in p if r in new and r not in block]
        return self._again(list(dict.fromkeys(hit))[:8], [], new) if hit else new

    def _settled(self, spots: Spots, cost: tuple[int, float]) -> tuple[Spots, tuple[int, float]]:
        """The placement with each part, and each block, looked at once more by itself."""
        for _ in range(3):
            was = cost
            for ref in self.order(self.f.refs):
                if ref not in spots:
                    continue
                rest = {r: s for r, s in spots.items() if r != ref}
                found = self.f.best(self.singles(ref), rest)
                for new in [] if found is None else [{**rest, **found[1]}]:
                    if (got := self.f.cost(new)) < cost:
                        spots, cost = new, got
            if cost == was:
                break
        return spots, cost
