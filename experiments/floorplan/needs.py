"""A board of a list of its needs: each is true or false of a finished board, whoever drew it.

``board(file)`` reads the list, ``needs.toml``, and the circuit, outline and footprints beside it,
and says all of it to the floorplan solver: the needs as musts, and then the general rules below as
wishes. The rules are the same for every board. They look at references, values, footprints, the
circuit and the currents, and hold nothing about any one board.

- A connector is at an edge, and the side its body reaches out on faces over it.
- A capacitor to ground is by a pin it serves: small ones first, one to a pin of a chip on its
  net, those with the most pins before others, and large ones the other way about. Then by whatever
  else is on that net. One on a crystal's net is by the crystal.
- A crystal is by the pins it is for.
- Any other part with two nets is by the largest part on the one of them that joins the least.
- What is left goes where its wires are shortest.
- Ground is poured on both faces and stitched. A net whose current asks for more than ``WIDE`` is
  poured round what the current goes through.
"""

from __future__ import annotations

import re
import tomllib
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from kinds import (
    AtEdge,
    Close,
    Mates,
    anywhere,
    at_edge,
    clear,
    close,
    cool,
    legible,
    mates,
    room,
    screws,
)
from strength import must

from pkidl import A, Board, Edge, degC, mm
from pkidl.circuit import Net, Part, Pin
from pkidl.intent import (
    Label,
    Pour,
    Rules,
    Source,
    Statement,
    Stitch,
    label,
    path,
    place,
    route,
    rules,
)
from pkidl.intent import Path as Way
from pkidl.intent import keepout as kept_out
from pkidl.paths import needed
from pkidl.placement import _shape

CONNECTOR = re.compile(r"(J|P|CON|CN|BJ|USB|X)\d+$")
PLUG = re.compile(r"header|conn|usb|jack|jst|terminal|socket|db-?\d+|sma_|molex|barrel", re.I)
JUMPER = re.compile(r"jumper|^jp\d", re.I)
CRYSTAL = re.compile(r"crystal|xtal|resonator", re.I)
GROUND = re.compile(r"GND|VSS|GROUND", re.I)
SUPPLY = re.compile(r"^/?([+-]|V(CC|DD|EE|IN|OUT|BUS|BAT|PP|SYS)|\d+V)|PWR|SUPPLY", re.I)
WIDE = 1.2  # millimetres of copper that a current asks for, over which it has a pour
AT_A_PIN, BY_A_PART, BULK = 4 * mm, 8 * mm, 0.9e-6  # how near is near, and what farads are many
SIDE = 2.5  # millimetres further than on the other side that a body reaches out where it opens
FARADS = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "μ": 1e-6, "m": 1e-3}
EDGES = {str(e.value): e for e in Edge}


class Wrong(ValueError):
    """The list cannot be read, or says what cannot be said: why, with the line."""


class Rule(Source):
    """In place of the line that made a statement, that no line did."""

    def __str__(self) -> str:
        return "a general rule"


# The list


