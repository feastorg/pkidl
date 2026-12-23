"""Part B: where every part goes when some parts and an edge move, and how the strands then go.

``python experiments/topology/move.py NAME [--by MM]`` solves a move of ``moves.toml`` on paper. It
writes the plan and a board with no new track in it, for looking at, and exits with 0, or with 1
where there is no answer within the limits, and says what stands in the way. ``README.md`` has the
method.
"""

from __future__ import annotations

import argparse
import math
import sys
from collections import Counter, defaultdict
from collections.abc import Iterator
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, replace
from itertools import islice, permutations
from multiprocessing import get_context

import numpy as np
from compact import FIXED, Demand, Loop, least
from copper import NM, XY, load
from lay import Laid, lay
from paper import Move, Paper, keeper
from plan import loose, write
from sketch import Gap

from pkidl.circuit import Pin, natural
from pkidl.keep import _Keeper
from pkidl.placement import Pose, _moved, _overlap, _turned
from pkidl.units import Length

AT_ONCE = 8  # placements worked out side by side; their number is part of the answer's order
MOST = 48  # placements, before it is given up
MORE = 16  # and once there is an answer, so many more
AWAY = NM  # a place that failed is not tried again nearer than this
MARGIN = 1.0  # millimetres that a capacitor's loop may grow by without its counting as harm
PULSED = ("U", "IC", "Q", "Y", "L")  # parts that draw current in pulses, or keep it swinging
AXES = 8  # how often the two axes are taken in turn
SPREAD = 2.0  # millimetres: a placement so much further off may have the shorter track
EASE = 30_000  # nanometres: a gap that is opened gets so much more, or no track at 45 degrees fits
STILL = 10_000  # nanometres: a shift less than this is none
GRID = 250_000  # nanometres: the grid a part looks for a place on
FAR = 15_000_000  # nanometres: how far off a place that keeps what is said is looked for
ORDERS = 24  # how many orders the parts are placed in

Rank = tuple[int, int, int, float]


def clear(k: _Keeper, ref: str, pose: Pose, of: set[str]) -> bool:
    """Whether *ref* is clear of the parts *of*, the edge and the holes, there. What was no further
    from another *beside* it on a finished board may be so again."""
    some = getattr(k, "beside", {})
    of = {o for o in of if (ref, o) not in some or o not in k.poses or some[ref, o] != (
        pose.x.nm - k.poses[o].x.nm, pose.y.nm - k.poses[o].y.nm, pose.rot, k.poses[o].rot)
        } if some else of  # fmt: skip
    turned = _turned(k.shapes[ref], pose.rot, pose.back)
    x, y = pose.x.nm, pose.y.nm
    return k._clear(ref, _moved(turned.box, x, y), pose.back, turned.through, of, True,
                    (turned, x, y))  # fmt: skip


def units(k: _Keeper, refs: set[str]) -> list[tuple[str, ...]]:
    """*refs*, those of one row together: they move as one."""
    return sorted({tuple(r for r in k.units[ref] if r in refs) for ref in refs})


def places(k: _Keeper, unit: tuple[str, ...], done: set[str]):
    """Where *unit* is clear of the parts *done*, the nearest to where it was first."""
    x0, y0, x1, y1 = k.board
    n = max(x1 - x0, y1 - y0) // GRID
    steps = np.arange(-n, n + 1) * GRID
    dx, dy = (a.ravel() for a in np.meshgrid(steps, steps))
    turns = (0, 90, 180, 270) if len(unit) == 1 else (0,)
    found = []
    for turn in turns:
        ok = np.ones(dx.shape, dtype=bool)
        for ref in unit:
            was = k.poses[ref]
            a = _moved(_turned(k.shapes[ref], (was.rot + turn) % 360, was.back).box, was.x.nm,
                       was.y.nm)  # fmt: skip
            ok &= (a[0] + dx >= x0) & (a[1] + dy >= y0) & (a[2] + dx <= x1) & (a[3] + dy <= y1)
            for other in done:  # by the outlines alone, which is most of it
                b = k._box(other) if other not in k.held else k._outer_box(other)
                ok &= ((a[2] + dx <= b[0]) | (a[0] + dx >= b[2])
                       | (a[3] + dy <= b[1]) | (a[1] + dy >= b[3]))  # fmt: skip
        found += [(int(dx[i]) ** 2 + int(dy[i]) ** 2, turn, int(dx[i]), int(dy[i]))
                  for i in np.flatnonzero(ok)]  # fmt: skip
    for far, turn, x, y in sorted(found):
        poses = {}
        for ref in unit:
            was = k.poses[ref]
            poses[ref] = Pose(Length(was.x.nm + x), Length(was.y.nm + y), (was.rot + turn) % 360,
                              was.back)  # fmt: skip
        if all(clear(k, ref, pose, done) for ref, pose in poses.items()):
            yield far, poses


