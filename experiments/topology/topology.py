"""The topology of a finished board, as a file, and what can be asked of it.

``python experiments/topology/topology.py read BOARD -o FILE`` writes it. ``check FILE`` reads
it, writes it again the same, and holds it to the level's rules. ``same OLD NEW`` compares two
boards, ``room BOARD`` tests every gap, and ``show FILE`` is the form for people. ``check``,
``same`` and ``room`` exit with 0 for yes, 1 for no; an error is 2.

The file has a line for each thing, in words with spaces between. ``A|B`` is a side of a
triangle, and ``s3.2`` is where strand 3 goes over its second side. Left and right are as seen
from the front, on every layer.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections import Counter, defaultdict
from collections.abc import Container, Iterable
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from copper import NM, Copper, Groups, Joint, frame, load
from nets import Net, nets
from plane import Plane, Side, tidied
from room import full
from same import differences

from pkidl.circuit import natural

HEAD = "topology 1"
Place = tuple[str, int]  # a strand, and which of the sides it goes over, from 1


@dataclass
class Thread:
    """A strand, in the file: its ends by name, and the sides it goes over in order. *first* is
    the third corner of the triangle it sets out in, where nothing else says which that is."""

    name: str
    net: str
    width: str  # in millimetres
    ends: tuple[str, str]
    word: list[tuple[str, str]]
    first: str = ""


@dataclass
class Layer:
    name: str
    corners: dict[str, str] = field(default_factory=dict)  # each one's net
    triangles: list[tuple[str, str, str]] = field(default_factory=list)  # clockwise
    points: dict[str, tuple[str, tuple[str, ...]]] = field(default_factory=dict)  # net, triangle
    strands: dict[str, Thread] = field(default_factory=dict)
    sides: dict[tuple[str, str], list[Place]] = field(default_factory=dict)


@dataclass
class Topology:
    layers: list[Layer] = field(default_factory=list)
    rest: dict[str, str] = field(default_factory=dict)  # which net has the rest of a layer
    # Name, net, layer, its pads and how each is joined, and where a track is on it.
    pours: list[tuple[str, str, str, list[tuple[str, str]], list[str]]] = field(
        default_factory=list
    )
    # Name, net, whether it carries, and what it joins.
    vias: list[tuple[str, str, bool, list[str]]] = field(default_factory=list)
    joined: list[tuple[str, str, str]] = field(default_factory=list)  # net, and two that touch
    touching: list[tuple[str, str, str]] = field(default_factory=list)  # layer and two nets


# From a board


def planes(copper: Copper, rim: dict) -> dict[str, tuple[Plane, dict[str, int]]]:
    out = {}
    for layer in copper.layers:
        some = {n: c.at for n, c in copper.corners.items() if layer in c.shapes} | rim
        names = sorted(some, key=natural)
        plane = Plane.over(names, np.array([some[n] for n in names], np.int64))
        out[layer] = plane, {n: i for i, n in enumerate(names)}
    return out


def _names(copper: Copper, found: dict[str, Net]) -> dict[Joint, str]:
    """A name for each via, branch point, loose end and piece of pour: its net, what it is,
    and the pads it leads to, one for each strand or pour it is on."""
    out: dict[Joint, str] = {("pad", n): n for n in copper.corners}
    seen: dict[str, int] = defaultdict(int)
    for net in found.values():
        near: dict[Joint, set[Joint]] = defaultdict(set)
        for a, b, _ in net.every():
            near[a].add(b)
            near[b].add(a)

        told = {*net.told()}

        def first(start: Joint, by: Joint, near: dict[Joint, set[Joint]] = near) -> str:
            """The nearest pad that is reached from *start* through *by*."""
            done, now = {start}, {by}
            while now:
                if pads := [j[1] for j in now if j[0] == "pad"]:
                    return min(pads, key=natural)
                done |= now
                now = {k for j in now for k in near[j]} - done
            return ""

        for j in sorted(near, key=str):
            if j[0] == "pad" or (j[0] == "via" and j not in told) or (
                j[0] == "pour" and j not in net.kept and not copper.pieces[j[1]].pads):  # fmt: skip
                continue
            kind = "pour" if j[0] == "pour" else "via" if j[0] == "via" else (
                "branch" if sum(j in pair for pair in net.strands) > 1 else "end")  # fmt: skip
            to = sorted({p for k in near[j] if (p := first(j, k))}, key=natural)
            name = f"{net.name}:{kind}:{'+'.join(to[:4])}"
            seen[name] += 1
            out[j] = name if seen[name] == 1 else f"{name}~{seen[name]}"
    return out


def topology(copper: Copper) -> Topology:
    found = nets(copper)
    names = _names(copper, found)
    out = Topology(rest=copper.rest, touching=copper.touching)
    corners = [c.at for c in copper.corners.values()]
    for layer, (plane, number) in planes(copper, frame(corners)).items():
        out.layers.append(_layer(copper, layer, plane, number, names))
    for k, piece in enumerate(copper.pieces):
        if ("pour", k) in found[piece.net].kept or piece.pads:
            points = {j for j, on, _ in found[piece.net].runs
                      if on == ("pour", k) and j[1] not in piece.pads}  # fmt: skip
            out.pours.append((names["pour", k], piece.net, piece.layer,
                              sorted(piece.pads.items(), key=lambda p: natural(p[0])),
                              sorted((names[j] for j in points), key=natural)))  # fmt: skip
    for net in found.values():
        for via in net.told():
            to = sorted((names[j] for j in net.near[via] if j in names and j[0] != "via"),
                        key=natural)  # fmt: skip
            out.vias.append((names[via], net.name, via in net.carry, to))
        for a, b, _ in net.joins:
            if a[0] == b[0] and a in names and b in names:  # a pad and a via are told of above
                x, y = sorted((names[a], names[b]))
                out.joined.append((net.name, x, y))
    out.joined = sorted(set(out.joined))
    out.pours.sort(key=lambda p: natural(p[0]))
    out.vias.sort(key=lambda v: natural(v[0]))
    return out


def _layer(copper: Copper, name: str, plane: Plane, number: dict[str, int],
           names: dict[Joint, str]) -> Layer:  # fmt: skip
    out = Layer(name)
    for n in plane.names:
        out.corners[n] = copper.corners[n].net if n in copper.corners else ""
    label = plane.names
    for t in plane.triangles():
        k = min(range(3), key=lambda k, t=t: natural(label[t[k]]))
        out.triangles.append((label[t[k]], label[t[(k + 1) % 3]], label[t[(k + 2) % 3]]))
    out.triangles.sort(key=lambda t: [natural(n) for n in t])

    strands = [s for s in copper.strands if s.layer == name]
    ends = [tuple(number[j[1]] if j[0] == "pad" else None for j in s.ends) for s in strands]
    drawn = [plane.word(s.way) for s in strands]
    faces = [plane.faces(s.way, e, w) for s, e, w in zip(strands, ends, drawn, strict=True)]
    words, sides = tidied(drawn, ends, faces)
    raw = []
    for n, (s, word) in enumerate(zip(strands, words, strict=True)):
        called = [names[j] for j in s.ends]
        if not word and called[0] == called[1]:
            continue  # it goes round nothing, back to its start
        if natural(called[1]) < natural(called[0]):
            called.reverse()
            word.reverse()
            faces[n].reverse()
        raw.append((called, s, n, word))
    raw.sort(key=lambda r: ([natural(n) for n in (r[1].net, *r[0])],
                            [natural(label[i]) for c, _ in r[3] for i in c]))  # fmt: skip
    place: dict[tuple[int, int], Place] = {}
    for i, (called, s, n, word) in enumerate(raw, 1):
        one = Thread(f"s{i}", s.net, f"{s.width / NM:g}", (called[0], called[1]), [])
        out.strands[one.name] = one
        for k, (c, m) in enumerate(word, 1):
            one.word.append(_pair(label, c)[0])
            place[n, m] = one.name, k
        if _open(one, out.corners):
            known = {called[0], *(one.word[0] if one.word else called)}
            (one.first,) = {label[i] for i in faces[n][0]} - known
        for j, end in zip(s.ends, (s.way[0], s.way[-1]), strict=True):
            if j[0] != "pad":
                t = plane.triangle_at(end)
                out.points[names[j]] = s.net, tuple(sorted((label[i] for i in t), key=natural))
    out.points = dict(sorted(out.points.items(), key=lambda p: natural(p[0])))
    for c, some in sides.items():
        pair, back = _pair(label, c)
        out.sides[pair] = [place[at] for at in (some[::-1] if back else some)]
    out.sides = dict(sorted(out.sides.items(), key=lambda p: [natural(n) for n in p[0]]))
    return out


def _open(s: Thread, corners: Container[str]) -> bool:
    """Whether the sides that *s* goes over do not say which triangle it sets out in: two have
    the corner it starts at and its first side, or the corner that it goes straight to."""
    if s.ends[0] not in corners:
        return False
    return s.ends[0] in s.word[0] if s.word else s.ends[1] in corners


def _pair(label: list[str], c: Side) -> tuple[tuple[str, str], bool]:
    """The names of the side *c*, in order, and whether that is the other way about."""
    a, b = label[c[0]], label[c[1]]
    return ((b, a), True) if natural(b) < natural(a) else ((a, b), False)


# The file


def _said(name: str) -> str:
    """*name* as one word of the file."""
    return "%" if not name else re.sub(r"[%|=\s]", lambda m: f"%{ord(m[0]):02X}", name)


def _name(word: str) -> str:
    return "" if word == "%" else re.sub(r"%([0-9A-F]{2})", lambda m: chr(int(m[1], 16)), word)


def dump(t: Topology) -> str:
    def words(*some: str) -> str:
        return " ".join(_said(w) for w in some)

    def pairs(some: Iterable[tuple[str, str]]) -> str:
        return " ".join(f"{_said(a)}|{_said(b)}" for a, b in some)

    out = [HEAD]
    out += [f"rest {words(layer, net)}" for layer, net in t.rest.items()]
    for layer in t.layers:
        out.append(f"layer {_said(layer.name)}")
        out += [f"corner {words(n, net)}" for n, net in layer.corners.items()]
        out += [f"triangle {words(*some)}" for some in layer.triangles]
        out += [f"point {words(n, net, *some)}" for n, (net, some) in layer.points.items()]
        for s in layer.strands.values():
            said = words(s.name, s.net, s.width, *s.ends, *([s.first] if s.first else []))
            out.append(f"strand {said} : {pairs(s.word)}".rstrip())
        out += [f"side {pairs([s])} : {' '.join(f'{n}.{k}' for n, k in some)}"
                for s, some in layer.sides.items()]  # fmt: skip
    for name, net, layer, pads, points in t.pours:
        said = " ".join(f"{_said(p)}={how}" for p, how in pads)
        out.append(f"pour {words(name, net, layer)} : {said} : {words(*points)}".rstrip())
    out += [f"via {words(name, net)} {'carries' if carries else 'stitches'} : {words(*to)}".rstrip()
            for name, net, carries, to in t.vias]  # fmt: skip
    out += [f"joined {words(*some)}" for some in t.joined]
    out += [f"touching {words(*some)}" for some in t.touching]
    return "\n".join(out) + "\n"


def parse(text: str) -> Topology:
    lines = text.split("\n")
    if lines[0] != HEAD:
        raise ValueError(f"line 1: not '{HEAD}'")
    t = Topology()
    for n, line in enumerate(lines[1:], 2):
        if line:
            try:
                _line(t, line)
            except (ValueError, IndexError, TypeError) as wrong:
                raise ValueError(f"line {n} cannot be read ({wrong}): {line}") from wrong
    return t


def _line(t: Topology, line: str) -> None:
    head, *parts = [p.split() for p in line.split(" :")]
    kind, *raw = head
    w = [_name(x) for x in raw]

    def pair(word: str) -> tuple[str, str]:
        a, b = word.split("|")
        return _name(a), _name(b)

    if kind in ("corner", "triangle", "point", "strand", "side") and not t.layers:
        raise ValueError("it is before any layer")
    if kind == "rest":
        (layer, net) = w
        t.rest[layer] = net
    elif kind == "layer":
        (name,) = w
        t.layers.append(Layer(name))
    elif kind == "corner":
        (name, net) = w
        t.layers[-1].corners[name] = net
    elif kind == "triangle":
        (a, b, c) = w
        t.layers[-1].triangles.append((a, b, c))
    elif kind == "point":
        name, net, a, b, c = w
        t.layers[-1].points[name] = net, (a, b, c)
    elif kind == "strand":
        name, net, width, a, b, *first = w
        t.layers[-1].strands[name] = Thread(
            name, net, width, (a, b), [pair(x) for x in parts[0]], *first)  # fmt: skip
    elif kind == "side":
        places = [x.rsplit(".", 1) for x in parts[0]]
        t.layers[-1].sides[pair(raw[0])] = [(name, int(k)) for name, k in places]
    elif kind == "pour":
        pads = [x.split("=") for x in parts[0]]
        name, net, layer = w
        t.pours.append((name, net, layer, [(_name(p), how) for p, how in pads],
                        [_name(x) for x in parts[1]]))  # fmt: skip
    elif kind == "via":
        name, net, says = w
        if says not in ("carries", "stitches"):
            raise ValueError("a via carries or stitches")
        t.vias.append((name, net, says == "carries", [_name(x) for x in parts[0]]))
    elif kind in ("joined", "touching"):
        (a, b, c) = w
        (t.joined if kind == "joined" else t.touching).append((a, b, c))
    else:
        raise ValueError("no such kind of line")


# The verifier


def verify(t: Topology) -> list[str]:
    """What is wrong with *t* by the level's own rules; nothing where it is sound."""
    out = [f"{a} and {b} touch on {layer}" for layer, a, b in t.touching]
    for layer in t.layers:
        out += [f"{layer.name}: {what}" for what in _triangles(layer) or _strands(layer)]
    return out + _names_agree(t) + _complete(t)


