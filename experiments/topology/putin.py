"""A change, put into a finished board: where the parts go, and how all then runs.

``begin`` writes the old board with the new parts beside it, the pads that change on their new
nets, the pours that are asked for, and what is taken out gone. ``Adder`` is part B's solver on
that: a new part has to move from beside the board to where the writer wants it, as one that is
there from where it was. ``Added`` lays the strands of one placement, the written ones first.
"""

from __future__ import annotations

import copy
import json
import math
import shutil
from collections import defaultdict
from collections.abc import Container, Iterator
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field, replace
from itertools import islice, permutations
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import shapely
from change import ANY, NOTHING, TRACK, Change, Edge, Leg, Pass, Relation, Way
from copper import NM, XY, Copper, load, read
from edges import FACES, OF_EDGE, SIDES, Stood, body, by_edge, faces, front, inset, made_for, needs
from given import pinned
from lay import Laid, Layer
from lead import Goal, lead, why_not
from make import via_of
from move import MOST, Rank, Solver, Try, clear
from nets import nets
from paper import Move, Paper, Shift, source
from plan import taut
from redraw import ASKED, outline
from shapely.geometry import LineString, Point, Polygon
from shapely.geometry.base import BaseGeometry
from sketch import Line, Sheet, Spot, _necked, spot_of
from topology import _names

from pkidl import Board, importer
from pkidl.circuit import natural
from pkidl.fill import _layers, _net, _pad_shape, _slit
from pkidl.footprint import Placement, footprint_path, place
from pkidl.importer import _property
from pkidl.intent import Edge as Rim
from pkidl.intent import Rules, canonical
from pkidl.keep import _Keeper
from pkidl.layout import Layout, Seat
from pkidl.measure import filled
from pkidl.placement import Pose, _moved, _turned
from pkidl.sexpr import Node, Sym, dumps, find, find_all, num, parse
from pkidl.units import Length

OTHERS = 5  # how many parts that are there may move
GRID = NM // 4  # where a new part is looked a place for
REACH = 25 * NM  # how far from what it is placed by, or joined to
PLACES = 6  # how many places of each new part are gone on with
APART = 0.75 * NM  # which are so far from each other
HOME = 5.0  # a millimetre off the place that a part is to keep, as so much track
MAKES_WAY = 4.0  # millimetres: what it costs a place that a part there has to move
SPARE = 1.5  # millimetres that are left about a new part, if it costs no more track than that
BROKEN = 10.0  # and that something preferred is given up
BESIDE = 1 * NM  # a pad so near to a piece of pour will be in it
VIA_COSTS = 3 * NM  # a via that is chosen is worth so much track
MOST_VIAS = 60  # and how many altogether for one strand
WHYS = 4  # how often it is looked for what is in the way of one strand: that takes longest
VIAS, ENOUGH = 40, 4  # how many places of a via are tried, and how many that do are compared
VIA_REACH = 3 * NM  # how far from what a via is by it may be

SCALES = 1.0, 0.75, 0.5, 0.35  # how much of the width that is asked for a strand may do with
LONG = 1.5  # times as long as it could be, and
MORE = 3 * NM  # so much more, a strand is told of, and others are asked to give way to it
ORDERS = 3  # how many more orders of laying the strands are tried, to have none so long

Names = dict[str, tuple[str, XY]]  # what the writer calls each via and point: its net and place
Olds = dict[str, tuple[XY, float]]  # the middle of the pads of a part that is there, and its turn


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
    out = change.removed.keys() | {r for r, p in change.parts.items() if p.instead}
    nodes = [n for n in nodes if not (isinstance(n, list) and n[0] == "footprint"
                                      and _property(n, "Reference") in out)]  # fmt: skip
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
    if change.areas:
        nodes = _repoured(nodes, c, change)
    shutil.rmtree(to, ignore_errors=True)
    to.mkdir(parents=True)
    (to / "before.kicad_pcb").write_text(dumps(nodes) + "\n")
    rules = old.with_suffix(".kicad_pro").read_text()
    (to / "before.kicad_pro").write_text(rules.replace(f"{old.stem}.", "before."))
    _source(old, nodes, to / "inputs", {*change.parts})


def _repoured(nodes: Node, c: Copper, change: Change) -> Node:
    """The board *nodes* with the pours that are asked for in place of what they change. A new one
    has the fill of the old, if there was one, and a line from each of its pads to the next, which
    says what it joins: its outline is drawn once the parts have their places
    (``redraw.poured``)."""
    assert c.rules is not None
    out, like, had = [], None, defaultdict(list)
    for node in nodes:
        if isinstance(node, list) and node[0] == "zone" and find(node, "keepout") is None:
            key, area = (_net(node), _layers(node)[0]), outline(node)
            if c.rest.get(key[1]) != key[0]:
                like = like or node
                of = [k for k, a in enumerate(change.areas) if (a.net, a.layer) == key and any(
                    n in c.corners and area.intersects(_mm(c.corners[n].shapes[key[1]]))
                    for n in a.olds)]  # fmt: skip
                if of:
                    had[of[0]] += [ring.buffer(0) for _, ring in filled(node)]
                    continue
        out.append(node)
    at: dict[str, list[tuple[list[str], BaseGeometry]]] = defaultdict(list)
    for fp in find_all(nodes, "footprint"):
        for pad in find_all(fp, "pad"):
            at[f"{_property(fp, 'Reference')}.{pad[1]}"].append((_layers(pad), _pad_shape(fp, pad)))
    for k, a in enumerate(change.areas):
        if not a.pads:
            continue
        pads = [shapely.union_all([s for on, s in at[p.partition("~")[0]] if a.layer in on])
                for p in a.pads]  # fmt: skip
        way = LineString([p.centroid for p in pads]) if len(pads) > 1 else pads[0]
        gap = c.rules.clearance(a.net) / NM
        new = Board()
        new.zone(a.net, a.layer, _slit(way.buffer(0.1)), clearance=gap, thermal_gap=gap, priority=1,
                 solid=like is None)  # fmt: skip
        (zone,) = new.items
        if like is not None:
            ring = find(zone, "polygon")
            zone[:] = [n for n in copy.deepcopy(like) if not (isinstance(n, list) and str(n[0]) in (
                "filled_polygon", "uuid", "name", "polygon"))]  # fmt: skip
            find(zone, "net")[-1], find(zone, "layer")[1] = a.net, a.layer  # type: ignore[index]
            zone.append(ring)
        off = [_mm(c.corners[n].shapes[a.layer]).buffer(2 * gap) for n in a.olds - {*a.pads}
               if n in c.corners and c.corners[n].part in c.poses]  # fmt: skip
        fill = shapely.union_all(had[k]).difference(shapely.union_all(off))
        fill = max(shapely.get_parts(shapely.union_all([fill, *pads, way]).buffer(1e-2)),
                   key=lambda p: p.area)  # fmt: skip
        zone += [[Sym("name"), f"{ASKED}{k}"], [Sym("filled_polygon"), [Sym("layer"), a.layer], [
            Sym("pts"), *([Sym("xy"), num(x), num(y)] for x, y in _slit(fill))]]]  # fmt: skip
        out.append(zone)
    return out


