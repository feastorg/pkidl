"""The readable form of the strands: a line for each, and those lines read back.

``USB_D+: P1.3 to U1.15, front, 0.2 mm, past U1.14 on its left; C5.2 on its right`` is a strand.
What it passes is in order from its first end to its second, and left and right are as one goes,
seen from the front on every layer. The board's parts and vias in their places have to be there
as well: ``read`` cuts them into triangles, and finds from the lines alone the sides that each
strand goes over, and in what order the strands go over each side.

Two things have no other line to tell them, and are told where they would be open:

- where a branch point is of which no strand goes over a side: ``NET: NAME lies between A, B and
  C, front``;
- on which hand of a strand such a point is that is in a triangle with it. It is then among what
  the strand passes, as a pad would be. A strand straight from a pad to its neighbour says in the
  same way on which side of such a point it goes, by the one corner that is beside it.

``python experiments/topology/readable.py BOARD ...`` reads boards back, and exits with 1 if one
is not the same.
"""

from __future__ import annotations

import re
import sys
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from graphlib import TopologicalSorter
from itertools import combinations
from pathlib import Path

from copper import Copper, frame, load
from topology import Layer, Place, Thread, Topology, _said, planes, topology, triangles

from pkidl.circuit import natural

FACES = {"F.Cu": "front", "B.Cu": "back"}
OTHER = {"left": "right", "right": "left"}
STRAND = re.compile(r"(\S+): (\S+) to (\S+), (\S+), ([\d.]+) mm(?:, past (.+))?")
LIES = re.compile(r"(\S+): (\S+) lies between (\S+), (\S+) and (\S+), (\S+)")
Side = tuple[str, str]
Item = tuple[str, str]  # what is passed, and the hand it is on


def face(layer: str) -> str:
    return FACES.get(layer, layer)


def layer_of(word: str) -> str:
    return next((n for n, said in FACES.items() if said == word), word)


def pair(a: str, b: str) -> Side:
    return (b, a) if natural(b) < natural(a) else (a, b)


