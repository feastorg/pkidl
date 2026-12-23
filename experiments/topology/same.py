"""Whether two boards have the same topology, and in words what differs.

The old board's triangles are carried along to where the new board has its parts: each goes in
a straight line and turns the shorter way, to the right at a half turn. A via goes in a straight
line from where it was. What each net's ways are over those triangles is then compared.

A branch point may slide along its net, so it is not compared: the ways between the pads and
vias it joins are. Pours are compared by what they join.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Iterable

import numpy as np
from copper import Copper, Groups, Joint, frame, turned
from nets import Net, nets
from plane import STEPS, Carried, End, Plane, Side, Stuck, Way, reduced

from pkidl.circuit import natural

Ways = dict[tuple[Joint, Joint], list[tuple[Side, ...]]]  # between two ends, each way there is
MANY = 400  # the most ways that are followed out of one end


def differences(old: Copper, new: Copper) -> tuple[list[str], list[str]]:
    """Each difference, and what else there is to tell."""
    if out := _parts(old, new):
        return out, []
    before, after = nets(old), nets(new)
    out = [f"{a} and {b} touch on {layer}" for layer, a, b in new.touching
           if (layer, a, b) not in old.touching]  # fmt: skip
    notes: list[str] = []
    for name in sorted(before.keys() | after.keys()):
        out += _joined(name, before.get(name), after.get(name), old, new, notes)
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


def _joined(name: str, was: Net | None, now: Net | None, old: Copper, new: Copper,
            notes: list[str]) -> list[str]:  # fmt: skip
    if was is None or now is None:
        return []  # it has no pads, or its copper is told of below
    out = []
    for a, b, gone in ((was, now, True), (now, was, False)):
        for how, strands in (("", True), (" by pours and vias", False)):
            whole = b.split(strands=strands)
            groups = [[g for w in whole if (g := group & w)] for group in a.split(strands=strands)]
            parted = sorted(" / ".join(sorted(map(_list, g))) for g in groups if len(g) > 1)
            said = [f"{name}: {'no longer' if gone else 'now'} joined{how}: {p}" for p in parted]
            if gone or strands:
                out += said
            else:
                notes += [f"note: {line}" for line in said]
            if parted:
                break  # what is not joined at all is not joined by pours either
    pours: list[dict[str, dict[str, str]]] = []
    counts: list[dict[str, int]] = []
    for board in (old, new):
        found: dict[str, dict[str, str]] = {}
        count: dict[str, int] = defaultdict(int)
        for piece in board.pieces:
            if piece.net == name and piece.pads:
                found.setdefault(piece.layer, {}).update(piece.pads)
                count[piece.layer] += 1
        pours.append(found)
        counts.append(count)
    for layer in sorted(pours[0].keys() | pours[1].keys()):
        a, b = (p.get(layer, {}) for p in pours)
        if not a or not b:
            out.append(f"{name}: its pour on {layer} is {'gone' if a else 'new'}")
            continue
        for pad in sorted(a.keys() | b.keys(), key=natural):
            if a.get(pad) != b.get(pad):
                how = [_how(x.get(pad)) for x in (a, b)]
                out.append(f"{name}: the pour on {layer} and {pad}: it {how[0]}, now it {how[1]}")
        if counts[0][layer] != counts[1][layer]:
            notes.append(f"note: {name}: the pour on {layer} had {counts[0][layer]} pieces with "
                         f"pads and has {counts[1][layer]}")  # fmt: skip
    return out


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
          ) -> tuple[dict[Joint, Joint], list[Joint], list[Joint]]:  # fmt: skip
    """Which via of the new board each via that carries, and that a strand ends at, has become:
    one of its net that leads to the same pads if there is one, and then the nearest to where
    it would be had it moved as those pads did. And those that are left."""
    pairs, left, more = {}, [], []
    for name in before.keys() | after.keys():
        some = []
        for board, net in ((old, before.get(name)), (new, after.get(name))):
            ended = net.ended & net.carry if net else set()
            some.append({j: _leads(board, net, j) for j in sorted(ended)} if net else {})
        near = []
        for a, leads in some[0].items():
            pads = {p[1] for _, to in leads for p in to}
            x, y = old.vias[a[1]].at
            if pads:
                x += sum(new.corners[p].at[0] - old.corners[p].at[0] for p in pads) / len(pads)
                y += sum(new.corners[p].at[1] - old.corners[p].at[1] for p in pads) / len(pads)
            near += [(leads != to, math.dist((x, y), new.vias[b[1]].at), a, b)
                     for b, to in some[1].items()]  # fmt: skip
        for *_, a, b in sorted(near):
            if a not in pairs and b not in pairs.values():
                pairs[a] = b
        left += [a for a in some[0] if a not in pairs]
        more += [b for b in some[1] if b not in pairs.values()]
    return pairs, sorted(left), sorted(more)


def _ways(copper: Copper, layer: str, plane: Plane, number: dict[str, int], tied: dict[Joint, Joint]
          ) -> tuple[dict[str, Ways], dict[str, int]]:  # fmt: skip
    """For each net, the ways on *layer* between its pads and the vias in *tied*, through any
    branch points there are; and how many loops they make. The word of each is reduced."""
    arms: dict[str, dict[Joint, list[tuple[Joint, tuple[Side, ...]]]]] = {}

    def end(j: Joint) -> End:
        return number[j[1]] if j[0] == "pad" else None

    for s in copper.strands:
        if s.layer == layer:
            # A via that is not matched is a branch point, and its number is only this board's.
            a, b = (tied.get(j, ("free", *j[1:]) if j[0] == "via" else j) for j in s.ends)
            word = tuple(reduced((c.side for c in plane.word(s.way)), (end(a), end(b))))
            net = arms.setdefault(s.net, defaultdict(list))
            if (a != b or word) and (b, word) not in net[a]:
                net[a].append((b, word))
                net[b].append((a, word[::-1]))
    fixed = set(tied.values())
    out: dict[str, Ways] = {}
    loops = {}
    for name, near in arms.items():
        # An arm that ends at nothing that is compared leads nowhere.
        while ends := [j for j, to in near.items()
                       if j[0] != "pad" and j not in fixed and len(to) == 1]:  # fmt: skip
            for j in ends:
                for other, word in near.pop(j):
                    if other in near:
                        near[other].remove((j, word[::-1]))
        ways: Ways = defaultdict(list)
        for start in near:
            if start[0] != "pad" and start not in fixed:
                continue
            todo: list[tuple[Joint, tuple[Side, ...], tuple[Joint, ...]]] = [(start, (), (start,))]
            for _ in range(MANY):
                if not todo:
                    break
                j, word, been = todo.pop()
                for other, more in near[j]:
                    if other[0] == "pad" or other in fixed:
                        whole = tuple(reduced([*word, *more], (end(start), end(other))))
                        if (start != other or whole) and (start, str(whole)) <= (other, str(whole)):
                            some = ways[start, other]
                            if whole not in some and (start != other or whole[::-1] not in some):
                                some.append(whole)
                    elif other not in been:
                        todo.append((other, (*word, *more), (*been, other)))
        out[name] = dict(ways)
        loops[name] = _loops(near, fixed, end)
    return out, loops


def _loops(near: dict, fixed: set[Joint], end) -> int:  # noqa: ANN001
    """How many loops there are, less those with nothing inside: each branch point is slid along
    to a neighbour until none is left, and what then lies on another strand is one with it."""
    edges = {(a, b, w) for a, to in near.items() for b, w in to}
    while loose := [j for e in edges for j in e[:1] if j[0] != "pad" and j not in fixed]:
        j = min(loose)
        to = min((b, w) for a, b, w in edges if a == j)
        if to[0] == j:
            edges = {e for e in edges if j not in e[:2]}
            continue
        back = to[1][::-1]
        moved = set()
        for a, b, w in edges:
            if a == j:
                a, w = to[0], (*back, *w)
            if b == j:
                b, w = to[0], (*w, *to[1])
            w = tuple(reduced(w, (end(a), end(b))))
            if a != b or w:
                moved.add((a, b, w))
        edges = moved
    ends = {a for a, _, _ in edges}
    parts = Groups((a, b) for a, b, _ in edges).split(ends)
    return len({min((a, b, w), (b, a, w[::-1])) for a, b, w in edges}) - len(ends) + len(parts)


def _motion(old: Copper, new: Copper, names: list[str], rim: dict, vias: list[tuple[Joint, Joint]]):
    """Where the corners *names* and the *vias* are at each time from 0 to ``STEPS``."""
    a = np.array([rim.get(n) or old.corners[n].at for n in names], float)
    b = np.array([rim.get(n) or new.corners[n].at for n in names], float)
    v = np.array([old.vias[i[1]].at for i, _ in vias], float).reshape(-1, 2)
    w = np.array([new.vias[j[1]].at for _, j in vias], float).reshape(-1, 2)
    part = [old.corners[n].part if n in old.corners else "" for n in names]
    turns = {}
    for ref, (x, y, angle, _) in old.poses.items():
        to = new.poses[ref]
        by = (to[2] - angle + 180) % 360 - 180  # KiCad's turn is to the left: a half is -180
        if by:
            turns[ref] = (np.array((x, y), float), np.array(to[:2], float), by)
    mine = {ref: [n for n, p in enumerate(part) if p == ref] for ref in turns}

    def at(t: int) -> tuple[np.ndarray, np.ndarray]:
        if t == STEPS:
            return b.astype(np.int64), w.astype(np.int64)
        f = t / STEPS
        out = a + (b - a) * f
        for ref, (x0, x1, by) in turns.items():
            for n in mine[ref]:
                p = a[n] - x0
                out[n] = x0 + (x1 - x0) * f + turned((p[0], p[1]), by * f)
        return np.round(out).astype(np.int64), np.round(v + (w - v) * f).astype(np.int64)

    return at


def _strands(old: Copper, new: Copper, before: dict[str, Net], after: dict[str, Net],
             notes: list[str]) -> list[str]:  # fmt: skip
    pairs, left, more = _vias(old, new, before, after)
    out: list[str] = []
    # That is no difference by itself: what it joined is compared, and how the rest goes.
    notes += [f"note: {old.vias[j[1]].net}: no via has the place of one that carried" for j in left]
    notes += [f"note: {new.vias[j[1]].net}: a via carries that has no like before" for j in more]
    vias = sorted(pairs.items())
    rim = frame([c.at for board in (old, new) for c in board.corners.values()])
    for layer in old.layers:
        names = sorted([*(n for n, c in old.corners.items() if layer in c.shapes), *rim],
                       key=natural)  # fmt: skip
        number = {n: i for i, n in enumerate(names)}
        at = _motion(old, new, names, rim, vias)
        plane = Plane.over(names, at(0)[0])
        # A via that is matched goes by one name on both boards: its number on the new one.
        was, loops0 = _ways(old, layer, plane, number, pairs)
        loose = {b: n for n, (_, b) in enumerate(vias)}
        carried: list[Way] = []
        for ways in was.values():
            for ends, words in ways.items():
                a, b = (number[j[1]] if j[0] == "pad" else None for j in ends)
                for word in words:
                    carried.append(Way((a, b), (loose.get(ends[0]), loose.get(ends[1])), [*word]))
        moving = Carried(plane, carried, at)
        try:
            moving.run()
        except Stuck as wrong:
            out.append(f"{layer}: the old board cannot be carried to the new one: {wrong}")
            continue
        notes += [f"note: {layer}: {names[a]}|{names[b]} is flipped to {names[c]}|{names[d]}"
                  for (a, b), (c, d) in moving.flips]  # fmt: skip
        now, loops1 = _ways(new, layer, plane, number, {b: b for b in pairs.values()})
        inside = {("pad", n): {i} for n, i in number.items()}
        inside |= {b: {*t} for (_, b), t in zip(vias, moving.inside, strict=True)}
        ends = iter(carried)
        for name, ways in was.items():
            was[name] = {k: [tuple(next(ends).word) for _ in w] for k, w in ways.items()}
        for name in sorted(was.keys() | now.keys()):
            out += [f"{name}, {layer}: {what}" for what in _compared(
                was.get(name, {}), now.get(name, {}), plane, inside, new,
                loops1.get(name, 0) - loops0.get(name, 0))]  # fmt: skip
    return out


def _compared(was: Ways, now: Ways, plane: Plane, inside: dict[Joint, set[int]], new: Copper,
              loops: int) -> list[str]:  # fmt: skip
    """The same if the ways that both have join all that either joins, and no loop is made or
    undone: a branch point that slides along a net to a pad adds a way or takes one away."""
    both = {k for k in was.keys() & now.keys() if {*was[k]} & {*now[k]}}
    ends = {j for k in (*was, *now) for j in k}
    a, b, c = (Groups(k).split(ends) for k in (was, now, both))
    if a == b == c and not loops:
        return []

    def called(j: Joint) -> str:
        if j[0] == "pad":
            return j[1]
        x, y = new.vias[j[1]].at
        return f"its via at {x / 1e6:.2f}, {y / 1e6:.2f}"

    def text(pair: tuple[Joint, Joint]) -> str:
        return f"{called(pair[0])} to {called(pair[1])}"

    out = []
    shared = Groups(both)
    for pair in sorted(was.keys() & now.keys() - both, key=text):
        if shared.of(pair[0]) != shared.of(pair[1]) or loops:
            how = _other_way(was[pair][0], now[pair][0], inside[pair[0]], plane)
            out.append(f"{text(pair)} {how}")
    for some, others, said in ((was, now, "is gone"), (now, was, "is new")):
        joined = Groups(others)
        for pair in sorted(some.keys() - others.keys(), key=text):
            if joined.of(pair[0]) != joined.of(pair[1]) or loops:
                out.append(f"the way from {text(pair)} {said}")
    for pair in sorted(both, key=text):
        if loops and len(was[pair]) != len(now[pair]):
            out.append(f"{text(pair)} had {len(was[pair])} ways and has {len(now[pair])}")
    if loops:
        out.append(f"its tracks make {abs(loops)} {'more' if loops > 0 else 'fewer'} loops")
    return out or [f"its ways were {', '.join(sorted(map(text, was)))}, and are "
                   f"{', '.join(sorted(map(text, now)))}"]  # fmt: skip


def _other_way(was: tuple[Side, ...], now: tuple[Side, ...], start: set[int], plane: Plane) -> str:
    """In words, what the way *now* has on its other hand from the way *was*, or, if there is
    nothing that both go by, what only one of them does."""
    a, b = (_hands(w, start, plane) for w in (was, now))
    both = sorted(a.keys() & b.keys(), key=lambda n: natural(plane.names[n]))
    if out := [f"{plane.names[n]} on its {a[n]}, now on its {b[n]}" for n in both if a[n] != b[n]]:
        return "passed " + "; ".join(out)
    said = [", ".join(f"{plane.names[n]} on its {hand}" for n, hand in some.items()
                      if n not in both) or "nothing else" for some in (a, b)]  # fmt: skip
    return f"went past {said[0]}, and now goes past {said[1]}"


def _hands(word: tuple[Side, ...], start: set[int], plane: Plane) -> dict[int, str]:
    """The corners that a way goes by, and the hand each is on, for one that sets out from the
    triangle that *start* is in or is a corner of."""
    if not word:
        return {}
    a, b = word[0]
    if plane.third.get((a, b)) not in start:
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
