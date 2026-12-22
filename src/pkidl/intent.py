"""Intent: what a board file says about where things go, as statements.

A statement is an immutable value. ``place(p1, against=Edge.LEFT, inset=1.27 * mm)`` makes
one and moves nothing; a board collects them (``board.place``, ``board.add``) and solves
them together when it is built, so the order they were written in never matters. A block
is a function that returns statements, to add to any board that has those parts.

Each aspect of a part is said once. Two statements that give it differently are a
conflict, reported with the line each was written on; neither wins.

``row(fans, along=Edge.BOTTOM)`` is about several parts at once: where they go along an
edge, in the order they are named. ``row(resistors, beside=switch, toward=Edge.RIGHT)``
is a row beside a part, on the side of it toward that edge.

``decouple(u1, caps, within=2 * mm)`` puts capacitors by a part's supply pins, one to
a pin.

``keepout(u1.area("antenna"), copper=True)`` is a statement too, about an area of a
part. It says nothing of where the part goes, so keepouts add up and never conflict.
``keepout(sink, copper=True)`` is about something fixed on the board, as
``board.fixed`` gives it: no copper under it.

``apart(caps, sink, 5 * mm)`` keeps parts a distance from something fixed on the board.
It places nothing: a part that looks for its place looks that far from the thing.

``path(jack, switch, regulator, current=1 * A)`` is the way a current goes through the
board, stop by stop, and how much of it. It places nothing. The tracks of each net it
goes through are as wide as its current needs, and the copper between each two stops
is measured on the board that is routed.

``label(header.pin(1), "5V")`` prints a text on the board by a pin, or by a part, wherever
it is placed.

``rules(track=0.25 * mm, clearance=0.2 * mm)`` and ``route()`` are about the board, not
a part: the widths its copper is held to, and that it is routed when it is built.
``rules(rise=20 * degC)`` is how much a track may warm with the current it carries.
``pour("GND", layer="B.Cu")`` is about the board as well: a net's copper over all of a
layer. It is said by a board, which knows its nets (``Board.pour``).
``stitch("GND")`` is said by a board too (``Board.stitch``): vias that join a net's pours
on the two faces.
"""

from __future__ import annotations

import json
import os
import re
import sys
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field, fields
from enum import Enum
from fractions import Fraction
from numbers import Real
from pathlib import Path as File
from typing import Any

from pkidl.circuit import Area, Circuit, Net, Part, Pin, natural
from pkidl.units import Current, Length, Rise, length, mm

_HERE = str(File(__file__).parent) + os.sep


class Edge(Enum):
    """A side of the board, as it is seen from the front."""

    LEFT = "left"
    RIGHT = "right"
    TOP = "top"
    BOTTOM = "bottom"

    def __str__(self) -> str:
        return f"Edge.{self.name}"


class Side(Enum):
    """A face of the board."""

    FRONT = "front"
    BACK = "back"

    def __str__(self) -> str:
        return f"Side.{self.name}"


@dataclass(frozen=True)
class Source:
    """The line of a board file that made a statement."""

    file: str
    line: int

    def __str__(self) -> str:
        return f"{File(self.file).name}:{self.line}"


def _written_at() -> Source | None:
    """The line that made the statement being made: the nearest caller outside pkidl."""
    frame = sys._getframe(1)
    while frame is not None and frame.f_code.co_filename.startswith(_HERE):
        frame = frame.f_back
    return None if frame is None else Source(frame.f_code.co_filename, frame.f_lineno)


@dataclass(frozen=True)
class Fixed:
    """Something on the board that the board file does not place, a mounting hole say:
    what it is called in a problem, its footprint's name in the library, where its
    origin is, its rotation in degrees and whether it is on the back."""

    label: str
    footprint: str
    x: Length
    y: Length
    rot: float = 0.0
    back: bool = False

    def __str__(self) -> str:
        return self.label


@dataclass(frozen=True)
class Statement:
    """Something said about the layout. Two statements that say the same thing are equal,
    wherever they were written."""

    source: Source | None = field(default=None, compare=False, repr=False, kw_only=True)

    def mentions(self) -> tuple[Part, ...]:
        """Every part it speaks of, the ones it is about first."""
        raise NotImplementedError

    def claims(self) -> dict[tuple[str, str], object]:
        """What it fixes, as ``(reference, aspect): value``: the things only one statement
        can say about a part."""
        return {}

    def data(self) -> dict[str, Any]:
        """The statement as plain data, the same however it was written."""
        raise NotImplementedError

    def check(self, circuit: Circuit) -> None:
        """Refuse a statement that speaks of something *circuit* has not got."""
        for part in self.mentions():
            circuit.part(part.ref)