@dataclass(frozen=True)
class Try:
    """One placement to work out. *avoid* has the places that failed, by part."""

    poses: tuple[tuple[str, Pose], ...]  # of the parts that are not where the old board has them
    put: tuple[tuple[str, XY], ...] = ()  # vias that go elsewhere
    order: tuple[tuple[str, ...], ...] = ()
    avoid: tuple[tuple[str, Pose], ...] = ()
    why: tuple[tuple[str, str], ...] = ()  # for what a part or via had to go that need not have


class Solver:
    reach = FAR

    def __init__(self, move: Move) -> None:
        self.move = move
        self.paper = self._paper()
        self.k = k = self._keeper()
        self.start = dict(k.poses)
        self.was = self._was()
        self.others = set(k.poses) - set(move.about)
        about = {r for r in move.about if r in k.poses}
        self.must = {r for r in self.others if not clear(k, r, k.poses[r], about)}
        self.stuck = [f"{r} is not clear of {', '.join(on)}" for r in sorted(about, key=natural)
                      if r not in k.held and (on := self.on(r, about))]  # fmt: skip
        self.limit = len(self.must) + 1 if move.limit is None else move.limit
        self.pads: dict[tuple, list] = {}
        self.pins = {r: self._pins(r) for r in k.poses}
        self.before = {r: self._loop(r, self.was) for r in sorted(self.others | about)}
        self.pulsed = {r for r in k.poses if self._pulsed(r)}
        self.found: dict[tuple, tuple[list, Iterator]] = {}
        self.nowhere = ""  # what last had no place
        self.odd: set[str] = set()  # what is not clear of all where it is, and may stay so
        self.fits: list[tuple[Try, Laid]] = []  # all placements that do, the best first

    def _keeper(self) -> _Keeper:
        return keeper(self.move)

    def _was(self) -> dict[str, Pose]:
        """Where every part was before the move."""
        some = any(self.move.by)
        return dict((keeper(replace(self.move, shifts=())) if some else self.k).poses)

    def _paper(self) -> Paper:
        return Paper.of(load(self.move.start / "before.kicad_pcb"))

    def on(self, ref: str, of: set[str] | None = None) -> list[str]:
        """What of the parts that the move is about, or *of*, *ref* is not clear of where it was,
        and whether that is so of the board by itself."""
        k, pose = self.k, self.start[ref]
        some = {r for r in self.move.about if r in k.poses} if of is None else of
        out = [
            r
            for r in sorted(some - {ref}, key=natural)
            if _overlap(self._around(ref), self._around(r))
        ] or [  # fmt: skip
            r for r in sorted(some - {ref}, key=natural) if not clear(k, ref, pose, {r})
        ]
        edge = not clear(k, ref, pose, set())
        return ["the board's edge or a hole in it", *out] if edge else out

    def _around(self, ref: str) -> tuple[int, int, int, int]:
        p = self.start[ref]
        return _moved(_turned(self.k.shapes[ref], p.rot, p.back).box, p.x.nm, p.y.nm)

    # What a placement is worth

    def _pins(self, ref: str) -> tuple[str, list[str]] | None:
        """If *ref* is a capacitor between a supply and the ground: the supply, and the parts whose
        pins on it are what it is for. That is the one the source puts it by, or else the chips
        and transistors, or else whatever is no capacitor or resistor."""
        k = self.k
        nets = [str(net) for net in k.nets[ref].values() if net is not None]
        if not ref.startswith("C") or len(nets) != 2 or len({*nets, self.move.ground}) != 2:
            return None
        (supply,) = {*nets} - {self.move.ground}
        on = [
            r
            for r in sorted(k.poses, key=natural)
            if r != ref and supply in map(str, k.nets[r].values()) and r[0] not in "CR"
        ]
        said = {s.near.part.ref if isinstance(s.near, Pin) else s.near.ref
                for s in k.asks.get(ref, []) if s.near is not None}  # fmt: skip
        for some in ([r for r in on if r in said],
                     [r for r in on if r.startswith(("U", "IC", "Q"))], on):  # fmt: skip
            if some:
                return supply, some
        return None

    def _pulsed(self, ref: str) -> bool:
        """Whether the loop of the capacitor *ref* carries the pulses of a chip, a transistor, a
        crystal or a coil. One between the ground and a net with none of those on it, as at a
        connector or on its shield, is a filter for what goes along the cable: it is better near
        too, but a millimetre of its loop is worth no more than one of track."""
        pins = self.pins[ref]
        return pins is not None and any(
            pins[0] in map(str, self.k.nets[r].values())
            for r in self.k.poses
            if r.startswith(PULSED)
        )

    def _longer(self, ref: str, poses: dict[str, Pose]) -> int:
        """By how many millimetres, begun, the loop of *ref* is longer than before past the
        margin."""
        was, now = self.before.get(ref), self._loop(ref, poses)
        if not was or not now:
            return 0
        return max(math.ceil(now[0] - was[0] - MARGIN - 1e-6), 0)

    def _pads(self, ref: str, pose: Pose, net: str) -> list[tuple[str, tuple[int, int]]]:
        key = (ref, pose, net)
        if key not in self.pads:
            t = _turned(self.k.shapes[ref], pose.rot, pose.back)
            self.pads[key] = [(f"{ref}.{n}", (x + pose.x.nm, y + pose.y.nm)) for n, x, y in t.pads
                              if str(self.k.nets[ref].get(n)) == net]  # fmt: skip
        return self.pads[key]

    def _loop(self, ref: str, poses: dict[str, Pose]) -> tuple[float, str] | None:
        """How far the two pads of a capacitor are, in millimetres, from the pin it is for and
        from that part's nearest ground, added up, and which pin that is."""
        if self.pins[ref] is None:
            return None
        (supply, some), net = self.pins[ref], self.move.ground
        ((_, at), *_), ((_, ground), *_) = (self._pads(ref, poses[ref], n) for n in (supply, net))
        out = []
        for r in some:
            grounds = [math.dist(ground, g) for _, g in self._pads(r, poses[r], net)]
            out += [((math.dist(at, pin) + min(grounds, default=0)) / NM, name)
                    for name, pin in self._pads(r, poses[r], supply)]  # fmt: skip
        return min(out)

    def harm(self, poses: dict[str, Pose]) -> int:
        """How much longer than before the loops are that carry pulses."""
        return sum(self._longer(r, poses) for r in self.before if r in self.pulsed)

    def filters(self, poses: dict[str, Pose]) -> int:
        """How much longer than before the loops are that only filter."""
        return sum(self._longer(r, poses) for r in self.before if r not in self.pulsed)

    def given_up(self, poses: dict[str, Pose]) -> list[tuple[str, str]]:
        k = self.k
        was, k.poses = k.poses, poses
        try:
            return [(r, p) for r in sorted(poses, key=natural) if r not in k.held
                    for p in self.breaks(r)]  # fmt: skip
        finally:
            k.poses = was

    def breaks(self, ref: str) -> list[str]:
        """What is said of *ref* that does not hold where it is: of its turn, and of its place."""
        k = self.k
        out = [k._breaks(ref)]
        rot = k.poses[ref].rot
        if out[0] is not None and rot not in k._rots(ref):
            turns = k._rots
            k._rots = lambda r: (rot,) if r == ref else turns(r)  # type: ignore[method-assign]
            out.append(k._breaks(ref))
            del k._rots
        return list(dict.fromkeys(str(p) for p in out if p is not None))

    def moved(self, poses: dict[str, Pose]) -> list[str]:
        return [r for r in sorted(self.others, key=natural) if poses[r] != self.start[r]]

    def rank(self, one: Try) -> Rank:
        poses = {**self.start, **dict(one.poses)}
        some = self.moved(poses)
        far = sum(math.dist((poses[r].x.nm, poses[r].y.nm),
                            (self.start[r].x.nm, self.start[r].y.nm)) for r in some)  # fmt: skip
        far = round(far / NM + self.filters(poses), 3)
        return self.harm(poses), len(self.given_up(poses)), len(some), far

    def holds(self, poses: dict[str, Pose]) -> bool:
        """Whether nothing that has to be is broken."""
        k = self.k
        was, k.poses = k.poses, poses
        try:
            return all(clear(k, r, poses[r], set(poses)) for r in poses if r not in k.held
                       and not (r in self.odd and poses[r] == self.start[r]))  # fmt: skip
        finally:
            k.poses = was

    def lay(self, poses: dict[str, Pose], put: dict[str, XY]) -> Laid:
        return lay(self.paper, self.move, poses, put)

    # Placements

    def _places(self, unit: tuple[str, ...], stay: frozenset[str]) -> Iterator[tuple[int, dict]]:
        """As ``fewest.places`` among the parts that *stay*, and remembered."""
        key = (unit, stay)
        if key not in self.found:
            self.found[key] = ([], places(self.k, unit, set(stay)))
        seen, more = self.found[key]
        n = 0
        while True:
            if n == len(seen):
                if (one := next(more, None)) is None:
                    return
                seen.append(one)
            yield seen[n]
            n += 1

    def place(self, order: tuple[tuple[str, ...], ...], avoid: tuple[tuple[str, Pose], ...]
              ) -> Try | None:  # fmt: skip
        """Each unit of *order* in turn in the nearest place where all that is said of it holds
        and its loop is no longer, or else the nearest where most of that does."""
        k, self.k.poses = self.k, dict(self.start)
        ours = {r for unit in order for r in unit}
        stay, done = frozenset(set(k.poses) - ours), set()
        for unit in order:
            best = None
            for far, poses in self._places(unit, stay):
                if far > self.reach**2 and best is not None:
                    break
                if any(p.rot == q.rot and math.dist((p.x.nm, p.y.nm), (q.x.nm, q.y.nm)) < AWAY
                       for r, q in avoid if r in poses for p in [poses[r]]):  # fmt: skip
                    continue
                before = {r: k.poses[r] for r in unit}
                k.poses.update(poses)
                cost = 0
                for r in unit:
                    cost += (1000 if r in self.pulsed else 1) * self._longer(r, k.poses)
                    cost += len(self.breaks(r))
                k.poses.update(before)
                if (best is None or cost < best[0]) and all(
                    clear(k, r, p, done) for r, p in poses.items()):  # fmt: skip
                    best = cost, poses
                    if cost == 0:
                        break
            if best is None:
                k.poses = dict(self.start)
                self.nowhere = " and ".join(unit)
                return None
            k.poses.update(best[1])
            done |= set(unit)
        out = tuple(sorted((r, k.poses[r]) for r in ours if k.poses[r] != self.start[r]))
        k.poses = dict(self.start)
        return Try(out, (), order, avoid)

    def all_begun(self, pool: ProcessPoolExecutor) -> list[tuple[list[Try], str]]:
        """The placements to begin with, by the order that the parts are placed in, each with what
        has no place."""
        return list(pool.map(_begun, islice(permutations(units(self.k, self.must)), ORDERS)))

    def begun(self, order: tuple[tuple[str, ...], ...]) -> list[Try]:
        one = self.place(order, ())
        return [one, *self.mended(one)] if one else []

    def mended(self, one: Try) -> Iterator[Try]:
        """*one* with one more part gone to where the source would have it, for each part that is
        not where it says."""
        poses = {**self.start, **dict(one.poses)}
        if len(self.moved(poses)) >= self.limit:
            return
        k = self.k
        for ref, _ in self.given_up(poses):
            if ref in self.must or ref in self.move.about or len(k.units[ref]) > 1:
                continue
            k.poses = {r: p for r, p in poses.items() if r != ref}
            told = k.problems, k.chosen
            k.problems, k.chosen, k.brief = {}, {}, True
            pose = k._place(ref, set(k.poses))
            k.problems, k.chosen = told
            k.poses = dict(self.start)
            if pose is not None and pose != poses[ref] and self.holds({**poses, ref: pose}):
                yield replace(one, poses=tuple(sorted({**dict(one.poses), ref: pose}.items())))

    def turned(self, one: Try) -> Iterator[Try]:
        """*one* with one of the parts that moved turned half round, or not turned after all,
        where that is no worse: its strands may then have less in their way."""
        poses = {**self.start, **dict(one.poses)}
        for ref, p in one.poses:
            if ref in self.move.about or len(self.k.units[ref]) > 1:
                continue
            new = {**poses, ref: replace(p, rot=(p.rot + 180) % 360)}
            now = Try(tuple(sorted({**dict(one.poses), ref: new[ref]}.items())), one.put,
                      one.order, one.avoid, one.why)  # fmt: skip
            if self.holds(new) and self.rank(now)[:3] <= self.rank(one)[:3]:
                yield now

    # What to try after one that failed

    def after(self, one: Try, laid: Laid) -> list[Try]:
        poses = {**self.start, **dict(one.poses)}
        some = self.moved(poses)
        blamed: set[str] = set()
        nets = {n for g in laid.gaps for n in (g.a.net, g.b.net, *g.nets)} | laid.unjoined.keys()
        for r in some:
            if {str(n) for n in self.k.nets[r].values()} & (nets - {self.move.ground, ""}) or any(
                r in (g.a.part, g.b.part) for g in laid.gaps):  # fmt: skip
                blamed.add(r)
        out = []
        for r in sorted(blamed, key=natural):
            if any(r in unit for unit in one.order):
                new = self.place(one.order, (*one.avoid, (r, poses[r])))
                out += [new, *self.mended(new)] if new else []
        if laid.gaps:
            out += self.shifted(one, laid)
        return out

    def shifted(self, one: Try, laid: Laid) -> list[Try]:
        """*one* with its parts and vias shifted the least that gives each gap its room, first with
        those that have moved, and then with each other part at a gap that is too full."""
        poses = {**self.start, **dict(one.poses)}
        some = {*self.moved(poses)}
        more = {p for g in laid.gaps for p in (g.a.part, g.b.part)} & self.others - some
        out = []
        for ref in ["", *sorted(more, key=natural)]:
            free = some | ({ref} if ref else set())
            if len(free) > self.limit:
                continue
            by = shift(self, poses, laid, free)
            if by is None:
                continue
            new = dict(poses)
            for r in free:
                if max(map(abs, by.get(r, (0, 0)))) >= STILL:
                    dx, dy = by[r]
                    new[r] = replace(new[r], x=Length(new[r].x.nm + dx), y=Length(new[r].y.nm + dy))
            put = dict(one.put)
            for v, (dx, dy) in by.items():
                if v in self.paper.vias and max(abs(dx), abs(dy)) >= STILL:
                    x, y = laid.paper.vias[v][1]
                    put[v] = (x + dx, y + dy)
            why = dict(one.why)
            for n in [ref, *(put.keys() - dict(one.put).keys())]:
                full = [str(g) for g in laid.gaps if n in (g.a.part, g.b.part, g.a.name, g.b.name)]
                if full:
                    why[n] = full[0]
            now = Try(tuple(sorted((r, p) for r, p in new.items() if p != self.start[r])),
                      tuple(sorted(put.items())), one.order, one.avoid,
                      tuple(sorted(why.items())))  # fmt: skip
            if (now.poses, now.put) != (one.poses, one.put) and self.holds(new):
                out.append(now)
        return out


