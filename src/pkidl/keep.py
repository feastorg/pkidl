"""Placement that starts from a layout: what still holds where it was stays there.

``keep`` is ``pkidl.placement.solve`` for a board that has a layout from its last build
(``pkidl.layout``). It places only what the layout does not settle:

- A part stays exactly where it was, turned as it was, when what is said of it holds
  there. That is what was said, ``within=`` and ``at_least=`` for ``near=``, the side for
  ``toward=``, past the others for ``after=`` and ``before=``, the edge for ``against=``;
  not that it is still the nearest place, the middle of the edge or the way round with the
  shortest connections. Those were chosen, and what was chosen stays chosen.
- A row is one thing: all of it stays or none. One along an edge at a length for a pitch
  may be anywhere along the edge. One beside a part stays while it is on that side
  of the same part, and no further from it than it was.
- A part that does not hold, is new or has another footprint is placed with the others
  as they are. Where a part whose place is given comes down on one that stayed, or a
  changed rule leaves two too near each other, one makes way: the one that looks for its
  place before a row, a row before what is held to an edge or a point, and the smaller of
  two alike. It goes to the nearest place to where it was that holds, and so does one
  with another footprint that holds where it was but for what is in its way.
- A part that looks for its place and is where a label is to be printed goes to the
  nearest place out of its way, if it has one with the others as they are, and stays
  where it was if not, or if something else would have to move after it.
- What is placed by a part that moved is asked again, with that part where it is now.
- Where a part has no place so, the fewest of those near it make way, and
  of as few the ones that leave the fewest parts moved, and those the least: a small
  part a little before a large one or a long way. What is held to an edge or a point does not.
- Where that leaves something that does not hold and a board laid out from nothing would
  not, or not as much, the whole board is laid out from nothing.

``Solution.changes`` says each part that is not where it was, and why.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, replace
from itertools import combinations
from typing import Any

import numpy as np

from pkidl.circuit import natural
from pkidl.intent import Edge, Label, Place, Row, Statement
from pkidl.layout import Layout, settled
from pkidl.placement import (
    _FURTHER,
    STEP,
    Box,
    Change,
    Pose,
    Problem,
    Solution,
    _by,
    _lies,
    _listed,
    _moved,
    _off,
    _offsets,
    _overlap,
    _past,
    _Shape,
    _Solver,
    _surely,
    _turned,
)
from pkidl.units import Length

_CLOSE = Length(10_000_000)  # where a part that makes way is looked for a place first
_ALONE, _TOGETHER = 12, 5  # how many parts are tried making way one by one, and in twos
_AGAIN = 4  # how often a part moves for a label, as those before it do

_Why = tuple[str, tuple[Statement, ...]]


def keep(layout: Layout, *given: Any) -> Solution:
    """The solution of what is *given* to the solver, starting from *layout*."""
    keeper, solution = _kept(layout, *given)
    if keeper.lacking:
        anew = afresh(*given)
        if len(anew.problems) < len(solution.problems):
            first = next(p for p in solution.problems if p not in keeper.unordered)
            about = f"what is said of {_listed(list(first.parts))} does not hold"
            keeper.why = {}
            return keeper.told(anew, (f"{about} with the others where they were, and all is "
                                      "laid out from nothing", first.statements))  # fmt: skip
    return keeper.told(solution)


def afresh(*given: Any) -> Solution:
    """The solution of what is *given* to the solver, starting from nothing. Where the
    room for labels leaves something not holding that would hold without it, the board is
    laid out without, and then what is in the way of a label there moves where it can."""
    solution = _Solver(*given).solution()
    bare, labels = _bare(*given)
    if solution.problems and labels:
        without = _Solver(*bare).solution()
        if len(without.problems) < len(solution.problems):
            return _kept(settled(given[0], given[3], without), *given, follow=True)[1]
    return solution


def _bare(*given: Any) -> tuple[tuple[Any, ...], dict[str, list[Label]]]:
    """What is *given* to the solver without its labels, and those, by part."""
    labels: dict[str, list[Label]] = {}
    for s in given[3]:
        if isinstance(s, Label):
            labels.setdefault(s.part.ref, []).append(s)
    said = [s for s in given[3] if not isinstance(s, Label)]
    return (*given[:3], said, *given[4:]), labels


def _kept(layout: Layout, *given: Any, follow: bool = False) -> tuple[_Keeper, Solution]:
    """What starts from *layout*. Where the room for labels leaves something not holding
    that would hold without it, room is kept for the parts whose labels do not, taken in
    turn. With *follow*, what is placed by a part that moves for a label moves after it."""
    keeper = _Keeper(layout, *given, follow=follow)
    solution = keeper.kept()
    (*start, said, edge, fixed, held), labels = _bare(*given)
    if not (keeper.lacking and labels):
        return keeper, solution
    without = _Keeper(layout, *start, said, edge, fixed, held, follow=follow)
    bare = without.kept()
    if len(bare.problems) >= len(solution.problems):
        return keeper, solution
    keeper, solution = without, bare
    for ref in sorted(labels, key=natural):
        more = _Keeper(layout, *start, [*said, *labels[ref]], edge, fixed, held, follow=follow)
        found = more.kept()
        if len(found.problems) <= len(bare.problems):
            keeper, solution, said = more, found, [*said, *labels[ref]]
    return keeper, solution


@dataclass(frozen=True)
class _Tried:
    """A placement with some parts making way: what there is to put it back."""

    yields: dict[str, _Why]
    stay: dict[str, Pose]
    why: dict[str, _Why]
    poses: dict[str, Pose]
    problems: dict[Problem, None]
    chosen: dict[str, None]


class _Keeper(_Solver):
    def __init__(self, layout: Layout, *given: Any, follow: bool) -> None:
        super().__init__(*given)
        self.layout, self.follow = layout, follow
        self.why: dict[str, _Why] = {}  # why each part that does not stay does not
        placed = [ref for ref in self._order() if ref not in self.barred]
        # The parts that are kept or moved as one: those of a row, and of rows that share
        # a part.
        self.units: dict[str, tuple[str, ...]] = {ref: (ref,) for ref in placed}
        for row in dict.fromkeys(row for rows in self.rows.values() for row in rows):
            one = {r for p in row.parts for r in self.units.get(p.ref, (p.ref,))}
            unit = tuple(sorted(one, key=natural))
            self.units.update(dict.fromkeys(unit, unit))
        # The parts the layout has a place for: placed, and with the footprint they had.
        self.same: dict[str, Pose] = {}
        for ref in placed:
            seat = layout.parts.get(ref)
            if seat is not None and seat.footprint == self.circuit.part(ref).footprint:
                self.same[ref] = seat.pose

    @property
    def lacking(self) -> bool:
        """Whether something does not hold that where the parts are could mend."""
        return any(p not in self.unordered for p in self.problems)

    def kept(self) -> Solution:
        """Everything placed with as much as can be where the layout has it."""
        self.brief = True
        tried = self._try({})
        while (lost := self._lost()) is not None:
            name = _listed(list(lost))
            why = (f"it makes way for {name}, which had no place with it where it was",
                   self._said_of(lost))  # fmt: skip
            for ways in self._makes_way(lost):
                found = [again for way in ways
                         for again in [self._try({**tried.yields, **{
                             ref: tried.why.get(ref, why) for ref in way}})]
                         if all(ref in again.poses for ref in (*lost, *way))
                         and len(again.problems) < len(tried.problems)]  # fmt: skip
                if found:
                    tried = min(found, key=self._work)
                    self._put_back(tried)
                    break
            else:
                break
        self.brief = False
        if any(ref not in tried.poses for ref in self.units):
            tried = self._try(tried.yields)  # to say what is in the way
        self._put_back(tried)
        return self._solved()

    def told(self, solution: Solution, afresh: _Why | None = None) -> Solution:
        """*solution* with what of the layout it did not keep, and why: of parts that
        moved the same way for the same reason, once."""
        changes: list[Change] = []
        alike: dict[tuple[int, int, float, bool | None, _Why], list[str]] = {}
        for ref, pose in solution.poses.items():
            if (seat := self.layout.parts.get(ref)) is None:
                changes.append(Change((ref,), f"{ref} is new", tuple(self.said[ref])))
                continue
            footprint, old = self.circuit.part(ref).footprint, seat.pose
            why = self.why.get(ref) or afresh or ("", ())
            if ref in self.held:
                why = ("it is fixed on the board there", ())
            elif seat.footprint != footprint:
                why = (f"its footprint is {footprint}, and was {seat.footprint}", ())
            moved = (pose.x.nm - old.x.nm, pose.y.nm - old.y.nm, (pose.rot - old.rot) % 360,
                     pose.back if pose.back != old.back else None)  # fmt: skip
            if moved != (0, 0, 0, None):
                alike.setdefault((*moved, why), []).append(ref)
        for (dx, dy, turn, back, (text, said)), refs in alike.items():
            did = []
            if dx or dy:  # to the micrometre, and never nothing
                did.append(f"moved {Length(max(round(math.hypot(dx, dy) / 1000), 1) * 1000)}")
            if turn:
                did.append(f"turned {turn:g} degrees")
            if back is not None:
                did.append(f"went to the {'back' if back else 'front'}")
            changes.append(Change(tuple(refs), f"{_listed(refs)} {' and '.join(did)}: {text}",
                                  said))  # fmt: skip
        have = {part.ref for part in self.circuit.parts()}
        changes += [Change((ref,), f"{ref} is in the layout and not in the circuit: it is left out")
                    for ref in self.layout.parts.keys() - have]  # fmt: skip
        changes.sort(key=lambda c: natural(c.parts[0]))
        return replace(solution, changes=tuple(changes))

    def _said_of(self, refs: Iterable[str]) -> tuple[Statement, ...]:
        return tuple(dict.fromkeys(s for ref in refs for s in self.said[ref]))

    def _try(self, yields: dict[str, _Why]) -> _Tried:
        """Everything placed with the parts in *yields*, each with why, making way, and
        every other where the layout has it that holds there."""
        self.cleared: dict[str, int] = {}  # how often each part has moved for a label
        self.yields, self.why, self.was = dict.fromkeys(yields, 2), dict(yields), dict(self.same)
        self.stay = {ref: pose for ref, pose in self.same.items() if ref not in yields}
        for unit in dict.fromkeys(self.units.values()):
            if new := [ref for ref in unit if ref not in self.same]:
                self._leave(unit[0], (f"its row has {_listed(new)} in it, which the layout has not",
                                      self._said_of(unit)))  # fmt: skip
        self._from_there()
        # What does not hold where it was before anything is placed, then what does not
        # once everything is.
        self._ask()
        while True:
            self._from_there()
            self._settle(self._order())
            if self._ask() or self._make_room():
                continue
            self._check()
            if not self._make_way():
                break
        return _Tried(yields, dict(self.stay), dict(self.why), dict(self.poses),
                      self.problems, self.chosen)  # fmt: skip

    def _work(self, tried: _Tried) -> tuple[int, float]:
        """How many parts a placement moves, and how far, a large part counting for more."""
        moved = [(ref, math.dist((pose.x.nm, pose.y.nm), (now.x.nm, now.y.nm)))
                 for ref, pose in self.same.items()
                 if (now := tried.poses.get(ref)) is not None and now != pose]  # fmt: skip
        return len(moved), sum(self._size(ref) * far for ref, far in moved)

    def _size(self, ref: str) -> int:
        x0, y0, x1, y1 = self.shapes[ref].box
        return (x1 - x0) * (y1 - y0)

    def _put_back(self, tried: _Tried) -> None:
        self.yields, self.stay, self.why = dict.fromkeys(tried.yields, 2), tried.stay, tried.why
        self.poses, self.problems, self.chosen = tried.poses, tried.problems, tried.chosen

    def _from_there(self) -> None:
        """Nothing on the board but what is held and what stays."""
        self.poses = {**{ref: self.poses[ref] for ref in self.held}, **self.stay}

    def _leave(self, ref: str, why: _Why, yields: bool = False) -> None:
        """*ref* does not stay where it was, nor does what is in a row with it."""
        for one in self.units[ref]:
            self.stay.pop(one, None)
            self.why.setdefault(one, why)
            if yields:
                self.yields.setdefault(one, 1)

    def _ask(self) -> bool:
        """Take each part where what is said of it does not hold from those that stay, and
        say whether there was any. One placed by a part that has no place, or none yet, is
        not asked until that has."""
        out: dict[tuple[str, ...], tuple[str, Problem]] = {}
        for ref in sorted(self.stay, key=natural):
            if self._by(ref) <= self.poses.keys() and (why := self._breaks(ref)) is not None:
                out.setdefault(self.units[ref], (ref, why))
        for ref, why in out.values():
            said = tuple(dict.fromkeys(self.origin.get(id(s), s) for s in why.statements))
            self._leave(ref, (why.text, said))
        return bool(out)

    def _by(self, ref: str) -> set[str]:
        """The parts *ref* is placed by, and those of a row it is in."""
        return {p.ref for s in (*self.asks[ref], *self.rows.get(ref, ())) for p in s.mentions()}

    def _make_room(self) -> bool:
        """Move each part that is where a label goes out of its way, one after another in
        the order they are placed in, and say whether there was any."""
        moved = False
        for ref in sorted(self.stay, key=lambda r: self.rank[r]) if self.labels else ():
            if self.cleared.get(ref, 0) < _AGAIN and (found := self._out_of_the_way(ref)):
                where, why = found
                self.stay.update(where)
                self.poses.update(where)
                self.cleared[ref] = self.cleared.get(ref, 0) + 1
                for one in where:
                    self.why.setdefault(one, why)
                moved = True
        return moved

    def _out_of_the_way(self, ref: str) -> tuple[dict[str, Pose], _Why] | None:
        """Where *ref*, and what is in a row with it, goes for a label it is in the way of,
        and why, if it has a place with every other part where it is. What is placed by it
        holds with it there too, or is itself in the way and has nothing placed by it: a
        label moves what is in its way, and nothing after that."""
        others = self.poses.keys() - set(self.units[ref])
        strips = self._strips(ref, others)

        def way(ref: str) -> list[str]:
            box, back, through = self._box(ref), self.poses[ref].back, self.shapes[ref].through
            return [r for r, kept, on in strips
                    if (through or on == back) and _overlap(box, kept)]  # fmt: skip

        if not (of := way(ref)):
            return None
        told = self.problems, self.chosen, self.turns, self.brief
        self.problems, self.chosen, self.turns, self.brief = {}, {}, {}, True
        self.strips, poses, back = strips, self.poses, self.poses[ref].back
        near, rots = next((s for s in self.asks[ref] if s.near), None), self._rots(ref)
        found: dict[str, Pose] = {}
        if near is None:
            row = next(r for r in self.rows[ref] if r.beside)
            for one, (x, y) in (self._banked(row, others) or {}).items():
                rot = (self._lie(one, _lies(row)) + self._turn_of(row)) % 360
                turned = self._rots(one)[0] if any(s.facing for s in self.asks[one]) else rot
                found[one] = Pose(Length(x), Length(y), turned, back)
        # A place as the board would have it from nothing, so that one laid out so stays,
        # and of those there are the nearest to where it is.
        elif (pose := super()._near(ref, near, rots, back, others)) is not None:
            self.yields = {**self.yields, ref: 1}
            found[ref] = self._near(ref, near, rots, back, others) or pose
            del self.yields[ref]
        self.strips = []
        if found and not self.follow:
            after = {r: [f for f in self.stay if r in self._by(f) and f not in self.units[r]]
                     for r in self.stay}  # fmt: skip
            follow = [f for one in found for f in after[one]
                      if self._by(f) <= poses.keys() and (after[f] or not way(f))]  # fmt: skip
            self.poses = {**poses, **found}
            if any(self._breaks(f) for f in follow):
                found = {}
            self.poses = poses
        self.problems, self.chosen, self.turns, self.brief = told
        said = tuple(s for s in self.printed if s.part.ref == of[0])
        return (found, (f"where it was, it is in the way of {of[0]}'s labels", said)) if (
            found) else None  # fmt: skip

    def _make_way(self) -> bool:
        """Of each problem there is with everything placed, take one part it is about
        from those that stay, and say whether there was any."""
        out: dict[tuple[str, ...], Problem] = {}
        for problem in sorted(self.problems, key=lambda p: ([natural(r) for r in p.parts], p.text)):
            units = {self.units[ref] for ref in problem.parts if ref in self.stay}
            if problem in self.unordered or not units or units & out.keys():
                continue
            out[min(units, key=self._rank)] = problem
        for unit, problem in out.items():
            self._leave(unit[0], (f"where it was, {problem.text}", problem.statements), True)
        return bool(out)

    def _rank(self, unit: tuple[str, ...]) -> tuple[int, int, list[Any]]:
        """Which of several makes way first: what looks for its place all round, a row
        beside a part, what looks along an edge, what is put at one; then the smallest."""
        asks = [s for ref in unit for s in self.asks[ref]]
        rows = [row for ref in unit for row in self.rows.get(ref, ())]
        kind = (0 if any(s.near for s in asks) else 1 if any(row.beside for row in rows)
                else 2 if any(s.after or s.before for s in asks) else 3)  # fmt: skip
        return kind, sum(self._size(ref) for ref in unit), [natural(ref) for ref in unit]

    def _lost(self) -> tuple[str, ...] | None:
        """The first part, or row, that has no place, if one has none."""
        return next((self.units[ref] for ref in self._order()
                     if ref in self.units and ref not in self.poses), None)  # fmt: skip

    def _makes_way(self, lost: tuple[str, ...]) -> Iterator[list[tuple[str, ...]]]:
        """Which parts to place after *lost* for it to have a place, those that stay and
        those that are placed again: each one near it, then each two of the first few,
        then all of those near it."""
        nears = [s for s in self.asks[lost[0]] if s.near is not None]
        beside = [row for row in self.rows.get(lost[0], ()) if row.beside is not None]
        by = {p.ref for ref in lost for s in (*self.asks[ref], *self.rows.get(ref, ()))
              for p in s.mentions()} - set(lost)  # fmt: skip
        if by - self.poses.keys():
            return
        about, reach = self.board, 0
        if nears and nears[0].within is not None:
            x0, y0, x1, y1 = self.shapes[lost[0]].box
            pads = self._targets(nears[0])
            if not pads:
                return
            about = (min(x for x, _, _ in pads), min(y for _, y, _ in pads),
                     max(x for x, _, _ in pads), max(y for _, y, _ in pads))  # fmt: skip
            reach = nears[0].within.nm + math.isqrt((x1 - x0) ** 2 + (y1 - y0) ** 2)
        elif beside and beside[0].beside is not None:
            about, reach = self._outer_box(beside[0].beside.ref), _FURTHER.nm
        near = []
        for unit in dict.fromkeys(self.units[ref] for ref in self.poses if ref in self.units):
            rank, far = (
                self._rank(unit),
                min(_off(about, self._box(r)) for r in unit if r in self.poses),
            )
            if rank[0] < 3 and far <= reach and not by & set(unit) and unit != lost:
                near.append((rank, unit))
        units = [unit for _, unit in sorted(near)]
        yield units[:_ALONE]
        yield [a + b for a, b in combinations(units[:_TOGETHER], 2)]
        if len(units) > 2:
            yield [tuple(ref for unit in units for ref in unit)]

    def _breaks(self, ref: str) -> Problem | None:
        """What is said of *ref* that does not hold where it is, if anything does not:
        of how it is placed, and not what is over it or too near it."""
        told = self.problems, self.chosen
        self.problems, self.chosen = {}, {}
        try:
            why = self._broken(ref)
            return next(iter(self.problems), None) or why
        finally:
            self.problems, self.chosen = told

    def _broken(self, ref: str) -> Problem | None:
        asks, rows, pose = self.asks[ref], self.rows.get(ref, []), self.poses[ref]
        if self._back(ref) != pose.back:
            return Problem((ref,), f"it is to be on the {'front' if pose.back else 'back'}",
                           tuple(s for s in asks if s.side) or tuple(self.said[ref]))  # fmt: skip
        for row in rows:
            if (why := self._row_broken(row)) is not None:
                return why
        rots = self._rots(ref)
        if pose.rot not in rots:
            how = tuple(s for s in asks if s.facing or s.outward or s.against)
            return Problem((ref,), f"it is to be turned {' or '.join(map(str, rots))} degrees, "
                           f"and was turned {pose.rot:g}", how)  # fmt: skip
        turned = _turned(self.shapes[ref], pose.rot, pose.back)
        if nears := [s for s in asks if s.near is not None]:
            return self._too_far(ref, nears[0], turned, pose.x.nm, pose.y.nm) if (
                self._alone(ref)) else None  # fmt: skip
        if len(rows) > 1 and any(row.beside for row in rows):
            return Problem((ref,), "it is in two rows", tuple(rows))
        edges = self._edges(ref)
        if (points := self._points(ref, turned, edges, [s for s in asks if s.between])) is None:
            return None  # what is wrong with them is told
        ends = [s for s in asks if s.after or s.before]
        for axis, (fixes, at) in enumerate(zip(points, (pose.x.nm, pose.y.nm), strict=True)):
            for v, s in fixes:
                if abs(v - at) > 1 and not isinstance(s, Row):  # a row's are asked as one
                    return Problem((ref,), f"{s} puts it there", (s,))
            across = (Edge.LEFT, Edge.RIGHT), (Edge.TOP, Edge.BOTTOM)
            if not fixes and not any(edge in across[1 - axis] for edge in edges):
                return Problem((ref,), "nothing says where it is", tuple(self.said[ref]))
        for s in ends:
            i = 0 if s.against in (Edge.TOP, Edge.BOTTOM) else 1
            box = self._box(ref)
            for word, other in (("after", s.after), ("before", s.before)):
                if other is None:
                    continue
                o = self._outer_box(other.ref)
                if box[i] < o[i + 2] if word == "after" else box[i + 2] > o[i]:
                    return Problem((ref,), f"where it was, {ref} is not {word} {other}", (s,))
        return None

    def _too_far(self, ref: str, s: Place, turned: _Shape, x: int, y: int) -> Problem | None:
        """What of ``near=`` does not hold for *ref*, turned and put there."""
        assert s.within is not None
        only, targets = self.pad.get(id(s)), self._targets(s)
        away = [((px + x - tx) ** 2 + (py + y - ty) ** 2, of) for number, px, py in turned.pads
                if only is None or number in only for tx, ty, of in targets]  # fmt: skip
        start = f"where it was, {ref} is"
        box = _moved(turned.box, x, y)
        near = min((d for d, _ in away), default=None)
        if near is None:
            return Problem((ref,), f"{start} by no pad of {s.near}", (s,))
        how = f"{Length(round(math.sqrt(near) / 1000) * 1000)} from {s.near}"
        if near > s.within.nm**2:
            return Problem((ref,), f"{start} {how}, and is to be within {s.within} of it", (s,))
        if s.at_least is not None and near < s.at_least.nm**2:
            return Problem((ref,), f"{start} {how}, and is to be at least {s.at_least} from it",
                           (s,))  # fmt: skip
        if not any(d <= s.within.nm**2 and _past(box, of, s.toward) for d, of in away):
            assert s.toward is not None
            return Problem((ref,), f"{start} not past {s.near} toward the {s.toward.value} edge "
                           f"and within {s.within} of it", (s,))  # fmt: skip
        return None

    def _row_broken(self, row: Row) -> Problem | None:
        """What a row says that does not hold where its parts are."""
        refs = [p.ref for p in row.parts]
        poses = {ref: self.poses[ref] for ref in refs}
        turns = {(poses[ref].rot - self._lie(ref, _lies(row))) % 360 for ref in refs
                 if not any(s.facing for s in self.asks[ref])}  # fmt: skip
        if len(turns) > 1:
            return Problem(tuple(refs), f"{row} is turned one way", (row,))
        shapes = [_turned(self.shapes[ref], poses[ref].rot, poses[ref].back) for ref in refs]
        puts = Problem(tuple(refs), f"{row} puts it there", (row,))
        if row.beside is None:
            axis = 0 if row.along in (Edge.TOP, Edge.BOTTOM) else 1
            off = []
            for ref, turned in zip(refs, shapes, strict=True):
                if (at := self._in_row(ref, row, turned)) is None:
                    return None  # what is wrong with it is told
                off.append((poses[ref].x.nm, poses[ref].y.nm)[axis] - at)
            loose = isinstance(row.pitch, Length)  # where along the edge it is was chosen
            return (
                puts if max(off) - min(off) > 1 or (not loose and max(map(abs, off)) > 1) else None
            )
        if len({poses[ref].back for ref in refs}) > 1:
            return puts
        by, seats = row.beside.ref, [self.layout.parts[ref] for ref in refs]
        if any(seat.beside != by for seat in seats):
            return Problem(tuple(refs), f"it is to be in {row}", (row,))
        a = 1 if row.toward in (Edge.LEFT, Edge.RIGHT) else 0
        out = row.toward in (Edge.RIGHT, Edge.BOTTOM)
        boxes = [self._box(ref) for ref in refs]
        lines = [box[1 - a] if out else box[3 - a] for box in boxes]
        mids = [(box[a] + box[a + 2]) // 2 for box in boxes]
        steps = {n - m for m, n in zip(mids, mids[1:], strict=False)}
        least = self._stood(row, int(turns.pop()) if turns else 0)[1]
        pitch = {row.pitch.nm} if isinstance(row.pitch, Length) else steps
        if len(set(lines)) > 1 or len(steps) > 1 or steps != pitch or min(steps) < least:
            return puts
        whole = (min(b[0] for b in boxes), min(b[1] for b in boxes),
                 max(b[2] for b in boxes), max(b[3] for b in boxes))  # fmt: skip

        def far(of: Box) -> int:
            """How far the row is, squared, from touching *of* and level with it."""
            level = (whole[a] + whole[a + 2]) // 2 - (of[a] + of[a + 2]) // 2
            gap = whole[1 - a] - of[3 - a] if out else of[1 - a] - whole[3 - a]
            return level * level + gap * gap

        there = self._outer_box(by)
        assert row.toward is not None
        if not _past(whole, there, row.toward):
            return puts
        then = self.layout.parts.get(by)
        if then is None or by in self.held:
            return None
        old = _turned(self.shapes[by], then.pose.rot, then.pose.back).box
        if far(there) > far(_moved(old, then.pose.x.nm, then.pose.y.nm)):
            return Problem(tuple(refs), f"it is beside {by}, which moved", (row,))
        return None

    def _near(self, ref: str, s: Place, rots: tuple[int, ...], back: bool,
              done: set[str]) -> Pose | None:  # fmt: skip
        """Its place as the solver finds it, but for a part that makes way and one with
        another footprint: the nearest to where it was, if what is said held there."""
        if ref in self.layout.parts and (ref in self.yields or ref not in self.same):
            old = self.layout.parts[ref].pose
            turned = _turned(self.shapes[ref], old.rot, old.back)
            stood = (old.back == back and old.rot in rots
                     and {p.ref for p in s.mentions()} <= {ref, *self.poses}
                     and self._too_far(ref, s, turned, old.x.nm, old.y.nm) is None)  # fmt: skip
            for reach in (_CLOSE, _FURTHER) if stood else ():
                if (pose := self._shift(ref, s, old, done, reach)) is not None:
                    return pose
        return super()._near(ref, s, rots, back, done)

    def _shift(self, ref: str, s: Place, old: Pose, done: set[str],
               reach: Length) -> Pose | None:  # fmt: skip
        """The place nearest *old*, turned as it was, where *s* holds and the part is
        clear, if one is within *reach*."""
        turned = _turned(self.shapes[ref], old.rot, old.back)
        x0, y0, x1, y1 = _moved(turned.box, old.x.nm, old.y.nm)
        offsets, dxs, dys = _offsets(reach.nm, STEP.nm)
        near = (x0 + dxs >= self.board[0]) & (y0 + dys >= self.board[1])
        near &= (x1 + dxs <= self.board[2]) & (y1 + dys <= self.board[3])
        for _, taken, room in self._in_the_way(ref, old.back, done):
            near &= ~_by(x0 + dxs, y0 + dys, x1 + dxs, y1 + dys, _surely(taken, room), 0)
        # Of those, the ones with a pad as near what it is by as is said.
        assert s.within is not None
        only, by = self.pad.get(id(s)), np.zeros(near.shape, dtype=bool)
        for number, px, py in turned.pads:
            for tx, ty, _ in self._targets(s) if only is None or number in only else ():
                ox, oy = old.x.nm + px - tx, old.y.nm + py - ty
                by |= (ox + dxs) ** 2 + (oy + dys) ** 2 <= s.within.nm**2
        for i in np.flatnonzero(near & by).tolist():
            _, dy, dx = offsets[i]
            x, y = old.x.nm + dx, old.y.nm + dy
            box = _moved(turned.box, x, y)
            if (self._too_far(ref, s, turned, x, y) is None and not self._outside(ref, box)
                    and self._clear(ref, box, old.back, turned.through, done, True,
                                    (turned, x, y))):  # fmt: skip
                return Pose(Length(x), Length(y), old.rot, old.back)
        return None