@dataclass(frozen=True)
class Place(Statement):
    """Where a part goes, by what it is related to. Made with ``place``."""

    part: Part
    against: Edge | None = None
    inset: Length | None = None
    between: tuple[Part, Part] | None = None
    facing: Edge | None = None
    near: Pin | Part | None = None
    within: Length | None = None
    side: Side | None = None
    toward: Edge | None = None
    centre: bool = False
    outward: str | None = None
    along: float | Length | None = None
    after: Part | None = None
    before: Part | None = None
    at_least: Length | None = None
    at: tuple[Length, Length] | None = None
    of: Pin | None = None
    on: Fixed | None = None
    overhang: Length | bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.part, Part):
            raise TypeError(f'place() takes a part, such as board["U1"], not {self.part!r}')
        if self.on is not None:
            if not isinstance(self.on, Fixed):
                raise TypeError(f"{self.part}: on= takes something fixed on the board, as "
                                f"board.fixed(name) gives it, not {self.on!r}")  # fmt: skip
            if self.at is None:  # on a thing is at its origin, where nothing says
                object.__setattr__(self, "at", (Length(0), Length(0)))
        if self.at is not None:
            if not (isinstance(self.at, tuple | list) and len(self.at) == 2
                    and all(isinstance(v, Length) for v in self.at)):  # fmt: skip
                raise TypeError(f"{self.part}: at= takes two lengths, across and down, such "
                                f"as (72 * mm, 76 * mm), not {self.at!r}")  # fmt: skip
            object.__setattr__(self, "at", tuple(self.at))
            word = "at" if self.on is None else "on"
            for name in ("against", "between", "centre", "near", "along", "after", "before"):
                if getattr(self, name) not in (None, False):
                    raise ValueError(f"{self.part}: {word}= says where the part is, and so "
                                     f"does {name}=: give one")  # fmt: skip
        if self.of is not None:
            if not isinstance(self.of, Pin):
                raise TypeError(f"{self.part}: of= takes a pin of the part, not {self.of!r}")
            if self.at is None:
                raise ValueError(f"{self.part}: of= says which pin of the part is at a point: "
                                 "give at= or on=")  # fmt: skip
            if self.of.part != self.part:
                raise ValueError(f"{self.part}: of= takes a pin of the part itself, such as "
                                 f"{self.part}.pin(1), not {self.of}")  # fmt: skip
        for name, other in (("after", self.after), ("before", self.before)):
            if other is None:
                continue
            if not isinstance(other, Part):
                raise TypeError(f"{self.part}: {name}= takes a part, not {other!r}")
            if other == self.part:
                raise ValueError(f"{self.part}: {name}= {other} is the part itself")
            if self.against is None:
                raise ValueError(f"{self.part}: {name}= says where along an edge the part "
                                 "is: give against=")  # fmt: skip
        if self.after is not None and self.after == self.before:
            raise ValueError(f"{self.part}: it cannot be both after and before {self.after}")
        if self.along is not None:
            if self.against is None:
                raise ValueError(f"{self.part}: along= says where along an edge the part "
                                 "is: give against=")  # fmt: skip
            if self.after is not None or self.before is not None:
                raise ValueError(f"{self.part}: along= says where along the edge, and "
                                 "after= or before= leaves it to be found: give one")  # fmt: skip
            if isinstance(self.along, bool) or not isinstance(self.along, Real | Length):
                raise TypeError(f"{self.part}: along= takes a share of the edge, such as "
                                f"1 / 3, or a distance along it, not {self.along!r}")  # fmt: skip
            if isinstance(self.along, Length):
                if self.along < Length(0):
                    raise ValueError(f"{self.part}: along= {self.along} is off the edge")
            elif 0 <= self.along <= 1:
                object.__setattr__(self, "along", float(self.along))  # a fraction is its share
            else:
                raise ValueError(f"{self.part}: along= {self.along} is a share of the edge, "
                                 "from 0 to 1; a distance has its unit: 12 * mm")  # fmt: skip
        if self.outward is not None:
            if not isinstance(self.outward, str) or not self.outward:
                raise TypeError(f"{self.part}: outward= takes the name of a side of the "
                                f"part, such as \"socket\", not {self.outward!r}")  # fmt: skip
            if self.against is None:
                raise ValueError(f"{self.part}: outward= says which side of the part is to "
                                 "an edge: give against=")  # fmt: skip
        for name, edge in (("against", self.against), ("facing", self.facing),
                           ("toward", self.toward)):  # fmt: skip
            if not isinstance(edge, Edge | None):
                raise TypeError(f"{self.part}: {name}= takes an edge, such as Edge.LEFT, "
                                f"not {edge!r}")  # fmt: skip
        if not isinstance(self.side, Side | None):
            raise TypeError(f"{self.part}: side= takes Side.FRONT or Side.BACK, not {self.side!r}")
        if not isinstance(self.centre, bool):
            raise TypeError(f"{self.part}: centre= takes True, not {self.centre!r}")
        if not (self.against or self.between or self.centre or self.facing or self.near
                or self.side or self.at):  # fmt: skip
            raise ValueError(f"place({self.part}) does not say where: give against=, at=, "
                             "between=, centre=True, facing=, near=, on= or side=")  # fmt: skip
        if self.toward is not None and self.near is None:
            raise ValueError(f"{self.part}: toward= says which side of what it is near: "
                             "give near=")  # fmt: skip
        if self.inset is not None and self.against is None:
            raise ValueError(f"{self.part}: inset= is measured from an edge: give against=")
        if self.inset is not None and self.inset < Length(0):
            raise ValueError(f"{self.part}: inset= {self.inset} is outside the board")
        if not isinstance(self.overhang, bool | Length):
            raise TypeError(f"{self.part}: overhang= takes a distance, such as 7 * mm, or True, "
                            f"not {self.overhang!r}")  # fmt: skip
        if self.overhang is not False:
            if self.against is None:
                raise ValueError(f"{self.part}: overhang= is past an edge: give against=")
            if self.inset is not None:
                raise ValueError(f"{self.part}: inset= is in from the edge and overhang= is "
                                 "past it: give one")  # fmt: skip
            if isinstance(self.overhang, Length) and self.overhang <= Length(0):
                raise ValueError(f"{self.part}: overhang= {self.overhang} is not past the edge")
        if (self.near is None) != (self.within is None):
            raise ValueError(f"{self.part}: near= and within= go together: what it is near, "
                             "and how near")  # fmt: skip
        if self.near is not None:
            if not isinstance(self.near, Part | Pin):
                raise TypeError(f"{self.part}: near= takes a part or a pin, not {self.near!r}")
            if _part_of(self.near) == self.part:
                raise ValueError(f"{self.part}: near= {self.near} is the part itself")
        if self.within is not None and self.within <= Length(0):
            raise ValueError(f"{self.part}: within= {self.within} leaves no room")
        if self.at_least is not None:
            if self.within is None:
                raise ValueError(f"{self.part}: at_least= is how far at the least from what "
                                 "it is near: give near= and within=")  # fmt: skip
            if not Length(0) < self.at_least < self.within:
                raise ValueError(f"{self.part}: at_least= {self.at_least} is more than "
                                 f"nothing and less than within= {self.within}")  # fmt: skip
        if self.between is not None:
            pair = tuple(self.between)
            if len(pair) != 2 or not all(isinstance(p, Part) for p in pair):
                raise TypeError(f"{self.part}: between= takes two parts, not {self.between!r}")
            if pair[0] == pair[1] or self.part in pair:
                raise ValueError(f"{self.part}: between= takes two other parts, not "
                                 f"{pair[0]} and {pair[1]}")  # fmt: skip
            # Between A and B is between B and A.
            object.__setattr__(self, "between", tuple(sorted(pair, key=_by_ref)))

    def _said(self) -> Iterator[tuple[str, Any]]:
        for name in ("on", "at", "of", "against", "inset", "overhang", "between", "facing",
                     "near", "within", "side", "toward", "centre", "outward", "along", "after",
                     "before", "at_least"):  # fmt: skip
            if (value := getattr(self, name)) is not None and value is not False:
                yield name, value

    def __str__(self) -> str:
        said = [f"{name}={_shown(value)}" for name, value in self._said()]
        return f"place({', '.join([self.part.ref, *said])})"

    def mentions(self) -> tuple[Part, ...]:
        near = () if self.near is None else (_part_of(self.near),)
        beside = tuple(p for p in (self.after, self.before) if p is not None)
        return tuple(dict.fromkeys((self.part, *(self.between or ()), *near, *beside)))

    def claims(self) -> dict[tuple[str, str], object]:
        claims: dict[tuple[str, str], object] = {}
        if self.against is not None:
            # One aspect: a part is in from an edge or past it.
            how = (self.inset if self.overhang is False else "as far past it as its copper allows"
                   if self.overhang is True else f"{self.overhang} past it")  # fmt: skip
            claims[self.part.ref, f"inset from the {self.against.value} edge"] = how
        if self.facing is not None:
            claims[self.part.ref, "facing"] = self.facing
        if self.along is not None:
            assert self.against is not None
            claims[self.part.ref, f"place along the {self.against.value} edge"] = self.along
        if self.near is not None:
            claims[self.part.ref, f"distance from {self.near}"] = self.within
        if self.toward is not None:
            claims[self.part.ref, f"side of {self.near}"] = self.toward
        if self.side is not None:
            claims[self.part.ref, "side"] = self.side
        if self.at is not None:
            # The point, which of the part is at it, and what it is a point of.
            where = _shown(self.at)
            where = where if self.of is None else f"{self.of} at {where}"
            if (on := self.on) is not None:
                # All that makes it the thing it is: two may go by one label.
                x, y = (str(v).removesuffix(" mm") for v in (on.x, on.y))
                turn = on.rot if float(f"{on.rot:g}") != on.rot else f"{on.rot:g}"
                where = (f"{where} on {on.footprint} at ({x}, {y}) turned {turn} degrees on "
                         f"the {'back' if on.back else 'front'}")  # fmt: skip
            claims[self.part.ref, "place on the board"] = where
        return claims

    def data(self) -> dict[str, Any]:
        data = {"place": self.part.ref, **{name: _data(value) for name, value in self._said()}}
        if self.at is not None:
            data["at"] = [v.nm for v in self.at]
        if self.of is not None:
            data["of"] = self.of.number
        if self.on is not None:
            data["on"] = {"footprint": self.on.footprint, "x": self.on.x.nm, "y": self.on.y.nm,
                          "rot": self.on.rot, "back": self.on.back}  # fmt: skip
        return data

    def check(self, circuit: Circuit) -> None:
        super().check(circuit)
        if isinstance(self.near, Pin):
            circuit.part(self.near.part.ref).pin(self.near.number)
        if self.of is not None:
            circuit.part(self.part.ref).pin(self.of.number)
        if self.outward is not None:
            circuit.part(self.part.ref).side(self.outward)


@dataclass(frozen=True)
class Align(Statement):
    """Parts a whole number of grid steps apart, across and along. Made with ``align``."""

    parts: tuple[Part, ...]
    grid: Length

    def __post_init__(self) -> None:
        parts = tuple(self.parts)
        if not all(isinstance(p, Part) for p in parts):
            raise TypeError(f'align() takes parts, such as board["U1"], not {self.parts!r}')
        if len(set(parts)) < 2:
            raise ValueError("align() takes two parts or more: the grid is between them")
        if self.grid <= Length(0):
            raise ValueError(f"align(): grid= {self.grid} is not a step")
        # Aligning A with B is aligning B with A.
        object.__setattr__(self, "parts", tuple(sorted(set(parts), key=_by_ref)))

    def __str__(self) -> str:
        return f"align({', '.join(p.ref for p in self.parts)}, grid={self.grid})"

    def mentions(self) -> tuple[Part, ...]:
        return self.parts

    def data(self) -> dict[str, Any]:
        return {"align": [p.ref for p in self.parts], "grid": self.grid.nm}