def _names_agree(t: Topology) -> list[str]:
    """What is told of twice, and what a line names that is not there, or is another net's."""
    layers = {layer.name for layer in t.layers}
    out = [f"{n} is told of twice" for n, k in Counter(
        [layer.name for layer in t.layers] + [p[0] for p in t.pours] + [v[0] for v in t.vias]
    ).items() if k > 1]  # fmt: skip
    out += [f"there is no layer {n}" for n in {*t.rest, *(p[2] for p in t.pours)} - layers]
    nets = {n: net for layer in t.layers for n, net in layer.corners.items()}
    nets |= {n: net for layer in t.layers for n, (net, _) in layer.points.items()}
    nets |= {p[0]: p[1] for p in t.pours} | {v[0]: v[1] for v in t.vias}
    said = [(p[1], n) for p in t.pours for n in (*(pad for pad, _ in p[3]), *p[4])]
    said += [(v[1], n) for v in t.vias for n in v[3]]
    said += [(net, n) for net, *two in t.joined for n in two]
    return out + [f"{n}, joined to {net}, is not of it" for net, n in said if nets.get(n) != net]


def _triangles(layer: Layer) -> list[str]:
    sides: dict[tuple[str, str], int] = defaultdict(int)
    out = []
    for t in layer.triangles:
        if len({*t}) < 3 or not {*t} <= layer.corners.keys():
            out.append(f"triangle {' '.join(t)} is not of three corners")
        for i in range(3):
            sides[t[i], t[(i + 1) % 3]] += 1
    out += [f"two triangles are on one bank of {a}|{b}" for (a, b), n in sides.items() if n > 1]
    rim = [s for s in sides if s[::-1] not in sides]
    if sorted(a for a, _ in rim) != ["far.1", "far.2", "far.3", "far.4"]:
        out.append("the rim of the triangles is not the four far corners")
    corners = {a for a, _ in sides}
    out += [f"corner {n} is in no triangle" for n in layer.corners if n not in corners]
    # As many corners and triangles as sides and one: there is no hole, and no second sheet.
    if not out and len(corners) + len(layer.triangles) != (len(sides) + len(rim)) // 2 + 1:
        out.append("the triangles are not one sheet")
    return out


