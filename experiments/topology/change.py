"""A change to a finished board, as a person writes it: what is added, exchanged, moved or taken
out, where it goes, and how the connections run. ``writing.md`` has the form.

``Change.read`` takes the text to pieces, and ``against`` holds every name in it to the board.
Both go on after what is wrong, so that all of it is told at once, each with its line.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from difflib import get_close_matches
from heapq import heappop, heappush

from copper import NM, Copper, Strand
from edges import OF_EDGE
from nets import Net, nets
from readable import FACES, face, layer_of
from shapely.geometry import LineString
from topology import _names

from pkidl.circuit import natural
from pkidl.paths import needed
from pkidl.units import A, degC, mm

WAYS = ("above", "below", "left of", "right of")
AWAY = {"above": "below", "below": "above", "left of": "right of", "right of": "left of"}
SIDES = ("up", "down", "left", "right")
NOTHING = "nothing"  # the net of a pad that is meant to be left open
ANY = "any"
MANY = 8  # how many strands are told of where one is not found
TRACK = "the track "
POUR = "the pour"
HAND = re.compile(r"(.+) on (?:its|the) (left|right)")
NAME = r"[A-Z]+\d+(\.\S+)?|\S+:(via|branch|neck|end):\S+"  # a part, a pad or a via
WIDTH = re.compile(r"(must )?([\d.]+) ?mm")
ALL = "all"
EDGES = ("left", "right", "top", "bottom")
STEP = {"right": (1, 0), "left": (-1, 0), "down": (0, 1), "up": (0, -1)}
HIDDEN = "nowhere"  # a label that is not to be printed
OUNCE, RISE = 0.035 * mm, 20 * degC  # the copper that a current's width is for, and its warmth
TENTH = 10_000  # nanometres: to which the width that a current needs is rounded up
Ends = tuple[str, list[str], list[str]]  # a net, and the pads at each end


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
    """What is said of a place: ``near``, ``between``, one of ``WAYS``, ``facing``, ``moved`` or
    ``turned`` *by* so much, or ``where`` it was; ``against`` an edge, *by* so much inside it, or
    over it if that is less than 0; ``level`` with a thing, or with the middle of that edge."""

    how: str
    what: tuple[str, ...]
    must: bool = False
    within: float | None = None  # millimetres
    least: float = 0.0
    pad: str = ""  # for ``facing``: which pad of the part, or the part for its front
    text: str = ""
    by: tuple[float, float] = (0, 0)  # millimetres, or degrees in the first
    kept: bool = False  # not written: as the part had it whose place it takes, or as is usual


@dataclass
class Leg:
    """A strand on one layer, "" if that is left open, and where the via is that it ends at."""

    layer: str = ""
    width: float | None = None  # millimetres
    must: bool = False  # whether it is to be as wide as that everywhere, or not at all
    by: list[Pass] = field(default_factory=list)
    via: list[Relation] | None = None


@dataclass
class Way:
    """A connection that is written: from a pad, to a pad, a via, ``any`` or a track. If only a
    width is said, *olds* has the strands that are there, which keep their way if they can."""

    net: str
    ends: tuple[str, str]
    legs: list[Leg]
    row: int
    text: str
    onto: list[Strand] = field(default_factory=list)
    any_of: tuple[str, ...] = ()  # the pads that it may end at in place of the second end
    olds: list[Strand] = field(default_factory=list)


@dataclass
class New:
    ref: str
    value: str
    footprint: str
    pads: dict[str, str]
    row: int
    instead: bool = False  # it comes in the place of one that is there


@dataclass
class Edge:
    """An edge of the board that moves *by* so many millimetres, with what is fixed to it."""

    side: str
    by: tuple[float, float]
    refs: tuple[str, ...]
    row: int


@dataclass
class Area:
    """A pour of *net* that is asked for, or changed: round these *pads* and no others, or those
    it had and *more*, less those in *less*. With none at all it is taken out."""

    net: str
    layer: str
    pads: tuple[str, ...]
    more: tuple[str, ...]
    less: tuple[str, ...]
    row: int
    olds: set[str] = field(default_factory=set)  # the pads of what is drawn again or goes


@dataclass
class Flow:
    """A current that goes by way of *names*, parts or pads, and the copper it needs."""

    names: tuple[str, ...]
    wide: float  # millimetres
    must: bool
    row: int
    text: str
    ends: list[Ends] = field(default_factory=list)


@dataclass
class Change:
    rows: list[str]
    parts: dict[str, New] = field(default_factory=dict)
    pads: dict[str, tuple[str, int]] = field(default_factory=dict)  # each pad's new net
    out: list[tuple[str, str, str, str, int]] = field(default_factory=list)  # net, ends, layer
    gone: set[int] = field(default_factory=set)  # those strands, and each laid anew, by number
    removed: dict[str, int] = field(default_factory=dict)  # each part taken out, and its row
    edges: list[Edge] = field(default_factory=list)
    areas: list[Area] = field(default_factory=list)
    flows: list[Flow] = field(default_factory=list)
    wide: dict[str, float] = field(default_factory=dict)  # millimetres, by pad, for a current
    poured: list[int] = field(default_factory=list)  # rows that have a pour in place of a track
    touched: set[str] = field(default_factory=set)  # nets that lose a track, a pour or a pad
    labels: dict[str, tuple[list[Relation], int]] = field(default_factory=dict)
    places: dict[str, list[Relation]] = field(default_factory=dict)
    ways: list[Way] = field(default_factory=list)
    wrong: list[tuple[int, str]] = field(default_factory=list)
    _at: dict[str, int] = field(default_factory=dict)

    @property
    def placed(self) -> list[str]:
        """The parts whose place is written, or to be chosen: the new ones, and then the rest."""
        return [*self.parts, *(r for r in self.places if r not in self.parts)]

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
            reads = {"part": out._part, "exchange": out._instead, "remove": out._remove,
                     "pad": out._pad, "take out pour": out._no_pour, "take out": out._out,
                     "place": out._place, "edge": out._edge, "pour": out._pour, "flow": out._flow,
                     "must flow": out._flow, "label": out._label, "": out._way}  # fmt: skip
            word = next(w for w in reads if line.startswith(f"{w} ") or not w)
            try:
                rest = line.removeprefix(f"{word} ").strip()
                reads[word](line if "flow" in word else rest, n)
            except ValueError as wrong:
                out.bad(n, str(wrong))
        return out

    def _instead(self, said: str, n: int) -> None:
        self._part(said, n, instead=True)

    def _remove(self, said: str, n: int) -> None:
        for ref in said.replace(",", " ").split():
            self.removed[ref] = n

    def _part(self, said: str, n: int, instead: bool = False) -> None:
        m = re.fullmatch(r"(\S+), (.+), (\S+?): (.+)", said)
        if not m:
            word = "exchange" if instead else "part"
            raise ValueError(f"this is '{word} REF, VALUE, FOOTPRINT: 1 NET, 2 NET, ...'")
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
        self.parts[ref] = New(ref, value, footprint, on, n, instead)
        if instead:  # unless its place is said, it stands where the old one did
            self.places.setdefault(ref, [])
            self._at.setdefault(ref, n)

    def _pad(self, said: str, n: int) -> None:
        m = re.fullmatch(r"(\S+): (\S+)", said)
        if not m:
            raise ValueError("a pad that changes is 'pad U1.5: NET'")
        self.pads[m[1]] = m[2], n

    def _out(self, said: str, n: int) -> None:
        m = re.fullmatch(r"(\S+): (\S+) to ([^\s,]+)(?:, ([^\s,]+).*)?", said)
        if not m and " " in said:
            raise ValueError("what is taken out is 'take out NET: A to B', as 'show' has it, or "
                             "'take out NET' for all of its tracks")  # fmt: skip
        self.out.append((m[1], m[2], m[3], layer_of(m[4] or ""), n) if m else (said, "", "", "", n))

    def _edge(self, said: str, n: int) -> None:
        m = re.fullmatch(r"(\w+): (moved [^,]+)(?:, with (.+))?", said)
        if not m or m[1] not in EDGES:
            raise ValueError("an edge that moves is 'edge left: moved 4 mm right, with P1 MH1', "
                             "with all that is fixed to it")  # fmt: skip
        self.edges.append(Edge(m[1], relation(m[2]).by, tuple((m[3] or "").split()), n))

    def _pour(self, said: str, n: int) -> None:
        m = re.fullmatch(r"(\S+), (\S+): (.+)", said)
        if not m:
            raise ValueError("a pour is 'pour NET, front: C1.1 U1.4 C2.1', with each pad that it "
                             "joins, or 'pour NET, front: with C5.1, without C2.1'")  # fmt: skip
        pads: dict[str, tuple[str, ...]] = {}
        for one in m[3].split(","):
            how, *some = one.split()
            pads[how if how in ("with", "without") else ""] = tuple(
                some if how in ("with", "without") else (how, *some))  # fmt: skip
        self.areas.append(Area(m[1], layer_of(m[2]), pads.get("", ()), pads.get("with", ()),
                               pads.get("without", ()), n))  # fmt: skip

    def _no_pour(self, said: str, n: int) -> None:
        m = re.fullmatch(r"(\S+), (\S+)", said)
        if not m:
            raise ValueError("a pour is taken out by 'take out pour NET, front'")
        self.areas.append(Area(m[1], layer_of(m[2]), (), (), (), n))

    def _flow(self, said: str, n: int) -> None:
        m = re.fullmatch(r"(must )?flow (\S+(?:, \S+)+): ([\d.]+) A(?:, ([\d.]+) degrees)?", said)
        if not m:
            raise ValueError("a current is 'flow P1, FB1, U1.4: 1.5 A', by way of parts or pads, "
                             "and ', 10 degrees' if it may warm its track by no more")  # fmt: skip
        rise = float(m[4]) * degC if m[4] else RISE
        wide = needed(float(m[3]) * A, rise, OUNCE).nm
        self.flows.append(Flow(tuple(m[2].split(", ")), -(-wide // TENTH) * TENTH / NM,
                               bool(m[1]), n, said))  # fmt: skip

    def _label(self, said: str, n: int) -> None:
        name, colon, rest = said.partition(": ")
        if not colon:
            raise ValueError("a label's place is 'label R5: above R5', or 'label \"USB\": near P1' "
                             "for a text of the board, or 'nowhere'")  # fmt: skip
        some = [relation(r.strip()) for r in rest.split(",")] if rest != HIDDEN else []
        if bad := [r.text for r in some if r.how not in (*WAYS, "near")]:
            raise ValueError(f"'{bad[0]}': a label is near, above, below, left of or right of")
        self.labels[name] = some, n

    def _place(self, said: str, n: int) -> None:
        ref, colon, rest = said.partition(": ")
        if not colon:
            raise ValueError("a place is 'place REF: near U1.5 within 3 mm, right of U1, ...'")
        self._at[ref] = n
        some = self.places.setdefault(ref, [])
        for one in re.sub(r" edge, *(?=inset |over it by )", " edge ", rest).split(","):
            try:
                some.append(relation(one.strip()))
            except ValueError as wrong:
                self.bad(n, str(wrong))

    def _way(self, said: str, n: int) -> None:
        if m := re.fullmatch(r"(\S+): all, (must )?([\d.]+) ?mm", said):
            leg = Leg(width=float(m[3]), must=bool(m[2]))
            self.ways.append(Way(m[1], (ALL, ALL), [leg], n, said))
            return
        m = re.fullmatch(r"(\S+): (\S+) to ((?:the track \S+ to )?[^,]+)(?:, (.+))?", said)
        if not m:
            raise ValueError(
                "this is no line that I know: it begins with 'part', 'exchange', 'remove', "
                "'pad', 'take out', 'place', 'edge', 'pour', 'flow' or 'label', or is "
                "'NET: A to B, front, past ...'"
            )
        net, a, b, rest = m.groups()
        legs, past = [Leg()], ""
        for one in [*(rest or "").split(","), None] if rest else ():
            one = one and one.strip()
            # What it passes may have commas in it, up to a layer, a width or a via.
            if one and (one.startswith("past ") or (past and one not in FACES.values()
                        and not one.startswith("via") and not WIDTH.fullmatch(one))):  # fmt: skip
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
                if any(r.how not in (*WAYS, "near", "between") for r in legs[-1].via):
                    self.bad(n, f"'{where}' is of a part: a via is near, between, above, below, "
                             "left of or right of something")  # fmt: skip
                legs.append(Leg())
            elif m := WIDTH.fullmatch(one):
                legs[-1].width, legs[-1].must = float(m[2]), bool(m[1])
            elif " " in one:
                self.bad(n, f"'{one}' is not a layer, a width, 'past ...' or 'via ...'")
            elif legs[-1].layer:
                self.bad(n, f"it is on {face(legs[-1].layer)} and on {one}, with no via between")
            else:
                legs[-1].layer = layer_of(one)
        if legs[-1] == Leg() and len(legs) > 1 and b == POUR:
            legs.pop()
        for one, two in zip(legs, legs[1:], strict=False):  # a width holds until another is said
            if two.width is None:
                two.width, two.must = one.width, one.must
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
        out = self.removed.keys() | {p.ref for p in self.parts.values() if p.instead}
        for ref, row in self.removed.items():
            self._known(ref, c.poses, row, "part")
        lost = {n for n, k in c.corners.items() if k.part in out}
        self.touched |= {c.corners[n].net for n in lost}
        corners -= lost
        pins = {n: k.net for n, k in c.corners.items()
                if k.part in c.poses and not k.hole and n not in lost}  # fmt: skip
        nets_ = {*pins.values()}
        for p in self.parts.values():
            if p.instead:
                self._known(p.ref, c.poses, p.row, "part")
            elif p.ref in c.poses:
                self.bad(p.row, f"there is a {p.ref} on the board already: if this comes in its "
                         f"place, write 'exchange {p.ref}, ...'")  # fmt: skip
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
        refs = {*c.poses, *self.parts} - self.removed.keys()
        known = _Names(corners | edges | names, refs, edges)
        called = _names(c, found)
        for net, a, b, layer, row in self.out:
            some = self._strand(net, a, b, layer, row, c, called) if a else [
                n for n, s in enumerate(c.strands) if s.net == net]  # fmt: skip
            if not some and not a:
                self.bad(row, f"{net} has no tracks{_like(net, {s.net for s in c.strands})}")
            self.gone |= {*some}
            self.touched.add(net)
        for edge in self.edges:
            for ref in edge.refs:
                self._known(ref, refs, edge.row, "part or hole")
        for ref, some in self.places.items():
            row = self._at[ref]
            self._known(ref, refs, row, "part")
            self.places[ref] = [self._relation(r, known, row, ref) for r in some]
            if ref not in self.parts and any(ref in e.refs for e in self.edges):
                self.bad(row, f"{ref} goes with an edge, and is placed by that")
        for name, (some, row) in self.labels.items():
            if not name.startswith('"'):
                self._known(name, refs, row, "part")
            for r in some:
                self._relation(r, known, row)
        for area in self.areas:
            self._area(area, now, known, c)
        for p in (p for p in self.parts.values() if p.instead):
            self._poured(p, c)
        self.ways = [one for way in self.ways for one in self._each(way, c, called)]
        for way in self.ways:
            self._checked(way, now, known, c, called)
        for way in self.ways:
            self._still_there(way, c, called)
        for flow in self.flows:
            self._flowed(flow, now, corners, c, found, called)
        for n, (net, _) in self.pads.items():
            self.touched |= {net, pins.get(n, net)}

    def _still_there(self, way: Way, c: Copper, names: dict) -> None:
        """Whether the via or branch point that *way* ends at is one yet, with what is laid anew."""
        for end in (e for e in way.ends if ":" in e and not way.olds):
            left = [[names[j] for j in s.ends] for n, s in enumerate(c.strands)
                    if n not in self.gone and end in [names[j] for j in s.ends]]  # fmt: skip
            if ":branch:" in end and len(left) in (0, 2):  # one track that is left still ends there
                far = [next((e for e in ends if e != end), end) for ends in left]
                self.bad(way.row, f"{end} is gone with what is taken out or laid anew" + (
                    f": what is left there is one track. End it at 'the track {far[0]} to {far[1]}'"
                    if len(far) == 2 else ". End it at a pad, or at 'any'"))  # fmt: skip

    def _known(self, name: str, some: Iterable[str], row: int, what: str) -> bool:
        some = {*some}
        if name not in some:
            self.bad(row, f"there is no {what} {name}{_like(name, some)}")
        return name in some

    def _each(self, way: Way, c: Copper, names: dict) -> list[Way]:
        """*way*, or if it is all of the tracks of a net, one for each."""
        if way.ends != (ALL, ALL):
            return [way]
        some = [s for n, s in enumerate(c.strands) if s.net == way.net and n not in self.gone]
        if not some:
            self.bad(
                way.row, f"{way.net} has no tracks{_like(way.net, {s.net for s in c.strands})}"
            )
        return [Way(way.net, (names[s.ends[0]], names[s.ends[1]]), [replace(way.legs[0])], way.row,
                    way.text, olds=[s]) for s in some]  # fmt: skip

    def _poured(self, p: New, c: Copper) -> None:
        """A part that comes in the place of one that was in a pour goes into that."""
        for piece in c.pieces:
            old = {n for n in piece.pads if c.corners[n].part == p.ref}
            new = {f"{p.ref}.{n}" for n, net in p.pads.items() if net == piece.net}
            if not old or not new or c.rest.get(piece.layer) == piece.net:
                continue
            area = next((a for a in self.areas if a.olds & {*piece.pads}), None)
            if area is None:
                stay = {n for n in piece.pads if c.corners[n].part in c.poses} - old
                area = Area(piece.net, piece.layer, tuple(stay), (), (), p.row, {*piece.pads})
                self.areas.append(area)
            area.pads = tuple(sorted({*area.pads} - old | new, key=natural))
            # A track to the old pad would end in the pour where that was, and it may not be there.
            on = {("pad", n) for n in old}
            self.gone |= {n for n, s in enumerate(c.strands)
                          if s.layer == piece.layer and on & {*s.ends}}  # fmt: skip

    def _area(self, area: Area, now: dict[str, str], known: _Names, c: Copper) -> None:
        """Which pads the pour of *area* joins, and which of the pours that are there it is."""
        if area.layer not in c.layers:
            self.bad(area.row, f"there is no layer {area.layer}")
        if c.rest.get(area.layer) == area.net:
            self.bad(area.row, f"{area.net} has the rest of the {face(area.layer)}, and all of its "
                     "pads there are in that already")  # fmt: skip
            return
        there = [p for p in c.pieces if (p.net, p.layer) == (area.net, area.layer)]
        sets = []
        for some in (area.pads, area.more, area.less):
            pads: list[str] = []
            for name in some:
                mine = [n for n in known.find(name) if now.get(n) == area.net]
                if not mine:
                    self.bad(area.row, f"{name} has no pad on {area.net}" if known.find(name) else
                             f"there is nothing called {name}{_like(name, known.every)}"
                             )  # fmt: skip
                pads += mine
            sets.append(pads)
        pads, more, less = sets
        old = [p for p in there if {*p.pads} & {*pads, *more, *less}] or (
            there if len(there) == 1 or not pads else [])  # fmt: skip
        if not old and not pads:
            self.bad(area.row, f"there is no pour of {area.net} on the {face(area.layer)}")
        if more and len(old) > 1:
            self.bad(area.row, f"{area.net} has {len(old)} pours there: name the pads of the one")
        area.olds = {n for p in old for n in p.pads}
        area.pads = tuple(pads) if not (more or less) else tuple(sorted(
            ({*pads, *more} | {n for n in area.olds if now.get(n) == area.net and n in known.corners
                               and ":" not in n}) - {*less}, key=natural))  # fmt: skip
        self.touched.add(area.net)

    def _flowed(self, flow: Flow, now: dict[str, str], corners: set[str], c: Copper,
                found: dict[str, Net], names: dict) -> None:  # fmt: skip
        """Find the nets that the current of *flow* goes by, and have each track on its way be wide
        enough for it: those that are there, and those that are written or will be chosen."""
        for x, y in zip(flow.names, flow.names[1:], strict=False):
            sides = [[n for n in now if n == e or n.split(".")[0] == e] for e in (x, y)]
            if lone := [e for e, some in zip((x, y), sides, strict=True) if not some]:
                self.bad(flow.row, f"there is no part or pad {lone[0]}{_like(lone[0], corners)}")
                continue
            both = {now[n] for n in sides[0]} & {now[n] for n in sides[1]}
            both = both - {*c.rest.values()} or both
            if len(both) != 1:
                self.bad(flow.row, f"{x} and {y} are both on {' and on '.join(sorted(both))}: name "
                         "the pads" if both else f"{x} and {y} have no net in common")  # fmt: skip
                continue
            (net,) = both
            one, two = ([n for n in some if now[n] == net] for some in sides)
            flow.ends.append((net, one, two))
            for n in (*one, *two):
                self.wide[n] = max(self.wide.get(n, 0), flow.wide)
            for way in (w for w in self.ways if w.net == net and {*w.ends} & {*one, *two}):
                for leg in way.legs:
                    if leg.width is None or leg.width < flow.wide:
                        leg.width, leg.must = flow.wide, flow.must
            path = _path(c, found.get(net), {*one}, {*two}, self.gone)
            leg = Leg(width=flow.wide, must=flow.must)
            joined = [w.ends for w in self.ways if w.net == net]
            joined += [a.pads for a in self.areas]
            if path is None and not any({*one} & {*j} and {*two} & {*j} for j in joined):
                one, two = sorted((one, two), key=len)
                self.ways.append(Way(net, (one[0], two[0]), [leg], flow.row, flow.text,
                                     any_of=tuple(two)))  # fmt: skip
            said = [s for w in self.ways for s in w.olds]
            for s in (c.strands[n] for n in path or ()):
                if s.width < round(flow.wide * NM) and not any(s is o for o in said):
                    self.ways.append(Way(net, (names[s.ends[0]], names[s.ends[1]]), [replace(leg)],
                                         flow.row, flow.text, olds=[s]))  # fmt: skip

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
            if r.how == "against" or name in SIDES and r.how == "facing":
                continue
            if not known.find(name):
                self.bad(row, f"there is nothing called {name}{_like(name, known.every)}")
            elif ref and r.how != "facing" and name.split(".")[0] == ref:
                self.bad(row, f"{ref} is placed by itself")
        if r.pad and r.pad != ref and (r.pad.split(".")[0] != ref or not known.find(r.pad)):
            self.bad(row, f"{r.pad} is no pad of {ref}")
        return r

    def _checked(self, way: Way, now: dict[str, str], known: _Names, c: Copper,
                 names: dict) -> None:  # fmt: skip
        a, b = way.ends
        if way.olds:
            return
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
        there = between(c, names, way.net, a, b, layer)
        plain = way.legs[0].width and way.legs == [
            Leg(width=way.legs[0].width, must=way.legs[0].must)]  # fmt: skip
        if plain and len(there) == 1:
            way.olds = [c.strands[n] for n in there[0]]
            return
        self.gone |= {n for some in there for n in some}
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


def _path(c: Copper, net: Net | None, one: set[str], two: set[str], gone: set[int]
          ) -> list[int] | None:  # fmt: skip
    """The strands of the shortest way there is from a pad of *one* to one of *two* by the copper of
    *net*, less what is *gone*. A pour has all of a current that goes through it."""
    if net is None:
        return None
    near: dict[tuple, list[tuple[tuple, float, int]]] = defaultdict(list)
    links = [(a, b, 0.0, -1) for a, b, _ in net.joins + net.runs]
    links += [(*s.ends, LineString(s.way).length, n) for n, s in enumerate(c.strands)
              if s.net == net.name and n not in gone]  # fmt: skip
    for a, b, far, n in links:
        near[a].append((b, far, n))
        near[b].append((a, far, n))
    heap: list[tuple[float, str, tuple, list[int]]] = [
        (0.0, "", ("pad", n), []) for n in sorted(one)]  # fmt: skip
    done = set()
    while heap:
        far, _, j, way = heappop(heap)
        if j in done:
            continue
        done.add(j)
        if j[0] == "pad" and j[1] in two:
            return way
        for to, more, n in near[j]:
            if to not in done:
                heappush(heap, (far + more, str(to), to, [*way, n] if n >= 0 else way))
    return None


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
    ``U2.1 facing up`` or ``U2.1 facing X``, ``moved 2 mm left 1 mm up``, ``turned 90``,
    ``where it was [within 2 mm]``, ``against the left edge [inset 2 mm | over it by 2 mm]``,
    ``level with X``, ``in the middle of it``."""
    must, rest = text.startswith("must "), text.removeprefix("must ").strip()
    if m := re.fullmatch(r"near (\S+)(?: within ([\d.]+) ?mm)?(?: at least ([\d.]+) ?mm)?", rest):
        return Relation("near", (m[1],), must, float(m[2]) if m[2] else None,
                        float(m[3] or 0), "", text)  # fmt: skip
    if m := re.fullmatch(r"between (\S+) and (\S+)", rest):
        return Relation("between", (m[1], m[2]), must, text=text)
    if m := re.fullmatch(r"(\S+) facing (?:the (left|right|top|bottom) edge|(\S+))", rest):
        to = OF_EDGE[m[2]] if m[2] else m[3]
        if "." not in m[1] and to not in SIDES:
            raise ValueError(f"'{text}': the front of a part faces an edge, as in '{m[1]} facing "
                             f"the left edge', or is up, down, left or right. To face {to}, say "
                             f"which pad of {m[1]} does")  # fmt: skip
        return Relation("facing", (to,), must, pad=m[1], text=text)
    if m := re.fullmatch(r"against the (left|right|top|bottom) edge"
                         r"(?: (inset|over it by) ([\d.]+) ?mm)?", rest):  # fmt: skip
        far = float(m[3] or 0) * (-1 if m[2] == "over it by" else 1)
        text = re.sub(r" edge (?=\w)", " edge, ", text)
        return Relation("against", (m[1],), must, abs(far) if m[2] else None, text=text,
                        by=(far, 0))  # fmt: skip
    if m := re.fullmatch(r"level with (\S+)|in the middle of it", rest):
        return Relation("level", (m[1],) if m[1] else (), must, text=text)
    if m := re.fullmatch(r"where it was(?: within ([\d.]+) ?mm)?", rest):
        return Relation("where", (), must, float(m[1]) if m[1] else None, text=text)
    if m := re.fullmatch(r"turned (90|180|270)", rest):
        return Relation("turned", (), must, by=(int(m[1]), 0), text=text)
    if re.fullmatch(r"moved(?: [\d.]+ ?mm (?:left|right|up|down))+", rest):
        by = [0.0, 0.0]
        for far, way in re.findall(r"([\d.]+) ?mm (\w+)", rest):
            by = [v + float(far) * d for v, d in zip(by, STEP[way], strict=True)]
        return Relation("moved", (), must, by=(by[0], by[1]), text=text)
    if m := re.fullmatch(rf"({'|'.join(WAYS)}) (\S+)", rest):
        return Relation(m[1], (m[2],), must, text=text)
    raise ValueError(
        f"'{text}' is no place that I know: 'near X within 3 mm', 'between X and Y', "
        "'left of', 'right of', 'above' or 'below X', 'U2.1 facing up', 'U2.1 facing X', "
        "'moved 2 mm left 1 mm up', 'turned 90', 'where it was', 'against the left edge', with "
        "', inset 2 mm' or ', over it by 2 mm', 'level with X' or 'R1 facing the left edge', each "
        "with 'must' before it if it is one"
    )
