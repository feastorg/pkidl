"""Assemble a KiCad board file from placed footprints, tracks, zones and text.

Zones are written with their outline only. KiCad fills them: run
``kicad-cli pcb drc --refill-zones`` (add ``--save-board`` to keep the fill).
Every UUID is derived from what the item is, so the same board always
serialises to the same bytes.
"""

from __future__ import annotations

import json
import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from fractions import Fraction
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pkidl import annotations, intent
from pkidl.circuit import Area, Circuit, Net, Part, Pin, Selector
from pkidl.edge import arc_bounds
from pkidl.edge import shape as edge_shape
from pkidl.footprint import VERSION, Placement, footprint_path, gen_uuid, pad_at, place
from pkidl.intent import (
    Align,
    Apart,
    Conflict,
    Decouple,
    Edge,
    Fixed,
    Inside,
    Keepout,
    Place,
    Pour,
    Region,
    Route,
    Row,
    Rules,
    Side,
    Statement,
    Stitch,
)
from pkidl.placement import Problem, Solution, _listed, solve
from pkidl.sexpr import Node, Sym, dumps, find, find_all, num, parse
from pkidl.units import Current, Length, Rise, length, mm

if TYPE_CHECKING:
    from shapely.geometry import Polygon

    from pkidl.build import Built
    from pkidl.routing import Router

# The two-layer stack, as KiCad 10 writes it: (id, name, type, user name).
_LAYERS = [
    (0, "F.Cu", "signal", None),
    (2, "B.Cu", "signal", None),
    (9, "F.Adhes", "user", "F.Adhesive"),
    (11, "B.Adhes", "user", "B.Adhesive"),
    (13, "F.Paste", "user", None),
    (15, "B.Paste", "user", None),
    (5, "F.SilkS", "user", "F.Silkscreen"),
    (7, "B.SilkS", "user", "B.Silkscreen"),
    (1, "F.Mask", "user", None),
    (3, "B.Mask", "user", None),
    (17, "Dwgs.User", "user", "User.Drawings"),
    (19, "Cmts.User", "user", "User.Comments"),
    (21, "Eco1.User", "user", "User.Eco1"),
    (23, "Eco2.User", "user", "User.Eco2"),
    (25, "Edge.Cuts", "user", None),
    (27, "Margin", "user", None),
    (31, "F.CrtYd", "user", "F.Courtyard"),
    (29, "B.CrtYd", "user", "B.Courtyard"),
    (35, "F.Fab", "user", None),
    (33, "B.Fab", "user", None),
]

Point = tuple[float, float]


def pad_hull(parts: Iterable[Node], net: str, margin: float) -> list[Point]:
    """The convex hull of *net*'s pads on *parts* (placed footprints), each pad's square of
    side its larger dimension grown by *margin*, counter-clockwise."""
    pts: list[Point] = []
    for fp in parts:
        for pad in find_all(fp, "pad"):
            pad_net = find(pad, "net")
            if pad_net is None or pad_net[1] != net:
                continue
            size = find(pad, "size")
            assert size is not None
            r = max(float(size[1]), float(size[2])) / 2 + margin
            cx, cy = pad_at(fp, pad)
            pts += [(cx - r, cy - r), (cx + r, cy - r), (cx + r, cy + r), (cx - r, cy + r)]
    if not pts:
        raise ValueError(f"no pad on net {net!r}")
    return _hull(sorted(set(pts)))


def _hull(pts: list[Point]) -> list[Point]:
    """Convex hull of sorted points (Andrew's monotone chain), counter-clockwise."""

    def cross(o: Point, a: Point, b: Point) -> float:
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower: list[Point] = []
    upper: list[Point] = []
    for p in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    for p in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    return [(round(x, 6), round(y, 6)) for x, y in lower[:-1] + upper[:-1]]


def _xy(p: Point, key: str = "xy") -> Node:
    return [Sym(key), num(p[0]), num(p[1])]


def _stroke(width: float) -> Node:
    return [Sym("stroke"), [Sym("width"), num(width)], [Sym("type"), Sym("solid")]]


class _Things(list[Fixed]):
    """What is fixed on a board, as a list, and one of them by its name when called:
    ``board.fixed("530002B02500G")``."""

    def __call__(self, name: str, *, at: Point | None = None) -> Fixed:
        """The one thing fixed on the board that goes by *name*: its footprint's name,
        with its library or without, or what a problem calls it, ``"Hole at (115,
        65)"``. Of several of one kind, the one *at* that place in board millimetres,
        as ``hole`` takes it. It is what a part is placed ``on=``."""
        found = [f for f in self
                 if name in (f.footprint, f.footprint.rpartition(":")[2], f.label)]  # fmt: skip
        if at is not None:
            numbers = (
                isinstance(at, tuple | list)
                and len(at) == 2
                and not any(isinstance(v, bool) or not isinstance(v, int | float) for v in at)
            )
            if not numbers:
                raise TypeError(f"fixed({name!r}): at= is a place in board millimetres, as "
                                "numbers, as board.hole takes it, such as at=(125, 55), not "
                                f"{at!r}")  # fmt: skip
            x, y = (round(v * 1_000_000) for v in at)
            found = [f for f in found if (f.x.nm, f.y.nm) == (x, y)]
        if len(found) == 1:
            return found[0]
        asked = repr(name) + ("" if at is None else f" at ({at[0]:g}, {at[1]:g})")
        if not found:
            there = sorted(self, key=lambda f: (f.x.nm, f.y.nm, f.label))
            raise LookupError(f"nothing fixed on the board is {asked}: " + (
                f"there is {_listed([f.label for f in there])}" if there
                else "nothing is fixed on it"))  # fmt: skip
        first = found[0]
        raise LookupError(f"{len(found)} things fixed on the board are {asked}: "
                          f"{_listed([f.label for f in found])}: say which, as in "
                          f"fixed({name!r}, at=({first.x.mm:g}, {first.y.mm:g}))")  # fmt: skip