@dataclass
class Entry:
    """One table of the list, with what reads it. What is not asked for is refused."""

    board: Board
    kind: str
    said: dict[str, Any]
    file: str
    line: int

    def wrong(self, why: str) -> Wrong:
        return Wrong(f"{self.file}:{self.line}: [{self.kind}] {why}")

    def take(self, key: str, kind: type | tuple[type, ...], default: Any = ...) -> Any:
        if key not in self.said:
            if default is ...:
                raise self.wrong(f"does not say {key}")
            return default
        value = self.said.pop(key)
        if not isinstance(value, kind) or (isinstance(value, bool) and kind is not bool):
            raise self.wrong(f"{key} = {value!r} is not what it takes")
        return value

    def mm(self, key: str, default: Any = ...) -> Any:
        """A length, or None where there is none and *default* says so."""
        value = self.take(key, (int, float), default)
        return None if value is None else self._length(key, value)

    def _length(self, key: str, value: Any) -> Any:
        if isinstance(value, bool) or not isinstance(value, int | float) or value < 0:
            raise self.wrong(f"{key} = {value!r} is no number of millimetres")
        return value * mm

    def span(self, key: str) -> Any:
        """A length, or the least and the most."""
        value = self.take(key, (int, float, list), None)
        if isinstance(value, list):
            if len(value) != 2:
                raise self.wrong(f"{key} = {value!r}: one number, or the least and the most")
            return tuple(self._length(key, v) for v in value)
        return None if value is None else self._length(key, value)

    def edge(self, key: str, default: Any = ...) -> Any:
        value = self.take(key, str, default)
        if value is not None and value not in EDGES:
            raise self.wrong(f"{key} = {value!r} is not one of {', '.join(EDGES)}")
        return None if value is None else EDGES[value]

    def one(self, name: Any) -> Part | Pin:
        """A part, ``J1``, or a pin of it, ``J1.2``."""
        ref, dot, pin = str(name).partition(".")
        try:
            return self.board[ref].pin(pin) if dot else self.board[ref]
        except LookupError as e:
            raise self.wrong(str(e.args[0])) from None

    def parts(self, key: str = "parts", default: Any = ...) -> Any:
        value = self.take(key, (str, list), default)
        if value is None:
            return None
        found = [self.one(name) for name in ([value] if isinstance(value, str) else value)]
        if not found or not all(isinstance(p, Part) for p in found):
            raise self.wrong(f"{key} = {value!r}: it takes parts")
        return found

    def pin(self, key: str) -> Pin:
        found = self.one(self.take(key, str))
        if not isinstance(found, Pin):
            raise self.wrong(f"{key} = {str(found)!r} is a part: name a pin of it, {found}.1 say")
        return found

    def stop(self, name: Any) -> Any:
        """A stop of a current: a net, a part, a pin, or some of them side by side."""
        if isinstance(name, list):
            return [self.one(n) for n in name]
        if name in {net.name for net in self.board.nets()}:
            return str(name)
        return self.one(name)


def _edge(e: Entry) -> Iterable[Statement]:
    how = {"opens": e.edge("opens", None), "to": e.edge("at", None),
           "within": e.mm("within", None), "past": e.span("past")}  # fmt: skip
    return [must(at_edge(part, **how)) for part in e.parts()]


def _near(e: Entry) -> Iterable[Statement]:
    pins = [e.one(name) for name in e.take("pins", list)]
    if len(pins) != 2:
        raise e.wrong("pins takes two pins, or parts, that are near each other")
    return [must(close(pins[0], pins[1], e.mm("within")))]


def _apart(e: Entry) -> Iterable[Statement]:
    parts = e.parts()
    return [clear(parts, e.parts("from", None) or parts, e.mm("by"))]


def _mates(e: Entry) -> Iterable[Statement]:
    parts, on = e.parts(), e.edge("next", None)
    return [must(mates(parts, next=on, apart=e.span("apart"), grid=e.mm("grid", None),
                       in_line=e.take("in_line", bool, False),
                       level=e.take("level", bool, False)))]  # fmt: skip


def _room(e: Entry) -> Iterable[Statement]:
    """Room by a side of a part, or a box of its footprint, for no part or no copper either."""
    (part,), both = e.parts("by"), _faces(e)
    if e.take("copper", bool, True) and "box" not in e.said:
        return [room(part, e.edge("side"), e.mm("deep"), both_sides=both)]
    if "box" in e.said:
        said = e.take("box", list)
        try:
            x0, y0, x1, y1 = (float(v) for v in said)
        except (TypeError, ValueError):
            raise e.wrong(f"box = {said!r}: left, top, right and bottom, in millimetres from the "
                          "origin of the footprint") from None  # fmt: skip
    else:
        from floor import before

        found = before(_shape(e.board.library[part.footprint]).box, e.edge("side"), e.mm("deep").nm)
        x0, y0, x1, y1 = (v / 1_000_000 for v in found)
    name = f"room_{e.line}"
    corners = ((x0 * mm, y0 * mm), (x1 * mm, y1 * mm))
    return [kept_out(a, copper=True, both_sides=both)
            for a in e.board.annotate(part, **{name: corners})]  # fmt: skip


def _faces(e: Entry) -> bool:
    if (said := e.take("faces", str, "its own")) not in ("both", "its own"):
        raise e.wrong(f'faces = {said!r} is "both", or is left out for the part\'s own')
    return said == "both"


def _face(e: Entry) -> Iterable[Statement]:
    if (side := e.take("side", str)) not in ("front", "back"):
        raise e.wrong(f'side = {side!r} is "front" or "back"')
    return [place(part, side=side) for part in e.parts()]


def _upright(e: Entry) -> Iterable[Statement]:
    top = e.edge("top", "top")
    return [must(place(part, facing=top), "facing") for part in e.parts()]


