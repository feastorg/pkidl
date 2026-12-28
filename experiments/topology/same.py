"""Whether two boards have the same topology, and in words what differs.

The old board's triangles are carried along to where the new board has its parts: each goes in
a straight line and turns the shorter way. A half turn is to the right from an angle under 180
degrees and to the left from any other, so that there and back are one motion. What each net's
ways are over those triangles is then compared.

A signal via is a corner of the triangles as a pad is. One that is still on its track has slid
along that, and any other has gone in a straight line. A via that only stitches is nothing here.

A branch point may slide along its net, so it is not compared: the ways between the pads and
vias it joins are. Pours are compared by the pads that share a piece, and a track that is all in
a pour of its net is part of that.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from itertools import combinations

import numpy as np
from copper import NM, Copper, Groups, Joint, Strand, aside, frame, turned
from nets import Net, nets
from plane import STEPS, Carried, Plane, Side, Stuck, Way, reduced
from shapely import get_coordinates
from shapely.geometry import LineString, Point
from shapely.ops import substring

from pkidl.circuit import natural

Pair = tuple[Joint, Joint]
Word = tuple[Side, ...]
Vias = list[tuple[Joint, Joint]]  # a via of the old board, and what it has become
MANY = 400  # the most ways that are followed out of one end
STILL = 100_000  # nanometres: what has moved less has stayed, to a via that slides along a track


def differences(old: Copper, new: Copper) -> tuple[list[str], list[str]]:
    """Each difference, and what else there is to tell."""
    if out := _parts(old, new):
        return out, []
    before, after = nets(old), nets(new)
    # Such a board has no topology, so it is the same as nothing.
    out = [f"{a} and {b} cross or touch on {layer} on the {which} board"
           for which, board in (("old", old), ("new", new)) for layer, a, b in board.touching
           ]  # fmt: skip
    notes: list[str] = []
    for name in sorted(before.keys() | after.keys()):
        out += _joined(name, before.get(name), after.get(name), old, new)
    out += _rest(old, new)
    out += _strands(old, new, before, after, notes)
    return out, notes


def _parts(old: Copper, new: Copper) -> list[str]:
    out = []
    for ref in sorted(old.poses.keys() | new.poses.keys(), key=natural):
        if ref not in new.poses or ref not in old.poses:
            out.append(f"part {ref} is {'gone' if ref in old.poses else 'new'}")
        elif old.poses[ref][3] != new.poses[ref][3]:
            out.append(f"part {ref} has gone to the other face")
    if old.layers != new.layers:
        out.append(f"the layers were {' '.join(old.layers)} and are {' '.join(new.layers)}")
    if out:
        return out
    for n in sorted(old.corners.keys() ^ new.corners.keys(), key=natural):
        out.append(f"corner {n} is {'gone' if n in old.corners else 'new'}")
    for n in old.corners.keys() & new.corners.keys():
        a, b = old.corners[n], new.corners[n]
        if a.net != b.net or a.shapes.keys() != b.shapes.keys():
            out.append(f"{n} was on {a.net}, {' '.join(a.shapes)}: is on {b.net}, "
                       f"{' '.join(b.shapes)}")  # fmt: skip
    return sorted(out)


# What is joined


def _list(pads: Iterable[Joint]) -> str:
    return " ".join(sorted((str(p[1]) for p in pads), key=natural))


def _joined(name: str, was: Net | None, now: Net | None, old: Copper, new: Copper) -> list[str]:
    if was is None or now is None:
        return []  # it has no pads, or its copper is told of below
    out = []
    for a, b, said in ((was, now, "no longer"), (now, was, "now")):
        whole = b.split()
        for group in sorted(a.split(), key=_list):
            parts = [g for w in whole if (g := group & w)]
            if len(parts) > 1:
                out.append(f"{name}: {said} joined: {' / '.join(sorted(map(_list, parts)))}")
    for layer in old.layers:
        a, b = (_poured(board, name, layer) for board in (old, new))
        if not a[0] and not b[0]:
            continue
        if not a[0] or not b[0]:
            out.append(f"{name}: its pour on {layer} is {'gone' if a[0] else 'new'}")
            continue
        for pad in sorted(a[0].keys() | b[0].keys(), key=natural):
            how = [_how(x.get(pad)) for x in (a[0], b[0])]
            if how[0] != how[1]:
                out.append(f"{name}: the pour on {layer} and {pad}: it {how[0]}, now it {how[1]}")
        both = a[0].keys() & b[0].keys()
        for x, y, said in ((a[1], b[1], "no longer"), (b[1], a[1], "now")):
            apart = sorted((p for p in x - y if {*p} <= both), key=lambda p: [*map(natural, p)])
            if apart:
                more = f", and {len(apart) - 3} pairs more" if len(apart) > 3 else ""
                each = ", ".join(" and ".join(p) for p in apart[:3])
                out.append(f"{name}: {said} in one piece of the pour on {layer}: {each}{more}")
    return out


def _poured(c: Copper, net: str, layer: str) -> tuple[dict[str, str], set[tuple[str, ...]]]:
    """The pads that *net*'s pour on *layer* joins, with how, and each two that share a piece."""
    pads: dict[str, str] = {}
    pairs: set[tuple[str, ...]] = set()
    for piece in c.pieces:
        if (piece.net, piece.layer) == (net, layer):
            pads |= piece.pads
            pairs |= {*combinations(sorted(piece.pads, key=natural), 2)}
    return pads, pairs


