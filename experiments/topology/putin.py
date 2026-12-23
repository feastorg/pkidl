"""New parts and connections, put into a finished board: where they go, and how all then runs.

``begin`` writes the old board with the new parts beside it, the pads that change on their new
nets, and what is taken out gone. ``Adder`` is part B's solver on that: a new part has to move
from beside the board to where the writer wants it. ``Added`` lays the strands of one placement,
the written ones first.
"""

from __future__ import annotations

import copy
import json
import math
import runpy
import shutil
from collections import defaultdict
from collections.abc import Iterator
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field, replace
from itertools import islice, permutations
from pathlib import Path

import numpy as np
import shapely
from change import ANY, NOTHING, TRACK, Change, Leg, Relation, Way
from copper import NM, XY, Copper, load
from fewest import clear
from given import pinned
from judge import read
from lay import Laid, Layer
from lead import Goal, lead, why_not
from make import via_of
from move import MOST, Rank, Solver, Try
from nets import nets
from paper import Move, Paper
from shapely.geometry import LineString, Point, Polygon
from shapely.geometry.base import BaseGeometry
from sketch import Line, Sheet, Spot, spot_of
from topology import _names

from pkidl import Board, importer
from pkidl.circuit import natural
from pkidl.fill import _net
from pkidl.footprint import Placement, footprint_path, place
from pkidl.importer import _property
from pkidl.intent import canonical
from pkidl.keep import _Keeper
from pkidl.layout import Layout, Seat
from pkidl.placement import Pose, _moved, _turned
from pkidl.sexpr import Node, dumps, find, find_all, parse
from pkidl.units import Length

OTHERS = 5  # how many parts that are there may move
GRID = NM // 4  # where a new part is looked a place for
REACH = 25 * NM  # how far from what it is placed by, or joined to
PLACES = 6  # how many places of each new part are gone on with
APART = 0.75 * NM  # which are so far from each other
MAKES_WAY = 4.0  # millimetres: what it costs a place that a part there has to move
SPARE = 1.5  # millimetres that are left about a new part, if it costs no more track than that
BROKEN = 10.0  # and that something preferred is given up
BESIDE = 1 * NM  # a pad so near to a piece of pour will be in it
VIA_COSTS = 3 * NM  # a via that is chosen is worth so much track
VIAS, ENOUGH = 40, 4  # how many places of a via are tried, and how many that do are compared
VIA_REACH = 3 * NM  # how far from what a via is by it may be

Names = dict[str, tuple[str, XY]]  # what the writer calls each via and point: its net and place


# The board to begin with


def names_of(c: Copper) -> tuple[Copper, Names]:
    """The board with its vias as corners, as it is shown, and where each via and branch is."""
    shown = pinned(c)
    names = {n: (k.net, k.at) for n, k in shown.corners.items() if n not in c.corners}
    for j, name in _names(shown, nets(shown)).items():
        if j[0] == "via":
            names[name] = c.vias[j[1]].net, c.vias[j[1]].at
        elif j[0] == "point":
            names[name] = "", (j[1], j[2])
    return shown, names


def footprints(where: list[Path], change: Change, old: Path) -> dict[str, Node]:
    """The footprint of each new part, by its name: in one of the folders *where*, as a KiCad
    library has it or by its file's name, or in the inputs beside the *old* board."""
    out = {}
    for p in change.parts.values():
        path = footprint_path(p.footprint)
        for folder in (*where, old.parent / "inputs" / "footprints"):
            some = [folder / path, folder / path.name]
            if (file := next((f for f in some if f.is_file()), None)) is not None:
                out[p.footprint] = parse(file.read_text())
                break
    return out


def begin(old: Path, change: Change, library: dict[str, Node], to: Path) -> None:
    """Write the board to begin with into *to*, with a source for it."""
    board, c = read(old), load(old)
    new_nets = {pad: net for pad, (net, _) in change.pads.items()}
    renamed, cut = _parted(c, new_nets, change.gone)
    nodes = _recut(board, c, renamed, cut)
    for fp in find_all(nodes, "footprint"):
        ref = _property(fp, "Reference")
        for pad in find_all(fp, "pad"):
            if (net := new_nets.get(f"{ref}.{pad[1]}")) is not None and (on := find(pad, "net")):
                on[-1] = net
    right = max(k.at[0] for k in c.corners.values()) / NM + 20
    top = min(k.at[1] for k in c.corners.values()) / NM
    for n, p in enumerate(change.parts.values()):
        on = {k: net for k, net in p.pads.items() if net != NOTHING}
        spot = Placement(p.footprint, p.ref, p.value, right, top + 15 * n, 0.0, False, nets=on)
        nodes.append(place(library[p.footprint], spot))
    shutil.rmtree(to, ignore_errors=True)
    to.mkdir(parents=True)
    (to / "before.kicad_pcb").write_text(dumps(nodes) + "\n")
    rules = old.with_suffix(".kicad_pro").read_text()
    (to / "before.kicad_pro").write_text(rules.replace(f"{old.stem}.", "before."))
    _source(old, nodes, to / "inputs", {*change.parts})


def _source(old: Path, nodes: Node, to: Path, new: set[str]) -> None:
    """What the board to begin with is of: its circuit and footprints with the new parts, and
    what the old board's own source says of the rest, if it is there."""
    was = old.parent / "inputs"
    if (was / "board.py").is_file():
        shutil.copytree(was, to)
    else:
        to.mkdir()
        (to / "mechanical.json").write_text(json.dumps(importer.mechanical(nodes)))
    (to / "circuit.json").write_text(json.dumps(importer.circuit(nodes), indent=1))
    for name, lib in importer.footprints(nodes)[0].items():
        path = to / "footprints" / footprint_path(name)
        if not path.is_file():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(dumps(lib))