@dataclass(frozen=True)
class Row(Statement):
    """Parts spread along an edge, or side by side beside a part on the side of it
    toward an edge, in the order named. Made with ``row``."""

    parts: tuple[Part, ...]
    along: Edge | None = None
    pitch: Length | str | None = None
    inset: Length | None = None
    beside: Part | None = None
    toward: Edge | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "parts", tuple(self.parts))
        if not all(isinstance(p, Part) for p in self.parts):
            raise TypeError(f'row() takes parts, such as board.parts("P3..P6"), not {self.parts!r}')
        if twice := [p.ref for p in dict.fromkeys(self.parts) if self.parts.count(p) > 1]:
            raise ValueError(f"row() has {', '.join(twice)} twice")
        if len(self.parts) < 2:
            raise ValueError("row() takes two parts or more: one is placed against= the edge, "
                             "or near= the part")  # fmt: skip
        if self.along is not None and self.beside is not None:
            raise ValueError("row(): along= says the row is along an edge, and beside= that "
                             "it is beside a part: give one")  # fmt: skip
        if self.toward is not None and self.beside is None:
            raise ValueError("row(): toward= says which side of a part the row is on: give "
                             "beside=")  # fmt: skip
        if self.along is None and self.beside is None:
            raise ValueError("row() does not say where: give along= an edge, or beside= a "
                             "part and toward= an edge")  # fmt: skip
        if self.beside is None:
            if not isinstance(self.along, Edge):
                raise TypeError("row(): along= takes an edge, such as Edge.BOTTOM, "
                                f"not {self.along!r}")  # fmt: skip
            if self.pitch is None:  # what is meant when no pitch is given
                object.__setattr__(self, "pitch", "even")
        else:
            if not isinstance(self.beside, Part):
                raise TypeError('row(): beside= takes a part, such as board["SW1"], '
                                f"not {self.beside!r}")  # fmt: skip
            if self.toward is None:
                raise ValueError(f"row(): beside= {self.beside} does not say which side of "
                                 "it: give toward= an edge")  # fmt: skip
            if not isinstance(self.toward, Edge):
                raise TypeError("row(): toward= takes an edge, such as Edge.RIGHT, "
                                f"not {self.toward!r}")  # fmt: skip
            if self.beside in self.parts:
                raise ValueError(f"row(): beside= {self.beside} is one of the row's parts")
            if self.inset is not None:
                raise ValueError("row(): inset= is measured from an edge: give along=")
            if self.pitch == "even":
                raise ValueError('row(): pitch="even" spreads a row along an edge: beside a '
                                 "part, give a length or leave it out")  # fmt: skip
        if isinstance(self.pitch, Length):
            if self.pitch <= Length(0):
                raise ValueError(f"row(): pitch= {self.pitch} is not a step")
        elif self.pitch != "even" and (self.pitch is not None or self.beside is None):
            raise TypeError(f'row(): pitch= takes "even" or a length, not {self.pitch!r}')
        if self.inset is not None and self.inset < Length(0):
            raise ValueError(f"row(): inset= {self.inset} is outside the board")

    def __str__(self) -> str:
        parts = ", ".join(p.ref for p in self.parts)
        if self.beside is not None:
            pitch = "" if self.pitch is None else f", pitch={self.pitch}"
            return f"row({parts}, beside={self.beside.ref}, toward={self.toward}{pitch})"
        pitch = '"even"' if self.pitch == "even" else self.pitch
        inset = "" if self.inset is None else f", inset={self.inset}"
        return f"row({parts}, along={self.along}, pitch={pitch}{inset})"

    def mentions(self) -> tuple[Part, ...]:
        return self.parts if self.beside is None else (*self.parts, self.beside)

    def claims(self) -> dict[tuple[str, str], object]:
        claims: dict[tuple[str, str], object] = {}
        for part in self.parts:
            if self.along is None:
                claims[part.ref, "row beside a part"] = str(self)
            else:
                claims[part.ref, f"inset from the {self.along.value} edge"] = self.inset
                claims[part.ref, f"row along the {self.along.value} edge"] = str(self)
        return claims

    def data(self) -> dict[str, Any]:
        if self.beside is not None:
            assert self.toward is not None
            pitch = {} if self.pitch is None else {"pitch": _data(self.pitch)}
            return {"row": [p.ref for p in self.parts], "beside": self.beside.ref,
                    "toward": self.toward.value, **pitch}  # fmt: skip
        assert self.along is not None
        inset = {} if self.inset is None else {"inset": self.inset.nm}
        return {"row": [p.ref for p in self.parts], "along": self.along.value,
                "pitch": _data(self.pitch), **inset}  # fmt: skip


@dataclass(frozen=True)
class Decouple(Statement):
    """Capacitors by the supply pins of a part, one to a pin. Made with ``decouple``."""

    part: Part
    caps: tuple[Part, ...]
    within: Length

    def __post_init__(self) -> None:
        object.__setattr__(self, "caps", tuple(self.caps))
        if not isinstance(self.part, Part) or not all(isinstance(c, Part) for c in self.caps):
            raise TypeError('decouple() takes a part and its capacitors, such as board["U1"] '
                            f'and board.parts("C1", "C2"), not {self.part!r} and '
                            f"{self.caps!r}")  # fmt: skip
        if not self.caps:
            raise ValueError(f"decouple({self.part}) names no capacitor")
        if twice := [c.ref for c in dict.fromkeys(self.caps) if self.caps.count(c) > 1]:
            raise ValueError(f"decouple({self.part}) has {', '.join(twice)} twice")
        if self.part in self.caps:
            raise ValueError(f"decouple({self.part}): {self.part} is the part itself")
        if self.within <= Length(0):
            raise ValueError(f"decouple({self.part}): within= {self.within} leaves no room")

    def __str__(self) -> str:
        caps = ", ".join(c.ref for c in self.caps)
        return f"decouple({self.part.ref}, {caps}, within={self.within})"

    def mentions(self) -> tuple[Part, ...]:
        return (*self.caps, self.part)

    def claims(self) -> dict[tuple[str, str], object]:
        # A capacitor decouples one part, and a part's capacitors are said once: which
        # of them has which pin is the order they are named in, in the one statement.
        return {(ref, "decoupling"): str(self) for ref in (self.part.ref, *self.refs)}

    @property
    def refs(self) -> tuple[str, ...]:
        return tuple(cap.ref for cap in self.caps)

    def data(self) -> dict[str, Any]:
        return {"decouple": self.part.ref, "caps": [c.ref for c in self.caps],
                "within": self.within.nm}  # fmt: skip


@dataclass(frozen=True)
class Keepout(Statement):
    """What stays out of an area of a part, or from under something fixed on the
    board. Made with ``keepout``."""

    area: Area | Fixed
    copper: bool = False
    both_sides: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.area, Area | Fixed):
            raise TypeError('keepout() takes an area of a part, such as u1.area("antenna"), '
                            "or something fixed on the board, as board.fixed(name) gives "
                            f"it, not {self.area!r}")  # fmt: skip
        if not self.copper:
            raise ValueError(f"keepout({self.area}) does not say what is kept out: give "
                             "copper=True")  # fmt: skip

    def __str__(self) -> str:
        sides = ", both_sides=True" if self.both_sides else ""
        return f"keepout({self.area}, copper=True{sides})"

    def mentions(self) -> tuple[Part, ...]:
        return () if isinstance(self.area, Fixed) else (self.area.part,)

    def data(self) -> dict[str, Any]:
        if isinstance(self.area, Fixed):
            return {"keepout": _thing(self.area), "copper": True, "both_sides": self.both_sides}
        return {"keepout": self.area.part.ref, "area": self.area.name, "copper": True,
                "both_sides": self.both_sides}  # fmt: skip

    def check(self, circuit: Circuit) -> None:
        if isinstance(self.area, Area):
            circuit.part(self.area.part.ref).area(self.area.name)


@dataclass(frozen=True)
class Apart(Statement):
    """Parts kept a distance from something fixed on the board. Made with ``apart``."""

    parts: tuple[Part, ...]
    thing: Fixed
    distance: Length

    def __post_init__(self) -> None:
        if not self.parts or not all(isinstance(p, Part) for p in self.parts):
            raise TypeError('apart() takes the parts kept apart, such as board["C1"] or '
                            f'board.parts("C1", "C2"), not {self.parts!r}')  # fmt: skip
        if not isinstance(self.thing, Fixed):
            raise TypeError("apart() keeps parts from something fixed on the board, as "
                            f"board.fixed(name) gives it, and from nothing else yet: not "
                            f"{self.thing!r}")  # fmt: skip
        if self.distance <= Length(0):
            raise ValueError(f"apart(): {self.distance} is not a distance to keep")
        # Keeping A and B from a thing is keeping B and A from it.
        object.__setattr__(self, "parts", tuple(sorted(dict.fromkeys(self.parts), key=_by_ref)))

    def __str__(self) -> str:
        return f"apart({', '.join(p.ref for p in self.parts)}, {self.thing}, {self.distance})"

    def mentions(self) -> tuple[Part, ...]:
        return self.parts

    def data(self) -> dict[str, Any]:
        return {"apart": [p.ref for p in self.parts], "from": _thing(self.thing),
                "distance": self.distance.nm}  # fmt: skip