def _how(style: str | None) -> str:
    return "did not join" if style is None else "joined solid" if style == "solid" else (
        f"joined by {style} mm spokes")  # fmt: skip


def _rest(old: Copper, new: Copper) -> list[str]:
    return [f"the rest of {n} was {old.rest.get(n, 'no net')}'s, and is {new.rest.get(n, 'none')}'s"
            for n in old.layers if old.rest.get(n) != new.rest.get(n)]  # fmt: skip


# How strands go


def _leads(copper: Copper, net: Net, via: Joint) -> frozenset[tuple[str, frozenset]]:
    """The pads that *via* leads to by the net's tracks and pours, on each layer."""
    apart = Groups((a, b) for a, b, _ in net.every() if via not in (a, b))
    by: dict[str, set[Joint]] = defaultdict(set)
    for s in copper.strands:
        if via in s.ends:
            by[s.layer] |= {*s.ends} - {via}
    for j in net.near.get(via, ()):
        if j[0] == "pour":
            by[copper.pieces[j[1]].layer].add(j)
    return frozenset((layer, frozenset(p for p in net.pads if apart.of(p) in to))
                     for layer, js in by.items() for to in [{apart.of(j) for j in js}])  # fmt: skip


def _vias(old: Copper, new: Copper, before: dict[str, Net], after: dict[str, Net]
          ) -> tuple[Vias, list[str], list[str]]:  # fmt: skip
    """What each signal via of the old board has become: one of its net that leads to the same
    pads if there is one, and then the nearest to where it would be had it moved as those pads
    did. Then what is to be said of those that are left: differences, and notes."""
    pairs: Vias = []
    out: list[str] = []
    notes: list[str] = []
    for name in sorted(before.keys() | after.keys()):
        some = []
        for board, net in ((old, before.get(name)), (new, after.get(name))):
            some.append({j: _leads(board, net, j) for j in net.signal()} if net else {})
        near = []
        for a, leads in some[0].items():
            by = _moved(old, new, leads)
            at = [x + d for x, d in zip(old.vias[a[1]].at, by, strict=True)]
            near += [(leads != to, math.dist(at, new.vias[b[1]].at), a, b)
                     for b, to in some[1].items()]  # fmt: skip
        found: dict[Joint, Joint] = {}
        for *_, a, b in sorted(near):
            if a not in found and b not in found.values():
                found[a] = b
        pairs += found.items()
        for more, which in (
            (len(some[0]) - len(found), "gone"),
            (len(some[1]) - len(found), "new"),
        ):
            if more:
                said = f"{name}: {more} of its signal vias {'is' if more == 1 else 'are'} {which}"
                # Where there is a pour, a via may only no longer be the one that is needed.
                poured = any(p.net == name for board in (old, new) for p in board.pieces)
                (notes if poured else out).append(f"note: {said}" if poured else said)
    return pairs, out, notes


def _moved(old: Copper, new: Copper, leads: Iterable[tuple[str, frozenset]]) -> tuple[float, float]:
    """How far the pads in *leads* have gone, on the average."""
    pads = {p[1] for _, to in leads for p in to}
    by = [[b - a for a, b in zip(old.corners[p].at, new.corners[p].at, strict=True)] for p in pads]
    n = len(by) or 1
    return sum(x for x, _ in by) / n, sum(y for _, y in by) / n