def _strands(layer: Layer) -> list[str]:
    out = []
    faces = {frozenset(t): t for t in layer.triangles}
    for name, (_, some) in layer.points.items():
        if frozenset(some) not in faces:
            out.append(f"{name} is in {' '.join(some)}, which is no triangle")
    listed = [(p, s) for s, places in layer.sides.items() for p in places]
    said = [((s.name, k), w) for s in layer.strands.values() for k, w in enumerate(s.word, 1)]
    for (name, k), s in sorted({*listed} ^ {*said}):
        out.append(f"{name}.{k} is over {s[0]}|{s[1]} by the strand or by the side, and not both")
    if len(listed) != len({p for p, _ in listed}):
        out.append("a strand is twice at one place on a side")
    # What each strand joins in each triangle: a corner, a point within, or a place on a side.
    inside: dict[frozenset[str], list[tuple[str, object, object]]] = defaultdict(list)
    for s in layer.strands.values():
        nets = [layer.corners.get(e, layer.points.get(e, ("",))[0]) for e in s.ends]
        if nets != [s.net, s.net]:
            out.append(f"strand {s.name} of {s.net} ends on {nets[0]} and {nets[1]}")
        marks = [s.ends[0], *((s.name, k) for k in range(1, len(s.word) + 1)), s.ends[1]]
        try:
            for f, a, b in zip(triangles(layer, s), marks[:-1], marks[1:], strict=True):
                inside[f].append((s.name, a, b))
        except ValueError as wrong:
            out.append(str(wrong))
    return out or [w for f, some in inside.items() for w in _crossed(layer, faces[f], some)]