def _parted(c: Copper, new: dict[str, str], gone: set[int]) -> tuple[dict[int, str], set[int]]:
    """The strands that go over to another net with the pads in *new*, and those that go: from a
    pad that changes its net to one that does not."""
    net_of = {n: new.get(n.partition("~")[0], k.net) for n, k in c.corners.items()}
    touched = {c.corners[n].net for n, net in net_of.items() if net != c.corners[n].net}
    renamed, cut = {}, set(gone)
    for net in touched:
        mine = {n: s for n, s in enumerate(c.strands) if s.net == net and n not in gone}
        near: dict[tuple, set[tuple]] = defaultdict(set)
        for a, b in [s.ends for s in mine.values()] + [
            (a, b) for a, b, _ in c.joins.get(net, []) + c.runs.get(net, [])]:  # fmt: skip
            near[a].add(b)
            near[b].add(a)
        reach: dict[tuple, set[str]] = defaultdict(set)
        for pad in (j for j in near if j[0] == "pad"):
            todo, been = [pad], {pad}
            while todo:
                j = todo.pop()
                reach[j].add(net_of[pad[1]])
                more = {k for k in near[j] if k[0] != "pad"} - been
                been |= more
                todo += more
        on = {j: net if net in some else min(some) for j, some in reach.items()}
        on |= {j: net_of[j[1]] for j in near if j[0] == "pad"}
        for n, s in mine.items():
            a, b = (on.get(j, net) for j in s.ends)
            if a != b:
                cut.add(n)
            elif a != net:
                renamed[n] = a
    return renamed, cut


def _recut(board: Node, c: Copper, renamed: dict[int, str], cut: set[int]) -> Node:
    """The *board* less the strands that are *cut*, with those *renamed* on their other nets."""
    if not (renamed or cut):
        return copy.deepcopy(board)
    lines = {n: LineString([(x / NM, y / NM) for x, y in s.way]).buffer(1e-3)
             for n, s in enumerate(c.strands)}  # fmt: skip
    touched = {(c.strands[n].net, c.strands[n].layer) for n in renamed.keys() | cut}
    # A net of which a strand goes is drawn again from the strands that stay, on the same lines.
    out = Board()
    ended = {j for n, s in enumerate(c.strands) if n not in cut for j in s.ends}
    dead = {j for n in cut for j in c.strands[n].ends if j not in ended and j[0] == "via"}
    dead -= {j for pairs in c.joins.values() for a, b, _ in pairs for j in (a, b) if "pour" in (
        a[0], b[0])}  # fmt: skip
    moved = {j: renamed[n] for n in renamed for j in c.strands[n].ends if j[0] == "via"}
    nodes = []
    for node in copy.deepcopy(board):
        kind = str(node[0]) if isinstance(node, list) else ""
        if kind in ("segment", "arc") and (_net(node), str(find(node, "layer")[1])) in touched:  # type: ignore[index]
            line = _line(node)
            near = [n for n, area in lines.items() if (c.strands[n].net, c.strands[n].layer) == (
                _net(node), str(find(node, "layer")[1])) and area.intersects(line)  # type: ignore[index]
                and area.intersection(line).length > 2e-3]  # fmt: skip
            if not {*near} & (renamed.keys() | cut):
                nodes.append(node)
                continue
            width = float(find(node, "width")[1])  # type: ignore[index]
            for n in near:
                if n not in cut:
                    for part in _parts(line.intersection(lines[n])):
                        out.track(part[0], part[-1], width, renamed.get(n, _net(node)),
                                  c.strands[n].layer)  # fmt: skip
            continue
        if kind == "via":
            at = find(node, "at")
            assert at is not None
            place_ = round(float(at[1]) * NM), round(float(at[2]) * NM)
            j = next(("via", n) for n, v in enumerate(c.vias) if v.at == place_
                     and v.net == _net(node))  # fmt: skip
            if j in dead:
                continue
            if j in moved:
                find(node, "net")[-1] = moved[j]  # type: ignore[index]
        nodes.append(node)
    return [*nodes, *out.items]


def _line(node: Node) -> LineString:
    a, b = (find(node, k) for k in ("start", "end"))
    assert a is not None and b is not None
    return LineString([(float(a[1]), float(a[2])), (float(b[1]), float(b[2]))])


def _parts(line) -> Iterator[list[tuple[float, float]]]:
    for part in getattr(line, "geoms", [line]):
        if part.length > 2e-3:
            yield [(round(x, 6), round(y, 6)) for x, y in part.coords]


# The strands of a placement


@dataclass
class Told(Laid):
    """As ``Laid``, with what came of the written lines: *lost* has why one has no way, by its
    row."""

    lost: dict[int, str] = field(default_factory=dict)