@dataclass
class Ways:
    """The ways of one net on one layer between its pads and signal vias. *plain* has those of
    which nothing is in a pour, *mixed* those of which some is, and *every* those and the rest.
    A *mixed* one may do as well by going to another pad of the pour."""

    every: dict[Pair, set[Word]] = field(default_factory=lambda: defaultdict(set))
    plain: dict[Pair, set[Word]] = field(default_factory=lambda: defaultdict(set))
    mixed: dict[Pair, set[Word]] = field(default_factory=lambda: defaultdict(set))
    loops: int = 0


def _ways(copper: Copper, layer: str, plane: Plane, number: dict[Joint, int],
          called: dict[Joint, Joint]) -> dict[str, Ways]:  # fmt: skip
    """Each net's ways on *layer* between the corners of the triangles, which *number* has,
    through any branch points there are. A via goes by what it is *called*, on both boards."""
    arms: dict[str, dict[Joint, list[tuple[Joint, Word, bool]]]] = {}

    def word(w: Iterable[Side], a: Joint, b: Joint) -> Word:
        return tuple(reduced(w, (number.get(a), number.get(b))))

    # Two that touch with no track between them are joined by a way as well.
    at = {**{("pad", n): c.at for n, c in copper.corners.items()},
          **{("via", n): v.at for n, v in enumerate(copper.vias)}}  # fmt: skip
    touch = [Strand(net, on, (a, b), (at[a], at[b]), 0) for net, pairs in copper.joins.items()
             for a, b, on in pairs if a in at and b in at]  # fmt: skip
    for s in (*copper.strands, *copper.leads, *touch):
        if s.layer == layer:
            a, b = (called.get(j, j) for j in s.ends)
            # A via's corner is a little aside of its middle, where its tracks end.
            ends = [[plane.at[number[j]]] if j in number else [] for j in (a, b)]
            way = np.array([*ends[0], *s.way, *ends[1]], np.int64)
            w = word((c.side for c in plane.word(way)), a, b)
            near = arms.setdefault(s.net, defaultdict(list))
            if (a != b or w) and (b, w, s.poured) not in near[a]:
                near[a].append((b, w, s.poured))
                near[b].append((a, w[::-1], s.poured))
    out = {}
    for name, near in arms.items():
        # An arm that ends at nothing that is compared leads nowhere.
        while ends := [j for j, to in near.items() if j not in number and len(to) == 1]:
            for j in ends:
                for other, w, poured in near.pop(j):
                    if other in near:
                        near[other].remove((j, w[::-1], poured))
        ways = out[name] = Ways()
        for start in (j for j in near if j in number):
            todo: list[tuple[Joint, Word, tuple[Joint, ...], frozenset[bool]]] = [
                (start, (), (start,), frozenset())]  # fmt: skip
            for _ in range(MANY):
                if not todo:
                    break
                j, w, been, kinds = todo.pop()
                for other, more, poured in near[j]:
                    if other not in number:
                        if other not in been:
                            todo.append((other, (*w, *more), (*been, other), kinds | {poured}))
                        continue
                    whole = word((*w, *more), start, other)
                    if start == other:
                        whole = min(whole, whole[::-1])
                    if start < other or (start == other and whole):
                        ways.every[start, other].add(whole)
                        if kinds | {poured} != {True}:
                            kind = ways.mixed if True in kinds | {poured} else ways.plain
                            kind[start, other].add(whole)
        if not any((p.net, p.layer) == (name, layer) for p in copper.pieces):
            ways.loops = _loops(
                {(a, b, w) for a, to in near.items() for b, w, _ in to}, number, word
            )
    return out


def _loops(edges: set[tuple[Joint, Joint, Word]], number: dict[Joint, int],
           word: Callable[[Word, Joint, Joint], Word]) -> int:  # fmt: skip
    """How many loops there are, less those with nothing inside: each branch point is slid along
    to a neighbour until none is left, and what then lies on another strand is one with it."""
    while loose := {a for a, _, _ in edges if a not in number}:
        j = min(loose)
        to = min(((b, w) for a, b, w in edges if a == j and b != j), default=None)
        if to is None:  # it is joined to nothing but itself
            edges = {e for e in edges if e[0] != j}
            continue
        moved = set()
        for a, b, w in edges:
            if a == j:
                a, w = to[0], (*to[1][::-1], *w)
            if b == j:
                b, w = to[0], (*w, *to[1])
            w = word(w, a, b)
            if a != b or w:
                moved.add((a, b, w))
        edges = moved
    ends = {a for a, _, _ in edges}
    parts = Groups((a, b) for a, b, _ in edges).split(ends)
    return len({min((a, b, w), (b, a, w[::-1])) for a, b, w in edges}) - len(ends) + len(parts)