@dataclass
class Sheet:
    """A layer as its strands are read or written. *faces* has the triangles that each strand goes
    through, and *beside* the hand that a point is on where a strand goes through its triangle."""

    layer: Layer
    faces: dict[str, list[frozenset[str]]] = field(default_factory=dict)
    beside: dict[tuple[str, int, str], str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.turn = {frozenset(t): t for t in self.layer.triangles}
        self.arms: dict[str, list[tuple[str, int]]] = defaultdict(list)
        for s in self.layer.strands.values():
            for k in (0, 1):
                self.arms[s.ends[k]].append((s.name, k))

    def left_of(self, t: frozenset[str], c: Side) -> str:
        """The corner of the side *c* that is on the left of what goes out of *t* over it."""
        a, b, d = self.turn[t]
        return next(x for x, y in ((a, b), (b, d), (d, a)) if {x, y} == {*c})

    # In which order two strands go over a side

    def order(self, a: Place, b: Place, c: Side) -> tuple[int, tuple | None]:
        """Less than 0 where *a* is nearer to the first corner of *c* than *b*, by where they part;
        0 where nothing says, and then where it was looked for last: a strand, which of the
        triangles it goes through, a point in that, and whether the point is *a*'s."""
        stuck = None
        for t in {self._of(a, k) for k in (0, 1)}:
            by, where = self._parted(a, b, c, t, set())
            if by:
                return by, None
            stuck = stuck or where
        return 0, stuck

    def _of(self, a: Place, k: int) -> frozenset[str]:
        return self.faces[a[0]][a[1] - 1 + k]

    def _on(self, a: Place, t: frozenset[str]) -> tuple[Place | str, int]:
        """What the strand comes to next in *t* from its crossing *a*: another, or its end; and
        which way along it that is."""
        s = self.layer.strands[a[0]]
        step = 1 if self._of(a, 1) == t else -1
        k = a[1] + step
        return ((a[0], k) if 1 <= k <= len(s.word) else s.ends[int(step > 0)]), step

    def _goes(self, a: Place, t: frozenset[str]) -> list[Place | str]:
        """All that is come to from the crossing *a* in *t*, through any points in it."""
        first, step = self._on(a, t)
        out, todo, been = [], [(first, (a[0], int(step > 0)))], set()
        while todo:
            to, by = todo.pop(0)
            if not isinstance(to, str) or to not in self.layer.points:
                out.append(to)
                continue
            been.add(to)
            for name, k in self.arms[to]:
                s = self.layer.strands[name]
                if (name, k) == by:
                    continue
                if s.word:
                    out.append((name, 1 if k == 0 else len(s.word)))
                elif s.ends[1 - k] not in been:
                    todo.append((s.ends[1 - k], (name, 1 - k)))
        return out

    def _parted(self, a: Place, b: Place, c: Side, t: frozenset[str], been: set
                ) -> tuple[int, tuple | None]:  # fmt: skip
        if (a, b) in been:
            return 0, None
        been |= {(a, b), (b, a)}
        low, high = c
        (z,) = t - {*c}
        rim = {low: 0, pair(low, z): 1, z: 2, pair(z, high): 3, high: 4}
        word = {n: s.word for n, s in self.layer.strands.items()}
        # What was said of a point in this triangle settles it.
        stuck = None
        for x, y, sign in ((a, b, 1), (b, a, -1)):
            to, step = self._on(y, t)
            if not isinstance(to, str) or to not in self.layer.points or to in self._ends(x, t):
                continue
            _, way = self._on(x, t)
            here = x[1] if way > 0 else x[1] - 1  # which of the triangles x goes through t is
            hand = self.beside.get((x[0], here, to))
            stuck = stuck or (x[0], here, to, sign < 0)
            if hand:
                # Into t over c the corner on the left is the one on the right out of it.
                left = ({*c} - {self.left_of(t, c)}).pop()
                left = left if way > 0 else ({*c} - {left}).pop()
                nearer = left if hand == "left" else ({*c} - {left}).pop()
                return (sign if nearer == low else -sign), None
        for x in self._goes(a, t):
            for y in self._goes(b, t):
                ranks = [rim.get(v if isinstance(v, str) else word[v[0]][v[1] - 1])
                         for v in (x, y)]  # fmt: skip
                if None in ranks:  # it goes back over c
                    if ranks == [None, None] and x != y and (x, y) != (a, b):
                        by, _ = self._across(x, y, c, t, been)
                        if by:
                            return by, None
                    continue
                if ranks[0] != ranks[1]:
                    return (-1 if ranks[0] < ranks[1] else 1), None  # type: ignore[operator]
                if isinstance(x, str) or isinstance(y, str) or x == y:
                    continue
                d = word[x[0]][x[1] - 1]
                by, where = self._across(x, y, d, t, been)
                # From low to z, or from z to high: the first corner of d may be the last there.
                if by:
                    return (by if d[0] in (low, z) and d != (z, low) and d != (high, z) else -by
                            ), None  # fmt: skip
                stuck = where or stuck
        return 0, stuck

    def _across(self, a: Place, b: Place, c: Side, t: frozenset[str], been: set
                ) -> tuple[int, tuple | None]:  # fmt: skip
        """As ``_parted``, in the triangle beyond *c* from *t*."""
        other = next((u for u in self.turn if {*c} <= u and u != t), None)
        if other is None or not all(other in (self._of(x, 0), self._of(x, 1)) for x in (a, b)):
            return 0, None
        return self._parted(a, b, c, other, been)

    def _ends(self, a: Place, t: frozenset[str]) -> tuple[str, ...]:
        to, _ = self._on(a, t)
        return (to,) if isinstance(to, str) else ()


def alike(a: Thread, b: Thread) -> bool:
    """Two of a net with one way are one strand."""
    return a.net == b.net and ((a.ends, a.word) in ((b.ends, b.word), (b.ends[::-1], b.word[::-1])))


# Writing


def items(sheet: Sheet, s: Thread) -> list[Item]:
    """What *s* passes, in order, each with the hand it is on."""
    faces = sheet.faces[s.name]
    points = [[(p, hand) for (n, k, p), hand in sheet.beside.items() if (n, k) == (s.name, at)]
              for at in range(len(faces))]  # fmt: skip
    if not s.word:
        if s.first and _busy(sheet, s):
            return [(s.first, _beside(sheet, s)), *points[0]]
        return points[0]
    left = sheet.left_of(faces[0], s.word[0])
    right = ({*s.word[0]} - {left}).pop()
    out = [*points[0], (left, "left"), (right, "right"), *points[1]]
    for n, (before, w) in enumerate(zip(s.word, s.word[1:], strict=False), 2):
        if w == before:
            left, right = right, left  # round a point, and back over the same side
            out += [(left, "left"), (right, "right")]
        elif left in w:
            (right,) = {*w} - {left}
            out.append((right, "right"))
        else:
            (left,) = {*w} - {right}
            out.append((left, "left"))
        out += points[n]
    return out


def _busy(sheet: Sheet, s: Thread) -> bool:
    """Whether a point is in a triangle beside the strand *s*, which is straight."""
    return any({*s.ends} <= {*t} for _, t in sheet.layer.points.values())


def _beside(sheet: Sheet, s: Thread) -> str:
    """The hand of the strand *s*, which is straight, that its corner ``first`` is on."""
    t = sheet.turn.get(frozenset((*s.ends, s.first)))
    if t is None:
        raise ValueError(f"{s.net}: {s.first} is not beside the straight way from {s.ends[0]} to "
                         f"{s.ends[1]}")  # fmt: skip
    a, b = (t.index(e) for e in s.ends)
    return "left" if (b - a) % 3 == 2 else "right"


def sheet_of(layer: Layer) -> Sheet:
    """The *layer* with what has to be said of its points for its strands to be read back."""
    out = Sheet(layer, {n: triangles(layer, s) for n, s in layer.strands.items()})
    for c, some in layer.sides.items():
        for (i, a), (j, b) in combinations(enumerate(some), 2):
            if alike(layer.strands[a[0]], layer.strands[b[0]]):
                continue
            by, where = out.order(a, b, c)
            while not by and where:
                name, at, point, _ = where
                out.beside[name, at, point] = "left"
                by, _ = out.order(a, b, c)
                if by and (by < 0) != (i < j):
                    out.beside[name, at, point] = "right"
                    by, _ = out.order(a, b, c)
                elif not by:
                    break
    return out


def told(some: Iterable[Item]) -> str:
    out: list[tuple[str, list[str]]] = []
    for name, hand in some:
        if out and out[-1][0] == hand:
            out[-1][1].append(_said(name))
        else:
            out.append((hand, [_said(name)]))
    return "; ".join(f"{' '.join(names)} on its {hand}" for hand, names in out)


def line(sheet: Sheet, s: Thread) -> str:
    by = told(items(sheet, s))
    return (f"{_said(s.net)}: {_said(s.ends[0])} to {_said(s.ends[1])}, {face(sheet.layer.name)}, "
            f"{s.width} mm" + (f", past {by}" if by else ""))  # fmt: skip


def lines(t: Topology) -> list[str]:
    """The strands and what else is needed to read them."""
    out = []
    for layer in t.layers:
        sheet = sheet_of(layer)
        out += [line(sheet, s) for s in layer.strands.values()]
        for name, (net, some) in layer.points.items():
            if not any(layer.strands[n].word for n, _ in sheet.arms[name]):
                a, b, c = map(_said, some)
                out.append(f"{_said(net)}: {_said(name)} lies between {a}, {b} and {c}, "
                           f"{face(layer.name)}")  # fmt: skip
    return out


# Reading


def _name(word: str) -> str:
    return re.sub(r"%([0-9A-F]{2})", lambda m: chr(int(m[1], 16)), word)


def passes(text: str) -> list[Item]:
    out = []
    for part in text.split("; "):
        names, _, hand = part.rpartition(" on its ")
        if hand not in OTHER or not names:
            raise ValueError(f"'{part}' is not '... on its left' or '... on its right'")
        out += [(_name(n), hand) for n in names.split()]
    return out


def read(text: str, copper: Copper) -> tuple[list[Layer], list[str]]:
    """The layers of the board with the strands of *text*, and nothing else of its copper than the
    places of its pads and vias in *copper*; and what the text leaves open, a line each."""
    layers = {}
    for name, (plane, _) in planes(copper, frame([c.at for c in copper.corners.values()])).items():
        one = layers[name] = Layer(name)
        one.corners = {n: copper.corners[n].net if n in copper.corners else "" for n in plane.names}
        one.triangles = [(plane.names[a], plane.names[b], plane.names[c])
                         for a, b, c in plane.triangles()]  # fmt: skip
    said: dict[str, list[tuple[Thread, list[Item]]]] = defaultdict(list)
    lies: dict[str, dict[str, tuple[str, frozenset[str]]]] = defaultdict(dict)
    for row in text.splitlines():
        if m := LIES.fullmatch(row):
            net, point, a, b, c, on = map(_name, m.groups())
            lies[layer_of(on)][point] = net, frozenset((a, b, c))
        elif m := STRAND.fullmatch(row):
            net, a, b, on, width, by = m.groups()
            one = Thread(f"s{len(said[layer_of(on)]) + 1}", _name(net), width,
                         (_name(a), _name(b)), [])  # fmt: skip
            said[layer_of(on)].append((one, passes(by) if by else []))
    open_: list[str] = []
    for name, some in said.items():
        layers[name].points = {p: (net, _three(t)) for p, (net, t) in lies[name].items()}
        open_ += _read(layers[name], some)
    return [*layers.values()], open_


def _three(t: Iterable[str]) -> tuple[str, str, str]:
    a, b, c = sorted(t, key=natural)
    return a, b, c


def _read(layer: Layer, some: list[tuple[Thread, list[Item]]]) -> list[str]:
    sheet = Sheet(layer)
    beyond = {(t[i], t[(i + 1) % 3]): frozenset(t) for t in layer.triangles for i in range(3)}
    out = []
    for s, by in some:
        layer.strands[s.name] = s
        faces: list[frozenset[str] | None] = [None]
        hands: dict[str, str] = {}
        at: list[Item] = [i for i in by if i[0] in layer.corners]
        for name, hand in by:
            if name not in layer.corners:
                sheet.beside[s.name, len(faces) - 1, name] = hand
                continue
            if len(at) == 1:  # it is straight, and this is the corner beside it
                a, b = s.ends
                faces, s.first = [frozenset((a, b, name))], name
                if hand != _beside(sheet, s):
                    raise ValueError(f"{s.net}: {name} is not on the {hand} of the straight way "
                                     f"from {a} to {b}")  # fmt: skip
                continue
            turned = hands.get(OTHER[hand]) == name
            if turned:
                hands = {}
            hands[hand] = name
            if len(hands) == 2:
                c = hands["left"], hands["right"]
                if c not in beyond or c[::-1] not in beyond:
                    raise ValueError(f"{s.net}: {s.ends[0]} to {s.ends[1]} cannot go between "
                                     f"{c[0]} and {c[1]}")  # fmt: skip
                # Out of a triangle whose corners go clockwise the first is on the left.
                if faces == [None]:
                    faces = [beyond[c]]
                if beyond[c] != faces[-1]:
                    raise ValueError(f"{s.net}: {s.ends[0]} to {s.ends[1]} does not come to "
                                     f"{name} on its {hand} there")  # fmt: skip
                s.word.append(pair(*c))
                faces.append(beyond[c[::-1]])
        for k in (0, -1):
            if faces[k] is not None and s.ends[k] in layer.corners and s.ends[k] not in faces[k]:
                raise ValueError(f"{s.net}: what is said to be passed first or last is not by "
                                 f"{s.ends[k]}, or is on the other hand")  # fmt: skip
        for k in (0, -1):
            if s.word and s.ends[k] not in layer.corners:
                (t,) = {faces[k]}
                assert t is not None
                layer.points.setdefault(s.ends[k], (s.net, _three(t)))
        sheet.faces[s.name] = faces  # type: ignore[assignment]
    for s, _ in some:
        if not s.word and sheet.faces[s.name] == [None]:
            ends = {x for e in s.ends for x in (layer.points[e][1] if e in layer.points else [e])}
            t = next((t for t in sheet.turn if ends <= t), None)
            if t is None:
                raise ValueError(f"{s.net}: {s.ends[0]} to {s.ends[1]} is not straight from one to "
                                 "the other")  # fmt: skip
            sheet.faces[s.name] = [t]
            if not {*s.ends} & layer.points.keys():
                (s.first,) = t - {*s.ends}
        elif s.word and s.ends[0] in s.word[0]:
            (s.first,) = sheet.faces[s.name][0] - {*s.word[0]}
    sheet.__post_init__()
    over: dict[Side, list[Place]] = defaultdict(list)
    for s, _ in some:
        for k, c in enumerate(s.word, 1):
            over[c].append((s.name, k))
    for c, row in over.items():
        before: dict[Place, set[Place]] = {a: set() for a in row}
        for a, b in combinations(row, 2):
            if by := sheet.order(a, b, c)[0]:
                before[b if by < 0 else a].add(a if by < 0 else b)
            elif not alike(*(layer.strands[x[0]] for x in (a, b))):
                x, y = (layer.strands[m[0]] for m in (a, b))
                out.append(f"{layer.name}: {x.net}, {x.ends[0]} to {x.ends[1]}, and {y.net}, "
                           f"{y.ends[0]} to {y.ends[1]}, between {c[0]} and {c[1]}")  # fmt: skip
        placed = [*TopologicalSorter(before).static_order()]
        layer.sides[c] = placed
    return out


def same(one: Layer, two: Layer) -> list[str]:
    """What of the strands of a layer is not the same in *two*, which was read back; the names of
    the strands are only numbers, and those of two that are one may be exchanged."""
    out = []
    if {frozenset(t) for t in one.triangles} != {frozenset(t) for t in two.triangles}:
        out.append("the triangles")
    if one.points != two.points:
        out += [f"where {p} is" for p in one.points if one.points[p] != two.points.get(p)]
    a, b = [*one.strands.values()], [*two.strands.values()]
    if len(a) != len(b):
        return [*out, "how many strands there are"]
    number = {}
    busy = {frozenset(t) for _, t in one.points.values()}
    for x, y in zip(a, b, strict=True):
        beside = any({*x.ends} <= t for t in busy)
        plain = replace(y, name=x.name, first=y.first if beside or x.word else x.first)
        if plain != x:
            out.append(f"{x.net}, {x.ends[0]} to {x.ends[1]}")
        number[y.name] = x.name
    for c in one.sides.keys() | two.sides.keys():
        rows = [one.sides.get(c, []), [(number[n], k) for n, k in two.sides.get(c, [])]]
        rows = [[(s.net, *sorted(s.ends), sorted(map(str, s.word))) for n, _ in row
                 for s in [one.strands[n]]] for row in rows]  # fmt: skip
        if rows[0] != rows[1]:
            out.append(f"the order between {c[0]} and {c[1]}")
    return out


def main(boards: list[str]) -> int:
    """Read the lines of each board back, and count those that would be open if nothing had been
    added to the form that ``show`` had before."""
    from given import pinned

    wrong = 0
    print("| Board | Vias are | Strands | Open without what was added | Not the same |")
    print("|---|---|---|---|---|")
    for board in boards:
        for vias, c in (
            ("in triangles", load(Path(board))),
            ("corners", pinned(load(Path(board)))),
        ):
            t = topology(c)
            layers, left = read("\n".join(lines(t)), c)
            bad = [w for a, b in zip(t.layers, layers, strict=True) for w in same(a, b)] + left
            strands = sum(len(layer.strands) for layer in t.layers)
            print(f"| {board} | {vias} | {strands} | {sum(map(added, t.layers))} | {len(bad)} |")
            wrong += len(bad)
    return 1 if wrong else 0


def added(layer: Layer) -> int:
    """The strands of *layer* that need more than what they pass of pads and holes."""
    sheet = sheet_of(layer)
    lies = {p for p in layer.points if not any(layer.strands[n].word for n, _ in sheet.arms[p])}
    beside = {name for name, _, _ in sheet.beside}
    return sum(bool(s.name in beside or lies & {*s.ends} or (
        s.first and not s.word and _busy(sheet, s))) for s in layer.strands.values())  # fmt: skip


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