@dataclass(frozen=True)
class Label(Statement):
    """What is printed on the board by a part, or by pins of it. Made with ``label``."""

    part: Part
    text: str | None = None
    pins: tuple[tuple[Pin, str], ...] = ()

    def __post_init__(self) -> None:
        for text in (*([] if self.text is None else [self.text]), *(t for _, t in self.pins)):
            if not isinstance(text, str) or not text.strip() or "\n" in text:
                raise ValueError(f"label({self.part}): {text!r} is not a line of text to print")
        object.__setattr__(self, "pins", tuple(sorted(self.pins, key=lambda p: _by_pin(p[0]))))

    def __str__(self) -> str:
        if self.text is not None:
            return f"label({self.part}, {_shown(self.text)})"
        if len(self.pins) == 1:
            return f"label({self.pins[0][0]}, {_shown(self.pins[0][1])})"
        pins = ", ".join(f"{pin.number}: {_shown(text)}" for pin, text in self.pins)
        return f"label({self.part}, {{{pins}}})"

    def texts(self) -> dict[str, str]:
        """What it prints, by pin number, or by ``""`` for the part itself."""
        return {pin.number: text for pin, text in self.pins} if self.text is None else {
            "": self.text}  # fmt: skip

    def mentions(self) -> tuple[Part, ...]:
        return (self.part,)

    def claims(self) -> dict[tuple[str, str], object]:
        ref = self.part.ref
        said: dict[tuple[str, str], object] = {
            (ref, f"label of pin {pin.number}"): text for pin, text in self.pins
        }
        return said if self.text is None else {(ref, "label"): self.text}

    def data(self) -> dict[str, Any]:
        if self.text is not None:
            return {"label": self.part.ref, "text": self.text}
        return {"label": self.part.ref, "pins": {pin.number: text for pin, text in self.pins}}

    def check(self, circuit: Circuit) -> None:
        for pin, _ in self.pins or [(None, "")]:
            part = circuit.part(self.part.ref)
            if pin is not None:
                part.pin(pin.number)


@dataclass(frozen=True)
class Stretch:
    """One net of a path between two of its stops, and its two ends, each taken as one
    point: the pins the stop names, and every pin on the net of a part it names whole.
    *whole* is the parts named whole that have several pins on the net."""

    net: Net
    ends: tuple[tuple[Pin, ...], tuple[Pin, ...]]
    whole: tuple[Part, ...] = ()

    def __str__(self) -> str:
        one, two = (_stop(self._said(end)) for end in self.ends)
        return f"{self.net}, {one} to {two}"

    def _said(self, end: tuple[Pin, ...]) -> tuple[Part | Pin, ...]:
        """An end as parts, and as the pins of a part that has others on the net and is
        not named whole."""
        said: dict[Part | Pin, None] = {}
        for pin in end:
            others = sum(p.net == self.net for p in pin.part.pins()) > 1
            said[pin if others and pin.part not in self.whole else pin.part] = None
        return tuple(said)


@dataclass(frozen=True)
class Path(Statement):
    """The way a current goes through the board, stop by stop, and how much of it. Made
    with ``path``."""

    stops: tuple[Part | Pin | Net | tuple[Part | Pin, ...], ...]
    current: Current

    def __post_init__(self) -> None:
        stops = tuple(tuple(s) if isinstance(s, Iterable) and not isinstance(s, str) else s
                      for s in self.stops)  # fmt: skip
        for stop in stops:
            if not (isinstance(stop, Part | Pin | Net | str)
                    or (isinstance(stop, tuple) and stop
                        and all(isinstance(p, Part | Pin) for p in stop))):  # fmt: skip
                raise TypeError("path() takes parts, nets and lists of parts side by side, "
                                f'such as board["U1"], "GND" and board.parts("Q1", "Q2"), '
                                f"not {stop!r}")  # fmt: skip
        object.__setattr__(self, "stops", stops)
        if not isinstance(self.current, Current):
            raise TypeError("path(): current= takes a current, such as 1 * A or 500 * mA, "
                            f"not {self.current!r}")  # fmt: skip
        if self.current <= Current(0):
            raise ValueError(f"path(): current= {self.current} is not a current to carry")
        for one, two in zip(stops, stops[1:], strict=False):
            if isinstance(one, Net | str) and isinstance(two, Net | str):
                raise ValueError(f"path(): {one} and {two} are two nets in a row: a net is "
                                 "named between the two parts it joins")  # fmt: skip
        sides = [_side(stop) for stop in stops if not isinstance(stop, Net | str)]
        if len(sides) < 2:
            raise ValueError("path() takes two parts or more: a stretch of it is the copper "
                             "between two of them")  # fmt: skip
        if len(stops) == 2 and _through(*sides):
            raise ValueError(f"path(): {stops[0]} to {stops[1]} is through {sides[0][0].part} "  # type: ignore[union-attr]
                             "and has no copper: name what the current comes from or goes "
                             "to")  # fmt: skip
        # A net said by a name is the net, in the circuit the path's parts are of.
        named = _part_of(sides[0][0]).circuit.net
        object.__setattr__(self, "stops",
                           tuple(named(s) if isinstance(s, str) else s for s in stops))  # fmt: skip
        for side in sides:
            if twice := [p for p in side if side.count(p) > 1 or _part_of(p) in side and
                         isinstance(p, Pin)]:  # fmt: skip
                raise ValueError(f"path(): {_stop(side)} has {twice[0]} twice")
        # A part is at one stop, or at two in a row: in by pins of it and out by others.
        was: list[set[Part]] = []
        for i, side in enumerate(sides):
            parts = {_part_of(p) for p in side}
            if i and _through(sides[i - 1], side) and not _through(sides[i - 2] if i > 1 else (),
                                                                    sides[i - 1]):  # fmt: skip
                continue
            if twice := sorted((p for p in parts if any(p in at for at in was)), key=_by_ref):
                raise ValueError(f"path(): {twice[0]} is at two stops of it: a current that "
                                 "comes back through a part is a second path")  # fmt: skip
            was.append(parts)
        # A list of one part is the part, and a list is the same list in any order.
        object.__setattr__(self, "stops", tuple(
            s if not isinstance(s, tuple) else s[0] if len(s) == 1
            else tuple(sorted(s, key=_by_pin)) for s in self.stops))  # fmt: skip

    def __str__(self) -> str:
        return f"path({', '.join(map(_stop, self.stops))}, current={self.current})"

    def mentions(self) -> tuple[Part, ...]:
        return tuple(dict.fromkeys(_part_of(p) for stop in self.stops for p in _side(stop)))

    def data(self) -> dict[str, Any]:
        def said(stop: Part | Pin) -> Any:
            return stop.ref if isinstance(stop, Part) else {"pin": [stop.part.ref, stop.number]}

        stops = [{"net": s.name} if isinstance(s, Net)
                 else [said(p) for p in s] if isinstance(s, tuple) else said(s)
                 for s in self.stops]  # fmt: skip
        return {"path": stops, "current": self.current.ua}

    def check(self, circuit: Circuit) -> None:
        super().check(circuit)
        for stop in self.stops:
            if isinstance(stop, Net):
                circuit.net(stop)
            for pin in _side(stop):
                if isinstance(pin, Pin):
                    circuit.part(pin.part.ref).pin(pin.number)

    def stretches(
        self, circuit: Circuit
    ) -> tuple[tuple[Stretch, ...], tuple[tuple[tuple[str, ...], str], ...]]:
        """Its stretches in *circuit*, in the order of its stops, and what is wrong with
        it there, each the parts it is about and a sentence.

        Two parts in a row are joined by the one net both have a pin on, each part of
        a list among them: sharing none is wrong, and so is sharing several, of which
        the one meant is named between them. A net named between two parts is the net
        of that stretch, and one named first or last says where the path comes in or
        goes out and is no stretch. A part with no pin on a net named beside it is
        wrong.

        A pin is itself alone, on its one net. Pins of a part in a row with others of it
        are the way through the part, and no stretch."""
        stops = [circuit.net(s) if isinstance(s, Net)
                 else tuple(circuit.part(p.ref) if isinstance(p, Part)
                            else circuit.part(p.part.ref).pin(p.number) for p in _side(s))
                 for s in self.stops]  # fmt: skip
        found: list[Stretch] = []
        wrong: list[tuple[tuple[str, ...], str]] = []

        def end(side: tuple[Part | Pin, ...], net: Net) -> tuple[Pin, ...] | None:
            pins = [[pin for pin in _pins(stop) if pin.net == net] for stop in side]
            for stop, on in zip(side, pins, strict=True):
                if not on:
                    why = "has no pad" if isinstance(stop, Part) else "is not"
                    wrong.append(((_part_of(stop).ref,), f"{stop} {why} on {net}"))
            return tuple(pin for on in pins for pin in on) if all(pins) else None

        def whole(*sides: tuple[Part | Pin, ...], net: Net) -> tuple[Part, ...]:
            return tuple(p for side in sides for p in side if isinstance(p, Part)
                         and sum(pin.net == net for pin in p.pins()) > 1)  # fmt: skip

        for i, stop in enumerate(stops):
            after = stops[i + 1] if i + 1 < len(stops) else None
            if isinstance(stop, Net):
                before = stops[i - 1] if i else None
                sides = [side for side in (before, after) if isinstance(side, tuple)]
                ends = [end(side, stop) for side in sides]
                if len(ends) == 2 and ends[0] is not None and ends[1] is not None:
                    found.append(Stretch(stop, (ends[0], ends[1]), whole(*sides, net=stop)))
            elif isinstance(after, tuple) and not _through(stop, after):
                shared = [net for net in dict.fromkeys(pin.net for pin in _pins(stop[0]))
                          if net is not None and all(any(pin.net == net for pin in _pins(p))
                                                     for p in (*stop, *after))]  # fmt: skip
                refs = tuple(dict.fromkeys(_part_of(p).ref for p in (*stop, *after)))
                one, two = _stop(stop), _stop(after)
                if not shared:
                    way = ""
                    if any(isinstance(p, Pin) for p in stop) and i:
                        way = (f": a current that goes in by {one} comes out by another pin, "
                               "which is named after it")  # fmt: skip
                    wrong.append((refs, f"{one} and {two} share no net{way}"))
                elif len(shared) > 1:
                    nets = [str(net) for net in shared]
                    wrong.append((refs, f"{one} and {two} share {', '.join(nets[:-1])} and "
                                  f"{nets[-1]}: name the one meant between them as a stop, "
                                  f'as in path({one}, "{nets[0]}", {two}, ...)'))  # fmt: skip
                else:
                    ends = end(stop, shared[0]), end(after, shared[0])
                    assert ends[0] is not None and ends[1] is not None
                    found.append(Stretch(shared[0], (ends[0], ends[1]),
                                         whole(stop, after, net=shared[0])))  # fmt: skip
        return tuple(found), tuple(wrong)