def _screws(e: Entry) -> Iterable[Statement]:
    return [screws(e.mm("clear"))]


def _cool(e: Entry) -> Iterable[Statement]:
    return [cool(e.pin("pin"), e.take("vias", int))]


def _current(e: Entry) -> Iterable[Statement]:
    stops = [e.stop(name) for name in e.take("way", list)]
    stops = [e.board.net(s) if isinstance(s, str) else s for s in stops]
    amps = e.take("amps", (int, float))
    return [path(*stops, current=amps * A)]


def _pour(e: Entry) -> Iterable[Statement]:
    try:
        net = e.board.net(e.take("net", str))
    except LookupError as why:
        raise e.wrong(str(why.args[0])) from None
    if (some := e.take("round", list, None)) is None:
        return [*_whole(net), Stitch(net, EVERY)]
    return [Pour(net, "F.Cu", around=tuple(e.one(name) for name in some))]


def _rules(e: Entry) -> Iterable[Statement]:
    how: dict[str, Any] = {"track": e.mm("track"), "clearance": e.mm("clearance")}
    if (edge := e.mm("edge", None)) is not None:
        how["edge"] = edge
    if (rise := e.take("rise", (int, float), None)) is not None:
        how["rise"] = rise * degC
    if e.take("by_hand", bool, False):
        how["assembly"] = "hand"
    return [rules(**how)]


# Each kind with what makes statements of it, and whether it has to say why.
KINDS: dict[str, tuple[Callable[[Entry], Iterable[Statement]], bool]] = {
    "edge": (_edge, True), "near": (_near, True), "apart": (_apart, True),
    "mates": (_mates, True), "room": (_room, True), "face": (_face, True),
    "upright": (_upright, True), "screws": (_screws, True), "cool": (_cool, True),
    "current": (_current, False), "pour": (_pour, False), "rules": (_rules, False),
}  # fmt: skip
ONCE = ("rules", "screws", "names")  # one table, and not a list of them


def _lines(text: str) -> dict[str, list[int]]:
    """The line each table of a kind begins on, in their order, and of ``names`` each name's."""
    found: dict[str, list[int]] = {}
    table = ""
    for n, line in enumerate(text.splitlines(), 1):
        if head := re.match(r"\s*\[{1,2}\s*(\w+)\s*\]", line):
            table = head[1]
            found.setdefault(table, []).append(n)
        elif table == "names" and (key := re.match(r"\s*[\"']?([^\"'=]+?)[\"']?\s*=", line)):
            found.setdefault(f"names {key[1]}", []).append(n)
    return found


def read(file: Path) -> tuple[Board, list[Statement]]:
    """The board that the list is of, with nothing said to it yet, and what the list says."""
    text = file.read_text()
    try:
        said = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise Wrong(f"{file.name}: {e}") from None
    if unknown := [name for name in said if name not in (*KINDS, "names")]:
        raise Wrong(f"{file.name}: there is no kind of need called {', '.join(unknown)}: there are "
                    f"{', '.join((*KINDS, 'names'))}")  # fmt: skip
    if "rules" not in said:
        raise Wrong(f"{file.name}: it has no [rules], with track and clearance")
    made, at = Board.from_inputs(file), _lines(text)
    found: list[Statement] = []
    for kind, (make, reasons) in KINDS.items():
        tables = said.get(kind, [])
        if isinstance(tables, dict) != (kind in ONCE) and tables:
            form = f"[{kind}]" if kind in ONCE else f"[[{kind}]]"
            raise Wrong(f"{file.name}: {kind} is written {form}")
        for n, table in enumerate([tables] if isinstance(tables, dict) else tables):
            e = Entry(made, kind, dict(table), file.name, at.get(kind, [0])[n:][0])
            why = e.take("why", str, "")
            if reasons and not why.strip():
                raise e.wrong("does not say why: what is outside the arrangement that needs it?")
            try:
                some = list(make(e))
            except Wrong:
                raise
            except (TypeError, ValueError, LookupError) as err:
                raise e.wrong(str(err.args[0] if err.args else err)) from None
            if e.said:
                raise e.wrong(f"has no {', '.join(e.said)}")
            found += [_sourced(s, Source(file.name, e.line)) for s in some]
    for name, says in said.get("names", {}).items():
        e = Entry(made, "names", {}, file.name, at.get(f"names {name}", [0])[0])
        if not isinstance(says, str):
            raise e.wrong(f'{name}: write "J1.2" = "5V", and what is printed in quotes')
        what = e.one(name)
        said_by = label(what.part, {what.number: says}) if isinstance(what, Pin) else (
            label(what, says))  # fmt: skip
        found.append(_sourced(said_by, Source(file.name, e.line)))
    parts = dict.fromkeys(s.part for s in found if isinstance(s, Label))
    found += [_sourced(legible(p), next(s.source for s in found if isinstance(s, Label)
                                        and s.part == p)) for p in parts]  # fmt: skip
    return made, found