def triangles(layer: Layer, s: Thread) -> list[frozenset[str]]:
    """The triangles that the strand *s* goes through, in order."""
    if bool(s.first) != _open(s, layer.corners):
        raise ValueError(f"strand {s.name} is to say which triangle it sets out in if, and only "
                         "if, nothing else does")  # fmt: skip
    every = [frozenset(t) for t in layer.triangles]
    start, end = ({*layer.points[e][1]} if e in layer.points else {e} for e in s.ends)
    first = start | {*(s.word[0] if s.word else end)} | ({s.first} if s.first else set())
    out = [next((t for t in every if first <= t), frozenset())]
    for w in s.word:
        out.append(next((t for t in every if {*w} <= t and t != out[-1]), frozenset()))
    for t, need in zip(out, [*({*w} for w in s.word), end], strict=True):
        if not need <= t:
            raise ValueError(f"strand {s.name} is not from one triangle to the next at "
                             f"{' '.join(sorted(need))}")  # fmt: skip
    return out


def _crossed(layer: Layer, t: tuple[str, str, str], some: list[tuple[str, object, object]]
             ) -> list[str]:  # fmt: skip
    """The strands that cross in the triangle *t*. Going round its rim, what is joined within it
    has to be nested: never a, b, a, b."""
    rim: list[object] = []
    for i in range(3):
        a, b = t[i], t[(i + 1) % 3]
        rim += [a, *(layer.sides.get((a, b)) or layer.sides.get((b, a), [])[::-1])]
    groups = Groups((a, b) for _, a, b in some)
    who = {groups.of(a): name for name, a, _ in some}
    places: dict[object, list[int]] = defaultdict(list)
    for n, mark in enumerate(rim):
        if groups.of(mark) in who:
            places[groups.of(mark)].append(n)
    out = []
    items = list(places.items())
    for i, (g, at) in enumerate(items):
        for h, on in items[:i]:
            # All of one has to be in one of the gaps that the other leaves.
            if len({sum(x > a for a in at) % len(at) for x in on}) > 1:
                a, b = (layer.strands[who[x]] for x in (g, h))
                out.append(f"{a.name} of {a.net} crosses {b.name} of {b.net} in {' '.join(t)}")
    return out


