"""A change to a finished board, as a person writes it: what is added, where it goes, and how its
connections run. ``writing.md`` has the form.

``Change.read`` takes the text to pieces, and ``against`` holds every name in it to the board.
Both go on after what is wrong, so that all of it is told at once, each with its line.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from difflib import get_close_matches

from copper import Copper, Strand
from nets import nets
from readable import FACES, face, layer_of
from topology import _names

from pkidl.circuit import natural

WAYS = ("above", "below", "left of", "right of")
AWAY = {"above": "below", "below": "above", "left of": "right of", "right of": "left of"}
SIDES = ("up", "down", "left", "right")
NOTHING = "nothing"  # the net of a pad that is meant to be left open
ANY = "any"
MANY = 8  # how many strands are told of where one is not found
TRACK = "the track "
POUR = "the pour"
HAND = re.compile(r"(.+) on (?:its|the) (left|right)")
NAME = r"[A-Z]+\d+(\.\S+)?|\S+:(via|branch|end):\S+"  # a part, a pad or a via
LENGTH = re.compile(r"([\d.]+) ?mm")


@dataclass(frozen=True)
class Pass:
    """One thing that a strand passes. *how* is the hand it is on, or which side of it the strand
    goes by, or ``between``; *names* are the corners that it may be, and *others* those that are
    across from it."""

    how: str
    names: tuple[str, ...]
    others: tuple[str, ...] = ()
    text: str = ""


@dataclass(frozen=True)
class Relation:
    """What is said of a place: ``near``, ``between``, one of ``WAYS``, ``facing``."""

    how: str
    what: tuple[str, ...]
    must: bool = False
    within: float | None = None  # millimetres
    least: float = 0.0
    pad: str = ""  # for ``facing``: which pad of the part
    text: str = ""


@dataclass
class Leg:
    """A strand on one layer, "" if that is left open, and where the via is that it ends at."""

    layer: str = ""
    width: float | None = None
    by: list[Pass] = field(default_factory=list)
    via: list[Relation] | None = None


@dataclass
class Way:
    """A connection that is written: from a pad, to a pad, a via, ``any`` or a track."""

    net: str
    ends: tuple[str, str]
    legs: list[Leg]
    row: int
    text: str
    onto: list[Strand] = field(default_factory=list)


@dataclass
class New:
    ref: str
    value: str
    footprint: str
    pads: dict[str, str]
    row: int


@dataclass
class Change:
    rows: list[str]
    parts: dict[str, New] = field(default_factory=dict)
    pads: dict[str, tuple[str, int]] = field(default_factory=dict)  # each pad's new net
    out: list[tuple[str, str, str, str, int]] = field(default_factory=list)  # net, ends, layer
    gone: set[int] = field(default_factory=set)  # those strands, and each laid anew, by number
    places: dict[str, list[Relation]] = field(default_factory=dict)
    ways: list[Way] = field(default_factory=list)
    wrong: list[tuple[int, str]] = field(default_factory=list)
    _at: dict[str, int] = field(default_factory=dict)

    def bad(self, row: int, what: str) -> None:
        if (row, what) not in self.wrong:
            self.wrong.append((row, what))

    def told(self) -> list[str]:
        """What is wrong, in the words of the file."""
        out, last = [], 0
        for n, what in sorted(self.wrong, key=lambda w: w[0]):
            out += [f"line {n}: {self.rows[n - 1].strip()}"] if n not in (0, last) else []
            out.append(f"    {what}" if n else what)
            last = n
        return out

    # The text

    @classmethod
    def read(cls, text: str) -> Change:
        out = cls(text.splitlines())
        for n, row in enumerate(out.rows, 1):
            line = re.sub(r"(^|\s)#.*", "", row).strip()
            if not line:
                continue
            word = next((w for w in ("part", "pad", "take out", "place")
                         if line.startswith(f"{w} ")), "")  # fmt: skip
            try:
                {"part": out._part, "pad": out._pad, "take out": out._out, "place": out._place,
                 "": out._way}[word](line.removeprefix(f"{word} ").strip(), n)  # fmt: skip
            except ValueError as wrong:
                out.bad(n, str(wrong))
        return out

    def _part(self, said: str, n: int) -> None:
        m = re.fullmatch(r"(\S+), (.+), (\S+?): (.+)", said)
        if not m:
            raise ValueError("a part is 'part REF, VALUE, FOOTPRINT: 1 NET, 2 NET, ...'")
        ref, value, footprint, pads = m.groups()
        if ref in self.parts:
            raise ValueError(f"{ref} is added twice")
        on = {}
        for one in pads.split(","):
            two = one.split()
            if len(two) != 2:
                raise ValueError(f"'{one.strip()}' is not a pad and its net, as in '1 GND'")
            if two[0] in on:
                raise ValueError(f"pad {two[0]} is given twice")
            on[two[0]] = two[1]
        self.parts[ref] = New(ref, value, footprint, on, n)

    def _pad(self, said: str, n: int) -> None:
        m = re.fullmatch(r"(\S+): (\S+)", said)
        if not m:
            raise ValueError("a pad that changes is 'pad U1.5: NET'")
        self.pads[m[1]] = m[2], n

    def _out(self, said: str, n: int) -> None:
        m = re.fullmatch(r"(\S+): (\S+) to ([^\s,]+)(?:, ([^\s,]+).*)?", said)
        if not m:
            raise ValueError("what is taken out is 'take out NET: A to B', as 'show' has it")
        self.out.append((m[1], m[2], m[3], layer_of(m[4] or ""), n))

    def _place(self, said: str, n: int) -> None:
        ref, colon, rest = said.partition(": ")
        if not colon:
            raise ValueError("a place is 'place REF: near U1.5 within 3 mm, right of U1, ...'")
        self._at[ref] = n
        some = self.places.setdefault(ref, [])
        for one in rest.split(","):
            try:
                some.append(relation(one.strip()))
            except ValueError as wrong:
                self.bad(n, str(wrong))

    def _way(self, said: str, n: int) -> None:
        m = re.fullmatch(r"(\S+): (\S+) to ((?:the track \S+ to )?[^,]+)(?:, (.+))?", said)
        if not m:
            raise ValueError(
                "this is no line that I know: it begins with 'part', 'pad', "
                "'take out' or 'place', or is 'NET: A to B, front, past ...'"
            )
        net, a, b, rest = m.groups()
        legs, past = [Leg()], ""
        for one in [*(rest or "").split(","), None] if rest else ():
            one = one and one.strip()
            # What it passes may have commas in it, up to a layer, a width or a via.
            if one and (one.startswith("past ") or (past and one not in FACES.values()
                        and not one.startswith("via") and not LENGTH.fullmatch(one))):  # fmt: skip
                past += f"; {one.removeprefix('past ')}" if past else one.removeprefix("past ")
                continue
            before = ""
            for p in past.split(";") if past else ():
                p = f"{before} {p.strip().removeprefix('then ')}".strip()
                before = p if all(re.fullmatch(NAME, w) for w in p.split()) else ""
                try:
                    legs[-1].by += [] if before else passed(p)
                except ValueError as wrong:
                    self.bad(n, str(wrong))
            if before:
                self.bad(n, f"{before}: on which hand is it passed? '{before} on its left'")
            past = ""
            if one is None:
                break
            if one == "via" or one.startswith("via "):
                where = one.removeprefix("via").strip()
                legs[-1].via = [relation(where)] if where else []
                legs.append(Leg())
            elif m := LENGTH.fullmatch(one):
                legs[-1].width = float(m[1])
            elif " " in one:
                self.bad(n, f"'{one}' is not a layer, a width, 'past ...' or 'via ...'")
            elif legs[-1].layer:
                self.bad(n, f"it is on {face(legs[-1].layer)} and on {one}, with no via between")
            else:
                legs[-1].layer = layer_of(one)
        if legs[-1] == Leg() and len(legs) > 1 and b == POUR:
            legs.pop()
        if b == POUR and legs[-1].via is None:
            self.bad(n, f"a pad in {POUR} of its own layer needs no line; to that of the other "
                     "layer it goes by a via: 'GND: C1.2 to the pour, front, via'")  # fmt: skip
        self.ways.append(Way(net, (a, b), legs, n, said))

    # The board

    def against(self, c: Copper, pads: dict[str, set[str]]) -> None:
        """Hold every name to the board *c*. *pads* has the pads of each new footprint that was
        found."""
        found = nets(c)
        names = {n for n in _names(c, found).values() if ":pour:" not in n}
        # *c* has its vias as corners too, of no part that is there.
        corners = {n for n, k in c.corners.items() if k.part}
        pins = {n: k.net for n, k in c.corners.items() if k.part in c.poses and not k.hole}
        nets_ = {*pins.values()}
        for p in self.parts.values():
            if p.ref in c.poses:
                self.bad(p.row, f"there is a {p.ref} on the board already")
            on = pads.get(p.footprint)
            if on is None:
                self.bad(p.row, f"no footprint {p.footprint} is among those given"
                         + _like(p.footprint, pads))  # fmt: skip
                on = {*p.pads}
            if lone := sorted(on - p.pads.keys(), key=natural):
                self.bad(p.row, f"pad {', '.join(lone)} of {p.ref} is on no net: give it one, or "
                         f"'{lone[0]} {NOTHING}' if it is to be left open")  # fmt: skip
            for number in sorted(p.pads.keys() - on, key=natural):
                self.bad(p.row, f"{p.footprint} has no pad {number}: it has "
                         f"{', '.join(sorted(on, key=natural))}")  # fmt: skip
            corners |= {f"{p.ref}.{number}" for number in on}
        asked = {f"{p.ref}.{k}": net for p in self.parts.values() for k, net in p.pads.items()
                 if net != NOTHING}  # fmt: skip
        for pad, (net, row) in self.pads.items():
            if self._known(pad, corners, row, "pad"):
                asked[pad] = net
        now = pins | asked
        for pad, net in asked.items():
            row = self.pads[pad][1] if pad in self.pads else self.parts[pad.split(".")[0]].row
            if list(now.values()).count(net) < 2:
                near = _like(net, nets_) or ": is it another's name?"
                self.bad(row, f"nothing but {pad} is on {net}{near}")
        edges = {n for n in c.corners if not c.corners[n].part}
        refs = {*c.poses, *self.parts}
        known = _Names(corners | edges | names, refs, edges)
        for net, a, b, layer, row in self.out:
            self.gone |= {*self._strand(net, a, b, layer, row, c, _names(c, found))}
        for ref, some in self.places.items():
            row = self._at[ref]
            if ref not in self.parts:
                self.bad(row, f"{ref} is not a part that is added"
                         + _like(ref, self.parts))  # fmt: skip
            self.places[ref] = [self._relation(r, known, row, ref) for r in some]
        for way in self.ways:
            self._checked(way, now, known, c, _names(c, found))

    def _known(self, name: str, some: Iterable[str], row: int, what: str) -> bool:
        some = {*some}
        if name not in some:
            self.bad(row, f"there is no {what} {name}{_like(name, some)}")
        return name in some

    def _strand(self, net: str, a: str, b: str, layer: str, row: int, c: Copper,
                names: dict) -> list[int]:  # fmt: skip
        """The strands of the board between *a* and *b*; if there is not one way, that is told."""
        some = between(c, names, net, a, b, layer)
        if len({c.strands[n[0]].layer for n in some}) > 1:
            self.bad(row, f"there are two of {net} from {a} to {b}: say "
                     + " or ".join(sorted({face(c.strands[n[0]].layer) for n in some}))
                     )  # fmt: skip
        elif not some:
            has = sorted({" to ".join(names[j] for j in s.ends) + f", {face(s.layer)}"
                          for s in c.strands if s.net == net}, key=natural)  # fmt: skip
            near = [h for h in has if {a, b} & {*h.split(", ")[0].split(" to ")}]
            self.bad(row, f"{net} has no strand from {a} to {b}. "
                     + (f"It has {'; '.join(near or has[:MANY])}"
                        + ("" if near or len(has) <= MANY else f", and {len(has) - MANY} more")
                        if has else "It has none at all" + _like(net, {s.net for s in c.strands})
                        ))  # fmt: skip
        return [n for way in some for n in way]

    def _relation(self, r: Relation, known: _Names, row: int, ref: str = "") -> Relation:
        for name in r.what:
            if name in SIDES and r.how == "facing":
                continue
            if not known.find(name):
                self.bad(row, f"there is nothing called {name}{_like(name, known.every)}")
            elif ref and r.how != "facing" and name.split(".")[0] == ref:
                self.bad(row, f"{ref} is placed by itself")
        if r.pad and (r.pad.split(".")[0] != ref or not known.find(r.pad)):
            self.bad(row, f"{r.pad} is no pad of {ref}")
        return r

    def _checked(self, way: Way, now: dict[str, str], known: _Names, c: Copper,
                 names: dict) -> None:  # fmt: skip
        a, b = way.ends
        if way.net not in now.values():
            self.bad(way.row, f"there is no net {way.net}{_like(way.net, {*now.values()})}")
            return
        on = now | {n: j_net for n, j_net in known.net_of(c, names).items() if n not in now}
        for end in (a, b):
            if end in (ANY, POUR) and end == b:
                continue
            if end == b and b.startswith(TRACK):
                x, _, y = b.removeprefix(TRACK).partition(" to ")
                way.onto = [c.strands[n] for n in self._strand(
                    way.net, x, y, way.legs[-1].layer, way.row, c, names)]  # fmt: skip
                continue
            if end not in on:
                more = [n for n in on if n.startswith(f"{end}.")]
                self.bad(way.row, f"{end} is a part: which pad of it, "
                         f"{' or '.join(sorted(more, key=natural))}?" if more else
                         f"there is nothing called {end} to end at{_like(end, on)}")  # fmt: skip
            elif on[end] != way.net:
                self.bad(way.row, f"{end} is on {on[end]}, and not on {way.net}")
        if a == b:
            self.bad(way.row, "it ends where it begins")
        layer = way.legs[0].layer if len(way.legs) == 1 else ""
        self.gone |= {n for some in between(c, names, way.net, a, b, layer) for n in some}
        for leg in way.legs:
            if leg.layer and leg.layer not in c.layers:
                self.bad(way.row, f"there is no layer {leg.layer}: there are "
                         f"{', '.join(map(face, c.layers))}")  # fmt: skip
            for r in leg.via or ():
                self._relation(r, known, way.row)
            by = []
            for p in leg.by:
                sets = []
                for name in (*p.names, *p.others):
                    if not (some := known.find(name)):
                        self.bad(way.row, f"there is nothing called {name} to pass"
                                 + _like(name, known.every))  # fmt: skip
                    sets.append(tuple(some))
                by.append(Pass(p.how, sets[0], sets[1] if len(sets) > 1 else (), p.text))
            leg.by = by
        for one, two in zip(way.legs, way.legs[1:], strict=False):
            if one.layer and one.layer == two.layer:
                self.bad(way.row, f"it is on {face(one.layer)} before the via and after it")


class _Names:
    """What may be named: corners and vias, and the parts, for all of their pads."""

    def __init__(self, corners: set[str], refs: set[str], edges: set[str]) -> None:
        self.corners, self.refs, self.edges = corners, refs, edges
        self.every = corners | refs | {"the edge"}

    def find(self, name: str) -> list[str]:
        if name == "the edge":
            return sorted(self.edges, key=natural)
        if name in self.corners:
            return [name]
        return sorted((n for n in self.corners if name in self.refs and n.split(".")[0] == name),
                      key=natural)  # fmt: skip

    def net_of(self, c: Copper, names: dict) -> dict[str, str]:
        out = {n: k.net for n, k in c.corners.items() if k.part and k.part not in c.poses}
        return out | {n: c.vias[j[1]].net if j[0] == "via" else next(
                          s.net for s in c.strands if j in s.ends)
                      for j, n in names.items() if j[0] in ("via", "point")}  # fmt: skip


def between(c: Copper, names: dict, net: str, a: str, b: str, layer: str) -> list[list[int]]:
    """The strands of *net* from *a* to *b*, by number: each that is one, or else those that are
    one after another with nothing but a via between."""
    mine = {n: [names[j] for j in s.ends] for n, s in enumerate(c.strands) if s.net == net
            and layer in ("", s.layer)}  # fmt: skip
    if some := [[n] for n, ends in mine.items() if {*ends} == {a, b}]:
        return some
    arms = Counter(e for ends in mine.values() for e in ends)
    out = []
    for first in (n for n, ends in mine.items() if a in ends):
        way, at = [first], a
        while True:
            at = next((e for e in mine[way[-1]] if e != at), at)
            on = [n for n, ends in mine.items() if at in ends and n not in way]
            if at == b or arms[at] != 2 or ":" not in at or len(on) != 1:
                break
            way += on
        out += [way] if at == b else []
    return out


def _like(name: str, some: Iterable[str]) -> str:
    """What was perhaps meant."""
    low = {s.lower(): s for s in sorted(some, reverse=True)}
    near = get_close_matches(name.lower(), low, n=4, cutoff=0.6)
    return f". Perhaps {' or '.join(low[n] for n in near)}" if near else ""


def passed(text: str) -> list[Pass]:
    """``A B on its left``, ``above A``, ``between A and B``."""
    if m := HAND.fullmatch(text):
        names = ["the edge"] if m[1] == "the edge" else m[1].split()
        # A line of ``show`` may have a point off the board in it, which nothing is at.
        return [Pass(m[2], (n,), (), f"{n} on its {m[2]}") for n in names if n[:4] != "far."]
    if m := re.fullmatch(r"between (the edge|\S+) and (the edge|\S+)", text):
        return [Pass("between", (m[1],), (m[2],), text)]
    for how in WAYS:
        if text.startswith(f"{how} ") and (name := text.removeprefix(f"{how} ")):
            if " " in name and name != "the edge":
                break
            return [Pass(how, (name,), (), text)]
    raise ValueError(
        f"'{text}' does not say how it is passed: 'X on its left', 'X on its right', "
        "'above X', 'below X', 'left of X', 'right of X' or 'between X and Y'"
    )


def relation(text: str) -> Relation:
    """``[must] near X [within 3 mm] [at least 1 mm]``, ``between A and B``, ``left of X``,
    ``U2.1 facing up`` or ``U2.1 facing X``."""
    must, rest = text.startswith("must "), text.removeprefix("must ").strip()
    if m := re.fullmatch(r"near (\S+)(?: within ([\d.]+) ?mm)?(?: at least ([\d.]+) ?mm)?", rest):
        return Relation("near", (m[1],), must, float(m[2]) if m[2] else None,
                        float(m[3] or 0), "", text)  # fmt: skip
    if m := re.fullmatch(r"between (\S+) and (\S+)", rest):
        return Relation("between", (m[1], m[2]), must, text=text)
    if m := re.fullmatch(r"(\S+) facing (\S+)", rest):
        return Relation("facing", (m[2],), must, pad=m[1], text=text)
    if m := re.fullmatch(rf"({'|'.join(WAYS)}) (\S+)", rest):
        return Relation(m[1], (m[2],), must, text=text)
    raise ValueError(
        f"'{text}' is no place that I know: 'near X within 3 mm', 'between X and Y', "
        "'left of', 'right of', 'above' or 'below X', 'U2.1 facing up' or "
        "'U2.1 facing X', each with 'must' before it if it is one"
    )