def _sourced(s: Statement, source: Source | None) -> Statement:
    """*s* as *source* says it, still a must where it is one."""
    new = replace(s, source=source)
    for mark in ("_must", "_must_to"):
        if hasattr(s, mark):
            object.__setattr__(new, mark, getattr(s, mark))
    return new


def board(file: Path) -> Board:
    """The board that the list in *file* is of, with all of it and the general rules said to it."""
    made, said = read(file)
    said += [_sourced(s, Rule("~", n)) for n, s in enumerate(general(made, said))]
    made.add(*said)
    return made


def counted(file: Path) -> dict[str, Any]:
    """How many needs of each kind the list has."""
    try:
        read(file)
        said = tomllib.loads(file.read_text())
    except (OSError, ValueError) as e:
        return {"not_counted": str(e)}
    return {k: len(v) if isinstance(v, list) or k == "names" else 1 for k, v in said.items()}


# What is done of every board

EVERY = 10 * mm  # how far apart the vias are that stitch a pour


def _whole(net: Net) -> list[Statement]:
    return [Pour(net, layer) for layer in ("B.Cu", "F.Cu")]


def farads(value: str) -> float:
    """What a capacitor's value says: ``4.7uF``, ``100n``, ``2u2``; nothing where it says none."""
    if found := re.match(r"\s*(\d+)([pnuµμm])(\d+)", value):
        said = float(f"{found[1]}.{found[3]}"), found[2]
    elif found := re.match(r"\s*(\d*\.?\d+)\s*([pnuµμm])", value, re.I):
        said = float(found[1]), found[2].lower()
    else:
        return 0.0
    return float(f"{said[0] * FARADS[said[1]]:.3g}")  # so that 0.1u is 100n


def opening(footprint: Any) -> Edge | None:
    """The side that a connector's body reaches out on past its pads, where it is one."""
    s = _shape(footprint)
    if not s.copper:
        return None
    c = [box for _, box in s.copper]
    out = {Edge.LEFT: min(b[0] for b in c) - s.box[0], Edge.TOP: min(b[1] for b in c) - s.box[1],
           Edge.RIGHT: s.box[2] - max(b[2] for b in c),
           Edge.BOTTOM: s.box[3] - max(b[3] for b in c)}  # fmt: skip
    far = max(out, key=lambda e: out[e])
    other = {Edge.LEFT: Edge.RIGHT, Edge.RIGHT: Edge.LEFT, Edge.TOP: Edge.BOTTOM,
             Edge.BOTTOM: Edge.TOP}[far]  # fmt: skip
    return far if out[far] - out[other] > SIDE * 1_000_000 else None