class Added(Layer):
    def __init__(self, was: Paper, move: Move, poses: dict[str, Pose],
                 put: dict[str, XY] | None, change: Change, names: Names) -> None:  # fmt: skip
        super().__init__(was, move, poses, put)
        self.change, self.names = change, names
        self.out = Told(was)
        self.new = {*change.parts}

    def _known(self, name: str) -> str:
        """What the writer calls *name*, as the sheets have it: by its place."""
        if name not in self.names:
            return name
        at = self.names[name][1]
        some = {n: s.at for sheet in self.was.sheets.values() for n, s in sheet.spots.items()
                if s.kind in ("via", "point")}  # fmt: skip
        near = min(some, key=lambda n: math.dist(some[n], at), default="")
        return near if near and math.dist(some[near], at) < 5000 else name

    def _written(self) -> bool:
        for layer, sheet in self.sheets.items():
            for n, s in sheet.spots.items():
                if s.part in self.new or n.partition("~")[0] in self.change.pads:
                    self.changed[layer].add(s.net)
        todo, first = list(self.change.ways), set()
        start = self._state()
        while todo:
            self._state(start)
            self.out.lost = {}
            for way in todo:
                if (why := self._line(way)) is not None:
                    self.out.lost[way.row] = why
            lost = [w for w in todo if w.row in self.out.lost]
            # One that has no way may have one if it is laid before the others.
            if not lost or lost[0].row in first or lost[0] is todo[0]:
                break
            first.add(lost[0].row)
            todo = [lost[0], *(w for w in todo if w is not lost[0])]
        self.out.unjoined = {f"line {row}": why for row, why in self.out.lost.items()}
        if not self.out.lost:
            self._unwritten()
        return not self.out.lost

    def _unwritten(self) -> None:
        """Join each new pad that no line speaks of, going over nothing, if there is such a way."""
        rest = {*self.copper.rest.values()}
        pads = {n: s.net for sheet in self.sheets.values() for n, s in sheet.spots.items()
                if s.part in self.new and s.net not in rest}  # fmt: skip
        for pad in sorted(pads, key=natural):
            on, every = self._parts(pads[pad])
            if any(on.of(p) != on.of(pad) for p in every if not p.startswith("via")):
                self._line(Way(pads[pad], (pad, ANY), [Leg()], 0, ""))

    def _joined(self) -> None:
        """As for a move; and what of the new pads finds no way on one layer is given a via."""
        super()._joined()
        for net in [*self.out.unjoined]:
            on, pads = self._parts(net)
            parts = sorted(on.split(p for p in pads if not p.startswith("via")), key=len)
            for part in parts[:-1]:
                pad = min((p for p in part if p.split(".")[0] in self.new), default=None)
                if pad and self._line(Way(net, (pad, ANY), [Leg()], 0, "")) is None:
                    self.out.unjoined.pop(net, None)
            on, pads = self._parts(net)
            if len(left := on.split(p for p in pads if not p.startswith("via"))) > 1:
                self.out.unjoined[net] = self._apart(net, left)

    def _state(self, to: tuple | None = None) -> tuple:
        if to is None:
            return (*super()._state(), set(self.poured))
        self.poured = set(to[-1])
        return (*super()._state(to[:-1]), set(self.poured))

    def _line(self, way: Way) -> str | None:
        """Lay one written strand. If it has no way, why."""
        a, b = (self._known(e) for e in way.ends)
        for end, said in ((a, way.ends[0]), (b, way.ends[1])):
            if said in self.names and end == said:
                return f"{said} is gone with what is taken out"
        layers = [n for n, s in self.sheets.items() if a in s.spots]
        first = way.legs[0].layer
        if first:
            if first not in layers:
                return f"{way.ends[0]} is not on that layer"
            layers = [first]
        done, whys = [], []
        start = self._state()
        tries = [way]
        if way.legs == [Leg()]:  # nothing is said of its layers: a via or two may be in it
            tries += [replace(way, legs=[Leg(via=[]), Leg()]),
                      replace(way, legs=[Leg(via=[]), Leg(via=[]), Leg()])]  # fmt: skip
        straight = min((math.dist(self._spot(a).at, self._spot(e).at) for e in (
            [b] if any(b in x.spots for x in self.sheets.values()) else self._ends_of(way, a))),
            default=0.0)  # fmt: skip
        for one in tries:
            # A way with vias in it is looked for if there is no other, or that is a long way round.
            if done and min(done)[0] - self._track_of(start) < 2 * straight + VIA_COSTS:
                break
            for layer in layers:
                self._state(start)
                why = self._leg(one, 0, layer, a, b)
                if why is None:
                    far = self._track() + VIA_COSTS * (len(one.legs) - 1)
                    done.append((far, len(done), self._state()))
                elif one is way:
                    whys.append(why)
        if not done:
            self._state(start)
            return "; or ".join(dict.fromkeys(whys))
        self._state(min(done, key=lambda d: d[:2])[2])
        return None

    _ran: list[tuple[str, tuple[str, str]]]

    def _spot(self, name: str) -> Spot:
        return next(x.spots[name] for x in self.sheets.values() if name in x.spots)

    def _ends_of(self, way: Way, a: str) -> list[str]:
        """What else is of the net of *way*, and not joined to *a*."""
        on, pads = self._parts(way.net)
        return [p for p in pads if on.of(p) != on.of(a)]

    @staticmethod
    def _track_of(state: tuple) -> float:
        return sum(LineString(x.way).length for s in state[0].values() for x in s.lines)

    def _goal(self, way: Way, layer: str, a: str, b: str) -> Goal:
        sheet = self.sheets[layer]
        mine = {n for n, x in enumerate(sheet.lines) if x.net == way.net}
        if b.startswith(TRACK):
            keys = [{*s.way} for s in way.onto if s.layer == layer]
            old = {
                n
                for n in mine
                for way_ in keys
                if any(math.dist(p, q) < 5000 for p in sheet.lines[n].way[1:-1] for q in way_)
            }
            named = {frozenset(map(self._known, b.removeprefix(TRACK).split(" to ")))}
            return Goal((), {n for n in mine if frozenset(sheet.lines[n].ends) in named} or old)
        if b == ANY:
            on, _ = self._parts(way.net)
            return Goal({n for n, s in sheet.spots.items() if s.net == way.net
                         and s.kind != "point" and on.of(n) != on.of(a)},
                        {n for n in mine if on.of(sheet.lines[n].ends[0]) != on.of(a)})  # fmt: skip
        return Goal({b})

    def _leg(self, way: Way, k: int, layer: str, a: str, b: str) -> str | None:
        """Lay the *k*th leg of *way* and those after it, from *a* on *layer*."""
        if k == 0:
            self._ran = []
        leg = way.legs[k]
        if leg.via is None:
            goal = self._goal(way, layer, a, b)
            if not (b.startswith(TRACK) or b == ANY) and b not in self.sheets[layer].spots:
                return f"{way.ends[1]} is not on that layer"
            return self._run(way, leg, layer, a, goal)
        others = [n for n in self.sheets if n != layer]
        next_ = way.legs[k + 1].layer if k + 1 < len(way.legs) else ""
        if next_ and next_ not in others:
            return "it comes to its via on the layer that it is to go on on"
        done: list[tuple[float, int, tuple, list]] = []
        whys: list[str] = []
        start, ran = self._state(), list(self._ran)
        last = k + 2 >= len(way.legs)
        within = self._within(layer, way.net, a, leg.width)
        if last and k + 1 < len(way.legs):  # it has to come from there to the end as well
            some = [self._within(n, way.net, b, way.legs[k + 1].width)
                    for n in ([next_] if next_ else others)
                    if b in self.sheets[n].spots]  # fmt: skip
            within = within.intersection(shapely.union_all(some)) if some else within
        many = VIAS if last else VIAS // 3
        for at in islice(self._spots_for(leg, way.net, a, b, within), many):
            self._state(start)
            self._ran = list(ran)
            name = self._via(way.net, at)
            if name is None:
                continue
            why = self._run(way, leg, layer, a, Goal({name}))
            if why is None and k + 1 < len(way.legs):
                for to in [next_] if next_ else others:
                    if (why := self._leg(way, k + 1, to, name, b)) is None:
                        break
                why = why and f"after its via: {why}"
            # Every side has room: whether every gap has is asked of what is left.
            if why is None and (full := self._too_full(self._ran[len(ran) :])):
                why = f"there is too little room on its way: {'; '.join(full)}"
            if why is None:
                done.append((self._track(), len(done), self._state(), list(self._ran)))
                if len(done) == (1 if k else ENOUGH):
                    break
            else:
                whys.append(why)
        if not done:
            self._state(start)
            return max(set(whys), key=whys.count) if whys else (
                "there is no place for its via" + (f" {leg.via[0].text}" if leg.via else "")
            )  # fmt: skip
        _, _, state, self._ran = min(done, key=lambda d: d[:2])
        self._state(state)
        return None

    def _too_full(self, ran: list[tuple[str, tuple[str, str]]]) -> list[str]:
        """The gaps that the strands *ran* make too full."""
        out = []
        for layer, ends in ran:
            sheet = self.sheets[layer]
            of = {n for n, x in enumerate(sheet.lines) if x.ends == ends}
            near = {e for e in ends if e.startswith("via new")}
            out += [str(g) for g in sheet.gaps(near=near, of=of) if g.full]
        return out

    def _run(self, way: Way, leg: Leg, layer: str, a: str, goal: Goal) -> str | None:
        sheet = self.sheets[layer]
        wide = leg.width and round(leg.width * NM)
        new = Line(way.net, wide or self._wide(way.net), ("", ""), (), said=way.row > 0)
        by = [replace(p, names=tuple(map(self._known, p.names)),
                      others=tuple(map(self._known, p.others))) for p in leg.by]  # fmt: skip
        for p in by:
            for n in (p.names, p.others):
                if n and not any(x in sheet.spots for x in n):
                    return f"'{p.text}': that is not on this layer, and is not passed there"
        by = [replace(p, names=tuple(n for n in p.names if n in sheet.spots),
                      others=tuple(n for n in p.others if n in sheet.spots))
              for p in by]  # fmt: skip
        found = lead(sheet, new, {a}, goal, by, sure=len(way.legs) == 1)
        if found is None:
            called = {self._known(n): n for n in self.names}
            return why_not(sheet, new, {a}, goal, by, called)
        out = sheet.with_(new, found, self._name())
        self.sheets[layer] = out
        self.changed[layer].add(way.net)
        self._ran.append((layer, out.lines[-1].ends))
        return None

    def _wide(self, net: str) -> int:
        """As wide as the net's other tracks mostly are, or else as the rules have them."""
        some = [x.width for s in self.was.sheets.values() for x in s.lines if x.net == net]
        return max(set(some), key=lambda w: (some.count(w), w)) if some else self.track

    track = NM // 5

    def _via(self, net: str, at: XY) -> str | None:
        """Put a via there, if it is clear and every gap about it has room."""
        size, on = round(self.size * NM), tuple(self.sheets)
        if not self._clear(net, at, size, on):
            return None
        name = self._name("via new")
        spot = spot_of(name, net, at, Point(at).buffer(size / 2), self.copper)
        for layer in on:
            sheet = self.sheets[layer]
            sheet = sheet.again(spots=sheet.spots | {name: spot})
            if _crowded(sheet, name, net):
                return None
            self.sheets[layer] = sheet
        self.vias[name] = net, at, size, on
        self.poured.add(name)  # it stays, though only one strand may end at it
        return name

    size = 0.6

    def _within(self, layer: str, net: str, a: str, wide: float | None) -> BaseGeometry:
        """Where a strand of *net* can come to from *a* on *layer*."""
        sheet = self.sheets[layer]
        line = Line(net, round(wide * NM) if wide else self._wide(net), ("", ""), ())
        return shapely.union_all([shapely.Polygon([sheet.plane.at[i] for i in t])
                                  for t in sheet.reach(line, a)])  # fmt: skip

    def _spots_for(self, leg: Leg, net: str, a: str, b: str, within: BaseGeometry) -> Iterator[XY]:
        """Where a via may be tried, the likeliest first: off the tracks that are there, and by
        what it is said to be by, or else no detour."""
        spots = {n: s for sheet in self.sheets.values() for n, s in sheet.spots.items()}
        start = spots[a].at
        end = spots[b].at if b in spots else start
        about = [spots[self._known(n)].at for r in leg.via or () for n in _pads(r.what, spots)
                 if self._known(n) in spots] or [start, end]  # fmt: skip
        lo, hi = np.min(about, axis=0) - VIA_REACH, np.max(about, axis=0) + VIA_REACH
        x, y = (v.ravel() for v in np.meshgrid(*(np.arange(p, q, GRID) for p, q in zip(
            lo, hi, strict=True))))  # fmt: skip
        far = 1.5 * np.hypot(x - start[0], y - start[1]) + np.hypot(x - end[0], y - end[1])
        if leg.via:
            far += np.min([np.hypot(x - p, y - q) for p, q in about], axis=0)
        gap = self.copper.rules.clearance(net) if self.copper.rules else 0.0
        size = round(self.size * NM)
        tracks = shapely.union_all([LineString(s.way).buffer(s.width / 2) for s in (
            self.copper.strands) if s.net != net])  # fmt: skip
        can = shapely.contains_xy(within, x, y)
        x, y, far = x[can], y[can], far[can]
        near = shapely.distance(shapely.points(x, y), tracks) < size / 2 + gap
        # Some that are far from each other come first, since near ones fail alike.
        tidy: list[XY] = []
        for apart, most in ((2.0 * NM, VIAS // 3), (0.4 * NM, VIAS)):
            for n in np.lexsort((far, near)).tolist():
                at = int(x[n]), int(y[n])
                if (
                    all(math.dist(p, at) > apart for p in tidy)
                    and all(self._stands(r, at, spots) for r in leg.via or ())
                    and self._clear(net, at, size, tuple(self.sheets))
                ):
                    tidy.append(at)
                    yield at
                    if len(tidy) >= most:
                        break

    def _stands(self, r: Relation, at: XY, spots: dict[str, Spot]) -> bool:
        some = [spots[self._known(n)] for n in _pads(r.what, spots) if self._known(n) in spots]
        if not some:
            return False
        boxes = [s.shape.bounds if s.shape is not None else (*s.at, *s.at) for s in some]
        if r.how == "near":
            far = min(math.dist(s.at, at) for s in some) / NM
            return r.least <= far <= (r.within or VIA_REACH / NM)
        return stands(r.how, (*at, *at), boxes if r.how == "between" else [_round(boxes)])

    # The ground

    def _grounds(self) -> list[str]:
        """The pads of new parts on a net that has the rest of a layer, on that or another, but
        for those that go through the board or have a line of their own."""
        poured = {*self.copper.rest.values()}
        said = {e for w in self.change.ways for e in w.ends}
        return sorted({n for sheet in self.sheets.values() for n, s in sheet.spots.items()
                       if s.part in self.new and s.net in poured and n not in said
                       and sum(n in x.spots for x in self.sheets.values()) == 1},
                      key=natural)  # fmt: skip

    def _own_vias(self) -> None:
        pads = [p for p in self._grounds() if p not in self.own]
        super()._own_vias()
        kept = dict(self.out.unjoined)
        mine, self.own = self.own, []
        for pad in pads:
            before = set(self.vias)
            self.own = [pad]
            super()._own_vias()
            self.poured |= self.vias.keys() - before
        self.own, self.out.unjoined = mine, kept  # without one the pour of its layer has to do
        self.poured |= self.vias.keys() - self.was.vias.keys()

    def _parted(self) -> list[tuple[int, list[str], str]]:
        out = super()._parted()
        # What is left alone by the pour of its own layer needs a via to that of the other.
        by_via = {e for sheet in self.sheets.values() for x in sheet.lines
                  if any(y.startswith("via") for y in x.ends) for e in x.ends}  # fmt: skip
        poured = {n for p in self.copper.pieces for n in p.pads}
        alone = [(0, [n], "it is in none") for n in self._grounds() if n not in poured]
        for _, group, why in out + alone:
            for pad in group:
                if pad.split(".")[0] in self.new and not {*group} & by_via and not any(
                    n.startswith("via") for n in group):  # fmt: skip
                    net = self._net(pad)
                    self.out.unjoined[net] = (f"{pad} is cut off from the pour of {net}, and there "
                                              f"is no place for a via by it: {why}")  # fmt: skip
        return out


def _crowded(sheet: Sheet, name: str, net: str) -> bool:
    """Whether the strands that go by the thing *name* have too little room on a side to it."""
    i, none = sheet.number[name], Line(net, 0, ("", ""), ())
    for c, some in sheet.sides.items():
        a, b = (sheet.spots[sheet.names[n]] for n in c)
        if i in c and a.shape is not None and b.shape is not None and "edge" not in (
            a.kind, b.kind) and sheet._over(*c, [n for n, _ in some], none):  # fmt: skip
            return True
    return False


def _pads(what: tuple[str, ...], spots: dict[str, Spot]) -> list[str]:
    """The corners that names of parts or corners stand for."""
    return [m for n in what for m in ([n] if n in spots or ":" in n else
                                      [k for k, s in spots.items() if s.part == n])]  # fmt: skip


def _round(boxes: list[tuple]) -> tuple:
    a = np.array(boxes)
    return (*a[:, :2].min(axis=0), *a[:, 2:].max(axis=0))


def stands(how: str, box: tuple, others: list[tuple]) -> bool:
    """Whether the *box* is above, below, left or right of the one other, or between two."""
    if how == "between":
        a, b = (Polygon([(x0, y0), (x1, y0), (x1, y1), (x0, y1)]) for x0, y0, x1, y1 in (
            others[0], others[-1]))  # fmt: skip
        middle = Point((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)
        return (
            a.union(b).convex_hull.covers(middle) and not a.covers(middle) and not b.covers(middle)
        )
    x0, y0, x1, y1 = others[0]
    return {"above": box[3] <= y0, "below": box[1] >= y1, "left of": box[2] <= x0,
            "right of": box[0] >= x1}[how]  # fmt: skip


# Where the parts go


class Adder(Solver):
    """The solver of part B, for a board that new parts come to and nothing else happens to."""

    def __init__(self, folder: Path, name: str, change: Change, names: Names) -> None:
        self.change, self.names = change, names
        self.new = [*change.parts]
        move = Move(name, folder, (0, 0), (), (-1, -1, -1, -1), OTHERS + len(self.new))
        super().__init__(move)
        self.must = {*self.new}
        Added.size = via_of(folder / "before.kicad_pcb")[0]
        Added.track = _track_of(folder / "before.kicad_pro")
        for ref in self.new:
            self.before[ref] = None

    def _keeper(self) -> _Keeper:
        inputs = self.move.start / "inputs"
        source = inputs / "board.py"
        board = (runpy.run_path(str(source))["board"] if source.is_file()
                 else Board.from_inputs(inputs))  # fmt: skip
        poses = {r: Pose(Length(x), Length(y), int(turn), on == "B.Cu")
                 for r, (x, y, turn, on) in self.paper.copper.poses.items()}  # fmt: skip
        circuit = {p.ref: p.footprint for p in board.circuit.parts()}
        seats = Layout({r: Seat(poses[r], f) for r, f in circuit.items()})
        k = _Keeper(seats, board.circuit, board.library, board.extent,
                    canonical(board.statements()), board.edge(), tuple(board.fixed), board.held,
                    follow=False)  # fmt: skip
        k.poses = {r: k.poses.get(r) or poses[r] for r in circuit}
        for r in circuit:
            k.units.setdefault(r, (r,))
        return k

    def _paper(self) -> Paper:
        """The board, with each new pad on a net that has the rest of a layer told of as joined: by
        that pour, or by a via to it."""
        out = Paper.of(load(self.move.start / "before.kicad_pcb"))
        c = out.copper
        for n in self._grounds(c):
            other = next((p for x in c.pieces if x.net == c.corners[n].net for p in x.pads), None)
            out.held += [(n, other)] if other else []
        return out

    def _grounds(self, c: Copper) -> list[str]:
        return [n for n, k in c.corners.items() if k.net in c.rest.values() and (
            k.part in self.new or n.partition("~")[0] in self.change.pads)]  # fmt: skip

    def lay(self, poses: dict[str, Pose], put: dict[str, XY]) -> Laid:
        """The strands, with each new pad in the piece of pour that it comes down in."""
        c = self.paper.copper
        pieces, joins = [*c.pieces], {net: [*some] for net, some in c.joins.items()}
        now = self.paper.moved(poses, self.move)
        for n in self._grounds(c):
            for layer in c.corners[n].shapes:
                shape = (now[layer].get(n) or self.paper.sheets[layer].spots[n]).shape
                near = [(p.shape.distance(shape), m) for m, p in enumerate(c.pieces)
                        if (p.net, p.layer) == (c.corners[n].net, layer) == (
                            c.rest.get(layer), layer)]  # fmt: skip
                if near and min(near)[0] < BESIDE:
                    m = min(near)[1]
                    pieces[m] = replace(pieces[m], pads=pieces[m].pads | {n: _spoke(c, m)})
                    joins.setdefault(c.corners[n].net, []).append(
                        (("pad", n), ("pour", m), layer))  # fmt: skip
        paper = replace(self.paper, copper=replace(c, pieces=pieces, joins=joins))
        return Added(paper, self.move, poses, put, self.change, self.names).run()

    # What is said of the places

    def _box(self, name: str, poses: dict[str, Pose]) -> list[tuple]:
        """The outlines of what *name* is: a part, one of its pads, or a via."""
        ref, _, number = name.partition(".")
        if name in self.names:
            x, y = self.names[name][1]
            return [(x, y, x, y)]
        if ref not in poses:
            return []
        if not number:
            t = _turned(self.k.shapes[ref], poses[ref].rot, poses[ref].back)
            return [_moved(t.box, poses[ref].x.nm, poses[ref].y.nm)]
        return [(*at, *at) for at in self._at(name, poses)]

    def _at(self, name: str, poses: dict[str, Pose]) -> list[XY]:
        """The middles of the pad *name*, or of each pad of a part."""
        if name in self.names:
            return [self.names[name][1]]
        ref, _, number = name.partition(".")
        if ref not in poses:
            return []
        p = poses[ref]
        t = _turned(self.k.shapes[ref], p.rot, p.back)
        return [(x + p.x.nm, y + p.y.nm) for n, x, y in t.pads
                if not number or n == number.partition("~")[0]]  # fmt: skip

    def off(self, ref: str, r: Relation, poses: dict[str, Pose]) -> float:
        """How far, in millimetres, what *r* says of *ref* is from being so: 0 if it is."""
        mine = self._box(ref, poses)[0]
        if r.how == "near":
            # Of its pads the one on the same net is meant, if there is one.
            pads = [p for p in self._at(ref, poses)]
            net = self._net_of(r.what[0])
            same = [at for n, x, y in _turned(self.k.shapes[ref], poses[ref].rot, False).pads
                    if net and str(self.k.nets[ref].get(n)) == net
                    for at in [(x + poses[ref].x.nm, y + poses[ref].y.nm)]]  # fmt: skip
            far = min((math.dist(p, q) for p in same or pads
                       for q in self._at(r.what[0], poses)), default=0) / NM  # fmt: skip
            return max(far - (r.within or math.inf), r.least - far, 0.0)
        if r.how == "facing":
            return self._facing(ref, r, poses)
        boxes = [b for n in r.what for b in self._box(n, poses)]
        return 0.0 if not boxes or stands(r.how, mine, boxes) else 1.0

    def _facing(self, ref: str, r: Relation, poses: dict[str, Pose]) -> float:
        """Whether of the pads of *ref* none is further to that side, or nearer to that thing."""
        ((x, y), *_), every = self._at(r.pad, poses), self._at(ref, poses)
        to = r.what[0]
        if to in ("up", "down", "left", "right"):
            i, sign = (1 if to in ("up", "down") else 0), (-1 if to in ("up", "left") else 1)
            return 0.0 if all(sign * (p[i] - (x, y)[i]) < 1000 for p in every) else 1.0
        near = self._at(to, poses)
        far = [min(math.dist(p, q) for q in near) for p in every]
        return 0.0 if min(math.dist((x, y), q) for q in near) <= min(far) + 1000 else 1.0

    def _net_of(self, name: str) -> str:
        ref, _, number = name.partition(".")
        return str(self.k.nets[ref].get(number)) if number and ref in self.k.nets else ""

    def said(self, ref: str) -> list[Relation]:
        return self.change.places.get(ref, [])

    def given_up(self, poses: dict[str, Pose]) -> list[tuple[str, str]]:
        """What does not hold that held on the old board, or is written."""
        was = getattr(self, "_was_given_up", None)
        if was is None:
            old = {r: p for r, p in self.start.items() if r not in self.new}
            was = self._was_given_up = {*self._of_source(old)}
        out = [x for x in self._of_source({r: p for r, p in poses.items() if r not in self.new})
               if x not in was]  # fmt: skip
        return out + [(ref, r.text) for ref in self.new for r in self.said(ref)
                      if self.off(ref, r, poses) > 1e-6]  # fmt: skip

    def breaks(self, ref: str) -> list[str]:
        return super().breaks(ref) if ref in self.k.asks else []  # nothing is said of it

    def _of_source(self, poses: dict[str, Pose]) -> list[tuple[str, str]]:
        return super().given_up(poses)

    def holds(self, poses: dict[str, Pose]) -> bool:
        return super().holds(poses) and all(
            self.off(ref, r, poses) < 1e-6 for ref in self.new for r in self.said(ref) if r.must
        )

    def rank(self, one: Try) -> Rank:
        poses = {**self.start, **dict(one.poses)}
        some = [r for r in self.moved(poses) if r not in self.new]
        far = sum(math.dist((poses[r].x.nm, poses[r].y.nm),
                            (self.start[r].x.nm, self.start[r].y.nm))
                  for r in some) / NM  # fmt: skip
        far += sum(self.wires(r, poses) for r in self.new)
        return self.harm(poses), len(self.given_up(poses)), len(some), round(far, 3)

    def wires(self, ref: str, poses: dict[str, Pose]) -> float:
        """About how much track the part *ref* needs, in millimetres: from each of its pads to the
        nearest of the same net, or what a line has it go to; and the way back of a capacitor."""
        out, rest = 0.0, {*self.paper.copper.rest.values()}
        lines = {a: b for w in self.change.ways for a, b in (w.ends, w.ends[::-1])}
        for number, net in self.k.nets[ref].items():
            if net is None or str(net) in rest:
                continue
            name = f"{ref}.{number}"
            to = [lines[name]] if self._at(lines.get(name, ""), poses) else [
                f"{r}.{n}" for r in poses for n, other in self.k.nets[r].items()
                if other is not None and str(other) == str(net) and r != ref]  # fmt: skip
            out += min((math.dist(p, q) for p in self._at(name, poses) for t in to
                        for q in self._at(t, poses)), default=0) / NM  # fmt: skip
        # Of a capacitor, how far its ground is from that of the part it is said to be near.
        ground = self.move.ground
        for to in (n.split(".")[0] for r in self.said(ref) if r.how == "near" for n in r.what):
            if self.pins.get(ref) and to in poses:
                grounds = [[p for _, p in self._pads(o, poses[o], ground)] for o in (ref, to)]
                out += min((math.dist(p, q) for p in grounds[0] for q in grounds[1]), default=0
                           ) / NM  # fmt: skip
        return out

    # Placements to begin with

    def spots(self, ref: str, poses: dict[str, Pose], fixed: set[str]
              ) -> list[tuple[float, Pose, frozenset[str]]]:  # fmt: skip
        """Places for the new part *ref* with the others at *poses*: what each costs, and which
        parts, none of them *fixed*, have to make way for it."""
        k, x0y0 = self.k, self.k.board
        by = [at for r in self.said(ref) if r.how != "facing" for n in r.what
              for at in self._at(n, poses)]  # fmt: skip
        nets_ = {str(n) for n in k.nets[ref].values() if n is not None} - {
            *self.paper.copper.rest.values()}  # fmt: skip
        by = by or [at for r in poses if r != ref for n, net in k.nets[r].items()
                    if str(net) in nets_ for at in self._at(f"{r}.{n}", poses)]  # fmt: skip
        by = by or [((x0y0[0] + x0y0[2]) // 2, (x0y0[1] + x0y0[3]) // 2)]
        xs, ys = np.array(by).T
        lo = max(xs.min() - REACH, x0y0[0]), max(ys.min() - REACH, x0y0[1])
        hi = min(xs.max() + REACH, x0y0[2]), min(ys.max() + REACH, x0y0[3])
        gx, gy = (a.ravel() for a in np.meshgrid(np.arange(lo[0], hi[0], GRID),
                                                 np.arange(lo[1], hi[1], GRID)))  # fmt: skip
        out = []
        turns = {_turned(k.shapes[ref], rot, False): rot for rot in (270, 180, 90, 0)}
        for turned, rot in sorted(turns.items(), key=lambda t: t[1]):  # one that is round has one
            box = turned.box
            ok = (gx + box[0] >= lo[0]) & (gx + box[2] <= hi[0]) & (gy + box[1] >= lo[1]) & (
                gy + box[3] <= hi[1])  # fmt: skip
            over: list[tuple[str, np.ndarray]] = []
            gap = np.full(len(gx), np.inf)  # how far it is from the nearest other part
            for o in poses:
                if o == ref:
                    continue
                b = self._box(o, poses)[0] if o not in k.held else k._outer_box(o)
                hit = (gx + box[2] > b[0]) & (gx + box[0] < b[2]) & (gy + box[3] > b[1]) & (
                    gy + box[1] < b[3])  # fmt: skip
                off = np.max([b[0] - gx - box[2], gx + box[0] - b[2], b[1] - gy - box[3],
                              gy + box[1] - b[3]], axis=0)  # fmt: skip
                gap = np.minimum(gap, np.where(hit, np.inf, off))
                if o in fixed:
                    ok &= ~hit
                elif hit.any():
                    over.append((o, hit))
            some = np.flatnonzero(ok)
            near = np.min([np.hypot(gx[some] - x, gy[some] - y) for x, y in by], axis=0)
            for n in some[np.argsort(near, kind="stable")][:1200].tolist():
                pose = Pose(Length(int(gx[n])), Length(int(gy[n])), rot, False)
                now = {**poses, ref: pose}
                broken = [r for r in self.said(ref) if self.off(ref, r, now) > 1e-6]
                if any(r.must for r in broken):
                    continue
                out_ = frozenset(o for o, hit in over if hit[n])
                cost = self.wires(ref, now) + BROKEN * len(broken) + MAKES_WAY * len(out_)
                cost += max(0.0, SPARE - gap[n] / NM) + 4 * max(0.0, 0.5 - gap[n] / NM)
                out.append((cost, pose, out_))
        out.sort(key=lambda t: (t[0], str(t[1])))
        kept: list[tuple[float, Pose, frozenset[str]]] = []
        for cost, pose, makes_way in out:
            if any(q.rot == pose.rot and o == makes_way and math.dist(
                (q.x.nm, q.y.nm), (pose.x.nm, pose.y.nm)) < APART for _, q, o in kept):  # fmt: skip
                continue
            others = set(poses) - {ref} - makes_way
            if len(makes_way) <= OTHERS and self._clear(ref, pose, others, poses):
                kept.append((cost, pose, makes_way))
                if len(kept) == PLACES:
                    break
        return kept

    def _clear(self, ref: str, pose: Pose, of: set[str], poses: dict[str, Pose]) -> bool:
        was, self.k.poses = self.k.poses, {**poses, ref: pose}
        try:
            return clear(self.k, ref, pose, of)
        finally:
            self.k.poses = was

    def firm(self) -> set[str]:
        """What does not make way for a new part: what is held, and what is much larger than all
        of the new ones, or has a place at an edge."""

        def size(r: str) -> int:
            x0, y0, x1, y1 = self.k.shapes[r].box
            return (x1 - x0) * (y1 - y0)

        most = 2 * max(map(size, self.new), default=0)
        return {r for r in self.k.poses if r in self.k.held or size(r) > most
                or any(s.against for s in self.k.asks.get(r, []))} - {*self.new}  # fmt: skip

    def all_begun(self, pool: ProcessPoolExecutor) -> list[tuple[list[Try], str]]:
        old = {r: p for r, p in self.start.items() if r not in self.new}
        if not self.new:
            return [([Try(())], "")]
        firm, out, self.nowhere = self.firm(), [], ""
        orders = [*islice(permutations(self.new), 24)]
        after = [o for o in orders if all(o.index(n.split(".")[0]) <= o.index(ref) for ref in o
                 for r in self.said(ref) for n in r.what if n.split(".")[0] in o)]  # fmt: skip
        for order in (after or orders)[:6]:
            some: list[tuple[float, dict[str, Pose], frozenset[str]]] = [(0.0, old, frozenset())]
            for ref in order:
                more = []
                for cost, poses, gone in some:
                    left = {r: p for r, p in poses.items() if r not in gone}
                    more += [
                        (cost + c, {**left, ref: pose, **{r: poses[r] for r in gone}}, gone | o)
                        for c, pose, o in self.spots(ref, left, firm | {*order} - {ref})
                    ]
                if not more:
                    self.nowhere = ref
                    break
                some = sorted(more, key=lambda t: t[0])[: PLACES * 2]
            else:
                for _, poses, gone in some:
                    if len(gone) <= OTHERS:
                        out += self._with(poses, gone)
        return [(out[: MOST // 2], self.nowhere)]

    def _with(self, poses: dict[str, Pose], gone: frozenset[str]) -> list[Try]:
        """The placement with what makes way in the nearest places to where it was."""
        new = tuple((r, poses[r]) for r in self.new)
        if not gone:
            return [Try(tuple(sorted(new)))] if self.holds({**self.start, **dict(new)}) else []
        was, self.start = self.start, {**self.start, **dict(new)}
        try:
            out = []
            for order in islice(permutations(sorted({self.k.units[r] for r in gone})), 3):
                if (one := self.place(order, ())) is not None:
                    every = {**dict(new), **dict(one.poses)}
                    # A row moves as one, and may be more than may.
                    if len(every) - len(new) <= OTHERS and self.holds({**was, **every}):
                        out.append(Try(tuple(sorted(every.items())), (), order))
            return out
        finally:
            self.start = was

    def turned(self, one: Try) -> Iterator[Try]:
        for new in super().turned(one):
            was = dict(one.poses)
            if any(_turned(self.k.shapes[r], p.rot, p.back) != _turned(
                self.k.shapes[r], was[r].rot, was[r].back) for r, p in new.poses):  # fmt: skip
                yield new

    def after(self, one: Try, laid: Laid) -> list[Try]:
        return self.shifted(one, laid) if laid.gaps else []


def _spoke(c: Copper, piece: int) -> str:
    some = [how for how in c.pieces[piece].pads.values() if how != "solid"]
    return max(set(some), key=some.count) if some else "0.5"


def _track_of(rules: Path) -> int:
    said = json.loads(rules.read_text())
    one = next(c for c in said["net_settings"]["classes"] if c["name"] == "Default")
    return round(one["track_width"] * NM)