def shift(s: Solver, poses: dict[str, Pose], laid: Laid, free: set[str]
          ) -> dict[str, tuple[int, int]] | None:  # fmt: skip
    """How far each part of *free* and each via has to go for every gap to have its room, with
    each thing on the side of the others where it is. Across and down are taken in turn."""
    k, paper = s.k, laid.paper
    rules = paper.copper.rules
    assert rules is not None
    near = {n for sheet in paper.sheets.values() for n, x in sheet.spots.items() if x.part in free}
    near |= {t.name for g in laid.gaps for t in (g.a, g.b) if t.name in s.paper.vias}
    gaps = [g for sheet in paper.sheets.values() for g in sheet.gaps(near=near)]
    vias = {n for n in near if n in s.paper.vias}

    def who(g: Gap) -> tuple[str, str]:
        return tuple(t.part if t.part in free else t.name if t.name in vias else FIXED
                     for t in (g.a, g.b))  # type: ignore[return-value]  # fmt: skip

    at: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    boxes = {r: _moved(_turned(k.shapes[r], p.rot, p.back).box, p.x.nm, p.y.nm)
             for r, p in poses.items()}  # fmt: skip
    asked: dict[int, list[Demand]] = {}
    for turn in range(AXES):
        axis = turn % 2
        demands = []
        for g in gaps:
            a, b = who(g)
            if a == b:
                continue
            by = [g.ends[1][i] + at[b][i] - g.ends[0][i] - at[a][i] for i in (0, 1)]
            needs = max(g.needs + EASE * bool(g.lines), rules.edge if g.b.kind == "edge" else 0)
            across = math.sqrt(max(needs**2 - by[1 - axis] ** 2, 0))
            if not across and g.b.kind != "edge":
                continue
            if by[axis] < 0:
                a, b = b, a
            short = across - abs(by[axis])
            if g.b.kind == "edge" and by[axis]:  # the nearest point of a wall goes along with it
                short = (needs - math.hypot(*by)) * math.hypot(*by) / abs(by[axis])
            if short > 0 and abs(by[1 - axis]) > abs(by[axis]):
                continue  # it is for the other axis to give it
            demands.append(Demand(a, b, math.ceil(short / 1000) * 1000 if short > 0 else short,
                                  str(g)))  # fmt: skip
        for r in sorted(free):
            for o, other in boxes.items():
                if o == r or (o in free and o < r):
                    continue
                mine = [v + at[r][i % 2] for i, v in enumerate(boxes[r])]
                them = [v + (at[o][i % 2] if o in free else 0) for i, v in enumerate(other)]
                gap = [max(them[i] - mine[i + 2], mine[i] - them[i + 2]) for i in (0, 1)]
                if gap[axis] < gap[1 - axis] or o in k.held:
                    continue
                pair = (r, o if o in free else FIXED)
                if mine[axis] > them[axis]:
                    pair = pair[::-1]
                demands.append(Demand(*pair, k.bodies_apart - gap[axis], f"{r} beside {o}"))
        asked[axis] = demands
        while True:
            try:
                by = least(demands)
                break
            except Loop as loop:
                # What the loop still lacks is left to the other axis.
                lacks = {d for d in loop.demands if d.least > 0}
                if not lacks:
                    return None
                demands = [replace(d, least=0.0) if d in lacks else d for d in demands]
        gone = {n: round(v) for n, v in by.items() if n != FIXED and abs(v) >= 1}
        for n, v in gone.items():
            at[n][axis] += v
        if not gone and turn:
            break
    return {n: (v[0], v[1]) for n, v in at.items()}


