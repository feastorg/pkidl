"""How firm a statement is: ``must`` in a board file marks what may never be given up.

``must(board.place(jack, against=Edge.LEFT, inset=2 * mm), "against")`` says that the jack is on
the left edge whatever happens, and leaves the inset a wish. With no name after the statement, all
of it must hold. ``to=`` a part says that a point given by ``at=`` is held to where that part is,
and not to the board: ``must(board.place(load, at=...), "at", to=supply)``.

What is not marked is a wish, but for what ``by_itself`` lists.
"""

from __future__ import annotations

from typing import Any

from kinds import AtEdge, Close, Kind, Legible, Mates

from pkidl.circuit import Circuit, Part, Pin
from pkidl.intent import Place, Row, Statement

_MARK, _TO = "_must", "_must_to"
_SAID = {
    Place: ("against", "inset", "overhang", "along", "after", "before", "between", "facing",
            "near", "toward", "at_least", "centre", "at"),
    Row: ("along", "inset", "order", "pitch", "turn", "beside"),
}  # fmt: skip


def must[S: Statement](said: S, *what: str, to: Part | None = None) -> S:
    """Mark *said*, or only *what* of it, as never to be given up, and give it back."""
    if isinstance(said, AtEdge | Mates | Close | Legible) and not what and to is None:
        object.__setattr__(said, _MARK, frozenset(("all",)))
        return said
    names = _SAID.get(type(said))
    if names is None and isinstance(said, Kind):
        raise TypeError(f"must(): {said} is must already, or is so as a whole")
    if names is None:
        raise TypeError(f"must() takes a place() or a row(), not {said}: the rest is must already")
    if wrong := [w for w in what if w not in names]:
        raise ValueError(f"must(): {said} has no {', '.join(wrong)}: it may have {names}")
    if to is not None and (not isinstance(said, Place) or said.at is None):
        raise ValueError(f"must(): to= says what a point is held to, and {said} has no at=")
    object.__setattr__(said, _MARK, marked(said) | frozenset(what or names))
    if to is not None:
        object.__setattr__(said, _TO, to)
    return said


def marked(said: Statement) -> frozenset[str]:
    return getattr(said, _MARK, frozenset())


def held_to(said: Statement) -> Part | None:
    return getattr(said, _TO, None)


def serves(circuit: Circuit, said: Place) -> bool:
    """Whether the part *said* is about is there for the pin it is near: it has two ends, and one
    of them is on the pin's net."""
    if not isinstance(said.near, Pin):
        return False
    nets = {p.net.name for p in circuit.part(said.part.ref).pins() if p.net is not None}
    net = circuit.part(said.near.part.ref).pin(said.near.number).net
    return net is not None and net.name in nets and len(nets) <= 2


def by_itself(circuit: Circuit, said: Statement) -> frozenset[str]:
    """What of a statement is must with nothing marked: how far a part is from the pin it serves,
    the edge of a part whose side to it is named or that hangs over it, and that side; the way up
    of a part that is read or worked one way up; a part's point on a thing fixed on the board."""
    if not isinstance(said, Place):
        return frozenset()
    out = set()
    if serves(circuit, said):
        out.add("near")
    if said.outward is not None or said.overhang is not False:
        out |= {"against", "facing"}
    if said.facing is not None and circuit.part(said.part.ref).way_up_matters:
        out.add("facing")
    if said.on is not None:
        out |= {"at", "facing"}
    return frozenset(out)


def firm(circuit: Circuit, said: Any) -> frozenset[str]:
    return marked(said) | by_itself(circuit, said)