def _complete(t: Topology) -> list[str]:
    joined = Groups((a, b) for _, a, b in t.joined)
    pads: dict[str, set[str]] = defaultdict(set)
    for layer in t.layers:
        for n, net in layer.corners.items():
            if net and net != n:
                pads[net].add(n)
        for s in layer.strands.values():
            joined.join(*s.ends)
    for name, _, _, some, points in t.pours:
        for other in (*(p for p, _ in some), *points):
            joined.join(name, other)
    for name, _, _, some in t.vias:
        for other in some:
            joined.join(name, other)
    out = []
    for net, some in sorted(pads.items()):
        if len(split := joined.split(some)) > 1:
            said = " / ".join(sorted(" ".join(sorted(map(str, g), key=natural)) for g in split))
            out.append(f"{net} is in {len(split)} parts: {said}")
    return out


# For people


def passed(layer: Layer, s: Thread) -> list[tuple[str, str]]:
    """Each corner that *s* goes by, in order, and the hand it is on."""
    if not s.word:
        return []
    first = s.word[0]
    start = triangles(layer, s)[0]
    t = next(t for t in layer.triangles if {*t} == start)
    # Out of a triangle whose corners go clockwise, the first corner of the side is on the left.
    k = next(k for k in range(3) if {t[k], t[(k + 1) % 3]} == {*first})
    left, right = t[k], t[(k + 1) % 3]
    out = [(left, "left"), (right, "right")]
    for before, w in zip(s.word, s.word[1:], strict=False):
        if w == before:
            left, right = right, left  # round a via or a branch, and back over the same side
            out += [(left, "left"), (right, "right")]
        elif left in w:
            right = w[0] if w[1] == left else w[1]
            out.append((right, "right"))
        else:
            left = w[0] if w[1] == right else w[1]
            out.append((left, "left"))
    return out