_SOLVER: Solver | None = None


def _begun(order: tuple[tuple[str, ...], ...]) -> tuple[list[Try], str]:
    """The placements to begin with, or what has no place."""
    assert _SOLVER is not None
    return _SOLVER.begun(order), _SOLVER.nowhere


def _work(one: Try) -> tuple[Laid, list[str], list[Try]]:
    """What came of *one*: its strands, what stood in the way if they do not fit, and what to try
    next."""
    assert _SOLVER is not None
    laid = _SOLVER.lay({**_SOLVER.start, **dict(one.poses)}, dict(one.put))
    if laid.ok:
        # It may be enough to shift a via, in place of sending strands another way.
        more = _SOLVER.shifted(one, laid.first) if laid.first and not one.put else []
        laid.first = None
        return laid, [], [*more, *_SOLVER.turned(one)]
    why = [*map(str, laid.gaps), *laid.unjoined.values()]
    more = _SOLVER.after(one, laid)
    laid.first = None
    return laid, why, more


@dataclass
class Answer:
    one: Try | None
    laid: Laid | None
    why: list[str]
    tried: int
    failed: tuple[Try, Laid] | None = None  # the first of those that do not fit that lack least


def solve(s: Solver, say: bool = False, most: int = MOST) -> Answer:
    """The best placement whose strands all have room: the first in order of rank. *most* are
    tried."""
    global _SOLVER
    if s.stuck or len(s.must) > s.limit:
        return Answer(None, None, [], 0)
    _SOLVER = s
    good: list[tuple[tuple, int, Try, Laid]] = []
    failed: Counter[str] = Counter()
    ranks: dict[Try, Rank] = {}
    tried, nearest = 0, 0.0
    lacks: tuple[tuple, Try, Laid] | None = None
    with ProcessPoolExecutor(AT_ONCE, mp_context=get_context("fork")) as pool:
        begun = s.all_begun(pool)
        queue = {(t.poses, t.put): t for some, _ in begun for t in some}
        if not queue:
            return Answer(None, None, sorted({lost for _, lost in begun}), 0)
        seen = set(queue)
        first = most  # how many had been tried at the first answer
        while tried < min(most, first + MORE):
            ranks |= {t: s.rank(t) for t in queue.values() if t not in ranks}
            todo = sorted(queue.values(), key=lambda t: (ranks[t], str((t.poses, t.put))))
            now = [t for t in todo if not good or ranks[t][:3] < good[0][0][0]
                   or (ranks[t][:3] == good[0][0][0] and ranks[t][3] <= nearest + SPREAD)
                   ][:min(AT_ONCE, most - tried)]  # fmt: skip
            if not now:
                break
            for t in now:
                del queue[t.poses, t.put]
            for t, (laid, why, more) in zip(now, pool.map(_work, now), strict=True):
                tried += 1
                if say:
                    print(
                        ranks[t],
                        *[f"{r}" for r, _ in t.poses],
                        "|",
                        *(
                            why
                            or [
                                f"it fits, {len(laid.parted)} parted, {len(laid.sent)} sent, "
                                f"{laid.track() / NM:.1f} mm"
                                if laid.ok
                                else ""
                            ]
                        ),
                        flush=True,
                    )
                if not laid.ok:
                    key = len(laid.unjoined), len(laid.gaps), tried
                    lacks = (key, t, laid) if lacks is None or key < lacks[0] else lacks
                else:
                    # What is left is millimetres: how far the parts go, and the track there is.
                    far = round(ranks[t][3] + laid.track() / NM, 1)
                    worth = ranks[t][:3], len(laid.parted), len(laid.sent), far, sum(
                        p.rot != s.start[r].rot for r, p in t.poses)  # fmt: skip
                    good.append((worth, tried, t, laid))
                failed.update(why)
                for m in more:
                    if (key := (m.poses, m.put)) not in seen:
                        seen.add(key)
                        queue[key] = m
            first = min(first, tried) if good else first
            good.sort(key=lambda g: g[:2])
            nearest = min((ranks[g[2]][3] for g in good if g[0][0] == good[0][0][0]), default=0.0)
    s.fits = [(one, laid) for _, _, one, laid in good]
    if good:
        _, _, one, laid = good[0]
        return Answer(one, laid, [], tried)
    return Answer(None, None, [f"{w} ({n} of {tried})" for w, n in failed.most_common(3)], tried,
                  lacks and lacks[1:])  # fmt: skip