def _slid(old: Copper, new: Copper, net: Net, pair: tuple[Joint, Joint]) -> np.ndarray:
    """The line that a via has gone along, from the old board to the new: along its own track,
    if it is on that yet and the pads it leads to have stayed, or else straight."""
    a, b = (board.vias[j[1]].at for board, j in zip((old, new), pair, strict=True))
    found = [LineString([a, b])]
    if math.hypot(*_moved(old, new, _leads(old, net, pair[0]))) < STILL < math.dist(a, b):
        slides = []
        for board, j, to in ((old, pair[0], b), (new, pair[1], a)):
            for s in (s for s in board.strands if j in s.ends):
                line, p = LineString(s.way if s.ends[0] == j else s.way[::-1]), Point(to)
                if line.distance(p) <= s.width / 2:
                    way = get_coordinates(substring(line, 0, line.project(p))).tolist()
                    slides.append(LineString([*way, to] if board is old else [*way, to][::-1]))
        found = sorted(slides, key=lambda line: line.length)[:1] or found
    line = found[0]
    return get_coordinates(line)


def _motion(old: Copper, new: Copper, names: list[str], still: dict, slides: list[np.ndarray]
            ) -> Callable[[int], np.ndarray]:  # fmt: skip
    """Where the corners *names*, and then the vias that go along *slides*, are at each time from
    0 to ``STEPS``."""
    a, b = (np.array([still.get(n) or board.corners[n].at for n in names], float)
            for board in (old, new))  # fmt: skip
    lines = [LineString(way) for way in slides]
    off = np.array([aside(f"via {n}") for n in range(len(slides))], float).reshape(-1, 2)
    turns = []
    for ref, (x, y, angle, _) in old.poses.items():
        to = new.poses[ref]
        by = (to[2] - angle + 180) % 360 - 180  # KiCad's turn is to the left
        if by == -180 and angle % 360 >= 180:
            by = 180
        mine = [n for n, c in enumerate(names) if c in old.corners and old.corners[c].part == ref]
        if by and mine:
            turns.append((mine, np.array((x, y), float), np.array(to[:2], float), by))

    def at(t: int) -> np.ndarray:
        f = t / STEPS
        out = a + (b - a) * f
        for mine, x0, x1, by in turns if t < STEPS else ():
            for n in mine:
                p = a[n] - x0
                out[n] = x0 + (x1 - x0) * f + turned((p[0], p[1]), by * f)
        vias = [get_coordinates(line.interpolate(f, normalized=True))[0] for line in lines]
        return np.round(np.vstack([out, np.array(vias, float).reshape(-1, 2) + off])).astype(
            np.int64
        )

    return at


def _strands(old: Copper, new: Copper, before: dict[str, Net], after: dict[str, Net],
             notes: list[str]) -> list[str]:  # fmt: skip
    pairs, out, more = _vias(old, new, before, after)
    notes += more
    rim = frame([c.at for board in (old, new) for c in board.corners.values()])
    slides = [_slid(old, new, before[old.vias[pair[0][1]].net], pair) for pair in pairs]
    for layer in old.layers:
        names = sorted([*(n for n, c in old.corners.items() if layer in c.shapes), *rim],
                       key=natural)  # fmt: skip
        # A via that is in a pad of its net, on either board, is part of that pad here.
        here = [n for n, (a, b) in enumerate(pairs)
                if not _in_pad(old, a, layer) and not _in_pad(new, b, layer)]  # fmt: skip
        at = _motion(old, new, names, rim, [slides[n] for n in here])
        number: dict[Joint, int] = {("pad", n): i for i, n in enumerate(names)}
        labels = list(names)
        called: list[dict[Joint, Joint]] = [{}, {}]
        for n in here:
            number["signal", str(n)] = len(labels)
            for by, j in zip(called, pairs[n], strict=True):
                by[j] = ("signal", str(n))
            via = new.vias[pairs[n][1][1]]
            labels.append(f"the via of {via.net} at {via.at[0] / NM:.2f}, {via.at[1] / NM:.2f}")
        plane = Plane.over(labels, at(0))
        was = _ways(old, layer, plane, number, called[0])
        carried = [(some, pair, Way((number[pair[0]], number[pair[1]]), [*word]))
                   for ways in was.values() for some in (ways.every, ways.plain, ways.mixed)
                   for pair, words in some.items() for word in words]  # fmt: skip
        moving = Carried(plane, [way for *_, way in carried], at)
        try:
            moving.run()
        except Stuck as wrong:
            out.append(f"{layer}: the old board cannot be carried to the new one: {wrong}")
            continue
        notes += [f"note: {layer}: {labels[a]}|{labels[b]} is flipped to {labels[c]}|{labels[d]}"
                  for (a, b), (c, d) in moving.flips]  # fmt: skip
        for some, pair, _ in carried:
            some[pair] = set()
        for some, pair, way in carried:
            word = tuple(way.word)
            some[pair].add(min(word, word[::-1]) if pair[0] == pair[1] else word)
        now = _ways(new, layer, plane, number, called[1])
        for name in sorted(was.keys() | now.keys()):
            shared = _poured(old, name, layer)[1] & _poured(new, name, layer)[1]
            poured = any((p.net, p.layer) == (name, layer) for p in (*old.pieces, *new.pieces))
            a, b = was.get(name, Ways()), now.get(name, Ways())
            said = _compared(a, b, plane, number, shared, poured)
            out += [f"{name}, {layer}: {what}" for what in said]
    return out