def show(t: Topology) -> str:
    out = []
    for layer in t.layers:
        for s in layer.strands.values():
            told: list[tuple[str, list[str]]] = []
            for name, hand in passed(layer, s):
                if told and told[-1][0] == hand:
                    told[-1][1].append(name)
                else:
                    told.append((hand, [name]))
            by = "; ".join(f"{' '.join(some)} on its {hand}" for hand, some in told)
            out.append(f"{s.net}: {s.ends[0]} to {s.ends[1]}, {layer.name}, {s.width} mm"
                       + (f", past {by}" if by else ""))  # fmt: skip
    for name, net, layer, pads, points in t.pours:
        hows: dict[str, list[str]] = defaultdict(list)
        for p, how in pads:
            hows[how].append(p)
        said = [f"{'solid to' if how == 'solid' else f'by {how} mm spokes to'} {' '.join(some)}"
                for how, some in sorted(hows.items())]  # fmt: skip
        vias = [v for v, _, carries, to in t.vias if carries and name in to]
        said += [f"vias that carry: {' '.join(vias)}"] if vias else []
        said += [f"tracks at {' '.join(points)}"] if points else []
        rest = ", which has the rest of the layer" if t.rest.get(layer) == net else ""
        out.append(f"pour of {net}, {layer}{rest}: {'; '.join(said)}")
    out += sorted({f"stitched: {' and '.join(to)}" for _, _, carries, to in t.vias
                   if not carries and len(to) > 1})  # fmt: skip
    return "\n".join(out) + "\n"


@dataclass
class Answers:
    """What the commands say of two boards. An empty list is a yes: they exit with 0 on it, and
    with 1 on any other. *files* has the topology of each board, as ``read`` writes it."""

    files: tuple[str, str]
    checks: tuple[list[str], list[str]]
    rooms: tuple[list[str], list[str]]
    same: list[str]
    back: list[str]  # the same question from the new board to the old


def answers(old: Path, new: Path) -> Answers:
    """All that ``read``, ``check``, ``room`` and ``same`` say of two boards, in one process and
    with each board read once. An error is raised, where a command exits with 2."""
    a, b = load(old), load(new)
    one, two = (dump(topology(c)) for c in (a, b))
    return Answers((one, two), (check(one), check(two)), (full(a)[0], full(b)[0]),
                   differences(a, b)[0], differences(b, a)[0])  # fmt: skip


def check(text: str) -> list[str]:
    """What is wrong with the file that says *text*: that it does not read back, or that it does
    and what it says is unsound or unfinished."""
    try:
        t = parse(text)
    except ValueError as wrong:
        return ["it does not read back:", str(wrong)]
    if dump(t) != text:
        return ["it does not read back: it is not written again as it was"]
    said = verify(t)
    return ["it reads back the same, but is not a sound and finished topology:"] * bool(said) + said


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    does = parser.add_subparsers(dest="does", required=True)
    one = does.add_parser("read", help="write the topology of a board")
    one.add_argument("board", type=Path)
    one.add_argument("-o", dest="out", type=Path, required=True)
    for name, what in (("check", "file"), ("show", "file"), ("room", "board")):
        does.add_parser(name).add_argument(what, type=Path)
    two = does.add_parser("same", help="compare two boards")
    two.add_argument("old", type=Path)
    two.add_argument("new", type=Path)
    a = parser.parse_args(argv)
    if a.does == "read":
        a.out.write_text(dump(topology(load(a.board))))
        return 0
    if a.does == "show":
        print(show(parse(a.file.read_text())), end="")
        return 0
    if a.does == "check":
        said = check(a.file.read_text())
    elif a.does == "room":
        said, tested = full(load(a.board))
        print(f"{tested} gaps tested, {len(said)} too full")
    else:
        said, notes = differences(load(a.old), load(a.new))
        print("\n".join([*notes, "the same topology" if not said else "not the same topology:"]))
    print("".join(f"{line}\n" for line in said), end="")
    return 1 if said else 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Exception as wrong:  # 1 is an answer, so a fault has to be told apart from it
        print(f"error: {type(wrong).__name__}: {wrong}", file=sys.stderr)
        sys.exit(2)