def told(s: Solver, a: Answer) -> dict:
    """The plan as data: what goes where, what is given up or changed, and why."""
    assert a.one is not None and a.laid is not None
    laid, paper = a.laid, a.laid.paper
    poses = {**s.start, **dict(a.one.poses)}
    about = {r for r in s.move.about if r in s.k.poses}
    k, moved = s.k, s.moved(poses)

    def why(ref: str) -> str:
        if ref not in s.must:
            was = [text for r, text in s.given_up({**poses, ref: s.start[ref]}) if r == ref]
            return dict(a.one.why).get(ref) or (was or ["it made way"])[0]  # type: ignore[union-attr]
        return f"it is not clear of {', '.join(s.on(ref))}"

    k.poses = poses
    ends = {n for some in laid.paper.sheets.values() for n, x in some.spots.items()
            if x.part in {*moved, *about}}  # fmt: skip
    gaps = [g for sheet in paper.sheets.values() for g in sheet.gaps(near=ends) if g.nets]
    tight = sorted(gaps, key=lambda g: (round((g.has - g.needs) / 1e4), str(g)))
    out = {
        "move": s.move.said(),
        "parts": {r: {"by_mm": [round((p.x.nm - q.x.nm) / NM, 3), round((p.y.nm - q.y.nm) / NM, 3)],
                      "turned": (p.rot - q.rot) % 360, "at_nm": [p.x.nm, p.y.nm], "rot": p.rot,
                      "why": why(r)}
                  for r in moved for p, q in [(poses[r], s.start[r])]},
        "limit": s.limit, "least": sorted(s.must, key=natural), "tried": a.tried,
        "given_up": [f"{r}: {text}" for r, text in s.given_up(poses)],
        "parted": [f"{p.net} on {p.layer}: {' '.join(some)}, for {why}"
                   for k, some, why in laid.parted for p in [s.paper.copper.pieces[k]]],
        "put_back": laid.hops, "sent": [
            f"{net}, {layer}: {text}" for (net, layer), text in sorted(laid.sent.items())],
        "vias": {n: {"net": v[0], "at_nm": [*v[1]], "size_nm": v[2],
                     "why": dict(a.one.why).get(n) or "a moved pad is joined to its pour by it"
                     if n not in s.paper.vias or n in dict(a.one.why) else
                     "a pad or the edge comes down on it"}
                 for n, v in paper.vias.items() if n not in s.paper.vias
                 or v[1] != s.paper.vias[n][1]},
        "loose_vias": {"were": len(s.paper.loose), "still_clear": len(loose(laid))},
        "capacitors": {r: {"to": now[1], "before_mm": round(was[0], 2),
                           "after_mm": round(now[0], 2)}
                       for r, was in s.before.items() if was and (now := s._loop(r, poses))
                       and abs(now[0] - was[0]) > 0.005},
        "tightest": [str(g) for g in tight[:5]],
    }  # fmt: skip
    return out