def _in_pad(board: Copper, via: Joint, layer: str) -> bool:
    v = board.vias[via[1]]
    return any(c.net == v.net and layer in c.shapes and c.shapes[layer].covers(Point(v.at))
               for c in board.corners.values())  # fmt: skip


def _compared(was: Ways, now: Ways, plane: Plane, number: dict[Joint, int],
              shared: set[tuple[str, ...]], poured: bool) -> list[str]:  # fmt: skip
    """The same if the ways that both have join all that a way of either joins, and no loop is
    made or undone: a branch point that slides along a net to a pad adds a way or takes one away.
    *shared* has the pads that are in one piece of pour on both boards. Where the net is
    *poured* the pour makes loops of its own, and their number says nothing."""
    both = {p for p in was.every.keys() & now.every.keys() if was.every[p] & now.every[p]}
    strict = Groups(both)
    ring = was.loops or now.loops
    loose = Groups([*both, *((("pad", a), ("pad", b)) for a, b in shared)])

    def text(pair: Pair) -> str:
        return " to ".join(plane.names[number[j]] for j in pair)

    out = []
    for one, other, said in ((was, now, "is gone"), (now, was, "is new")):
        for ways, joined in ((one.plain, strict), (one.mixed, loose)):
            for pair in sorted(ways, key=text):
                tied = joined.of(pair[0]) == joined.of(pair[1]) and pair[0] != pair[1]
                # Round a ring, what else joins two ends says nothing of the way between them.
                if pair in both or (tied and not (ring and pair in other.every)):
                    continue
                if pair not in other.every:
                    out.append(f"the way from {text(pair)} {said}")
                elif one is was or pair not in was.plain.keys() | was.mixed.keys():
                    a, b = (min(some.every[pair]) for some in (was, now))
                    out.append(f"{text(pair)} {_other_way(a, b, number[pair[0]], plane)}")
    if not poured and (by := now.loops - was.loops):
        out.append(f"its tracks make {abs(by)} {'more' if by > 0 else 'fewer'} loops")
    return out


def _other_way(was: tuple[Side, ...], now: tuple[Side, ...], start: int, plane: Plane) -> str:
    """In words, what the way *now* has on its other hand from the way *was*, or, if there is
    nothing that both go by, what only one of them does."""
    a, b = (_hands(w, start, plane) for w in (was, now))
    both = sorted(a.keys() & b.keys(), key=lambda n: natural(plane.names[n]))
    if out := [f"{plane.names[n]} on its {a[n]}, now on its {b[n]}" for n in both if a[n] != b[n]]:
        return "passed " + "; ".join(out)
    said = [", ".join(f"{plane.names[n]} on its {hand}" for n, hand in some.items()
                      if n not in both) or "nothing else" for some in (a, b)]  # fmt: skip
    return f"went past {said[0]}, and now goes past {said[1]}"


def _hands(word: tuple[Side, ...], start: int, plane: Plane) -> dict[int, str]:
    """The corners that a way goes by, and the hand each is on, for one that sets out from the
    corner *start*."""
    if not word:
        return {}
    a, b = word[0]
    if plane.third.get((a, b)) != start:
        a, b = b, a
    # Out of a triangle whose corners go clockwise a, b: a is on the left.
    out = {a: "left", b: "right"}
    left, right = a, b
    for s in word[1:]:
        if left in s:
            right = s[0] if s[1] == left else s[1]
            out.setdefault(right, "right")
        else:
            left = s[0] if s[1] == right else s[1]
            out.setdefault(left, "left")
    return out