def general(made: Board, said: list[Statement]) -> list[Statement]:
    """The rules that are the same for every board, for what *said* leaves open."""
    parts = [p for p in made.circuit.parts() if p.ref not in made.held]
    on: dict[str, list[Pin]] = {}
    for p in made.circuit.parts():
        for pin in p.pins():
            if pin.net is not None:
                on.setdefault(pin.net.name, []).append(pin)
    size = Counter({net: len(pins) for net, pins in on.items()})
    grounds = [n for n in on if GROUND.search(n)]
    ground = max(grounds, key=lambda n: size[n], default=None)
    ways = [s for s in said if isinstance(s, Way)]
    amps: dict[str, float] = {}
    for way in ways:
        for stretch in way.stretches(made.circuit)[0]:
            name = stretch.net.name
            amps[name] = max(amps.get(name, 0.0), way.current.ua / 1e6)
    rails = {n for n in on if SUPPLY.search(n)} | {*grounds, *amps}
    if grounds:
        made.ground(*grounds)
    out: list[Statement] = []

    # What the list has a place for already: by its edge, or by a pin of its own.
    held = {p.ref for s in said if isinstance(s, AtEdge | Mates) for p in s.mentions()}
    by_pin = {p.ref for s in said if isinstance(s, Close) for p in s.mentions()
              if len(p.nets()) == 2}  # fmt: skip

    def plugs(p: Part) -> bool:
        if JUMPER.search(p.ref) or JUMPER.search(p.value) or CRYSTAL.search(p.footprint):
            return False
        name = p.footprint.rpartition(":")[2]
        return bool(CONNECTOR.match(p.ref) or PLUG.search(name)) and len(p.pins()) > 1

    crystal = {p.ref for p in parts if CRYSTAL.search(f"{p.footprint} {p.value}")
               and len({n.name for n in p.nets()} - set(grounds)) == 2}  # fmt: skip
    for p in parts:
        if plugs(p) and p.ref not in held:
            out.append(at_edge(p, opens=opening(made.library[p.footprint])))
    chips = {p.ref for p in parts if len(p.nets()) > 2 and not plugs(p)}
    connectors = {p.ref for p in parts if plugs(p)}

    # The capacitors to ground, small ones first.
    served: Counter[Pin] = Counter()
    done = {*by_pin, *connectors, *chips}
    for one in (s for s in said if isinstance(s, Close)):
        for end in (one.one, one.other):
            if isinstance(end, Pin) and end.part.ref in chips:
                served[end] += 1
    caps = [p for p in parts if p.ref[0] == "C" and p.ref not in done
            and len(p.nets()) == 2 and any(n.name in grounds for n in p.nets())]  # fmt: skip
    for p in sorted(caps, key=lambda p: farads(p.value)):
        mine = next(pin for pin in p.pins() if pin.net and pin.net.name not in grounds)
        assert mine.net is not None
        others = [pin for pin in on[mine.net.name] if pin.part.ref != p.ref]
        first = [pin for pin in others if pin.part.ref in crystal] or [
            pin for pin in others if pin.part.ref in chips]  # fmt: skip
        if not first or min(served[pin] for pin in first) > 0:
            first += [pin for pin in others if pin.part.ref not in chips and pin.part.ref[0] != "C"]
        if not first:
            continue
        large = farads(p.value) >= BULK
        most = [len(pin.part.pins()) * (1 if large else -1) for pin in first]
        to = min(first, key=lambda pin: (served[pin], most[first.index(pin)], first.index(pin)))
        served[to] += 1
        far = BY_A_PART if large else AT_A_PIN
        out.append(close(mine, to, far))
        done.add(p.ref)

    # A crystal by its pins, and what else has two nets by what it is there for.
    for p in parts:
        nets = [n.name for n in p.nets() if n.name not in grounds or p.ref not in crystal]
        if p.ref in done or len(nets) != 2:
            continue
        if p.ref in crystal:
            for net in nets:
                mine = next(pin for pin in p.pins() if pin.net and pin.net.name == net)
                if to := next((pin for pin in on[net] if pin.part.ref in chips), None):
                    out.append(close(mine, to, AT_A_PIN))
            done.add(p.ref)
            continue
        net = min(nets, key=lambda n: (n in rails, size[n], n))
        mine = next(pin for pin in p.pins() if pin.net and pin.net.name == net)
        others = [pin for pin in on[net] if pin.part.ref != p.ref]
        if others and size[net] <= 12:
            to = max(others, key=lambda pin: (pin.part.ref not in connectors, len(pin.part.pins())))
            out.append(close(mine, to, BY_A_PART))
        done.add(p.ref)
    out.append(anywhere(*parts))

    # Copper.
    poured = {s.net.name for s in said if isinstance(s, Pour) and not s.around}
    if ground is not None and ground not in poured:
        out += [*_whole(made.net(ground)), Stitch(made.net(ground), EVERY)]
        poured.add(ground)
    rule = next(s for s in said if isinstance(s, Rules))
    round_them: dict[str, dict[Pin, None]] = {}
    for way in ways:
        for stretch in way.stretches(made.circuit)[0]:
            name = stretch.net.name
            if name not in poured and needed(way.current, rule.rise, rule.copper).mm > WIDE:
                round_them.setdefault(name, {}).update(
                    dict.fromkeys(pin for end in stretch.ends for pin in end))  # fmt: skip
    said_round = {s.net.name for s in said if isinstance(s, Pour) and s.around}
    for name, pins in round_them.items():
        if name not in said_round:
            out.append(Pour(made.net(name), "F.Cu", around=tuple(pins)))
    out.append(route())
    return out