def words(said: dict) -> Iterator[str]:
    """The plan for a person."""
    many, least_, most = len(said["parts"]), len(said["least"]), said["limit"]
    yield f"{many} other parts move; {least_} have to, {most} may."
    for ref, p in said["parts"].items():
        turn = f", turned {p['turned']:g} degrees" if p["turned"] else ""
        yield f"  {ref} by {p['by_mm'][0]:g}, {p['by_mm'][1]:g} mm{turn}: {p['why']}"
    for head, some in (
        ("Given up", said["given_up"]),
        ("Vias", [f"{n} at {v['at_nm'][0] / NM:.2f}, {v['at_nm'][1] / NM:.2f}: {v['why']}"
                  for n, v in said["vias"].items()]),
        ("Pours of the ground parted", said["parted"]), ("Sent another way", said["sent"]), 
        ("Topology changed", said["topology"]),
        ("Laid afresh", said["laid_afresh"]),
        ("Capacitors, to their pin and back by the ground",
         [f"{r} to {c['to']}: {c['before_mm']} mm, now {c['after_mm']}"
          for r, c in said["capacitors"].items()]),
        ("Tightest", said["tightest"])):  # fmt: skip
        yield f"{head}:" + ("" if some else " nothing")
        yield from (f"  {x}" for x in some)