@dataclass(frozen=True)
class Region:
    """A part of the board, for parts to be said to be inside: a *share* of it from an
    *edge*, the whole of that edge's length, or a *box*, its left, top, right and bottom
    from the board's top left corner. Made with ``area``."""

    edge: Edge | None = None
    share: float | None = None
    box: tuple[Length, Length, Length, Length] | None = None

    def __post_init__(self) -> None:
        if (self.edge is None) == (self.box is None) or (
            self.box is not None and self.share is not None
        ):
            raise ValueError("area() takes an edge and a share of the board from it, or a "
                             "box=: one of them")  # fmt: skip
        if self.edge is not None:
            if not isinstance(self.edge, Edge):
                raise TypeError(f"area() takes an edge, such as Edge.LEFT, not {self.edge!r}")
            if isinstance(self.share, bool) or not isinstance(self.share, Real):
                raise TypeError("area(): share= is how much of the board from that edge, "
                                f"such as 1 / 3, not {self.share!r}")  # fmt: skip
            if not 0 < self.share <= 1:
                raise ValueError(f"area(): share= {self.share} is a share of the board, more "
                                 "than 0 and no more than 1")  # fmt: skip
            object.__setattr__(self, "share", float(self.share))
        else:
            assert self.box is not None
            x0, y0, x1, y1 = self.box
            if not (Length(0) <= x0 < x1 and Length(0) <= y0 < y1):
                raise ValueError("area(): box= is two opposite corners, each across and down "
                                 "from the board's top left, with room between them")  # fmt: skip

    def __str__(self) -> str:
        if self.edge is not None:
            assert self.share is not None
            # As short as says which share it is: two that differ read differently.
            short = format(self.share, "g")
            return f"area({self.edge}, share={short if float(short) == self.share else self.share})"
        assert self.box is not None
        x0, y0, x1, y1 = self.box
        return f"area(box=(({x0}, {y0}), ({x1}, {y1})))"

    def within(self, board: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
        """Where it is on a board with the box *board*, in nanometres."""
        x0, y0, x1, y1 = board
        if self.box is not None:
            a, b, c, d = (v.nm for v in self.box)
            return x0 + a, y0 + b, x0 + c, y0 + d
        assert self.share is not None and self.edge is not None
        w, h = round(self.share * (x1 - x0)), round(self.share * (y1 - y0))
        return {
            Edge.LEFT: (x0, y0, x0 + w, y1),
            Edge.RIGHT: (x1 - w, y0, x1, y1),
            Edge.TOP: (x0, y0, x1, y0 + h),
            Edge.BOTTOM: (x0, y1 - h, x1, y1),
        }[self.edge]


@dataclass(frozen=True)
class Inside(Statement):
    """Parts that go inside an area of the board. Made with ``inside``."""

    area: Region
    parts: tuple[Part, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.area, Region):
            raise TypeError("inside() takes an area of the board, such as "
                            f"board.area(Edge.LEFT, share=1 / 3), not {self.area!r}")  # fmt: skip
        if not self.parts or not all(isinstance(p, Part) for p in self.parts):
            raise TypeError(f"inside({self.area}) takes the parts that go inside it")
        object.__setattr__(self, "parts", tuple(sorted(dict.fromkeys(self.parts), key=_by_ref)))

    def __str__(self) -> str:
        return f"inside({self.area}, {', '.join(p.ref for p in self.parts)})"

    def mentions(self) -> tuple[Part, ...]:
        return self.parts

    def data(self) -> dict[str, Any]:
        # The area as it is and not as it reads, so that two never have one order by chance.
        area = self.area
        if area.box is not None:
            said: dict[str, Any] = {"box": [v.nm for v in area.box]}
        else:
            assert area.edge is not None
            said = {"edge": area.edge.value, "share": area.share}
        return {"inside": said, "parts": [p.ref for p in self.parts]}


COPPER = ("F.Cu", "B.Cu")  # the layers a pour can be on
BOARD = "the board"


# How far apart each way of putting a board together keeps the pads of different parts,
# and the parts themselves.
ASSEMBLED = {"hand": (Length(1_270_000), Length(500_000)), "machine": (Length(0), Length(0))}
OUNCE = Length(35_000)  # how thick the outer copper is where nothing says: 1 oz
RISE = Rise(10_000)  # how much a track may warm with its current where nothing says
PLATING = Length(20_000)  # how thick a via's plating is where nothing says
EVERY = Length(5_000_000)  # how far apart stitching vias are where nothing says


@dataclass(frozen=True)
class Rules(Statement):
    """The widths the board's copper is held to, how far apart its parts are kept for
    the way it is assembled, how thick its outer copper and a via's plating are, and
    how much a track may warm with the current it carries. Made with ``rules``."""

    track: Length
    clearance: Length
    edge: Length
    assembly: str | None = None
    pads_apart: Length | None = None
    bodies_apart: Length | None = None
    copper: Length = OUNCE
    rise: Rise = RISE
    plating: Length = PLATING

    def __post_init__(self) -> None:
        for name, value in (("track", self.track), ("clearance", self.clearance)):
            if value <= Length(0):
                raise ValueError(f"rules(): {name}= {value} is not a width")
        if self.edge < Length(0):
            raise ValueError(f"rules(): edge= {self.edge} is outside the board")
        if self.assembly is not None and not (
            isinstance(self.assembly, str) and self.assembly in ASSEMBLED
        ):
            words = " or ".join(_shown(word) for word in ASSEMBLED)
            raise ValueError(f"rules(): assembly= {_shown(self.assembly)} is not how a board is "
                             f"assembled: {words}")  # fmt: skip
        for name, value in (("pads_apart", self.pads_apart), ("bodies_apart", self.bodies_apart)):
            if value is not None and value < Length(0):
                raise ValueError(f"rules(): {name}= {value} is not a distance")
        if self.copper <= Length(0):
            raise ValueError(f"rules(): copper= {self.copper} is not a thickness")
        if self.plating <= Length(0):
            raise ValueError(f"rules(): plating= {self.plating} is not a thickness")
        if not isinstance(self.rise, Rise):
            raise TypeError("rules(): rise= takes a rise in temperature, such as 10 * degC, "
                            f"not {self.rise!r}")  # fmt: skip
        if self.rise <= Rise(0):
            raise ValueError(f"rules(): rise= {self.rise} is not a rise")

    def __str__(self) -> str:
        said = {"track": self.track, "clearance": self.clearance, "edge": self.edge,
                "assembly": self.assembly, "pads_apart": self.pads_apart,
                "bodies_apart": self.bodies_apart,
                "copper": None if self.copper == OUNCE else self.copper,
                "rise": None if self.rise == RISE else self.rise,
                "plating": None if self.plating == PLATING else self.plating}  # fmt: skip
        return f"rules({', '.join(f'{k}={_shown(v)}' for k, v in said.items() if v is not None)})"

    def mentions(self) -> tuple[Part, ...]:
        return ()

    def apart(self) -> tuple[Length, Length]:
        """How far apart the pads of different parts are kept, and the parts: each the
        distance said, or else the one the way the board is assembled has."""
        pads, bodies = ASSEMBLED[self.assembly] if self.assembly else (Length(0), Length(0))
        return (pads if self.pads_apart is None else self.pads_apart,
                bodies if self.bodies_apart is None else self.bodies_apart)  # fmt: skip

    def claims(self) -> dict[tuple[str, str], object]:
        pads, bodies = self.apart()
        word = {} if self.assembly is None else {(BOARD, "assembly"): _shown(self.assembly)}
        return {(BOARD, "track width"): self.track, (BOARD, "clearance"): self.clearance,
                (BOARD, "clearance from the edge"): self.edge, **word,
                (BOARD, "distance between the pads of different parts"): pads,
                (BOARD, "distance between parts"): bodies,
                (BOARD, "copper thickness"): self.copper,
                (BOARD, "temperature rise"): self.rise,
                (BOARD, "plating thickness"): self.plating}  # fmt: skip

    def data(self) -> dict[str, Any]:
        said = {"assembly": self.assembly, "pads_apart": self.pads_apart,
                "bodies_apart": self.bodies_apart,
                "copper": None if self.copper == OUNCE else self.copper,
                "rise": None if self.rise == RISE else self.rise,
                "plating": None if self.plating == PLATING else self.plating}  # fmt: skip
        return {"rules": {"track": self.track.nm, "clearance": self.clearance.nm,
                          "edge": self.edge.nm,
                          **{k: _data(v) for k, v in said.items() if v is not None}}}  # fmt: skip


@dataclass(frozen=True)
class Pour(Statement):
    """A net poured over the whole of a layer. Made with ``Board.pour``: lengths are in
    millimetres, as ``Board.zone`` takes them, and a clearance or thermal gap that is None
    was not said, and is the board's rules' to give. One kept *whole* has its layer to
    itself, as far as a router can leave it that. One said *around* parts and pins is
    poured round the pads of its net on those, and drawn when they are placed
    (``pkidl.around``)."""

    net: Net
    layer: str
    clearance: float | None = None
    min_thickness: float = 0.25
    thermal_gap: float | None = None
    thermal_bridge: float = 0.5
    priority: int = 0
    solid: bool = False
    whole: bool = False
    around: tuple[Part | Pin, ...] = ()

    def __post_init__(self) -> None:
        poured_on(self.layer)
        # The same ones in any order, and each once.
        object.__setattr__(self, "around", tuple(sorted(dict.fromkeys(self.around), key=_by_pin)))
        if not isinstance(self.whole, bool):
            raise TypeError(f"pour(): whole= {self.whole!r} is not True or False")
        for name in ("clearance", "min_thickness", "thermal_gap", "thermal_bridge"):
            value = getattr(self, name)
            if value is None and name in ("clearance", "thermal_gap"):
                continue  # the rules' to give
            if not (isinstance(value, Real) and 0 <= float(value) < float("inf")):
                raise ValueError(f"pour(): {name}= {value} is not a number of millimetres")

    def _said(self) -> dict[str, Any]:
        """What it says of the pour beyond its net and layer, where that is not what one
        that says nothing has."""
        return {f.name: getattr(self, f.name) for f in fields(self)
                if f.name not in ("source", "net", "layer", "around")
                and getattr(self, f.name) != f.default}  # fmt: skip

    def _where(self) -> str:
        return f", around=[{', '.join(map(str, self.around))}]" if self.around else ""

    def __str__(self) -> str:
        said = "".join(f", {k}={v}" for k, v in self._said().items())
        return f"pour({self.net}, layer={_shown(self.layer)}{self._where()}{said})"

    def mentions(self) -> tuple[Part, ...]:
        return tuple(dict.fromkeys(_part_of(of) for of in self.around))

    def claims(self) -> dict[tuple[str, str], object]:
        said = ", ".join(f"{k}={v}" for k, v in self._said().items())
        claims: dict[tuple[str, str], object] = {
            (
                BOARD,
                f"pour of {self.net} on {self.layer}"
                + (f" around {', '.join(map(str, self.around))}" if self.around else ""),
            ): said or "plain"
        }
        if self.whole:
            claims[(BOARD, f"the pour {self.layer} is kept whole for")] = self.net
        return claims

    def data(self) -> dict[str, Any]:
        said = {k: round(v * 1_000_000) if k not in ("priority", "solid", "whole") else v
                for k, v in self._said().items()}  # fmt: skip
        if self.around:
            said["around"] = [of.ref if isinstance(of, Part) else {"pin": [of.part.ref, of.number]}
                              for of in self.around]  # fmt: skip
        return {"pour": self.net.name, "layer": self.layer, **said}

    def check(self, circuit: Circuit) -> None:
        super().check(circuit)
        if circuit.nets():  # a board drawn with no circuit has no nets to know
            circuit.net(self.net)
        for of in self.around:
            part = circuit.part(_part_of(of).ref)
            pins = part.pins() if isinstance(of, Part) else (part.pin(of.number),)
            if not any(pin.net == self.net for pin in pins):
                raise LookupError(f"{of} {'has no pad' if isinstance(of, Part) else 'is not'} "
                                  f"on {self.net}")  # fmt: skip


@dataclass(frozen=True)
class Stitch(Statement):
    """A net's pours on the two faces joined by vias. Made with ``Board.stitch``."""

    net: Net
    every: Length = EVERY

    def __post_init__(self) -> None:
        if self.every <= Length(0):
            raise ValueError(f"stitch(): every= {self.every} is not a distance between vias")

    def __str__(self) -> str:
        said = "" if self.every == EVERY else f", every={self.every}"
        return f"stitch({self.net}{said})"

    def mentions(self) -> tuple[Part, ...]:
        return ()

    def claims(self) -> dict[tuple[str, str], object]:
        return {(BOARD, f"distance between the vias that stitch {self.net}"): self.every}

    def data(self) -> dict[str, Any]:
        return {"stitch": self.net.name, "every": self.every.nm}

    def check(self, circuit: Circuit) -> None:
        if circuit.nets():  # as for a pour
            circuit.net(self.net)


def poured_on(layer: str) -> None:
    """Refuse a layer no pour can be on: a board has copper on its two faces."""
    if layer not in COPPER:
        raise ValueError(f"pour(): layer= {_shown(layer)} is not a layer of the board's copper: "
                         f"{' or '.join(_shown(name) for name in COPPER)}")  # fmt: skip


@dataclass(frozen=True)
class Route(Statement):
    """That the board is routed when it is built. Made with ``route``."""

    def __str__(self) -> str:
        return "route()"

    def mentions(self) -> tuple[Part, ...]:
        return ()

    def data(self) -> dict[str, Any]:
        return {"route": True}


def place(
    part: Part,
    *,
    against: Edge | None = None,
    inset: Length | str | None = None,
    between: tuple[Part, Part] | None = None,
    facing: Edge | None = None,
    near: Pin | Part | None = None,
    within: Length | str | None = None,
    side: Side | str | None = None,
    toward: Edge | None = None,
    centre: bool = False,
    outward: str | None = None,
    along: float | Fraction | Length | str | None = None,
    after: Part | None = None,
    before: Part | None = None,
    at_least: Length | str | None = None,
    at: tuple[Length | str, Length | str] | None = None,
    of: Pin | None = None,
    on: Fixed | None = None,
    overhang: Length | str | bool = False,
) -> Place:
    """Say where *part* goes: *at* a point of the board, two lengths across and down
    from its top left corner, where the footprint's origin goes, or the pin *of* the
    part that is named; *on* something fixed on the board, as ``board.fixed`` gives it,
    *at* a point of that thing in its own footprint's coordinates, and free to overlap
    it; *against* an edge of the board, *inset* from it, or with its outline an
    *overhang* past it, ``True`` for as far as its copper may go, with the
    side of it named *outward* to that edge (``annotate(sides=)`` names a part's sides),
    and *along* the edge by a share of it, ``1 / 3``, or a distance, ``12 * mm``, from
    its top end or its left end to the part's middle, or *after* or *before* another
    part along it, as near that part as there is room;
    *between* two parts; *facing* an edge; *near* a pin or a part, *within* a distance of it and
    *at_least* a distance from it, and
    on the side of it that is *toward* an edge; at the *centre* of the board; on which
    *side* of the board, ``Side.BACK`` or ``"back"``. One statement can say several.
    Nothing moves until the board is built."""
    inset = None if inset is None else length(inset)
    within = None if within is None else length(within)
    if isinstance(side, str) and side in ("front", "back"):
        side = Side(side)
    if isinstance(at, tuple | list) and len(at) == 2:
        at = tuple(length(v) if isinstance(v, str) else v for v in at)  # type: ignore[assignment]
    return Place(part, against, inset, between, facing, near, within, side,  # type: ignore[arg-type]
                 toward, centre, outward,
                 length(along) if isinstance(along, str)
                 else float(along) if isinstance(along, Fraction) else along,
                 after, before, None if at_least is None else length(at_least),
                 at=at, of=of, on=on,  # type: ignore[arg-type]
                 overhang=length(overhang) if isinstance(overhang, str) else overhang,
                 source=_written_at())  # fmt: skip


def align(*parts: Part, grid: Length | str) -> Align:
    """Say that *parts* sit a whole number of *grid* steps from each other, across and
    along: what puts two headers into one breadboard."""
    return Align(parts, length(grid), source=_written_at())


def row(parts: Iterable[Part], *, along: Edge | None = None,
        pitch: Length | str | None = None, inset: Length | str | None = None,
        beside: Part | None = None, toward: Edge | None = None) -> Row:  # fmt: skip
    """Say that *parts* go in a row, in the order named, one of two ways.

    *along* an edge of the board: from the left along the top or bottom, from the top
    down a side. Each lies against the edge as ``place(part, against=)`` has it, *inset*
    from it likewise. With *pitch* ``"even"``, which is what no pitch means, the gaps
    are equal: between the parts, and from each end of the edge to the part nearest it.
    With a length, the parts' middles are that far apart and the row is about the
    middle of the edge.

    *beside* a part, on the side of it *toward* an edge: one above another down its left
    or right side, the first uppermost, or from the left along its top or bottom. Each
    stands across the row, its length away from the part, like the rungs of a ladder,
    and all are turned the same way. Their middles are *pitch* apart, or as close as
    keeps their outlines clear of each other and their pads as far apart as the board's
    rules say. The row is as near the part as it is clear, its middle level with the
    part's, and further out or along from there where something is in the way."""
    return Row(tuple(parts), along, pitch if pitch is None or pitch == "even" else length(pitch),
               None if inset is None else length(inset), beside, toward,
               source=_written_at())  # fmt: skip


def decouple(part: Part, caps: Iterable[Part], *, within: Length | str) -> Decouple:
    """Say that *caps* decouple *part*. Each is across one of the part's supplies and
    ground, which ``board.ground`` declares, and goes by one of the part's pins on that
    supply: its own pad on the supply *within* that distance of the pin, and one
    capacitor to a pin, in the order named and the order of the pin numbers. A part's
    capacitors are said in one statement. A capacitor with no pin left is a problem,
    not a second capacitor on a pin, and so is one that is not across ground and a net
    the part is on: either belongs by some other part."""
    if isinstance(caps, Part):
        raise TypeError(f"decouple({part}) takes its capacitors together, as in "
                        f"decouple({part}, [{caps}], within=...)")  # fmt: skip
    return Decouple(part, tuple(caps), length(within), source=_written_at())


def area(
    edge: Edge | None = None,
    *,
    share: float | Fraction | None = None,
    box: tuple[tuple[Length | str, Length | str], tuple[Length | str, Length | str]] | None = None,
) -> Region:
    """An area of the board: a *share* of it from an *edge*, ``area(Edge.LEFT, share=1 /
    3)`` the left third, or a *box* by two opposite corners, each across and down from
    the board's top left corner. It says nothing by itself: ``inside`` puts parts in it."""
    if box is None:
        return Region(edge, share)  # type: ignore[arg-type]
    if not (isinstance(box, tuple | list) and len(box) == 2
            and all(isinstance(xy, tuple | list) and len(xy) == 2 for xy in box)):  # fmt: skip
        raise TypeError("area(): box= is two opposite corners, as in box=((0 * mm, 0 * mm), "
                        f"(30 * mm, 40 * mm)), not {box!r}")  # fmt: skip
    (ax, ay), (bx, by) = ((length(x), length(y)) for x, y in box)
    return Region(edge, share, (min(ax, bx), min(ay, by), max(ax, bx), max(ay, by)))  # type: ignore[arg-type]


def inside(area: Region, parts: Iterable[Part]) -> Inside:
    """Say that *parts* go inside *area*: the whole outline of each. An area keeps parts
    in and does nothing else: it does not spread them over itself."""
    if isinstance(parts, Part):
        raise TypeError(f"inside({area}) takes its parts together, as in "
                        f"inside({area}, [{parts}])")  # fmt: skip
    return Inside(area, tuple(parts), source=_written_at())


def keepout(area: Area | Fixed, *, copper: bool = False, both_sides: bool = False) -> Keepout:
    """Say what stays out of *area*, a named area of a part such as
    ``u1.area("antenna")``, wherever the part is placed. *copper*: no other part, and no
    track, via or pour, on the part's face of the board, or on both with *both_sides*.
    Keepouts add up: an area is clear of everything any of them says.

    Or of something fixed on the board, as ``board.fixed`` gives it: the box round its
    outline. *copper*: no track and no pour on the thing's face of the board, or on
    either with *both_sides*, and no via. A pad is not kept out: a part placed ``on=``
    the thing has its pads there, and a pin in a hole is reached from the face that is
    not kept. A pad on a net with its middle inside the box that no track can reach is
    a problem: one on the surface of a face that is kept, and any when both are.
    Parts are kept off the thing as they are with nothing said."""
    return Keepout(area, bool(copper), bool(both_sides), source=_written_at())


def apart(parts: Part | Iterable[Part], thing: Fixed, distance: Length | str) -> Apart:
    """Say that each of *parts*, one part or several, is at least *distance* from
    *thing*, something fixed on the board as ``board.fixed`` gives it: between the
    part's outline and the thing's, each the box round it, whichever face either is on.
    A part that looks for its place looks only where that holds, and a place that is
    given and breaks it is a problem. Where the board's rules keep parts apart as well,
    or a second ``apart`` speaks of the same part and thing, the largest distance is
    the one held."""
    return Apart((parts,) if isinstance(parts, Part) else tuple(parts), thing,
                 length(distance), source=_written_at())  # fmt: skip


def label(what: Part | Pin, text: str | Mapping[int | str, str] | None = None) -> Label:
    """Say what is printed on the board by a pin, ``label(header.pin(1), "5V")``, or by a
    part, ``label(led, "PWR")``. A part's pins are labelled together by their numbers,
    or their names where the board file named them: ``label(header, {1: "5V", 2: "GND"})``.
    With no text, a pin, or each pin of a part that is on a net, has its net's name:
    ``label(header)``. Of a net on a sheet, ``/power/5V``, that is the last of it, ``5V``.

    The label is on the part's face of the board by what it labels, wherever that is
    placed: off pads, holes, other text, other parts and the board's edge. The labels
    of a line of pins are in a line on one side of it, each by its own pin. It is 1 mm
    high, or as little as 0.8 mm where that is what fits. Labels get their places before
    the parts' references do, and one with no clear place is not printed and is in the
    build's result (``Built.unprinted``)."""
    source = _written_at()
    if not isinstance(what, Part | Pin):
        raise TypeError("label() takes a pin or a part, such as header.pin(1), not "
                        f"{what!r}")  # fmt: skip
    if text is None:
        pins = [p for p in _pins(what) if p.net is not None
                and not p.net.name.startswith("unconnected-(")]  # fmt: skip
        if not pins:
            raise ValueError(f"label({what}) has no net to name it by: say what it is to read")
        return Label(_part_of(what), pins=tuple((p, _net_name(p)) for p in pins), source=source)
    if isinstance(text, Mapping):
        if isinstance(what, Pin):
            raise TypeError(f"label({what}) is of one pin: give it one text")
        if not text:
            raise ValueError(f"label({what}) names no pins")
        said: dict[Pin, str] = {}
        for number, words in text.items():
            if said.setdefault(pin := what.pin(number), words) != words:
                raise ValueError(f"label({what}): pin {pin.number} is given two texts, "
                                 f"{said[pin]!r} and {words!r}")  # fmt: skip
        return Label(what, pins=tuple(said.items()), source=source)
    if isinstance(what, Pin):
        return Label(what.part, pins=((what, text),), source=source)
    return Label(what, text, source=source)


def _net_name(pin: Pin) -> str:
    """The name of a pin's net as a person would print it by the pin."""
    name = str(pin.net)
    # What KiCad and Eagle call a net that nobody named.
    if re.match(r"Net-\(|N-\d+$|N\$\d+$", name):
        raise ValueError(f"label(): {pin} is on {name}, which is no name to print: say what "
                         f"{pin} is to read, or name the net with name_nets first")  # fmt: skip
    return name.rpartition("/")[2] or name


def path(*stops: Part | Pin | Net | str | Iterable[Part | Pin], current: Current) -> Path:
    """Say the way a *current* goes through the board, stop by stop, as ``1 * A`` or
    ``500 * mA``. A stop is a part; a net, itself or its name; or a list of parts side
    by side, which share the current between them. A list of one part is the part, and
    a list is the same list in any order. A part is at one stop of a path: a current
    that comes back through a part is a second path.

    Each two parts in a row are a stretch of the path: the copper of one net between
    them, the one net both have a pin on. Where they share several, the one meant is
    named between them, and parts that share none are a problem. A net named first or
    last says where the path comes into its first part or leaves its last. An end of a
    stretch is every pad the part has on the net, and every pad the parts of a list
    have, taken as one point.

    A stop may be a pin, ``u1.pin("IN")``, or pins among a list, and is then that pin
    and no other: a converter's enable pin is often on its supply as well, and nearer.
    Two pins of a part in a row are the way through it, in by the one and out by the
    other: ``path(jack, u1.pin("IN"), u1.pin("LX"), coil, current=1 * A)``.

    A net's name is looked up where it is said, in the circuit the path's parts are of,
    by the circuit's name for it or the one ``name_nets`` gave it: said by the net or
    by either name, it is one statement.

    It places nothing. Every net that is the net of a stretch has its tracks, all of
    them, as wide as the current needs to warm them by no more than the board's
    ``rules(rise=)`` allow (``pkidl.paths.needed``), where that is wider than
    ``rules(track=)``, and never narrower than it. A net on stretches of several paths
    takes the largest of their currents and not their sum: two paths over one net are
    often two ways through a switch, and nothing yet says which copper two currents
    share. A net that parts side by side share is given the path's whole current, not
    a share of it.

    A build that routes the board measures each stretch on it (``pkidl.paths``), and
    the result has what it found (``Routed.paths``)."""
    return Path(stops, current, source=_written_at())  # type: ignore[arg-type]


def rules(*, track: Length | str, clearance: Length | str, edge: Length | str = 0.5 * mm,
          assembly: str | None = None, pads_apart: Length | str | None = None,
          bodies_apart: Length | str | None = None,
          copper: Length | str = OUNCE, rise: Rise = RISE,
          plating: Length | str = PLATING) -> Rules:  # fmt: skip
    """Say the widths the board's copper is held to: how wide a *track* is, the
    *clearance* between copper of two nets, and how far copper stays from the board's
    *edge*. They are the rules the router is given and the ones written into the
    project for KiCad's DRC. Each is said once: a second ``rules`` that gives one
    differently is a conflict.

    *assembly* is how the board is put together, ``"hand"`` or ``"machine"``, and says
    how much room its parts are given: *pads_apart* between the copper of pads of
    different parts, whatever their nets, and *bodies_apart* between the outlines of
    different parts and of what is fixed on the board. By hand that is 1.27 mm and
    0.5 mm, and by machine nothing, which is what a board that says none of it has.
    Either distance may be said, with the word or without, and is then the one. They
    are held where the parts are placed, and nothing is written to the project for them.

    *copper* is how thick the copper of the outer layers is: 0.035 mm, 1 oz, where
    nothing says. A track's resistance is reckoned with it (``path``), and nothing is
    written to the project for it.

    *rise* is how much warmer than the board around it a track may be with the current
    it carries: ``10 * degC`` where nothing says. The tracks of a net a ``path`` goes
    through are as wide as keeps them within it, and nothing is written to the project
    for the rise itself.

    *plating* is how thick the copper of a via's barrel is: 0.02 mm where nothing says,
    the least average IPC-6012 asks of a Class 2 board as fabricators give it. A via's
    resistance is reckoned with it (``path``), and nothing is written to the project
    for it."""
    return Rules(length(track), length(clearance), length(edge), assembly,
                 None if pads_apart is None else length(pads_apart),
                 None if bodies_apart is None else length(bodies_apart),
                 length(copper), rise, length(plating), source=_written_at())  # fmt: skip


def route() -> Route:
    """Say that the board is routed when it is built: every net, to the board's
    ``rules``, around its parts and out of every area kept clear of copper."""
    return Route(source=_written_at())


@dataclass(frozen=True)
class Conflict:
    """One aspect of one part, or of the board, given differently by two statements."""

    part: str
    aspect: str
    first: Statement
    second: Statement

    def __str__(self) -> str:
        a, b = (_spoken(s.claims()[self.part, self.aspect]) + (f" ({s.source})" if s.source else "")
                for s in (self.first, self.second))  # fmt: skip
        return f"{self.part}: {self.aspect} is {a} and {b}"


def canonical(statements: Iterable[Statement]) -> list[Statement]:
    """*statements* in an order that depends on what they say and where they were written,
    never on when they were added."""
    return sorted(statements, key=_order)


def conflicts(statements: Iterable[Statement]) -> tuple[Conflict, ...]:
    """Each aspect of a part that two of *statements* give differently, by part and then by
    aspect. The statement written first in the file is the one the others are held to."""
    said: dict[tuple[str, str], list[tuple[object, Statement]]] = {}
    for statement in canonical(statements):
        for claim, value in statement.claims().items():
            said.setdefault(claim, []).append((value, statement))
    found = []
    for (ref, aspect), values in sorted(said.items(), key=lambda kv: (natural(kv[0][0]), kv[0][1])):
        seen = [values[0][0]]
        for value, statement in values[1:]:
            if value not in seen:
                seen.append(value)
                found.append(Conflict(ref, aspect, values[0][1], statement))
    return tuple(found)


def _order(statement: Statement) -> tuple:
    at = statement.source
    return (at.file if at else "", at.line if at else 0,
            json.dumps(statement.data(), sort_keys=True))  # fmt: skip


def _by_ref(part: Part) -> tuple:
    return natural(part.ref)


def _part_of(thing: Part | Pin) -> Part:
    return thing.part if isinstance(thing, Pin) else thing


def _by_pin(stop: Part | Pin) -> tuple:
    return (_by_ref(_part_of(stop)), natural(stop.number) if isinstance(stop, Pin) else ())


def _pins(stop: Part | Pin) -> tuple[Pin, ...]:
    return (stop,) if isinstance(stop, Pin) else stop.pins()


def _through(one: tuple[Part | Pin, ...], two: tuple[Part | Pin, ...]) -> bool:
    """Whether two stops of a path are the way through what they are of: in by some pins
    of it and out by others of the same."""
    return (bool(one) and all(isinstance(p, Pin) for p in (*one, *two))
            and {_part_of(p) for p in one} == {_part_of(p) for p in two}
            and not set(one) & set(two))  # fmt: skip


def _side(stop: Part | Pin | Net | tuple[Part | Pin, ...]) -> tuple[Part | Pin, ...]:
    """The parts and pins of a stop of a path: none where it is a net."""
    return stop if isinstance(stop, tuple) else () if isinstance(stop, Net) else (stop,)


def _stop(stop: Part | Pin | Net | tuple[Part | Pin, ...]) -> str:
    """A stop of a path as a sentence has it: what is side by side as a list."""
    if isinstance(stop, tuple):
        return str(stop[0]) if len(stop) == 1 else f"[{', '.join(map(str, stop))}]"
    return str(stop)


def _thing(fixed: Fixed) -> dict[str, Any]:
    """All that makes something fixed the thing it is: two may go by one label."""
    return {"footprint": fixed.footprint, "x": fixed.x.nm, "y": fixed.y.nm, "rot": fixed.rot,
            "back": fixed.back}  # fmt: skip


def _shown(value: Any) -> str:
    """A value as the board file wrote it."""
    if isinstance(value, tuple):
        return f"({', '.join(map(str, value))})"
    if isinstance(value, str):
        return f'"{value}"'
    return str(value)


def _spoken(value: object) -> str:
    """A value as a sentence has it."""
    if value is None:
        return "left unsaid"
    if isinstance(value, Side):
        return f"the {value.value}"
    return f"the {value.value} edge" if isinstance(value, Edge) else str(value)


def _data(value: Any) -> Any:
    if isinstance(value, Length):
        return value.nm
    if isinstance(value, Rise):
        return value.mk
    if isinstance(value, bool | int | float):
        return value
    if isinstance(value, Edge | Side):
        return value.value
    if isinstance(value, tuple):
        return [str(v) for v in value]
    return str(value)