def _mm(shape: BaseGeometry) -> BaseGeometry:
    return shapely.transform(shape, lambda c: c / NM)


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
        self.widths = {n: round(w * NM) for n, w in change.wide.items()}
        self.asked: dict[tuple[str, XY], list[Relation]] = {}  # what is said of each new via
        self.scale = 1.0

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
        """Lay what is written, and with it what has to be chosen. The order is that of the file,
        and then what comes apart. What has no way in that is laid before the others, until all
        have one; and then so is what has a long way, if all of it is the better for it."""
        for layer, sheet in self.sheets.items():
            for n, s in sheet.spots.items():
                if s.part in self.new or n.partition("~")[0] in self.change.pads:
                    self.changed[layer].add(s.net)
        self.changed[next(iter(self.sheets))] |= self.change.touched
        start, order, firsts = self._state(), [*self.change.ways], set()

        def tried(todo: list[Way | str]) -> tuple:
            self._state(start)
            self._all(todo)
            long = self._long() if not self.out.lost else []
            far = self._track() + VIA_COSTS * sum(n.startswith("via new") for n in self.vias)
            worth = len(self.out.lost), len(self.out.unjoined), sum(by for by, _ in long) + far
            return worth, self._state(), dict(self.out.lost), dict(self.out.narrow), long, todo

        def before(first: Way | str, todo: list[Way | str]) -> list[Way | str]:
            return [first, *(w for w in todo if w is not first and w != first)]

        best = tried([*order])
        while lost := best[2]:
            first = next(w for w in best[5] if isinstance(w, Way) and w.row in lost)
            if first.row in firsts or first is best[5][0]:
                break
            firsts.add(first.row)
            now = tried(before(first, best[5]))
            best = now if now[0] < best[0] or now[2].keys() - firsts else best
        for _ in range(ORDERS):
            long = next((w for _, w in best[4] if str(w) not in firsts), None)
            if best[2] or long is None:
                break
            firsts.add(str(long))
            now = tried(before(long, best[5]))
            best = min(best, now, key=lambda b: b[0])
        self._state(best[1])
        self.out.lost, self.out.narrow = best[2:4]
        if self.out.lost:
            self.out.unjoined = {f"line {row}": why for row, why in self.out.lost.items()}
        return not self.out.lost

    def _all(self, todo: list[Way | str]) -> None:
        """Lay all of *todo* in its order, a net by its name, and then what is left."""
        self.out.lost, self.out.narrow, self.out.unjoined = {}, {}, {}
        for way in todo:
            if isinstance(way, str):
                self._joined({way})
            elif (why := self._line(way)) is not None:
                self.out.lost[way.row] = why
        if not self.out.lost:
            self._unwritten()
            self._joined()

    def _long(self) -> list[tuple[float, Way | str]]:
        """Each strand laid here that is much longer than it could be: by how much, and what it is
        laid for."""
        out: list[tuple[float, Way | str]] = []
        for sheet in self.sheets.values():
            for n, x in enumerate(sheet.lines):
                if x.fresh and (far := taut(sheet, n)) > MORE:
                    could, _ = least(sheet, x)
                    if far > LONG * could + MORE:
                        way = next((w for w in self.change.ways if w.row == x.said), x.net)
                        out.append((far - could, way))
        return sorted(out, key=lambda o: -o[0])

    def _unwritten(self) -> None:
        """Join each new pad that no line speaks of, going over nothing, if there is such a way."""
        rest = {*self.copper.rest.values()}
        pads = {n: s.net for sheet in self.sheets.values() for n, s in sheet.spots.items()
                if s.part in self.new and s.net not in rest}  # fmt: skip
        for pad in sorted(pads, key=natural):
            on, every = self._parts(pads[pad])
            if any(on.of(p) != on.of(pad) for p in every if not p.startswith("via")):
                self._line(Way(pads[pad], (pad, ANY), [Leg()], 0, ""))

    def _joined(self, only: Container[str] | None = None) -> None:
        """As for a move; and what of the new pads finds no way on one layer is given a via."""
        super()._joined(only)
        for net in [*self.out.unjoined]:
            on, pads = self._parts(net)
            parts = sorted(on.split(p for p in pads if not p.startswith("via")), key=len)
            for part in parts[:-1]:
                pads_ = sorted((p for p in part if not p.startswith("via")), key=lambda p: (
                    p.split(".")[0] not in self.new, natural(p)))  # fmt: skip
                if pads_ and self._line(Way(net, (pads_[0], ANY), [Leg()], 0, "")) is None:
                    self.out.unjoined.pop(net, None)
            on, pads = self._parts(net)
            if len(left := on.split(p for p in pads if not p.startswith("via"))) > 1:
                self.out.unjoined[net] = self._apart(net, left)

    def _room(self) -> None:
        """As for a move; and what was chosen and is still in too narrow a gap is laid again by a
        way that is sure of every gap, and may have vias in it."""
        super()._room()
        while self.out.gaps and not self.out.unjoined:
            g, was, few = self.out.gaps[0], self._state(), self.out.gaps
            for n in dict.fromkeys(g.lines):
                x = self.sheets[g.layer].lines[n]
                if x.said or x.held or not x.fresh:
                    continue
                self.sheets[g.layer] = self._rip(self.sheets[g.layer], n, None)
                self._tidy(dead=True)
                on, pads = self._parts(x.net)
                parts = sorted(on.split(p for p in pads if not p.startswith("via")), key=lambda p: (
                    len(p), min(map(str, p))))  # fmt: skip
                pad = min(map(str, parts[0]), key=natural)
                why = self._line(Way(x.net, (pad, ANY), [Leg()], 0, "")) if len(parts) == 2 else ""
                now = self._full()
                if why is None and len(now) < len(few):
                    self.out.gaps = now
                    break
                self._state(was)
            if self.out.gaps is few:
                break

    def _state(self, to: tuple | None = None) -> tuple:
        if to is None:
            return (*super()._state(), set(self.poured))
        self.poured = set(to[-1])
        return (*super()._state(to[:-1]), set(self.poured))

    def _line(self, way: Way) -> str | None:
        """Lay one written strand: as wide as it is said to be, or if that is only wished for and
        there is no room for it, less wide. If it has no way, why."""
        if way.olds:
            return self._widened(way)
        top, why = max(leg.width or 0 for leg in way.legs), None
        for self.scale in SCALES if top and not any(leg.must for leg in way.legs) else (1.0,):
            if self.scale < 1 and top * self.scale * NM < self.track:
                break
            if (now := self._way(way)) is None:
                if self.scale < 1:
                    self.out.narrow[way.row] = self.scale
                return None
            why = why or now
        return why

    def _widened(self, way: Way) -> str | None:
        """Give the strands that are there the width that is written, where they are if they have
        room there and else by the shortest way that has it."""
        for old in way.olds:
            ends = old.way[0], old.way[-1]
            some = [(LineString(x.way).hausdorff_distance(LineString(old.way)), layer, n)
                    for layer, sheet in self.sheets.items() for n, x in enumerate(sheet.lines)
                    if layer == old.layer and x.net == old.net and any(
                        math.dist(p, x.way[0]) < 5000 and math.dist(q, x.way[-1]) < 5000
                        for p, q in (ends, ends[::-1]))]  # fmt: skip
            wide, why = round((way.legs[0].width or 0) * NM), None
            if not some:  # an end of it has moved: what joins it again is to be so wide
                self.widths |= {j[1]: wide for j in old.ends if j[0] == "pad"}
                continue
            _, layer, n = min(some)
            sheet = self.sheets[layer]
            x, others = sheet.lines[n], [y for m, y in enumerate(sheet.lines) if m != n]
            for scale in SCALES if not way.legs[0].must else (1.0,):
                new = replace(x, width=round(wide * scale), said=way.row, fresh=True)
                if new.width <= x.width:
                    break
                new, spots = sheet.fitted(new, x.ends, x.width), dict(sheet.spots)
                laid = _necked(new, self._name(), spots)
                now = sheet.again(spots=spots, lines=[*others, *laid])
                full = [g for g in now.gaps(near=(), of=range(len(others), len(now.lines)))
                        if g.full]  # fmt: skip
                if full:
                    why = why or f"there is too little room for it: {'; '.join(map(str, full[:3]))}"
                    now = self._led(sheet.again(lines=others), new, {x.ends[0]}, Goal(
                        {x.ends[1]}), [], sure=True, press=scale == 1)  # fmt: skip
                    if now is None:
                        continue
                if scale < 1:
                    self.out.narrow[way.row] = scale
                self.sheets[layer], why = now, None
                self.changed[layer].add(x.net)
                break
            if why and way.legs[0].must:
                return why
            if why:
                self.out.narrow[way.row] = 0.0  # it stays as it was
        return None

    told = 0  # how often it was looked for what is in the way of a strand
    left = 0  # and how many more vias may be tried for it

    def _way(self, way: Way) -> str | None:
        self.told, self.left = 0, MOST_VIAS // (1 if way.row else 2)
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
        if way.any_of:
            return Goal({*way.any_of})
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
            if not (b.startswith(TRACK) or b == ANY) and not (
                {b, *way.any_of} & self.sheets[layer].spots.keys()):  # fmt: skip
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
        many = (VIAS if last else VIAS // 3) // (1 if way.row else 2)
        for at in islice(self._spots_for(leg, way.net, a, b, within), many):
            if self.left <= 0:
                break
            self.left -= 1
            self._state(start)
            self._ran = list(ran)
            name = self._via(way.net, at)
            if name is None:
                continue
            self.asked[name, at] = leg.via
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
                if len(done) == (1 if k or not way.row else ENOUGH):
                    break
            else:
                whys.append(why)
        if not done:
            self._state(start)
            if whys:
                return max(dict.fromkeys(whys), key=whys.count)
            why = "there is no place for its via" + (f" {leg.via[0].text}" if leg.via else "")
            if leg.via and leg.via[0].within:  # how near would do
                r = leg.via[0]
                free = replace(leg, via=[replace(r, within=None)])
                spots = {n: s for x in self.sheets.values() for n, s in x.spots.items()}
                to = [spots[self._known(n)].at for n in _pads(r.what, spots)
                      if self._known(n) in spots]  # fmt: skip
                far = [math.dist(p, q) / NM for p in islice(
                    self._spots_for(free, way.net, a, b, within), VIAS) for q in to]  # fmt: skip
                why += f": the nearest is {min(far):.2f} mm off, middle to middle" if far else ""
            return why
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
        wide = max(round((leg.width or 0) * self.scale * NM), self.track * (self.scale < 1))
        new = Line(way.net, wide or self._wide(way.net, way.ends), ("", ""), (), said=way.row,
                   fresh=True)  # fmt: skip
        pads = {a, *(n for n, s in sheet.spots.items() if s.kind == "pad" and n in goal.corners)}
        new = sheet.fitted(new, pads, min(self.track, new.width))
        by = [replace(p, names=tuple(map(self._known, p.names)),
                      others=tuple(map(self._known, p.others))) for p in leg.by]  # fmt: skip
        for p in by:
            for n in (p.names, p.others):
                if n and not any(x in sheet.spots for x in n):
                    return f"'{p.text}': that is not on this layer, and is not passed there"
        by = [replace(p, names=tuple(n for n in p.names if n in sheet.spots),
                      others=tuple(n for n in p.others if n in sheet.spots))
              for p in by]  # fmt: skip
        out = self._led(sheet, new, {a}, goal, by, len(way.legs) == 1, wide > self.track
                        and self.scale == 1 and len(way.legs) == 1)  # fmt: skip
        if out is None:
            if not way.row or self.told >= WHYS:
                return "it has no way at all on that layer"
            self.told += 1
            called = {self._known(n): n for n in self.names}
            return why_not(sheet, new, {a}, goal, by, called)
        self.sheets[layer] = out
        self.changed[layer].add(way.net)
        self._ran += [(layer, out.lines[n].ends) for n in out.laid]
        return None

    def _led(self, sheet: Sheet, new: Line, start: set[str], goal: Goal, by: list[Pass], sure: bool,
             press: bool) -> Sheet | None:  # fmt: skip
        """The *sheet* with the *new* strand laid. If it is to *press*, and has no way amid the
        others, those that nothing is said of give way to it, and are joined again later."""
        found = lead(sheet, new, start, goal, by, sure)
        if found is None and press:
            found = lead(sheet, new, start, goal, by, sure, lambda n: self._price(sheet, n))
        if found is None:
            return None
        if not found.cuts:
            return sheet.with_(new, found, self._name())
        return self._laid(sheet, new, found, f"{new.net}, {new.width / NM:g} mm wide, needs room")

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
        line = Line(net, round((wide or 0) * self.scale * NM) or self._wide(net), ("", ""), ())
        line = sheet.fitted(line, [a], min(self.track, line.width))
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
        # And where the net had one, which was not badly chosen.
        olds = [at for n, (of, at) in self.names.items() if of == net and ":via:" in n]
        x, y = (np.concatenate([v, np.array([p[k] for p in olds], v.dtype)])
                for k, v in enumerate((x, y)))  # fmt: skip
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
        far = far + VIA_COSTS * shapely.contains_xy(self._between(), x, y)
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

    def _track(self) -> float:
        """How much track there is, with what is new on the side that has less counted twice: it
        cuts the ground under the rest."""
        main = max(self.sheets, key=lambda n: len(self.was.sheets[n].lines))
        return super()._track() + sum(LineString(x.way).length for n, s in self.sheets.items()
                                      if n != main for x in s.lines if x.fresh)  # fmt: skip

    def _between(self) -> BaseGeometry:
        """What lies between the tracks that are there and the lines that stand for them here: a
        via there would be on another hand of a track than it seems."""
        some = []
        for layer, sheet in self.sheets.items():
            for x in (x for x in sheet.lines if not x.fresh):
                both = LineString(self._old(layer, x)), LineString(x.way)
                some += shapely.polygonize([shapely.union_all(both)]).geoms
        return shapely.union_all(some)

    def run(self) -> Laid:
        out = super().run()
        spots = {n: s for sheet in self.sheets.values() for n, s in sheet.spots.items()}
        for name, via in self.vias.items():
            for r in self.asked.get((name, via[1]), ()):
                some = [spots[self._known(n)] for n in _pads(r.what, spots)
                        if self._known(n) in spots]  # fmt: skip
                area = _within(r, some)
                if area is not None:
                    out.within[name] = out.within.get(name, area).intersection(area)
        return out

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


def least(sheet: Sheet, x: Line) -> tuple[float, list[int]]:
    """How long the strand *x* would be if it could go over the others, and which it would go over
    then; infinitely, if it has no way at all."""
    found = sheet.way(replace(x, necks=()), {x.ends[0]}, {x.ends[1]}, (), lambda n: 0.0,
                      roomy=False,
        over_own=True)  # fmt: skip
    if found is None:
        return math.inf, []
    laid = sheet.again(lines=[]).with_(replace(x, necks=()), replace(found, nodes=tuple(
        (c, 0) for c, _ in found.nodes), cuts=frozenset()), "an end")  # fmt: skip
    return taut(laid, 0), sorted(n for n in found.cuts if sheet.lines[n].net != x.net)


def _crowded(sheet: Sheet, name: str, net: str) -> bool:
    """Whether the strands that go by the thing *name* have too little room on a side to it."""
    i, none = sheet.number[name], Line(net, 0, ("", ""), ())
    for c, some in sheet.sides.items():
        a, b = (sheet.spots[sheet.names[n]] for n in c)
        if i in c and a.shape is not None and b.shape is not None and "edge" not in (
            a.kind, b.kind) and sheet._over(*c, [n for n, _ in some], none):  # fmt: skip
            return True
    return False


def _apart(a: Pose, b: Pose) -> tuple[int, int, int, int]:
    return a.x.nm - b.x.nm, a.y.nm - b.y.nm, a.rot, b.rot


def _pads(what: tuple[str, ...], spots: dict[str, Spot]) -> list[str]:
    """The corners that names of parts or corners stand for."""
    return [m for n in what for m in ([n] if n in spots or ":" in n else
                                      [k for k, s in spots.items() if s.part == n])]  # fmt: skip


def _within(r: Relation, some: list[Spot]) -> BaseGeometry | None:
    """Where the middle of a via may be by *r*, which is said of the things *some*."""
    if r.how == "near":
        far = (r.within or VIA_REACH / NM) * NM
        area = shapely.union_all([Point(s.at).buffer(far) for s in some])
        return area.difference(shapely.union_all([Point(s.at).buffer(r.least * NM) for s in some]))
    if r.how == "between" or not some:
        return None
    x0, y0, x1, y1 = _round([s.shape.bounds if s.shape is not None else (*s.at, *s.at)
                             for s in some])  # fmt: skip
    far = 1000 * NM
    return shapely.box(*{"above": (-far, -far, far, y0), "below": (-far, y1, far, far),
                         "left of": (-far, -far, x0, far), "right of": (x1, -far, far, far)}[
                             r.how])  # fmt: skip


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
    """The solver of part B, for a board that a change is written of. *new* has the parts that are
    not on it yet, and *placed* those and the others whose place is written."""

    reach = 4 * NM  # what makes way goes no further, if there is a place that near

    def __init__(self, folder: Path, name: str, change: Change, names: Names, c: Copper,
                 stood: dict[str, Stood] | None = None) -> None:  # fmt: skip
        self.change, self.names, self.placed = change, names, change.placed
        self.over: dict[str, dict[str, float]] = {}  # how far a body may stand over which edges
        self._at_edges(stood or {})
        self.new = [*change.parts]
        self.homes = homes(c)
        self.open = {n for n, net in nets(c).items() if len(net.split()) > 1}  # not finished before
        Layer.track = _track_of(folder / "before.kicad_pro")
        self.sourceless = False  # whether the board's own source could not be held to
        for e in change.edges:  # what is new has its place by the edge, wherever that is
            e.refs = tuple(ref for ref in e.refs if ref not in change.parts)
        move = Move(name, folder, tuple(shift_of(e, c) for e in change.edges),
                    OTHERS + len(self.placed))  # fmt: skip
        super().__init__(move)
        if holes := [ref for ref in self.placed if ref not in self.k.poses or ref in self.k.held]:
            raise ValueError(f"{holes[0]} is a hole of the board: it goes only with an edge, as in "
                             f"'edge left: moved 2 mm right, with {holes[0]}'")  # fmt: skip
        self.pushed = self._pushed() if change.edges else set()
        self.must = {*self.placed} | self.pushed
        self.stuck = []
        self._fronts(stood or {})
        for ref in {*self.homes} & {*self.k.poses} - {*self.new}:  # to the nanometre
            self.homes[ref] = self._middle(ref, self.was[ref]), self.homes[ref][1]
        self.others -= self.firm()
        there = {r for r in self.k.poses if r not in self.must}
        self.odd = {r for r in there if r not in self.k.held and not clear(
            self.k, r, self.k.poses[r], there)}  # fmt: skip
        Added.size = via_of(folder / "before.kicad_pcb")[0]
        for ref in self.new:
            self.before[ref] = None

    def _at_edges(self, stood: dict[str, Stood]) -> None:
        """Which parts go to an edge: those that are said to, and one that comes in the place of
        another that was at one, if nothing but its turn is said."""
        for ref, (side, far, _) in stood.items():
            some = self.said(ref)
            if all(r.how in ("turned", "facing", "level") for r in some):
                text = f"{by_edge(side, far)}, as the old one"
                some.append(Relation("against", (side,), by=(far / NM, 0), kept=True, text=text))
            elif far < 0:
                self.over[ref] = {side: -far}
        for ref in self.placed:
            if some := self.rims(ref):
                self.over[ref] = {r.what[0]: max(-r.by[0] * NM, 0) for r in some}

    def _fronts(self, stood: dict[str, Stood]) -> None:
        """What is known of the bodies and fronts of what goes to an edge; and a wish that its
        front is outward, or as that of the part whose place it takes, if nothing is said."""
        k = self.k
        nodes = {r: (k.library[p.footprint], p.footprint) for r in self.placed if r in k.poses
                 for p in [k.circuit.part(r)]}  # fmt: skip
        self.bodies = {r: body(fp) for r, (fp, _) in nodes.items()}
        self.front = {r: front(*some) for r, some in nodes.items()}
        self.free = {r: made_for(fp) for r, (fp, _) in nodes.items()}
        edge = k.edge if k.edge is not None else shapely.box(*k.board)
        self.rim = edge.boundary
        shy = k._shy
        k._shy = lambda t, x, y, ref="": shy(replace(t, copper=tuple(  # type: ignore[method-assign]
            c for c in t.copper if c[0] not in self.free.get(ref, ()))), x, y, ref)  # fmt: skip
        for ref in nodes:
            some = self.rims(ref)
            if len(some) == 1 and self.front[ref] and not any(
                r.how in ("turned", "facing") for r in self.said(ref)):  # fmt: skip
                way = OF_EDGE[some[0].what[0]]
                way = (some[0].kept and stood[ref][2]) or way
                self.said(ref).append(Relation("facing", (way,), pad=ref, kept=True, text=(
                    f"its front {way}")))  # fmt: skip

    def rims(self, ref: str) -> list[Relation]:
        """The edges that *ref* is to be against."""
        return [r for r in self.said(ref) if r.how == "against"]

    def cannot(self) -> Iterator[tuple[int, str]]:
        """What is said of a part at an edge and can be nowhere, with its row."""
        for ref in self.placed:
            row, some = self.change._at.get(ref, 0), self.rims(ref)
            for r in self.said(ref):
                if r.how == "facing" and r.pad == ref and self.front.get(ref) is None:
                    first = min(self.k.nets[ref] or ["1"], key=natural)
                    yield row, (f"nothing says which side of {ref} is its front: its footprint "
                                "marks no edge of a board, and its body goes past its pads on no "
                                "side alone. Say which way one of its pads is then, as in "
                                f"'{ref}.{first} facing right', or 'turned 90'")  # fmt: skip
                if r.how == "level" and len(some) != 1:
                    yield row, (f"'{r.text}' is where along an edge {ref} is: say which one, as in "
                                f"'against the left edge, {r.text}'")  # fmt: skip
            if len({SIDES[r.what[0]][0] % 2 for r in some}) < len(some):
                yield (
                    row,
                    f"{ref} cannot be against the {' and the '.join(r.what[0] for r in some)}",
                )
            for r in some:
                turns = [rot for rot in (0, 90, 180, 270) if all(self._turn_is(ref, x, rot)
                         for x in self.said(ref))] or [0, 90, 180, 270]  # fmt: skip
                need, pad = min(self._needs(ref, r.what[0], rot) for rot in turns)
                if r.within is None or need <= round(r.by[0] * NM) + 1:
                    continue
                off = r.by[0] - (need - self.k.margin) / NM
                where = (
                    f"{off:.2f} mm from the edge" if off >= 0 else f"{-off:.2f} mm over the edge"
                )
                most = f"can stand {math.floor(-need / 1e4) / 100:.2f} mm over it at the most"
                least_ = f"has to be {math.ceil(need / 1e4) / 100:.2f} mm inside it"
                yield row, (f"'{r.text}' puts {ref}.{pad} {where}, and copper keeps "
                            f"{self.k.margin / NM:g} mm from it. The body of {ref} "
                            f"{most if need < 0 else least_}")  # fmt: skip

    def _turn_is(self, ref: str, r: Relation, rot: int) -> bool:
        """Whether *ref* can be turned so for what is said of its turn alone."""
        if r.how == "turned" or (r.how == "facing" and r.what[0] in FACES):
            return self.off(ref, r, {ref: Pose(Length(0), Length(0), rot, False)}) < 1e-6
        return True

    def _needs(self, ref: str, side: str, rot: float, back: bool = False) -> tuple[int, str]:
        """How far inside that edge the body of *ref* has to be for its copper, and which pad's."""
        shape = _turned(self.k.shapes[ref], rot, back)
        return needs(shape, _turned(self.bodies[ref][0], rot, back).box, side, self.k.margin,
                     self.free[ref])  # fmt: skip

    def body(self, ref: str, pose: Pose) -> tuple[int, int, int, int]:
        t = _turned(self.bodies[ref][0], pose.rot, pose.back)
        return _moved(t.box, pose.x.nm, pose.y.nm)

    def _depth(self, ref: str, r: Relation, rot: float, back: bool) -> float:
        """How far inside the edge that *r* speaks of the body is to be: as it is said, or else no
        further than its pads need."""
        far = round(r.by[0] * NM)
        return far if r.within is not None else max(far, self._needs(ref, r.what[0], rot, back)[0])

    def _too_far(self, ref: str, pose: Pose) -> bool:
        """Whether the body stands further over an edge than it may."""
        return ref in self.over and any(
            inset(self.rim, side, self.body(ref, pose)) < -far - 2
            for side, far in self.over[ref].items())  # fmt: skip

    def _level(self, ref: str, r: Relation, poses: dict[str, Pose]) -> tuple[int, list[int]]:
        """Along which axis *r* is, and the places there that the middle of the body may have."""
        i = 1 - SIDES[self.rims(ref)[0].what[0]][0] % 2
        if not r.what:
            return i, [round(self.rim.bounds[i] + self.rim.bounds[i + 2]) // 2]
        name = r.what[0]
        if name in poses and name in self.bodies:
            b = self.body(name, poses[name])
            return i, [(b[i] + b[i + 2]) // 2]
        some = self._box(name, poses)
        return i, [round(b[i] + b[i + 2]) // 2 for b in some]

    def _pushed(self) -> set[str]:
        """The parts that are not clear of what goes with an edge, and were."""
        about, now = {r for r in self.move.about if r in self.k.poses}, self.k
        some = {r for r in self.others - {*self.placed} if not clear(now, r, now.poses[r], about)}
        before = self._keeper(replace(self.move, shifts=()))
        return {r for r in some if clear(before, r, before.poses[r], about)}

    def _was(self) -> dict[str, Pose]:
        return {r: self._pose(r, Move("", Path())) for r in self.k.poses}

    def _pose(self, ref: str, move: Move) -> Pose:
        x, y, turn, on = self.paper.copper.poses[ref]
        x, y = move.to(ref, (x, y))
        return Pose(Length(x), Length(y), int(turn), on == "B.Cu")

    def _keeper(self, move: Move | None = None) -> _Keeper:
        move = move or self.move
        with TemporaryDirectory() as tmp:
            try:
                board = source(move, Path(tmp) / "inputs")
            except Exception:  # it speaks of a part or a pin that is there no more
                self.sourceless = True
                (Path(tmp) / "inputs" / "board.py").unlink()
                board = Board.from_inputs(Path(tmp) / "inputs")
        rules = self.paper.copper.rules
        assert rules is not None
        if not any(isinstance(s, Rules) for s in board.statements()):  # it is held to its project's
            board.rules(track=Length(Layer.track), clearance=Length(round(rules.clearance(""))),
                        edge=Length(round(rules.edge)))  # fmt: skip
        poses = {r: self._pose(r, move) for r in self.paper.copper.poses}
        circuit = {p.ref: p.footprint for p in board.circuit.parts()}
        seats = Layout({r: Seat(poses[r], f) for r, f in circuit.items()})
        k = _Keeper(seats, board.circuit, board.library, board.extent,
                    canonical(board.statements()), board.edge(), tuple(board.fixed), board.held,
                    follow=False)  # fmt: skip
        k.poses = {r: k.poses.get(r) or poses[r] for r in circuit}
        for r in circuit:
            k.units.setdefault(r, (r,))
        # What hangs over the edge of the old board may, and what lies by another as it did.
        there = [r for r in circuit if r not in self.new and r not in k.held]
        for r, sides in self.over.items():
            k.past[r] = dict.fromkeys(map(Rim, sides))  # type: ignore[arg-type]
        over = {r for r in there if r not in self.over and not k._fits(r, k._box(r))}
        fits = k._fits
        k._fits = lambda ref, box: ref in over or fits(ref, box)  # type: ignore[method-assign]
        k.beside = {  # type: ignore[attr-defined]
            (a, b): _apart(k.poses[a], k.poses[b])
            for a in there
            for b in there
            if a != b and not clear(k, a, k.poses[a], {b})
        }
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
        if r.how == "against":
            p = poses[ref]
            far = inset(self.rim, r.what[0], self.body(ref, p)) - self._depth(ref, r, p.rot, p.back)
            return max(abs(far) / NM - 0.002, 0.0)
        if r.how == "level":
            i, some = self._level(ref, r, poses)
            b = self.body(ref, poses[ref])
            far = min((abs((b[i] + b[i + 2]) / 2 - v) for v in some), default=0) / NM
            return max(far - 0.002, 0.0)
        if r.how == "turned":
            return float((poses[ref].rot - self.homes.get(ref, ((0, 0), 0))[1] - r.by[0]) % 360 > 0)
        if r.how in ("where", "moved"):
            far = math.dist(self._middle(ref, poses[ref]), self._home(ref, r)) / NM
            return max(far - max(r.within or 0, 0.002), 0.0)
        boxes = [b for n in r.what for b in self._box(n, poses)]
        return 0.0 if not boxes or stands(r.how, mine, boxes) else 1.0

    def _home(self, ref: str, r: Relation) -> XY:
        """Where *r* has the middle of *ref*: where it was, or so much off that."""
        x, y = self.homes[ref][0]
        return round(x + r.by[0] * NM), round(y + r.by[1] * NM)

    def in_the_way(self, ref: str, r: Relation) -> list[str]:
        """What there is at the one place that *r* leaves *ref*, turned as it was or else as it
        is said to be."""
        turn = next((x.by[0] for x in self.said(ref) if x.how == "turned"), 0)
        rot = int(self.homes[ref][1] + turn) % 360
        x, y = self._home(ref, r)
        u, v = self._middle(ref, Pose(Length(0), Length(0), rot, False))
        pose = Pose(Length(x - u), Length(y - v), rot, False)
        others = self.start.keys() - {*self.new}
        if not clear(self.k, ref, pose, set()):
            return ["the board's edge or a hole in it"]
        return sorted((o for o in others - {ref} if not clear(self.k, ref, pose, {o})), key=natural)

    def beside(self, ref: str, r: Relation) -> list[str]:
        """What stands as near to the edge that *r* speaks of as *ref* is deep."""
        x0, y0, x1, y1 = self.bodies[ref][0].box
        deep = min(x1 - x0, y1 - y0) + r.by[0] * NM
        return sorted((o for o in self.start.keys() - {*self.new, ref} if inset(
            self.rim, r.what[0], self._box(o, self.start)[0]) < deep), key=natural)  # fmt: skip

    def _middle(self, ref: str, pose: Pose) -> XY:
        t = _turned(self.k.shapes[ref], pose.rot, pose.back)
        xs, ys = zip(*((x, y) for _, x, y in t.pads), strict=True)
        return (min(xs) + max(xs)) // 2 + pose.x.nm, (min(ys) + max(ys)) // 2 + pose.y.nm

    def _facing(self, ref: str, r: Relation, poses: dict[str, Pose]) -> float:
        """Whether of the pads of *ref* none is further to that side, or nearer to that thing, and
        some are less so: a pad is on no side of a part whose pads are all as far."""
        if r.pad == ref:
            known = self.front.get(ref)
            return float(not known or faces(
                known[0], poses[ref].rot, poses[ref].back) != r.what[0])  # fmt: skip
        ((x, y), *_), every = self._at(r.pad, poses), self._at(ref, poses)
        to = r.what[0]
        if to in ("up", "down", "left", "right"):
            i, sign = (1 if to in ("up", "down") else 0), (-1 if to in ("up", "left") else 1)
            far, mine = [-sign * p[i] for p in every], -sign * (x, y)[i]
        else:
            near = self._at(to, poses)
            far = [min(math.dist(p, q) for q in near) for p in every]
            mine = min(math.dist((x, y), q) for q in near)
        return float(mine > min(far) + 1000 or (len(far) > 1 and max(far) < mine + 1000))

    def _net_of(self, name: str) -> str:
        ref, _, number = name.partition(".")
        return str(self.k.nets[ref].get(number)) if number and ref in self.k.nets else ""

    def said(self, ref: str) -> list[Relation]:
        return self.change.places.get(ref, [])

    def given_up(self, poses: dict[str, Pose]) -> list[tuple[str, str]]:
        """What of the source no longer holds because a part had to make way, or is written and
        does not."""
        out = []
        if any(poses[r] != self.start[r] for r in self.others - {*self.placed}):
            was = super().given_up({**self.start, **{r: poses[r] for r in self.placed}})
            out = [x for x in super().given_up(poses) if x not in was and x[0] not in self.placed]
        return out + [(ref, r.text) for ref in self.placed for r in self.said(ref)
                      if self.off(ref, r, poses) > 1e-6]  # fmt: skip

    def breaks(self, ref: str) -> list[str]:
        return super().breaks(ref) if ref in self.k.asks else []  # nothing is said of it

    def holds(self, poses: dict[str, Pose]) -> bool:
        if any(self._too_far(r, poses[r]) for r in self.over):
            return False
        return super().holds(poses) and all(
            self.off(ref, r, poses) < 1e-6 for ref in self.placed for r in self.said(ref) if r.must
        )

    def rank(self, one: Try) -> Rank:
        poses = {**self.start, **dict(one.poses)}
        some = [r for r in self.moved(poses) if r not in self.placed]
        far = sum(math.dist((poses[r].x.nm, poses[r].y.nm),
                            (self.start[r].x.nm, self.start[r].y.nm))
                  for r in some) / NM  # fmt: skip
        far += sum(self.wires(r, poses) for r in self.placed)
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
        """Places for the part *ref* with the others at *poses*: what each costs, and which parts,
        none of them *fixed*, have to make way for it."""
        k, x0y0 = self.k, self.k.board
        exact = [self._home(ref, r) for r in self.said(ref) if r.how in ("where", "moved")]
        # If it is only said to be turned, or in the place of another, it is best where that was.
        home = ref in self.homes and all(
            r.how in ("turned", "facing", "against") for r in self.said(ref))  # fmt: skip
        exact += [self.homes[ref][0]] if home else []
        rims = self.rims(ref)
        by = [at for r in self.said(ref) if r.how not in ("facing", "against") for n in r.what
              for at in self._at(n, poses)]  # fmt: skip
        nets_ = {str(n) for n in k.nets[ref].values() if n is not None} - {
            *self.paper.copper.rest.values()}  # fmt: skip
        by = by or [at for r in poses if r != ref for n, net in k.nets[r].items()
                    if str(net) in nets_ for at in self._at(f"{r}.{n}", poses)]  # fmt: skip
        by = [*exact, *by] if home else exact or by
        by = by or [((x0y0[0] + x0y0[2]) // 2, (x0y0[1] + x0y0[3]) // 2)]
        xs, ys = np.array(by).T
        lo = max(xs.min() - REACH, x0y0[0]), max(ys.min() - REACH, x0y0[1])
        hi = min(xs.max() + REACH, x0y0[2]), min(ys.max() + REACH, x0y0[3])
        grid = [a.ravel() for a in np.meshgrid(np.arange(lo[0], hi[0], GRID),
                                               np.arange(lo[1], hi[1], GRID))]  # fmt: skip
        out = []
        # One that is round has one turn, if its body has no edge to be at.
        turns = {(_turned(k.shapes[ref], rot, False), rot * bool(rims)): rot
                 for rot in (270, 180, 90, 0)}  # fmt: skip
        for (turned, _), rot in sorted(turns.items(), key=lambda t: t[1]):
            box, middle = turned.box, self._middle(ref, Pose(Length(0), Length(0), rot, False))
            sure = [(x - middle[0], y - middle[1]) for x, y in exact]
            sure += self._along(ref, rot, poses) if rims else []
            gx, gy = (np.concatenate([[p[i] for p in sure], grid[i]]).astype(np.int64)
                      for i in (0, 1))  # fmt: skip
            ok = (gx + box[0] >= lo[0]) & (gx + box[2] <= hi[0]) & (gy + box[1] >= lo[1]) & (
                gy + box[3] <= hi[1]) & (not any(r.must for r in rims)) | (
                    np.arange(len(gx)) < len(sure))  # fmt: skip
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
            near[some < len(sure)] -= REACH * 100 * bool(rims)  # those at the edge are all tried
            for n in some[np.argsort(near, kind="stable")][
                : 1200 + len(sure) * bool(rims)
            ].tolist():
                pose = Pose(Length(int(gx[n])), Length(int(gy[n])), rot, False)
                now = {**poses, ref: pose}
                broken = [r for r in self.said(ref) if self.off(ref, r, now) > 1e-6]
                if any(r.must for r in broken):
                    continue
                out_ = frozenset(o for o, hit in over if hit[n])
                cost = self.wires(ref, now) + BROKEN * len(broken) + MAKES_WAY * len(out_)
                cost += max(0.0, SPARE - gap[n] / NM) + 4 * max(0.0, 0.5 - gap[n] / NM)
                cost += sum(HOME * self.off(ref, r, now) for r in broken if
                            r.how in ("against", "level"))  # fmt: skip
                if home:
                    off = [*map(int, np.subtract(self._middle(ref, pose), exact[-1]))]
                    for r in rims:  # how far it is from the edge is said, and only the rest is not
                        off[SIDES[r.what[0]][0] % 2] = 0
                    cost += HOME * math.hypot(*off) / NM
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

    def _along(self, ref: str, rot: int, poses: dict[str, Pose]) -> list[XY]:
        """Where the origin of *ref* may be with its body at the edges that it is against: at what
        it is level with, where it was, and all along."""
        rims, b = self.rims(ref), _turned(self.bodies[ref][0], rot, False).box
        j, ends = 1 - SIDES[rims[0].what[0]][0] % 2, [round(v) for v in self.rim.bounds]
        if len(rims) > 1:  # in a corner there is one place
            n = SIDES[rims[1].what[0]][0]
            some = [ends[n] - b[n]]
        else:
            some = [v - (b[j] + b[j + 2]) // 2 for r in self.said(ref) if r.how == "level"
                    for v in self._level(ref, r, poses)[1]]  # fmt: skip
            if ref in self.homes:
                none = Pose(Length(0), Length(0), rot, False)
                some.append(self.homes[ref][0][j] - self._middle(ref, none)[j])
            some += range(ends[j] - b[j], ends[j + 2] - b[j + 2] + 1, GRID)
        out = []
        for along in some:
            at = [0, 0]
            at[j] = along
            for r in rims:
                n, way = SIDES[r.what[0]]
                far = inset(self.rim, r.what[0], _moved(b, *at))
                at[n % 2] += way * (far - round(self._depth(ref, r, rot, False)))
            out.append((at[0], at[1]))
        return out

    def _clear(self, ref: str, pose: Pose, of: set[str], poses: dict[str, Pose]) -> bool:
        was, self.k.poses = self.k.poses, {**poses, ref: pose}
        try:
            return not self._too_far(ref, pose) and clear(self.k, ref, pose, of)
        finally:
            self.k.poses = was

    def firm(self) -> set[str]:
        """What does not make way for a part that is placed: what is held or has pins through the
        board, as a connector has, and what is much larger than all of those, or has a place at
        an edge."""

        def size(r: str) -> int:
            x0, y0, x1, y1 = self.k.shapes[r].box
            return (x1 - x0) * (y1 - y0)

        most = 2 * max(map(size, self.placed), default=0)
        return {r for r in self.k.poses if r in self.k.held or r in self.move.about or (
            size(r) > most or self.k.shapes[r].through or any(
                s.against for s in self.k.asks.get(r, []))
            ) and r not in self.pushed} - {*self.placed}  # fmt: skip

    def all_begun(self, pool: ProcessPoolExecutor | None) -> list[tuple[list[Try], str]]:
        old = {r: p for r, p in self.start.items() if r not in self.placed}
        if not self.must:
            return [([Try(())], "")]
        firm, out, self.nowhere = self.firm(), [], ""
        orders = [*islice(permutations(self.placed), 24)]
        after = [o for o in orders if all(o.index(n.split(".")[0]) <= o.index(ref) for ref in o
                 for r in self.said(ref) for n in r.what if n.split(".")[0] in o)]  # fmt: skip
        for order in (after or orders)[:6]:
            some: list[tuple[float, dict[str, Pose], frozenset[str]]] = [
                (0.0, old, frozenset(self.pushed))]  # fmt: skip
            for ref in order:
                more = []
                for cost, poses, gone in some:
                    left = {r: p for r, p in poses.items() if r not in gone}
                    more += [
                        (n // 2, cost + c, {**left, ref: pose, **{r: poses[r] for r in gone}},
                         gone | o)
                        for n, (c, pose, o) in enumerate(
                            self.spots(ref, left, firm | {*order} - {ref}))]  # fmt: skip
                if not more:
                    self.nowhere = ref
                    break
                # Of each placement so far the best two places first, or all would be alike.
                some = [t[1:] for t in sorted(more, key=lambda t: t[:2])[: PLACES * 2]]
            else:
                for _, poses, gone in some:
                    if len(gone) <= OTHERS:
                        out += self._with(poses, gone)
        return [([*dict.fromkeys(out)][: MOST // 2], self.nowhere)]

    def _with(self, poses: dict[str, Pose], gone: frozenset[str]) -> list[Try]:
        """The placement with what makes way in the nearest places to where it was."""
        new = tuple((r, poses[r]) for r in self.placed if poses[r] != self.start[r])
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


def homes(c: Copper) -> Olds:
    """The middle of the pads of each part of the board, and its turn."""
    at = defaultdict(list)
    for k in c.corners.values():
        if k.part:
            at[k.part].append(k.at)
    out = {}
    for r, some in at.items():
        if r in c.poses:
            x, y = (round((min(v) + max(v)) / 2, -4) for v in zip(*some, strict=True))
            out[r] = (int(x), int(y)), c.poses[r][2]
    return out


def shift_of(edge: Edge, c: Copper) -> Shift:
    """What goes with an *edge*: all of the outline on that half of the board."""
    x0, y0, x1, y1 = (v / NM for v in c.edges.bounds)
    x, y = (x0 + x1) / 2, (y0 + y1) / 2
    box = {
        "left": (x0 - 1, y0 - 1, x, y1 + 1),
        "right": (x, y0 - 1, x1 + 1, y1 + 1),
        "top": (x0 - 1, y0 - 1, x1 + 1, y),
        "bottom": (x0 - 1, y, x1 + 1, y1 + 1),
    }[edge.side]
    return Shift((round(edge.by[0] * NM), round(edge.by[1] * NM)), edge.refs, box)


def _spoke(c: Copper, piece: int) -> str:
    some = [how for how in c.pieces[piece].pads.values() if how != "solid"]
    return max(set(some), key=some.count) if some else "0.5"


def _track_of(rules: Path) -> int:
    said = json.loads(rules.read_text())
    one = next(c for c in said["net_settings"]["classes"] if c["name"] == "Default")
    return round(one["track_width"] * NM)