def refusal(s: Solver, a: Answer) -> list[str]:
    """Why there is no answer, in words."""
    far = f"{math.hypot(*s.move.by) / NM:g} mm"
    if s.stuck:
        return [f"The move of {far} cannot be made, whatever else moves:", *s.stuck]
    if s.stuck or len(s.must) > s.limit:
        return [f"The move of {far} needs {len(s.must)} other parts to move, and {s.limit} may:",
                *(f"{r} is not clear of {', '.join(s.on(r))}" for r in sorted(s.must, key=natural))
                ]  # fmt: skip
    if not a.tried:
        return [f"With the move of {far}, {', '.join(sorted(s.must, key=natural))} have to move. "
                f"Whichever is placed first, there is no room left on the board for {lost}."
                for lost in [", or for ".join(a.why)]]  # fmt: skip
    return [
        f"With the move of {far} the parts have places, and the strands have not: "
        f"{a.tried} placements were tried. What was too full in most of them:",
        *a.why,
    ]


def main(argv: list[str]) -> int:
    from asked import MOVES, asked  # the moves of the experiment, which nothing else needs

    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("name", help=f"one of {', '.join(MOVES)}")
    parser.add_argument("--by", type=float, help="millimetres, in place of the move's own")
    parser.add_argument("--parts", type=int, help="the most other parts, in place of the limit")
    parser.add_argument("--say", action="store_true", help="tell of each placement tried")
    a = parser.parse_args(argv)
    move = asked(a.name, a.by)
    if a.parts is not None:
        move = replace(move, limit=a.parts)
    s = Solver(move)
    answer = solve(s, a.say)
    if answer.one is None or answer.laid is None:
        print("NO ANSWER.", *refusal(s, answer), sep="\n")
        return 1
    poses = {**s.start, **dict(answer.one.poses)}
    said = told(s, answer)
    where = write(
        a.name if a.by is None else f"{a.name}-{a.by:g}mm", said, answer.laid, poses, move
    )
    print(*words(said), f"{where}, after {answer.tried} placements", sep="\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
