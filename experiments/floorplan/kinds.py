"""Kinds of need that pkidl's own statements have no word for, and this solver reads.

Each is true or false of a finished board, whoever drew it: a part opens over an edge, some parts
mate with one thing, a pin is close to a pin, parts are clear of each other, room is kept before a
part, screws have room, a pad's heat gets to the other face. A board file adds one with
``board.add(...)``, and a list of needs is made of them (``needs.py``).

``at_edge``, ``mates``, ``close`` and ``legible`` are wishes, and musts where they are marked with
``must()``. ``clear``, ``room``, ``screws`` and ``cool`` are never given up. ``anywhere`` asks for
nothing.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Iterable
from dataclasses import dataclass, fields
from typing import Any

from pkidl.circuit import Circuit, Part, Pin
from pkidl.intent import Edge, Fixed, Source, Statement
from pkidl.units import Length, length

HOLE = re.compile(r"hole|mount|screw|stand-?off", re.I)  # what a screw goes through, by its name
VIA, DRILL = 0.6, 0.3  # millimetres: a via that takes heat through the board
FRONT = Length(10_000_000)  # what is kept free before the side a part opens by
Many = Part | Iterable[Part]


@dataclass(frozen=True)
class Kind(Statement):
    """A statement that only this solver reads."""

    def mentions(self) -> tuple[Part, ...]:
        found: dict[Part, None] = {}
        for f in fields(self):
            value = getattr(self, f.name)
            for one in value if isinstance(value, tuple) else (value,):
                if isinstance(one, Part | Pin):
                    found.setdefault(one.part if isinstance(one, Pin) else one)
        return tuple(found)

    def _said(self) -> list[tuple[str, Any]]:
        return [(f.name, v) for f in fields(self) if f.name != "source"
                and (v := getattr(self, f.name)) not in (None, False)]  # fmt: skip

    def data(self) -> dict[str, Any]:
        return {type(self).__name__: [[name, _shown(value)] for name, value in self._said()]}

    def check(self, circuit: Circuit) -> None:
        super().check(circuit)
        for f in fields(self):
            if isinstance(pin := getattr(self, f.name), Pin):
                circuit.part(pin.part.ref).pin(pin.number)


def _shown(value: Any) -> str:
    if isinstance(value, tuple):
        return f"[{', '.join(map(_shown, value))}]"
    return str(value)


@dataclass(frozen=True)
class AtEdge(Kind):
    part: Part
    opens: Edge | None = None
    to: Edge | None = None
    within: Length | None = None
    past: tuple[Length, Length] | None = None

    def __str__(self) -> str:
        said = [f", {name}={_shown(v)}" for name, v in self._said()[1:]]
        return f"at_edge({self.part}{''.join(said)})"


@dataclass(frozen=True)
class Mates(Kind):
    parts: tuple[Part, ...]
    next: Edge | None = None
    apart: tuple[Length, Length] | None = None
    grid: Length | None = None
    in_line: bool = False
    level: bool = False

    def __str__(self) -> str:
        said = [f", {name}={_shown(v)}" for name, v in self._said()[1:]]
        return f"mates({_shown(self.parts)}{''.join(said)})"


@dataclass(frozen=True)
class Close(Kind):
    one: Pin | Part
    other: Pin | Part
    within: Length

    def __str__(self) -> str:
        return f"close({self.one}, {self.other}, {self.within})"


@dataclass(frozen=True)
class Clear(Kind):
    parts: tuple[Part, ...]
    others: tuple[Part, ...]
    by: Length

    def __str__(self) -> str:
        return f"clear({_shown(self.parts)}, {_shown(self.others)}, {self.by})"


@dataclass(frozen=True)
class Room(Kind):
    part: Part
    side: Edge
    deep: Length
    both_sides: bool = False

    def __str__(self) -> str:
        both = ", both_sides=True" if self.both_sides else ""
        return f"room({self.part}, {self.side}, {self.deep}{both})"


@dataclass(frozen=True)
class Screws(Kind):
    clear: Length

    def __str__(self) -> str:
        return f"screws({self.clear})"


@dataclass(frozen=True)
class Cool(Kind):
    pin: Pin
    vias: int

    def __str__(self) -> str:
        return f"cool({self.pin}, vias={self.vias})"


@dataclass(frozen=True)
class Anywhere(Kind):
    parts: tuple[Part, ...]

    def __str__(self) -> str:
        return f"anywhere({_shown(self.parts)})"


@dataclass(frozen=True)
class Legible(Kind):
    parts: tuple[Part, ...]

    def __str__(self) -> str:
        return f"legible({_shown(self.parts)})"


def _here() -> Source:
    """The line that called the function that called this."""
    frame = sys._getframe(2)
    return Source(frame.f_code.co_filename, frame.f_lineno)


def _parts(some: Many, what: str) -> tuple[Part, ...]:
    found = (some,) if isinstance(some, Part) else tuple(some)
    if not found or not all(isinstance(p, Part) for p in found):
        raise TypeError(f"{what} takes parts, such as board.parts('J1', 'J2'), not {some!r}")
    return tuple(dict.fromkeys(found))


def _most(value: Length | str, what: str) -> Length:
    if (v := length(value)) <= Length(0):
        raise ValueError(f"{what} {v} is no distance")
    return v


def _span(value: Any, least: Length, what: str) -> tuple[Length, Length] | None:
    """*value* as the least and the most: a pair, or one length, which is the most."""
    if value is None:
        return None
    a, b = value if isinstance(value, tuple | list) else (least, value)
    a, b = length(a), length(b)
    if not Length(0) <= a <= b:
        raise ValueError(f"{what} {a} to {b}: the least goes first, and neither is below nothing")
    return a, b


def at_edge(part: Part, *, opens: Edge | None = None, to: Edge | None = None,
            within: Length | str | None = None, past: Any = None) -> AtEdge:  # fmt: skip
    """*part* is at an edge of the board, *to* the one the outside fixes or whichever there is room
    at. With *opens*, a side of its footprint as that is drawn, that side faces out over the edge,
    no more than *within* in from it or *past* it, and nothing is before it. Without it, its row of
    pins lies along the edge, the middles of the nearest no more than *within* in."""
    if not isinstance(part, Part):
        raise TypeError(f"at_edge() takes a part, not {part!r}")
    for name, edge in (("opens", opens), ("to", to)):
        if not isinstance(edge, Edge | None):
            raise TypeError(f"at_edge({part}): {name}= takes an edge, not {edge!r}")
    if past is not None and opens is None:
        raise ValueError(f"at_edge({part}): past= is of the side it opens by: give opens=")
    span = _span(past, Length(0), f"at_edge({part}): past=")
    far = None if within is None else length(within)
    if far is not None and (far < Length(0) or (span is not None and span[0] > Length(0))):
        raise ValueError(f"at_edge({part}): within= is how far in from the edge it may be, and "
                         "not with a past= that keeps it over the edge")  # fmt: skip
    return AtEdge(part, opens, to, far, span, source=_here())


def mates(parts: Iterable[Part], *, next: Edge | None = None, apart: Any = None,
          grid: Length | str | None = None, in_line: bool = False,
          level: bool = False) -> Mates:  # fmt: skip
    """*parts* mate with one thing, so their rows of pins are parallel, or *in_line*. *apart* is
    from one row to the next, or in line from first pin to first pin: a length, or the least and
    the most. With *grid* they are whole steps of it apart along their rows, and from row to row
    too where *apart* is no one length. *level* has their first pins
    level. *next* is the side of each, as its footprint is drawn, that the next one is on: then all
    are turned one way."""
    found = _parts(parts, "mates()")
    if len(found) < 2:
        raise ValueError("mates() takes two parts or more")
    if not isinstance(next, Edge | None):
        raise TypeError(f"mates(): next= takes an edge, not {next!r}")
    if apart is not None and not isinstance(apart, tuple | list):
        apart = (apart, apart)
    step = None if grid is None else _most(grid, "mates(): grid=")
    return Mates(found, next, _span(apart, Length(0), "mates(): apart="), step,
                 bool(in_line), bool(level), source=_here())  # fmt: skip


def close(one: Pin | Part, other: Pin | Part, within: Length | str) -> Close:
    """The gap between the pads of two pins, or the nearest of a part, is no more than *within*."""
    if not (isinstance(one, Pin | Part) and isinstance(other, Pin | Part)):
        raise TypeError(f"close() takes two pins or parts, not {one!r} and {other!r}")
    if _of(one) == _of(other):
        raise ValueError(f"close(): {one} and {other} are of one part")
    return Close(one, other, _most(within, "close(): within="), source=_here())


def clear(parts: Many, others: Many, by: Length | str) -> Clear:
    """Each of *parts* is *by* or more from each of *others*, from outline to outline."""
    some, rest = _parts(parts, "clear()"), _parts(others, "clear()")
    if not any(a != b for a in some for b in rest):
        raise ValueError(f"clear(): {some[0]} is the part itself")
    return Clear(some, rest, _most(by, "clear(): by"), source=_here())


def room(part: Part, side: Edge, deep: Length | str, *, both_sides: bool = False) -> Room:
    """No other part is before a *side* of the part, as its footprint is drawn, for *deep*."""
    if not isinstance(part, Part) or not isinstance(side, Edge):
        raise TypeError(f"room() takes a part and an edge, not {part!r} and {side!r}")
    return Room(part, side, _most(deep, "room(): deep"), bool(both_sides), source=_here())


def screws(clear: Length | str) -> Screws:
    """No part and no copper but ground's is within *clear* of the middle of a mounting hole."""
    return Screws(_most(clear, "screws()"), source=_here())


def cool(pin: Pin, vias: int) -> Cool:
    """So many *vias* are in the pad of *pin*, through to the other face."""
    if not isinstance(pin, Pin) or pin.net is None:
        raise TypeError(f"cool() takes a pin that is on a net, not {pin!r}")
    if isinstance(vias, bool) or not isinstance(vias, int) or vias < 1:
        raise ValueError(f"cool({pin}): vias= {vias!r} is how many")
    return Cool(pin, vias, source=_here())


def anywhere(*parts: Part) -> Anywhere:
    """*parts* go where the wires are shortest."""
    return Anywhere(_parts(parts, "anywhere()"), source=_here())


def legible(*parts: Part) -> Legible:
    """There is room by *parts* for all that their labels say, on their own face."""
    return Legible(_parts(parts, "legible()"), source=_here())


def _of(end: Pin | Part) -> Part:
    return end.part if isinstance(end, Pin) else end


def holed(things: Iterable[Fixed]) -> list[Fixed]:
    """What of *things* fixed on a board a screw goes through."""
    return [f for f in things if HOLE.search(f.footprint)]