@dataclass
class Board:
    thickness: float = 1.6
    items: list[Node] = field(default_factory=list)
    _uuids: set[str] = field(default_factory=set, repr=False)
    extent: tuple[float, float, float, float] | None = None  # the outline's box, once drawn
    # What from_inputs loads: the circuit, and the library footprint behind each footprint
    # name it uses.
    circuit: Circuit = field(default_factory=Circuit, repr=False)
    library: dict[str, Node] = field(default_factory=dict, repr=False)
    # What the board file has said about the layout, each statement once.
    _statements: dict[Statement, None] = field(default_factory=dict, repr=False)
    name: str = ""  # what its files are called: from_inputs gives its directory's name
    # The outline as it was drawn, item by item, and what is on the board that the board
    # file does not place: its mounting holes.
    _edge: list[dict[str, Any]] = field(default_factory=list, repr=False)
    # A list, and called with a name it gives the one that goes by it.
    fixed: _Things = field(default_factory=_Things, repr=False)
    # The parts of the circuit that are fixed things as well, mounting holes on a net,
    # by reference: a build puts each where it is fixed, and nothing else places it.
    held: dict[str, Fixed] = field(default_factory=dict, repr=False)
    # Each pour whose clearance or thermal gap was not said, by its zone's UUID: a build
    # takes them from the board's rules.
    _unsized: dict[str, tuple[str, ...]] = field(default_factory=dict, repr=False)
    # The file of the layout a build starts from where it is there, and writes.
    layout: Path | None = None

    def __setattr__(self, name: str, value: Any) -> None:
        # A plain list given for what is fixed is still had by name.
        if name == "fixed" and not isinstance(value, _Things):
            value = _Things(value)
        super().__setattr__(name, value)

    @classmethod
    def from_inputs(cls, where: Path | str, *, layout: Path | str | None = None) -> Board:
        """A board from its inputs: the directory holding ``circuit.json`` (the parts, their
        footprints and pad nets), ``mechanical.json`` (the outline and the mounting holes)
        and ``footprints/`` (laid out as KiCad libraries), or a file in that directory, so
        a board file passes ``__file__``.

        The outline is drawn and the holes are placed where ``mechanical.json`` puts them.
        A hole that is a part of the circuit as well (``"part": true``) is that part, held
        there (``hole``). The other parts are not placed: where they go is the board
        file's to say. A footprint that pkidl ships an annotation for has its named areas
        (``pkidl.annotations``).

        *layout* is a file in the directory, ``layout="layout.json"``, that keeps the
        layout from one build to the next (``pkidl.layout``). Where it is there, what still
        holds where it has it stays there, and a build that succeeds writes it. Deleting
        it lays the board out from nothing, as a board with no *layout* always is.
        """
        d = Path(where)
        if not d.is_dir():
            d = d.parent
        board = cls(name=d.resolve().name)
        if layout is not None:
            board.layout = d / layout
            if not Path(layout).name or not board.layout.parent.is_dir():
                raise ValueError(
                    f"layout= {str(layout)!r} is not a file in a directory that is there"
                )
        circuit = json.loads((d / "circuit.json").read_text())
        mech = json.loads((d / "mechanical.json").read_text())
        uses = [(p["ref"], p["footprint"]) for p in circuit["parts"]]
        uses += [(f"the hole at {h['at']}", h["footprint"]) for h in mech["holes"]]
        for user, name in uses:
            path = d / "footprints" / footprint_path(name)
            if not path.is_file():
                raise ValueError(f"{user}: no footprint {name!r} at {path}")
            board.library.setdefault(name, parse(path.read_text()))
        pads = {name: [str(pad[1]) for pad in find_all(lib, "pad")]
                for name, lib in board.library.items()}  # fmt: skip
        for part in circuit["parts"]:
            if missing := sorted(set(part["pads"]) - set(pads[part["footprint"]])):
                raise ValueError(f"{part['ref']}: its footprint {part['footprint']!r} has no "
                                 f"pad {', '.join(missing)}")  # fmt: skip
        board.circuit = Circuit(circuit, pads)
        for name in dict.fromkeys(p["footprint"] for p in circuit["parts"]):
            if (note := annotations.shipped().get(name.rpartition(":")[2])) is not None:
                try:
                    board.circuit.annotate(name, annotations.fit(note, board.library[name]))
                except ValueError as e:
                    board.circuit.unfitted[name] = str(e)
        board.outline(mech["outline"])
        for hole in mech["holes"]:
            board.hole(hole["footprint"], tuple(hole["at"]), rot=hole["rot"], back=hole["back"],
                       ref=hole["ref"],
                       part=board[hole["ref"]] if hole.get("part") else None)  # fmt: skip
        return board

    def hole(self, footprint: str, at: Point, *, rot: float = 0.0, back: bool = False,
             ref: str = "REF**", part: Part | None = None) -> Fixed:  # fmt: skip
        """Put a mounting hole on the board, or whatever else is fixed there: the library
        footprint named *footprint*, *at* a place in board millimetres. Parts are kept
        clear of it, and a row along an edge spreads over what it leaves clear. Gives
        back what the solver is told of it.

        With *part*, a part of the circuit whose footprint that is, the hole is that
        part, a grounded standoff say: a build puts it there, with its reference and its
        nets, so routing joins it, and nothing else places it. Otherwise the hole is no
        part of the circuit, and is written with *ref*."""
        if footprint not in self.library:
            raise ValueError(f"no footprint {footprint!r} in the board's library")
        x, y = at
        name = footprint.rpartition(":")[2]
        fx, fy = Length(round(x * 1_000_000)), Length(round(y * 1_000_000))
        where = ", ".join(str(v).removesuffix(" mm") for v in (fx, fy))
        fixed = Fixed(f"{name} at ({where})", footprint, fx, fy, float(rot), back)
        if part is not None:
            if part.footprint != footprint:
                raise ValueError(f"hole({footprint!r}): {part.ref}'s footprint is "
                                 f"{part.footprint!r}")  # fmt: skip
            self.held[part.ref] = fixed
        else:
            placed = Placement(footprint, ref, name, x, y, rot, back, board_only=True,
                               uid=f"hole:{x},{y}")  # fmt: skip
            self.footprint(place(self.library[footprint], placed))
        self.fixed.append(fixed)
        return fixed

    def __getitem__(self, ref: str) -> Part:
        """The part with this reference: ``board["U1"]``."""
        return self.circuit.part(ref)

    def parts(self, *which: str | Part | Selector) -> tuple[Part, ...]:
        """The parts selected, each once, in the order asked for: ``"U1"``, a run such as
        ``"R1..R5"``, or a selector such as ``on_net("GND")``; with nothing asked for,
        every part. See ``Circuit.parts``."""
        return self.circuit.parts(*which)

    def net(self, name: Net | str) -> Net:
        """A net by the circuit's name for it, or by the name ``name_nets`` gave it."""
        return self.circuit.net(name)

    def nets(self) -> tuple[Net, ...]:
        return self.circuit.nets()

    def rails(self, *nets: Net | str) -> tuple[Net, ...]:
        """Declare the supplies and grounds, and get them back: what ``signal_net`` leaves
        out. See ``Circuit.rails``."""
        return self.circuit.rails(*nets)

    def ground(self, *nets: Net | str) -> tuple[Net, ...]:
        """Declare which nets are ground, and get them back: ``board.ground("GND")``.
        ``decouple`` puts a capacitor by the pin on its other net. A ground is a rail
        as well. See ``Circuit.ground``."""
        return self.circuit.ground(*nets)

    def name_nets(self, names: Mapping[str, str]) -> tuple[Net, ...]:
        """Give anonymous nets a name to write and read, and get them back:
        ``vin, sw = board.name_nets({"Net-(C106-Pad1)": "VIN", "Net-(C105-Pad1)": "SW"})``.
        See ``Circuit.name_nets``."""
        return self.circuit.name_nets(names)

    def add(self, *statements: Statement) -> tuple[Statement, ...]:
        """Add statements made elsewhere, by a block function say, and give them back.
        Nothing moves: the board solves everything said about it together when it is
        built, whatever order it was said in. Saying the same thing twice says it once.
        A pour is drawn as it is added (``pour``)."""
        for statement in statements:
            if not isinstance(statement, Statement):
                raise TypeError(f"add() takes statements, such as place(...), not {statement!r}")
            try:
                statement.check(self.circuit)
            except LookupError as e:
                raise LookupError(f"{statement}: {e.args[0]}") from None
            on = statement.on if isinstance(statement, Place) else None
            if isinstance(statement, Apart):
                on = statement.thing
            elif isinstance(statement, Keepout) and isinstance(statement.area, Fixed):
                on = statement.area
            if on is not None and on not in self.fixed:
                there = _listed([f.label for f in self.fixed]) if self.fixed else "nothing"
                raise LookupError(f"{statement}: {on} is not fixed on this board, which "
                                  f"has {there}")  # fmt: skip
            if isinstance(statement, Pour) and not statement.around and self.extent is None:
                raise ValueError("pour over the whole board before its outline is drawn")
        # One made for another board may have its net by the name it goes by here.
        statements = tuple(replace(s, net=self._net(s.net)) if isinstance(s, Pour | Stitch) else s
                           for s in statements)  # fmt: skip
        for statement in statements:
            if (isinstance(statement, Pour) and not statement.around
                    and statement not in self._statements):  # fmt: skip
                self._draw(statement)
            self._statements.setdefault(statement)
        return statements

    def place(
        self,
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
        """Say where *part* goes, and get the statement back. See ``pkidl.place``."""
        statement = intent.place(part, against=against, inset=inset, between=between,
                                 facing=facing, near=near, within=within, side=side,
                                 toward=toward, centre=centre, outward=outward, along=along,
                                 after=after, before=before, at_least=at_least, at=at, of=of,
                                 on=on, overhang=overhang)  # fmt: skip
        self.add(statement)
        return statement

    def align(self, *parts: Part, grid: Length | str) -> Align:
        """Say that *parts* sit a whole number of *grid* steps apart, and get the
        statement back. See ``pkidl.align``."""
        statement = intent.align(*parts, grid=grid)
        self.add(statement)
        return statement

    def row(self, parts: Iterable[Part], *, along: Edge | None = None,
            pitch: Length | str | None = None, inset: Length | str | None = None,
            beside: Part | None = None, toward: Edge | None = None) -> Row:  # fmt: skip
        """Say that *parts* go in a row, in the order named, along an edge or beside a
        part on the side of it toward an edge, and get the statement back. See
        ``pkidl.row``."""
        statement = intent.row(parts, along=along, pitch=pitch, inset=inset, beside=beside,
                               toward=toward)  # fmt: skip
        self.add(statement)
        return statement

    def decouple(self, part: Part, caps: Iterable[Part], *, within: Length | str) -> Decouple:
        """Say that *caps* decouple *part*, one by each of its supply pins, and get the
        statement back. See ``pkidl.decouple``."""
        statement = intent.decouple(part, caps, within=within)
        self.add(statement)
        return statement

    def annotate(
        self, part: Part, *, pins: Mapping[str, int | str] | None = None,
        sides: Mapping[str, Edge] | None = None, oriented: bool = False,
        **areas: tuple[tuple[Length | str, Length | str], tuple[Length | str, Length | str]]
    ) -> tuple[Area, ...]:  # fmt: skip
        """Say what *part*'s footprint means, where no annotation ships for it: each
        named area by two opposite corners, in the footprint's own coordinates as a
        footprint editor shows them, and get the areas back.
        ``(antenna,) = board.annotate(u1, antenna=((0 * mm, -8.4 * mm), (16 * mm, -2.6 * mm)))``.
        Every part with that footprint has them.

        *pins* names *part*'s pins, each name with the pin's number:
        ``board.annotate(q, pins={"B": 1, "E": 2, "C": 3})``, and then ``q.pin("B")``.
        Only *part* has the names: a footprint does not say which pad of a transistor
        is its base.

        *sides* names sides of the footprint, each by where it is as the footprint is
        drawn: ``board.annotate(jack, sides={"socket": Edge.LEFT})``, and then
        ``place(jack, against=Edge.LEFT, outward="socket")``. Every part with that
        footprint has the names: a side is where it is on the footprint.

        ``oriented=True`` says that which way round *part* is matters, as a display's
        does, and naming a side says it too. Of a part so marked the way round is never
        chosen: a board file that does not say it, with ``facing=`` or ``outward=``,
        is told so. Only *part* is marked. Another part with the same footprint, a
        second header of the same kind, is turned as before until it is marked."""
        part = self.circuit.part(part.ref)
        boxes = {}
        for name, corners in areas.items():
            (x0, y0), (x1, y1) = (tuple(length(v).nm for v in corner) for corner in corners)
            if x0 == x1 or y0 == y1:
                raise ValueError(f"{part}: area {name} has no size")
            boxes[name] = (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
        names = {name: str(number) for name, number in (pins or {}).items()}
        for name, edge in (sides or {}).items():
            if not isinstance(edge, Edge):
                raise TypeError(f"{part}: side {name} is a side of the footprint, such as "
                                f"Edge.LEFT, not {edge!r}")  # fmt: skip
        if not isinstance(oriented, bool):
            raise TypeError(f"{part}: oriented= takes True, not {oriented!r}")
        self.circuit.annotate(part.footprint, boxes, {part.ref: names},
                              {name: edge.value for name, edge in (sides or {}).items()},
                              [part.ref] if oriented or sides else [])  # fmt: skip
        return tuple(part.area(name) for name in areas)

    def area(
        self,
        edge: Edge | None = None,
        *,
        share: float | Fraction | None = None,
        box: tuple[tuple[Length | str, Length | str], tuple[Length | str, Length | str]]
        | None = None,
    ) -> Region:
        """An area of the board, for parts to be said to be inside. See ``pkidl.area``."""
        return intent.area(edge, share=share, box=box)

    def inside(self, area: Region, parts: Iterable[Part]) -> Inside:
        """Say that parts go inside an area of the board, and get the statement back. See
        ``pkidl.inside``."""
        statement = intent.inside(area, parts)
        self.add(statement)
        return statement

    def keepout(self, area: Area | Fixed, *, copper: bool = False,
                both_sides: bool = False) -> Keepout:  # fmt: skip
        """Say what stays out of an area of a part, or from under something fixed on
        the board, and get the statement back. See ``pkidl.keepout``."""
        statement = intent.keepout(area, copper=copper, both_sides=both_sides)
        self.add(statement)
        return statement

    def apart(self, parts: Part | Iterable[Part], thing: Fixed, distance: Length | str) -> Apart:
        """Say that parts are kept a distance from something fixed on the board, and
        get the statement back. See ``pkidl.apart``."""
        statement = intent.apart(parts, thing, distance)
        self.add(statement)
        return statement

    def label(
        self, what: Part | Pin, text: str | Mapping[int | str, str] | None = None
    ) -> intent.Label:
        """Say what is printed on the board by a pin or a part, and get the statement
        back. See ``pkidl.label``."""
        statement = intent.label(what, text)
        self.add(statement)
        return statement

    def path(
        self, *stops: Part | Pin | Net | str | Iterable[Part | Pin], current: Current
    ) -> intent.Path:
        """Say the way a current goes through the board, stop by stop, and get the
        statement back. See ``pkidl.path``."""
        statement = intent.path(*stops, current=current)
        self.add(statement)
        return statement

    def rules(self, *, track: Length | str, clearance: Length | str,
              edge: Length | str = 0.5 * mm, assembly: str | None = None,
              pads_apart: Length | str | None = None,
              bodies_apart: Length | str | None = None,
              copper: Length | str = intent.OUNCE,
              rise: Rise = intent.RISE,
              plating: Length | str = intent.PLATING) -> Rules:  # fmt: skip
        """Say the widths the board's copper is held to, how far apart its parts are
        kept for the way it is assembled, how thick its copper and a via's plating are
        and how much a track may warm, and get the statement back. See ``pkidl.intent.rules``."""
        statement = intent.rules(track=track, clearance=clearance, edge=edge, assembly=assembly,
                                 pads_apart=pads_apart, bodies_apart=bodies_apart,
                                 copper=copper, rise=rise, plating=plating)  # fmt: skip
        self.add(statement)
        return statement

    def route(self) -> Route:
        """Say that the board is routed when it is built, and get the statement back.
        See ``pkidl.intent.route``."""
        statement = intent.route()
        self.add(statement)
        return statement

    def statements(self, about: Part | str | None = None) -> tuple[Statement, ...]:
        """What has been said about the layout, in the order it was added, which means
        nothing; with *about*, what speaks of that part."""
        if about is None:
            return tuple(self._statements)
        part = self.circuit.part(about.ref if isinstance(about, Part) else about)
        return tuple(s for s in self._statements if part in s.mentions())

    def conflicts(self) -> tuple[Conflict, ...]:
        """Each aspect of a part that two statements give differently, with both."""
        return intent.conflicts(self._statements)

    def solve(self) -> Solution:
        """Where everything said puts each part: a pose for each part placed, the parts
        nothing places, and what was said that does not hold, with its lines. Nothing
        on the board moves. A board with a layout (``from_inputs``) starts from that, and
        ``Solution.changes`` says what is not where it was. See ``pkidl.placement``."""
        try:
            edge = self.edge()
        except ValueError as e:  # an outline that is not one board: nothing is placed on it
            return Solution({}, (), (Problem((), str(e)),), ())
        from pkidl import layout as layouts  # it holds tracks, which are written from a board

        there = self.layout is not None and self.layout.exists()
        was = layouts.read(self.layout) if self.layout and there else None
        solution = solve(self.circuit, self.library, self.extent, self._statements,
                         edge=edge, fixed=self.fixed, held=self.held, layout=was)  # fmt: skip
        return replace(solution, problems=(*solution.problems, *self._unpoured()))

    def _unpoured(self) -> list[Problem]:
        """Each net said to be stitched that has no pour on one of the faces, however its
        pours were drawn. Asked once everything is said: a pour may be said after."""
        poured = {(str(net[1]), str(layer[1])) for item in self.items
                  if item[0] == "zone" and find(item, "keepout") is None
                  and (net := find(item, "net")) and (layer := find(item, "layer"))}  # fmt: skip
        found = []
        for s in intent.canonical(self._statements):
            if isinstance(s, Stitch) and (
                bare := [f for f in intent.COPPER if (s.net.name, f) not in poured]
            ):
                say = " and ".join(f'board.pour("{s.net}", layer="{face}")' for face in bare)
                found.append(Problem((), f"{s}: {s.net} has no pour on {' or '.join(bare)} to "
                                     f"stitch: say {say}", (s,)))  # fmt: skip
        return found

    def edge(self) -> Polygon | None:
        """The area inside the board's outline, in board millimetres, or None for a
        board whose outline was not drawn item by item (only its ``extent`` given).
        See ``pkidl.edge``."""
        return edge_shape(self._edge) if self._edge else None

    def build(self, outdir: Path | str, name: str | None = None, *,
              router: Router | None = None) -> Built:  # fmt: skip
        """Write the board's KiCad files into *outdir*, named *name* or, for a board
        from its inputs, after their directory: the parts where everything said puts
        them, each area kept clear as a rule area, and the board routed by *router*
        (Freerouting where none is given) if ``route()`` was said. The board itself is
        left as it was. See ``pkidl.build``."""
        from pkidl.build import build  # the router's files are written from a board

        if not (name or self.name):
            raise ValueError("build() needs a name for the board's files: give name=")
        return build(self, Path(outdir), name or self.name, router)

    def _uuid(self, *parts: str) -> str:
        """A UUID from what the item is; repeats of the same item are numbered."""
        uid, n = gen_uuid(*parts), 1
        while uid in self._uuids:
            uid, n = gen_uuid(*parts, str(n)), n + 1
        self._uuids.add(uid)
        return uid

    def footprint(self, node: Node) -> None:
        self.items.append(node)

    def outline(self, items: Iterable[dict[str, Any]]) -> None:
        """Board edge on Edge.Cuts from drawn items, as ``mechanical.json`` lists them:
        each a ``type`` (``gr_line``, ``gr_arc``, ``gr_rect``, ``gr_circle`` or ``gr_poly``)
        with the points that type has (``start`` and ``end``; ``mid`` for an arc; ``center``
        and a point on it, ``end``, for a circle; ``pts`` for a polygon)."""
        box: list[Point] = []
        for item in items:
            kind = item["type"]
            if kind not in ("gr_line", "gr_arc", "gr_rect", "gr_circle", "gr_poly"):
                raise ValueError(f"outline: {kind!r} is not something Edge.Cuts is drawn with")
            pts = {k: (float(item[k][0]), float(item[k][1]))
                   for k in ("start", "mid", "end", "center") if k in item}  # fmt: skip
            node: Node = [Sym(kind), *(_xy(p, k) for k, p in pts.items())]
            if kind == "gr_poly":
                corners = [(float(x), float(y)) for x, y in item["pts"]]
                node.append([Sym("pts"), *(_xy(p) for p in corners)])
                box += corners
            elif kind == "gr_arc":
                box += arc_bounds(pts["start"], pts["mid"], pts["end"])
            elif kind == "gr_circle":
                (cx, cy), r = pts["center"], math.dist(pts["center"], pts["end"])
                box += [(cx - r, cy - r), (cx + r, cy + r)]
            else:
                box += [pts["start"], pts["end"]]
            node.append(_stroke(0.05))
            if kind in ("gr_rect", "gr_circle", "gr_poly"):
                node.append([Sym("fill"), Sym("no")])
            uid = self._uuid("edge", kind, str(sorted(item.items())))
            node += [[Sym("layer"), "Edge.Cuts"], [Sym("uuid"), uid]]
            self.items.append(node)
            self._edge.append(dict(item))
        if self.extent is not None:
            box += [self.extent[:2], self.extent[2:]]
        xs, ys = [round(x, 6) for x, _ in box], [round(y, 6) for _, y in box]
        self.extent = (min(xs), min(ys), max(xs), max(ys))

    def outline_rounded_rect(self, x0: float, y0: float, x1: float, y1: float, r: float) -> None:
        """Board edge: a rectangle with radius-*r* corners, square where it is 0, on
        Edge.Cuts."""
        self.extent = (x0, y0, x1, y1)
        w = 0.05
        for a, b in [
            ((x0 + r, y0), (x1 - r, y0)),
            ((x1, y0 + r), (x1, y1 - r)),
            ((x1 - r, y1), (x0 + r, y1)),
            ((x0, y1 - r), (x0, y0 + r)),
        ]:
            self.items.append(
                [Sym("gr_line"), _xy(a, "start"), _xy(b, "end"), _stroke(w),
                 [Sym("layer"), "Edge.Cuts"], [Sym("uuid"), self._uuid("edge", str(a), str(b))]]
            )  # fmt: skip
            self._edge.append({"type": "gr_line", "start": a, "end": b})
        if r == 0:
            return  # KiCad takes no outline with an arc of no size
        k = r * (1 - math.sqrt(0.5))
        for start, mid, end in [
            ((x0, y0 + r), (x0 + k, y0 + k), (x0 + r, y0)),
            ((x1 - r, y0), (x1 - k, y0 + k), (x1, y0 + r)),
            ((x1, y1 - r), (x1 - k, y1 - k), (x1 - r, y1)),
            ((x0 + r, y1), (x0 + k, y1 - k), (x0, y1 - r)),
        ]:
            self.items.append(
                [Sym("gr_arc"), _xy(start, "start"), _xy(mid, "mid"), _xy(end, "end"),
                 _stroke(w), [Sym("layer"), "Edge.Cuts"],
                 [Sym("uuid"), self._uuid("edge-arc", str(start), str(end))]]
            )  # fmt: skip
            self._edge.append({"type": "gr_arc", "start": start, "mid": mid, "end": end})

    def track(self, start: Point, end: Point, width: float, net: str, layer: str = "F.Cu") -> None:
        self.items.append(
            [Sym("segment"), _xy(start, "start"), _xy(end, "end"), [Sym("width"), num(width)],
             [Sym("layer"), layer], [Sym("net"), net],
             [Sym("uuid"), self._uuid("track", net, layer, str(start), str(end))]]
        )  # fmt: skip

    def via(self, at: Point, size: float, drill: float, net: str, *,
            tented: bool | Side | str | None = None) -> None:  # fmt: skip
        """A through via, F.Cu to B.Cu. *tented* is whether solder mask covers it:
        ``True`` on both faces, ``False`` on neither, or on the one face it names,
        ``Side.FRONT`` or ``"front"``. Where it is not said, the via has the board's
        default, which KiCad takes to be covered."""
        tenting: list[Node] = []
        if tented is not None:
            if isinstance(tented, str) and tented in ("front", "back"):
                tented = Side(tented)
            if not isinstance(tented, bool | Side):
                raise ValueError(f"via(): tented= {tented!r} is not True, False, "
                                 "'front' or 'back'")  # fmt: skip
            # Face by face: KiCad 10 passes over a via's ``(tenting none)``.
            tenting = [[Sym("tenting"), *(
                [Sym(face.value), Sym("yes" if tented in (True, face) else "no")]
                for face in Side)]]  # fmt: skip
        self.items.append(
            [Sym("via"), _xy(at, "at"), [Sym("size"), num(size)], [Sym("drill"), num(drill)],
             [Sym("layers"), "F.Cu", "B.Cu"], *tenting, [Sym("net"), net],
             [Sym("uuid"), self._uuid("via", net, str(at))]]
        )  # fmt: skip

    def zone(
        self,
        net: str,
        layer: str,
        outline: list[Point],
        *,
        clearance: float = 0.4,
        min_thickness: float = 0.25,
        thermal_gap: float = 0.5,
        thermal_bridge: float = 0.5,
        priority: int = 0,
        solid: bool = False,
    ) -> None:
        """A copper pour; islands with no pad on *net* are removed when filled.

        Pads join it through thermal reliefs, or directly when *solid*.
        """
        node: Node = [Sym("zone"), [Sym("net"), net], [Sym("layer"), layer],
                      [Sym("uuid"), self._uuid("zone", net, layer)],
                      [Sym("hatch"), Sym("edge"), num(0.5)]]  # fmt: skip
        if priority:
            node.append([Sym("priority"), Sym(str(priority))])
        connect: Node = [Sym("connect_pads"), [Sym("clearance"), num(clearance)]]
        if solid:
            connect.insert(1, Sym("yes"))
        node += [
            connect,
            [Sym("min_thickness"), num(min_thickness)],
            [Sym("fill"), Sym("yes"), [Sym("thermal_gap"), num(thermal_gap)],
             [Sym("thermal_bridge_width"), num(thermal_bridge)],
             [Sym("island_removal_mode"), Sym("0")]],
            [Sym("polygon"), [Sym("pts"), *(_xy(p) for p in outline)]],
        ]  # fmt: skip
        self.items.append(node)

    def pour(
        self,
        net: Net | str,
        layer: str,
        *,
        around: Iterable[Part | Pin] | Iterable[Node] | None = None,
        margin: float = 0.0,
        whole: bool = False,
        **zone: Any,
    ) -> Pour | None:
        """Pour *net* on *layer*: over the whole board, or *around* some parts and pins,
        ``around=[q1, q3, c115]``. Where the pour meets other copper the fill keeps its
        clearance. *zone* is as for ``zone``.

        Around parts and pins it takes in the pads of *net* on those and the board
        between them, wherever they are placed: it is a statement, drawn when the board
        is built, and again at each build. It fills where a pour over the whole layer
        would, and two of different nets that would overlap share the room, each part of
        it to the one whose pads are nearer; what one loses is in the build's result
        (``Built.shared``). Its pads join it solidly, which takes more heat to solder: a
        relief would be the neck of it. A ``path`` whose stretch it takes in, both ends
        in one piece, is carried by it: the tracks of the net need not be as wide as the
        current asks, and the reading says where the pour's neck is narrower than that.
        See ``pkidl.around``.

        Over the whole board it is a statement, and given back: said twice it is one
        pour, and said twice with other settings it is a conflict, with both lines. The
        net is one of the circuit's, by its name there or the one ``name_nets`` gave it;
        a board with no circuit takes any name. It is drawn when it is said, so the
        outline is drawn first, and a board that is written and not built has it. Around
        placed footprints, as nodes, it is no statement: it is drawn there and then, the
        convex hull of the net's pads on them, each grown by *margin*.

        A pour whose ``clearance`` or ``thermal_gap`` is not said has them from the
        board's ``rules`` when the board is built: both the rules' clearance, so the
        pour is as near other copper, and as near the pads it joins, as a track may
        be. The thermal gap is never made wider than ``zone``'s own. On a board with
        no rules, and until it is built, both are ``zone``'s own.

        *whole* keeps the layer for the pour: the router keeps other nets' tracks off it
        but where it must cross, and there in hops as short as it can make them. An
        unmade connection is worse than a cut pour, so it is no promise: what is on the
        layer all the same, and how much of the pour is left, is in the build's result
        (``Built.whole``). It is said of a pour over the whole board."""
        intent.poured_on(layer)
        if whole and around is not None:
            raise ValueError("pour(): whole= keeps a layer for a pour over the whole board, "
                             "not for one around= parts")  # fmt: skip
        net = self._net(net)
        placed: list[Any] = [] if around is None else list(around)
        parts = tuple(of for of in placed if isinstance(of, Part | Pin))
        if parts and len(parts) < len(placed):
            raise TypeError("pour(): around= takes parts and pins, or placed footprints, not both")
        if parts and margin:
            raise TypeError("pour(): margin= is for around= placed footprints, not parts and pins")
        if around is None or parts:
            statement = Pour(net, layer, **zone, whole=whole, around=parts,
                             source=intent._written_at())  # fmt: skip
            self.add(statement)
            return statement
        self._pour(net.name, layer, pad_hull(placed, net.name, margin), zone)
        return None

    def stitch(self, net: Net | str, *, every: Length | str = intent.EVERY) -> Stitch:
        """Say that *net*'s pours on the two faces are joined by vias, and get the
        statement back. The net has to be poured on both, before this is said or after:
        a board where it is not has a problem, with this line.

        *every* is how far apart the vias are at the most where there is room. They go
        in on a grid of that pitch; where something is in the way of the grid, others go
        in beside it, so that no place with room for a via is further than 0.8 of *every*
        from one. A piece of pour that only a via joins to its net gets one,
        however small, where one fits. Where nothing says, it is 5 mm: a twentieth of a
        wavelength in FR-4 at 1.4 GHz, under which the two pours are one conductor to
        the edges of ordinary logic.

        The vias go in when the board is built, once it is routed: each with its copper
        in both pours, clear of every pad, hole, area kept clear and other net's copper
        by the board's ``rules``, which it needs. Their size is the net's class's.
        ``Built.stitched`` says how many there are."""
        statement = Stitch(self._net(net), length(every), source=intent._written_at())
        self.add(statement)
        return statement

    def _net(self, net: Net | str) -> Net:
        """The circuit's net of that name, or any net on a board with no circuit."""
        if self.circuit.nets():
            return self.circuit.net(net)
        return net if isinstance(net, Net) else Net(net, self.circuit)

    def _draw(self, pour: Pour, pieces: Iterable[list[Point]] | None = None, over: int = 0
              ) -> None:  # fmt: skip
        """The zone of a pour over the whole board, or one for each of *pieces*, filled
        before what has a priority under *over*."""
        if pieces is None:
            assert self.extent is not None  # ``add`` asks
            x0, y0, x1, y1 = self.extent
            pieces = [[(x0, y0), (x1, y0), (x1, y1), (x0, y1)]]
        said = {"min_thickness": pour.min_thickness, "thermal_bridge": pour.thermal_bridge,
                "priority": pour.priority + over,
                "solid": pour.solid or bool(pour.around)}  # fmt: skip
        for key in ("clearance", "thermal_gap"):
            if (value := getattr(pour, key)) is not None:
                said[key] = value
        for outline in pieces:
            self._pour(pour.net.name, pour.layer, outline, said)

    def _pour(self, net: str, layer: str, outline: list[Point], zone: Mapping[str, Any]) -> None:
        """Draw a pour as a zone, and keep what its board's rules are to size of it."""
        self.zone(net, layer, outline, **zone)
        if unsaid := tuple(key for key in ("clearance", "thermal_gap") if key not in zone):
            uid = find(self.items[-1], "uuid")
            assert uid is not None
            self._unsized[str(uid[1])] = unsaid

    def rule_area(
        self,
        name: str,
        layer: str,
        outline: list[Point],
        *,
        tracks: bool = False,
        vias: bool = False,
        pours: bool = False,
    ) -> None:
        """A rule area on *layer*: no tracks, vias or pours inside unless allowed."""

        def allowed(ok: bool) -> Sym:
            return Sym("allowed" if ok else "not_allowed")

        self.items.append(
            [Sym("zone"), [Sym("layer"), layer], [Sym("uuid"), self._uuid("keepout", name, layer)],
             [Sym("name"), name], [Sym("hatch"), Sym("edge"), num(0.5)],
             [Sym("connect_pads"), [Sym("clearance"), num(0)]],
             [Sym("min_thickness"), num(0.25)],
             [Sym("keepout"), [Sym("tracks"), allowed(tracks)], [Sym("vias"), allowed(vias)],
              [Sym("pads"), allowed(True)], [Sym("copperpour"), allowed(pours)],
              [Sym("footprints"), allowed(True)]],
             [Sym("fill"), [Sym("thermal_gap"), num(0.5)], [Sym("thermal_bridge_width"), num(0.5)],
              [Sym("island_removal_mode"), Sym("0")]],
             [Sym("polygon"), [Sym("pts"), *(_xy(p) for p in outline)]]]
        )  # fmt: skip

    def text(
        self,
        text: str,
        at: Point,
        *,
        layer: str = "F.SilkS",
        size: float = 1.0,
        thickness: float = 0.15,
        angle: float = 0.0,
        justify: str = "",
    ) -> None:
        """A text with its middle at *at*, or the end of it *justify* names, ``"left"`` or
        ``"right"`` as it is read."""
        pos = _xy(at, "at")
        if angle:
            pos.append(num(angle))
        effects: Node = [Sym("effects"), [Sym("font"), [Sym("size"), num(size), num(size)],
                                          [Sym("thickness"), num(thickness)]]]  # fmt: skip
        # On the back it is read from the back.
        how = [Sym(j) for j in (justify, "mirror" if layer.startswith("B.") else "") if j]
        if how:
            effects.append([Sym("justify"), *how])
        self.items.append(
            [Sym("gr_text"), text, pos, [Sym("layer"), layer],
             [Sym("uuid"), self._uuid("text", text, layer)], effects]
        )  # fmt: skip

    def sexpr(self) -> Node:
        layers: Node = [Sym("layers")]
        for lid, name, kind, user in _LAYERS:
            entry: Node = [Sym(str(lid)), name, Sym(kind)]
            if user:
                entry.append(user)
            layers.append(entry)
        return [
            Sym("kicad_pcb"),
            [Sym("version"), Sym(VERSION)],
            [Sym("generator"), "pkidl"],
            [Sym("generator_version"), "0.1"],
            [Sym("general"), [Sym("thickness"), num(self.thickness)],
             [Sym("legacy_teardrops"), Sym("no")]],
            [Sym("paper"), "A4"],
            layers,
            [Sym("setup"), [Sym("pad_to_mask_clearance"), Sym("0")],
             [Sym("allow_soldermask_bridges_in_footprints"), Sym("no")]],
            *self.items,
        ]  # fmt: skip

    def write(self, path: Path) -> Path:
        path.write_text(dumps(self.sexpr()) + "\n")
        return path
