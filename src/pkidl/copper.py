"""Routing that starts from a layout: copper that is still right stays where it was.

A board with a layout (``pkidl.layout``) has the tracks and vias of its last build.
``Recalled`` is those of them that can stay on the board as it is now placed, and has the
router lay only the rest:

- A track stays that is on a net of the circuit, as wide as its net has to be now, and as
  far as the rules say from every pad, hole, area kept clear, edge and other net's track.
  Where one of them is new or has moved onto it, it goes, that stretch of it alone.
- What then ends on nothing is dropped, back to a pad, a via, a pour or another track. A
  pad that moved is nothing to a track that ended on it, unless its middle is there still.
- A net whose path is wider than it was keeps no track that is thinner. A layer that
  is to be kept whole for its pour, and was not, keeps no track at all.
- The router is given the rest as fixed. A run that has nothing to join is not made at
  all, so a board nothing changed on is built with no router.
- Where a connection is left unmade, what was kept near it is let go, and it is routed
  again: first with that copper loose, for the router to take up where it is in the way,
  and the net that had no way laid before the rest; then without it, and without what is a
  little further off. What hangs of the rest once it is routed is dropped. Where more than
  ``FEW`` are left unmade that is not tried.
- All of that is ``RUNS`` runs of the router at the most, a run of a net alone or of what
  a pour left cut off among them. Only where they do not make it is the board routed from
  nothing, and only used where that leaves fewer unmade. Where less than ``LEAST`` of the
  track could stay, it is routed from nothing at once.

``Kept`` says how much stayed, and for each net that was laid again, why.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from itertools import pairwise
from pathlib import Path

from shapely import STRtree
from shapely.geometry import LineString, Polygon
from shapely.geometry import Point as Dot
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union

from pkidl.circuit import natural
from pkidl.dsn import Via, Wire, via_size
from pkidl.fill import Cut, _layers, _net, _num, _pad_shape, _pours, _ref, _turned, fills
from pkidl.footprint import pad_at
from pkidl.layout import Copper, Layout, in_order
from pkidl.placement import Solution, _listed
from pkidl.reach import REACH, Tight
from pkidl.reach import _pads as _pins
from pkidl.routing import Job, Plane, Routed, Router, Run
from pkidl.sexpr import Node, Sym, find, find_all, num

Point = tuple[float, float]
_NONE = Copper()
FACES = ("F.Cu", "B.Cu")
SPECK = 0.05  # mm: less track than this is where one crosses another
SLACK = 0.002  # mm: a router writes to a tenth of a micrometre, so this near is there
IN_WAY = " is in its way"
# How far from an unmade connection kept copper is let go, in mm, turn by turn, and whether
# it is gone or only loose. That is how the changes in docs/design/board-files.md came out.
TURNS = ((2.0, False), (4.0, True))
FEW = 4  # unmade connections: where there are more, the board is routed from nothing
# How much of the track has to be able to stay, as a share, for a board to be routed round it.
LEAST = 0.25
RUNS = 4  # of a router round kept copper, all in all, before the board is routed from nothing
PASSES = 15  # of a router round kept copper: each that made all of it took no more
AHEAD = "ahead"  # the stage of a run that lays what had no way left before the rest


@dataclass(frozen=True)
class Kept:
    """What became of the copper of a layout: for each net that had any the millimetres of
    its track that stayed and that there were, the vias that did of how many, and each
    net that was laid again or anew, with why."""

    nets: Mapping[str, tuple[float, float]]
    vias: tuple[int, int]
    again: tuple[str, ...]

    @property
    def share(self) -> float:
        """How much of the track stayed, from 0 to 1."""
        was = sum(there for _, there in self.nets.values())
        return sum(stayed for stayed, _ in self.nets.values()) / was if was else 1.0

    def __str__(self) -> str:
        stayed, was = (sum(mm[i] for mm in self.nets.values()) for i in (0, 1))
        return (f"{stayed:.1f} of {was:.1f} mm of track and {self.vias[0]} of {self.vias[1]} "
                "vias stay as they were")  # fmt: skip


@dataclass(frozen=True)
class _Pad:
    """A pad on the board: its name, net, faces, middle, copper and the clearance it asks
    for itself, whether it is only a hole, and whether its part is where it was."""

    name: str
    net: str
    faces: tuple[str, ...]
    at: Point
    shape: BaseGeometry
    own: float
    hole: bool
    stood: bool


@dataclass(eq=False)
class _Bit:
    """A straight stretch of a track, and which run of the layout it is of."""

    net: str
    layer: str
    width: float
    a: Point
    b: Point
    of: int
    line: LineString = field(init=False)

    def __post_init__(self) -> None:
        self.line = LineString([self.a, self.b])

    @property
    def ends(self) -> tuple[Point, Point]:
        return self.a, self.b


def _exact(fp: Node, pad: Node) -> BaseGeometry:
    """A pad's copper as a router is told of it: the corners of a rounded one rounded,
    where the model of a fill has it square."""
    size, ratio = find(pad, "size"), find(pad, "roundrect_rratio")
    if str(pad[3]) != "roundrect" or ratio is None or size is None:
        return _pad_shape(fp, pad)
    w, h = float(size[1]), float(size[2])
    r = float(ratio[1]) * min(w, h)
    core = LineString([(r - w / 2, r - h / 2), (w / 2 - r, r - h / 2), (w / 2 - r, h / 2 - r),
                       (r - w / 2, h / 2 - r)]).convex_hull  # fmt: skip
    return _turned(core.buffer(r), fp, pad)


def _pads(items: Iterable[Node], changed: Collection[str] = ()) -> list[_Pad]:
    out = []
    for fp in (item for item in items if str(item[0]) == "footprint"):
        ref = _ref(fp)
        for pad in find_all(fp, "pad"):
            faces = tuple(layer for layer in _layers(pad) if layer in FACES)
            if not faces or find(pad, "size") is None:
                continue
            shape, hole = _exact(fp, pad), str(pad[2]) == "np_thru_hole"
            own = _num(pad, "clearance") or _num(fp, "clearance")
            out.append(_Pad(f"{ref}.{pad[1]}" if str(pad[1]) else f"the hole of {ref}",
                            _net(pad), faces, pad_at(fp, pad), shape, own, hole,
                            ref not in changed))  # fmt: skip
    return out


class _Groups:
    """Things that are joined, by their numbers."""

    def __init__(self, n: int) -> None:
        self.of = list(range(n))

    def root(self, i: int) -> int:
        while self.of[i] != i:
            self.of[i] = self.of[self.of[i]]
            i = self.of[i]
        return i

    def join(self, i: int, j: int) -> None:
        self.of[self.root(i)] = self.root(j)


def _parted(pads: Sequence[_Pad], wires: Iterable[Wire], vias: Iterable[Via],
            planes: Iterable[tuple[str, str, Sequence[Point]]] = ()
            ) -> dict[str, list[list[_Pad]]]:  # fmt: skip
    """The pads of each net in the groups its copper joins them in, the largest first."""
    on: dict[str, list[tuple[tuple[str, ...], BaseGeometry]]] = {}
    mine: dict[str, list[_Pad]] = {}
    for pad in pads:
        if pad.net:
            mine.setdefault(pad.net, []).append(pad)
            on.setdefault(pad.net, []).append((pad.faces, pad.shape))
    for w in wires:
        if w.net in on:
            on[w.net].append(((w.layer,), LineString(w.points).buffer(w.width / 2)))
    for v in vias:
        if v.net in on:
            on[v.net].append((FACES, Dot(v.at).buffer(via_size(v.padstack)[0] / 2)))
    for net, layer, corners in planes:
        if net in on:
            on[net].append(((layer,), Polygon(corners).buffer(0)))
    out = {}
    for net, of in mine.items():
        shapes, groups = [shape for _, shape in on[net]], _Groups(len(on[net]))
        for i, j in zip(*STRtree(shapes).query(shapes, predicate="intersects"), strict=True):
            if i < j and set(on[net][i][0]) & set(on[net][j][0]):
                groups.join(int(i), int(j))
        found: dict[int, list[_Pad]] = {}
        for i, pad in enumerate(of):  # the pads are the first of what is on a net
            found.setdefault(groups.root(i), []).append(pad)
        out[net] = sorted(found.values(), key=lambda g: (-len(g), natural(g[0].name)))
    return out


def _runs(bits: Iterable[_Bit]) -> list[Wire]:
    """Stretches that follow one another in one run of track, as wires."""
    wires: list[Wire] = []
    last: _Bit | None = None
    for bit in bits:
        if last is not None and last.of == bit.of and last.b == bit.a:
            wires[-1].points.append(bit.b)
        else:
            wires.append(Wire(bit.net, bit.layer, bit.width, [bit.a, bit.b]))
        last = bit
    return wires


def _bits(wires: Iterable[Wire]) -> list[_Bit]:
    return [_Bit(w.net, w.layer, w.width, a, b, i)
            for i, w in enumerate(wires) for a, b in pairwise(w.points) if a != b]  # fmt: skip


_Thing = tuple[str, tuple[str, ...], BaseGeometry, float]  # net, faces, middle, half its width


def _things(bits: Iterable[_Bit], vias: Iterable[Via]) -> list[_Thing]:
    return [*((b.net, (b.layer,), b.line, b.width / 2) for b in bits),
            *((v.net, FACES, Dot(v.at), via_size(v.padstack)[0] / 2) for v in vias)]  # fmt: skip


def _too_near(things: Sequence[_Thing], clearance: float) -> list[tuple[int, int]]:
    """Each two of *things* on different nets that are nearer than *clearance*, in order."""
    if not things:
        return []
    shapes = [line.buffer(r + clearance / 2) for _, _, line, r in things]
    found = []
    for i, j in zip(*STRtree(shapes).query(shapes, predicate="intersects"), strict=True):
        (net, on, line, r), (other, over, line2, r2) = things[i], things[j]
        if (i < j and net != other and set(on) & set(over)
                and line.distance(line2) - r - r2 < clearance - SLACK):  # fmt: skip
            found.append((int(i), int(j)))
    return sorted(found)


def _long(wires: Iterable[Wire]) -> dict[str, float]:
    out: dict[str, float] = {}
    for w in wires:
        out[w.net] = out.get(w.net, 0.0) + LineString(w.points).length
    return out


class _Spent(Exception):
    """A router was to be run once more than it may be."""


@dataclass
class Few:
    """*router*, to be run *left* times and no more."""

    router: Router
    left: int = RUNS

    def route(self, job: Job, outdir: Path, name: str, stage: str = "") -> Run:
        if not self.left:
            raise _Spent
        self.left -= 1
        return self.router.route(job, outdir, name, stage)


class _Unmade(Exception):
    """A run round kept copper left a connection unmade: ``args[0]`` is what it laid."""


@dataclass(frozen=True)
class _Around:
    """A router that is not run where there is nothing left to join, and that hands back
    the wires and vias it was given as kept just as they were. It stops at the first run
    that leaves a connection unmade (``_Unmade``): letting go of the copper in the way of
    that is less to do than the turns ``poured`` takes from there.

    What is *loose* is given to each run of the whole board as copper it may take up: what
    of it is in nothing's way comes back as it was."""

    router: Router
    kept: Copper
    loose: Copper = _NONE

    def route(self, job: Job, outdir: Path, name: str, stage: str = "") -> Run:
        nets = job.only
        parted = _parted(_pads(job.footprints), job.wires, job.vias, job.planes)
        if all(len(groups) == 1 for net, groups in parted.items() if nets is None or net in nets):
            return Run(tuple(w for w in job.wires if nets is None or w.net in nets),
                       tuple(v for v in job.vias if nets is None or v.net in nets), 0)  # fmt: skip
        if nets is None:
            wires, vias = self._loose(job)
            job = replace(job, loose=([*job.loose[0], *wires], [*job.loose[1], *vias]))
        run = self.router.route(job, outdir, name, stage)
        kept = [w for w in self.kept.wires if nets is None or w.net in nets]
        there: dict[tuple[str, str], list[BaseGeometry]] = {}
        for w in kept:
            there.setdefault((w.net, w.layer), []).append(LineString(w.points).buffer(SLACK))
        new = [bit for bit in _bits(run.wires) if not any(
            shape.covers(bit.line) for shape in there.get((bit.net, bit.layer), ()))]  # fmt: skip
        vias = [v for v in self.kept.vias if nets is None or v.net in nets]
        more = [v for v in run.vias if not any(v.net == k.net and math.dist(v.at, k.at) <= SLACK
                                               for k in vias)]  # fmt: skip
        run = replace(run, wires=(*kept, *_runs(new)), vias=(*vias, *more))
        if run.unrouted:
            wires = [w for w in job.wires if nets is not None and w.net not in nets]
            holes = [v for v in job.vias if nets is not None and v.net not in nets]
            raise _Unmade(Routed((*run.wires, *wires), (*run.vias, *holes), ((stage, run),)))
        return run

    def _loose(self, job: Job) -> tuple[list[Wire], list[Via]]:
        """What is loose, but for the nets a run before this one laid some of, and what is
        in the way of what is laid: Freerouting 2.5.0 leaves that where it is."""
        there = {(w.net, w.layer, tuple(w.points)) for w in self.kept.wires}
        laid = {w.net for w in job.wires if (w.net, w.layer, tuple(w.points)) not in there}
        bits = [b for b in _bits(self.loose.wires) if b.net not in laid]
        vias = [v for v in self.loose.vias if v.net not in laid]
        first = _things(_bits(job.wires), job.vias)
        near = {j - len(first) for i, j in _too_near([*first, *_things(bits, vias)],
                                                     job.netclasses[0].clearance)
                if i < len(first) <= j}  # fmt: skip
        return (_runs(b for i, b in enumerate(bits) if i not in near),
                [v for i, v in enumerate(vias, len(bits)) if i not in near])  # fmt: skip


class Recalled:
    """The copper of the layout *was* that can stay on the board that *items* are, its
    parts placed as *solution* says and nothing yet laid, and what became of the rest.

    *widths* is how wide each net's tracks are, and ``""`` any other's; *outline*, *edge*
    and *clearances* are as for ``pkidl.fill.fills``; *clearance* is the rules', *areas*
    what is kept clear of copper (layer, corners) and *whole* the layers kept for their
    pours. *ends* is the pads each net's path is between (``pkidl.routing.path_first``),
    and *files* the directory and the name a router leaves its files under."""

    def __init__(self, was: Layout, items: Sequence[Node], solution: Solution,
                 nets: Collection[str], widths: Mapping[str, float],
                 ends: Mapping[str, Collection[str]],
                 areas: Sequence[tuple[str, Sequence[Point]]], whole: Collection[str],
                 outline: Polygon, edge: float, clearances: Mapping[str, float],
                 clearance: float, files: tuple[Path, str],
                 tight: Sequence[Tight] = ()) -> None:  # fmt: skip
        self.was, self.items, self.widths = was.copper, list(items), widths
        self.outline, self.edge, self.clearances = outline, edge, dict(clearances)
        self.clearance, self.areas, self.nets = clearance, areas, set(nets)
        self.files = files
        self.fresh = {layer for layer in whole if layer not in self.was.whole}
        # Each part that is not as it was, and how.
        self.changed: dict[str, str] = {}
        parts = {_ref(item): str(item[1]) for item in items if str(item[0]) == "footprint"}
        for ref, name in parts.items():
            if (pose := solution.poses.get(ref)) is None:
                continue  # a hole, which is always looked at
            if (seat := was.parts.get(ref)) is None:
                self.changed[ref] = "is new"
            elif seat.footprint != name:
                self.changed[ref] = "has another footprint"
            elif seat.pose != pose:
                self.changed[ref] = "moved"
        self.gone = sorted(was.parts.keys() - solution.poses.keys(), key=natural)
        self.pads = _pads(self.items, self.changed)
        self.why: dict[str, dict[str, None]] = {}  # for each net, why it is laid again
        # The pads with no room for a track as wide as their net's, and the narrow stretches
        # that come in to them, each with its pin.
        pins = {t.pin for t in tight}
        self.tight = [p for p in _pins(self.items, {t.net for t in tight}) if p.pin in pins]
        self.anew = False  # whether it was routed from nothing in the end
        self.first = self._whole_paths(ends)
        self.kept = self._joined(*self._clear())
        self.shown = Routed((), (), ())
        self.solid = tuple(name for name in self.was.solid if any(
            p.name == name and p.stood and p.net in self.nets for p in self.pads))  # fmt: skip
        self.ways_in = [(pin, (b.net, b.layer, b.a, b.b, b.width)) for b in _bits(self.kept.wires)
                        if b.width < self.widths.get(b.net, 0.0) - 1e-6
                        and (pin := self._way_in(b)) is not None]  # fmt: skip

    # What can stay.

    def _because(self, net: str, why: str) -> None:
        self.why.setdefault(net, {}).setdefault(why)

    def _way_in(self, bit: _Bit) -> str | None:
        """The pin a narrow stretch comes in to: the nearest that has no room for a wide
        one, as ``pkidl.reach.Narrowing`` has it, if it is where it was."""
        by = [p for p in self.tight if p.net == bit.net and bit.layer in p.layers
              and p.pin.rpartition(".")[0] not in self.changed
              and p.copper.buffer(REACH).covers(bit.line)]  # fmt: skip
        return min(by, key=lambda p: p.copper.distance(bit.line)).pin if by else None

    def _come_in(self, wires: Sequence[Wire], vias: Sequence[Via]
                 ) -> tuple[list[Wire], list[Via]]:  # fmt: skip
        """*wires* and *vias* less each net that has lost a way in to a pin with no room for
        its track: a net is narrowed into its pins once, with all of it to lay."""
        had: dict[str, list[_Bit]] = {}
        for bit in _bits(self.was.wires):
            had.setdefault(bit.net, []).append(bit)
        lost = {}
        for net in {p.net for p in self.tight}:
            there = unary_union([LineString(w.points).buffer(SLACK) for w in wires if w.net == net])
            for p in (p for p in self.tight if p.net == net):
                ins = [b for b in had.get(net, ()) if b.layer in p.layers
                       and p.copper.distance(b.line) <= SLACK]  # fmt: skip
                if p.pin.rpartition(".")[0] in self.changed or not all(
                        there.covers(b.line) for b in ins):  # fmt: skip
                    lost.setdefault(net, p.pin)
        for net, pin in lost.items():
            if net in had:
                self._because(net, f"it is to come in to {pin} afresh")
        return [w for w in wires if w.net not in lost], [v for v in vias if v.net not in lost]

    def _whole_paths(self, ends: Mapping[str, Collection[str]]) -> dict[str, float]:
        """The nets whose paths were laid first, where all of them are still as wide as
        they are to be and still join their ends: their branches may then be thin."""
        paths = dict(self.was.paths)
        wide = {net: w for net, w in self.widths.items() if net in ends}
        if not paths or {n: round(w, 6) for n, w in paths.items()} != {
            n: round(w, 6) for n, w in wide.items()
        }:
            return {}
        self.first = paths
        wires, vias = self._clear(dry=True)
        for net, width in paths.items():
            pads = [p for p in self.pads if p.net == net and p.name in ends[net]]
            thick = _runs(b for b in _bits(wires) if b.net == net
                          and (b.width >= width - 1e-6 or self._way_in(b) is not None))  # fmt: skip
            groups = _parted(pads, thick, [v for v in vias if v.net == net]).get(net, [])
            if len(groups) != 1 or not all(p.stood for p in pads):
                return {}
        return paths

    def _clear(self, dry: bool = False) -> tuple[list[Wire], list[Via]]:
        """The stretches of track and the vias that nothing on the board is too near."""
        why = self.why
        if dry:
            self.why = {}
        trees = {layer: [p for p in self.pads if layer in p.faces] for layer in FACES}
        near = {layer: STRtree([p.shape for p in of]) for layer, of in trees.items()}
        most = max([self.clearance, Job.hole_clearance, *(p.own for p in self.pads)])
        rim, inside = self.outline.boundary, self.outline
        kept_off = [(layer, Polygon(corners)) for layer, corners in self.areas]

        def wrong(net: str, layers: Sequence[str], line: BaseGeometry, r: float) -> str | None:
            """What is wrong with copper that far about a line on those faces."""
            if net not in self.nets:
                return "the circuit has no such net"
            for layer in layers:
                for k in near[layer].query(line.buffer(r + most)):
                    pad = trees[layer][int(k)]
                    if pad.net == net and not pad.hole:
                        continue
                    need = max(Job.hole_clearance if pad.hole else self.clearance, pad.own)
                    if line.distance(pad.shape) - r < need - SLACK:
                        return f"{pad.name}{IN_WAY}"
            if not inside.covers(line) or line.distance(rim) - r < self.edge - SLACK:
                return "it is nearer the board's edge than the rules let it be"
            copper = line.buffer(max(r - SLACK, 1e-6))
            if any(layer in layers and copper.intersects(area) for layer, area in kept_off):
                return "it is in an area kept clear of copper"
            return None

        bits = []
        for bit in _bits(self.was.wires):
            least = self.widths.get(bit.net, self.widths[""])
            if bit.net in self.first:
                least = self.widths[""]
            if bit.width < least - 1e-6 and self._way_in(bit) is None:
                bad = f"its tracks are to be {round(least, 3):g} mm wide"
            elif bit.layer in self.fresh:
                bad = f"{bit.layer} is kept whole for its pour now"
            else:
                bad = wrong(bit.net, (bit.layer,), bit.line, bit.width / 2)
            if bad is None:
                bits.append(bit)
            else:
                self._because(bit.net, bad)
        vias = []
        for via in self.was.vias:
            if (bad := wrong(via.net, FACES, Dot(via.at), via_size(via.padstack)[0] / 2)) is None:
                vias.append(via)
            else:
                self._because(via.net, bad)
        # Copper of two nets that a rule now keeps further apart: the later of the two goes.
        gone: set[int] = set()
        for i, j in _too_near(_things(bits, vias), self.clearance):
            if not {i, j} & gone:
                gone.add(j)
                one, two = ([*bits, *vias][k].net for k in (i, j))
                self._because(two, f"it is nearer {one} than the rules let it be")
        if dry:
            self.why = why
        return (_runs(b for i, b in enumerate(bits) if i not in gone),
                [v for i, v in enumerate(vias, len(bits)) if i not in gone])  # fmt: skip

    def _joined(self, wires: Sequence[Wire], vias: Sequence[Via]) -> Copper:
        """*wires* and *vias* less what ends on nothing, back to where it joins something,
        and less what joins no pad. As they are where nothing was taken from them and no
        part is other than it was: what ended on nothing then did so before."""
        same = in_order(wires, vias) == in_order(self.was.wires, self.was.vias)
        if not (same and not self.changed and not self.gone):
            wires, vias = self._come_in(*self._trimmed(wires, vias))
        wires, vias = in_order(wires, vias)
        off = tuple(name for name in self.was.off if self._carried(name, wires))
        return Copper(wires, vias, off, tuple(sorted(self.first.items())), self.was.whole)

    def _carried(self, name: str, wires: Sequence[Wire]) -> bool:
        """Whether a pad that was off its pour is where it was, with a track to it."""
        pads = [p for p in self.pads if p.name == name and p.stood]
        return bool(pads) and all(
            any(w.net == p.net and w.layer in p.faces and p.shape.intersects(LineString(w.points))
                for w in wires) for p in pads)  # fmt: skip

    def _trimmed(self, wires: Sequence[Wire], vias: Sequence[Via]
                 ) -> tuple[list[Wire], list[Via]]:  # fmt: skip
        laid = self._laid(wires, vias)
        poured = {
            (net, layer) for z in _pours(self.items) for net in [_net(z)] for layer in _layers(z)
        }
        pours: dict[tuple[str, str], list[Polygon]] = {}
        if poured:
            for net, layer, piece in fills(laid, self.outline, self.edge, self.clearances):
                pours.setdefault((net, layer), []).append(piece)
        out: list[Wire] = []
        left: list[Via] = []
        bits = _bits(wires)
        for net in sorted({b.net for b in bits} | {v.net for v in vias}, key=natural):
            some, holes = self._net_trimmed(net, [b for b in bits if b.net == net],
                                            [v for v in vias if v.net == net], pours)  # fmt: skip
            out += _runs(some)
            left += holes
        return out, left

    def _laid(self, wires: Iterable[Wire], vias: Iterable[Via]) -> list[Node]:
        """The board's items with these on it, as the model of a fill reads them."""

        def xy(key: str, p: Point) -> Node:
            return [Sym(key), num(p[0]), num(p[1])]

        out = list(self.items)
        for bit in _bits(wires):
            out.append([Sym("segment"), xy("start", bit.a), xy("end", bit.b),
                        [Sym("width"), num(bit.width)], [Sym("layer"), bit.layer],
                        [Sym("net"), bit.net]])  # fmt: skip
        for v in vias:
            out.append([Sym("via"), xy("at", v.at), [Sym("size"), num(via_size(v.padstack)[0])],
                        [Sym("layers"), *FACES], [Sym("net"), v.net]])  # fmt: skip
        return out

    def _net_trimmed(self, net: str, bits: list[_Bit], vias: list[Via],
                     pours: Mapping[tuple[str, str], list[Polygon]]
                     ) -> tuple[list[_Bit], list[Via]]:  # fmt: skip
        """One net's stretches and vias less what hangs (``_joined``)."""
        pads = [p for p in self.pads if p.net == net and not p.hole]

        def padded(p: Point, layer: str) -> bool:
            """On a pad that is where it was, or at the middle of any."""
            return any(layer in pad.faces and (math.dist(p, pad.at) <= SLACK or (
                pad.stood and pad.shape.distance(Dot(p)) <= SLACK)) for pad in pads)  # fmt: skip

        def flooded(p: Point, layer: str) -> bool:
            return any(piece.covers(Dot(p)) for piece in pours.get((net, layer), ()))

        # Every stretch is parted where another ends on it, or a via or a pad is on it: it
        # can then be dropped back to there.
        marks: dict[str, list[Point]] = {layer: [v.at for v in vias] for layer in FACES}
        for pad in pads:
            for layer in pad.faces:
                marks[layer].append(pad.at)
        for bit in bits:
            marks[bit.layer] += bit.ends
        parted: list[_Bit] = []
        for bit in bits:
            on = {round(bit.line.project(Dot(p)), 6): p for p in marks[bit.layer]
                  if bit.line.distance(Dot(p)) <= SLACK}  # fmt: skip
            stops = [bit.a, *(p for d, p in sorted(on.items())
                              if SLACK < d < bit.line.length - SLACK), bit.b]  # fmt: skip
            parted += [_Bit(net, bit.layer, bit.width, a, b, bit.of) for a, b in pairwise(stops)]
        # Points a router wrote a hair apart are one.
        points: list[Point] = []
        one: dict[Point, Point] = {}
        for p in (*(p for bit in parted for p in bit.ends), *(v.at for v in vias)):
            if p not in one:
                one[p] = next((q for q in points if math.dist(p, q) <= SLACK), p)
                points += [p] if one[p] == p else []
        fast = {(one[p], layer) for p in one for layer in FACES
                if padded(p, layer) or flooded(p, layer)}  # fmt: skip
        while True:
            ending = Counter((one[p], bit.layer) for bit in parted for p in bit.ends)
            holes = [v for v in vias if all((one[v.at], layer) in fast or ending[one[v.at], layer]
                                            for layer in FACES)]  # fmt: skip
            drilled = {one[v.at] for v in holes}
            stay = [bit for bit in parted if all(
                (one[p], bit.layer) in fast or ending[one[p], bit.layer] > 1 or one[p] in drilled
                for p in bit.ends)]  # fmt: skip
            if len(stay) == len(parted) and len(holes) == len(vias):
                break
            parted, vias = stay, holes
        # What is left can still go round in a ring that joins no pad.
        place = {(p, layer): 2 * k + n for k, p in enumerate(points)
                 for n, layer in enumerate(FACES)}  # fmt: skip
        groups = _Groups(len(place) + 1)  # the last of them is what holds
        for at in fast:
            groups.join(place[at], len(place))
        for bit in parted:
            groups.join(*(place[one[p], bit.layer] for p in bit.ends))
        for v in vias:
            groups.join(*(place[one[v.at], layer] for layer in FACES))
        held = groups.root(len(place))
        parted = [b for b in parted if groups.root(place[one[b.a], b.layer]) == held]
        vias = [v for v in vias if groups.root(place[one[v.at], FACES[0]]) == held]
        # A stretch that lost nothing is one stretch again.
        whole = {bit.of: 0.0 for bit in bits}
        for bit in parted:
            whole[bit.of] += bit.line.length
        was = {of: sum(b.line.length for b in bits if b.of == of) for of in whole}
        out = []
        for of in whole:
            if abs(whole[of] - was[of]) < 1e-6:
                out += [bit for bit in bits if bit.of == of]
            else:
                out += [bit for bit in parted if bit.of == of]
        return out, vias

    # What is laid round it.

    def routed(self, router: Router, job: Job, make: Callable[[Router, Job, Copper], Routed],
               anew: Callable[[], Routed], check: Callable[..., Sequence[Cut]]
               ) -> Routed:  # fmt: skip
        """The routing of *job* round what is kept: *make* routes one round copper that is
        given to it, with a router that keeps it, and *anew* routes the board from
        nothing, the last resort. Gives the first of them that leaves nothing unmade, or
        the one that leaves the least, of which *check* is asked what the pours leave cut
        off, as ``poured`` asks it."""
        kept = self.kept
        there, was = (sum(_long(wires).values()) for wires in (kept.wires, self.was.wires))
        if there <= LEAST * was:
            self.anew = True
            for net in {w.net for w in self.was.wires} if there else ():
                self._because(net, f"{there:.1f} of {was:.1f} mm of the board's track could have "
                              "stayed, too little to route round")  # fmt: skip
            return self._ended(anew())

        def better(now: Routed | None) -> bool:
            return now is not None and self._sound(now) and (
                best is None or (now.unmade or 0) < (best.unmade or 0))  # fmt: skip

        best: Routed | None = None
        now = self._round(router, job, kept, make)
        ways = self._ways(now, job.planes) if now is not None and now.unmade else []
        few = now is not None and (now.unmade or 0) <= FEW
        best = now if better(now) else None
        for by, gone in TURNS if ways and few else ():
            held, loose, why = self._let_go(kept, ways, by)
            first = {net for net, _ in ways}
            now = (self._round(router, job, held, make) if gone else
                   self._round(router, job, held, make, loose, first))  # fmt: skip
            if better(now):
                best = now
                for net, of in why.items():
                    self._because(net, f"it was in the way of {of}")
            if best is not None and not best.unmade:
                break
        if best is not None and best.unmade:
            left = check(best.wires, best.vias, best.taken_off)
            best = replace(best, left=tuple(left))
        if best is not None and not best.unmade:
            return self._ended(best)
        fresh = anew()
        if best is not None and (fresh.unmade is None or fresh.unmade >= (best.unmade or 0)):
            return self._ended(best)
        why = (f"{best.unmade} connections were unmade with the tracks there were kept, and laid "
               f"from nothing {fresh.unmade}" if best is not None else
               "it could not be made whole with the tracks there were kept, and all is laid "
               "from nothing")  # fmt: skip
        self.why = {}
        for net in {w.net for w in (*self.was.wires, *fresh.wires)}:
            self._because(net, why)
        self.anew = True
        return self._ended(fresh)

    def _round(self, router: Router, job: Job, kept: Copper,
               make: Callable[[Router, Job, Copper], Routed],
               loose: Copper = _NONE, first: Collection[str] = ()) -> Routed | None:  # fmt: skip
        """*job* routed round *kept*, with what is *loose* there to be taken up, and the
        nets *first*, which had no way left with the rest, laid before it. None
        where that takes more runs than there are left, or the nets *first* have no way
        with nothing else to be laid."""
        # What keeps other nets out of a pour lets by the tracks of theirs that are there.
        ways: dict[str, BaseGeometry] = {}
        for net in {w.net for w in job.held}:
            of = [LineString(w.points).buffer(w.width / 2) for w in kept.wires if w.net != net]
            of += [Dot(v.at).buffer(via_size(v.padstack)[0] / 2) for v in kept.vias if v.net != net]
            ways[net] = unary_union(of)
        strokes = []
        for s in job.held:
            free = LineString(s.points).difference(
                ways[s.net].buffer(self.clearance + s.width / 2 + SLACK))  # fmt: skip
            strokes += [replace(s, points=[(x, y) for x, y in part.coords])
                        for part in getattr(free, "geoms", [free])
                        if isinstance(part, LineString) and part.length > s.width]  # fmt: skip
        job = replace(job, wires=kept.wires, vias=kept.vias, held=strokes)
        if kept.paths:  # the paths are there, and the rest of their nets as wide as any track
            job = replace(job, netclasses=job.netclasses[:1], members={})
        around = _Around(router, kept, loose)
        try:
            if first:
                nets = frozenset(first)
                run = around.route(replace(job, only=nets, quick=bool(job.planes)),
                                   *self.files, AHEAD)  # fmt: skip
                rest = [w for w in job.wires if w.net not in nets]
                holes = [v for v in job.vias if v.net not in nets]
                job = replace(job, wires=[*run.wires, *rest], vias=[*run.vias, *holes])
            now = make(around, job, kept)
        except _Spent:
            return None
        except _Unmade as short:
            now = short.args[0]
            if now.runs[0][0] == AHEAD:
                return None
        if kept is not self.kept:
            # What was held by copper that was let go hangs. It goes where that parts nothing.
            wires, vias = self._trimmed(now.wires, now.vias)
            if self._whole(wires, vias, job.planes) == self._whole(now.wires, now.vias, job.planes):
                now = replace(now, wires=tuple(wires), vias=tuple(vias))
        stays = tuple(f"{pad} stays off its pour: a track joins it to its net" for pad in kept.off)
        return replace(now, taken_off=(*kept.off, *now.taken_off), first=kept.paths,
                       unjoined=(*stays, *now.unjoined))  # fmt: skip

    def _sound(self, routed: Routed) -> bool:
        """Whether no two nets of it are nearer than the rules say, which a router that is
        given tracks to go round does not always see to."""
        return not _too_near(_things(_bits(routed.wires), routed.vias), self.clearance)

    def _whole(self, wires: Iterable[Wire], vias: Iterable[Via], planes: Sequence[Plane]
               ) -> dict[str, int]:  # fmt: skip
        """In how many groups the pads of each net are."""
        return {net: len(g) for net, g in _parted(self.pads, wires, vias, planes).items()}

    def _ways(self, now: Routed, planes: Sequence[Plane]) -> list[tuple[str, LineString]]:
        """Each connection *now* leaves unmade, as its net and the line it would be."""
        cut = {name for c in now.left if not c.starved for name in c.pads}
        poured = {_net(z) for z in _pours(self.items)}
        ways: list[tuple[str, LineString]] = []
        for net, groups in _parted(self.pads, now.wires, now.vias, planes).items():
            if net in poured and cut:
                here = [p for p in self.pads if p.net == net and p.name in cut]
                rest = [p for p in self.pads if p.net == net and p.name not in cut]
                groups = [rest, *([p] for p in here)] if here and rest else [[]]
            for i, group in enumerate(groups[1:], 1):
                others = [p for j, g in enumerate(groups) if j != i for p in g]
                _, _, _, a, b = min((math.dist(p.at, q.at), p.name, q.name, p.at, q.at)
                                    for p in group for q in others)  # fmt: skip
                ways.append((net, LineString([a, b])))
        return ways

    def _let_go(self, kept: Copper, ways: Sequence[tuple[str, LineString]], by: float
                ) -> tuple[Copper, Copper, dict[str, str]]:  # fmt: skip
        """*kept* less what is within *by* of one of *ways*, what that is, and the nets it
        is of, each with the net of the way it is in."""

        def near(line: BaseGeometry) -> str | None:
            return next((net for net, way in ways if way.distance(line) < by), None)

        nets: dict[str, str] = {}
        held: tuple[list[_Bit], list[Via]] = [], []
        loose: tuple[list[_Bit], list[Via]] = [], []
        for bit in _bits(kept.wires):
            of = near(bit.line)
            (held if of is None else loose)[0].append(bit)
            if of is not None and of != bit.net:
                nets.setdefault(bit.net, of)
        for via in kept.vias:
            (held if near(Dot(via.at)) is None else loose)[1].append(via)
        # A net that is narrowed into a pin is held whole or not at all.
        broken = {p.net for p in self.tight} & {of.net for of in (*loose[0], *loose[1])}
        held, loose = (([b for b in bits if b.net not in broken],
                        [v for v in vias if v.net not in broken])
                       for bits, vias in (held, loose))  # fmt: skip
        # A path is held whole or its net is laid as any net of its width.
        wide = dict(kept.paths)
        if any(b.width >= wide.get(b.net, math.inf) - 1e-6 for b in loose[0]):
            held = (
                [b for b in held[0] if b.net not in wide],
                [v for v in held[1] if v.net not in wide],
            )
            loose = ([b for b in loose[0] if b.net not in wide],
                     [v for v in loose[1] if v.net not in wide])  # fmt: skip
            wide = {}
        wires, vias = in_order(_runs(held[0]), held[1])
        off = tuple(name for name in kept.off if self._carried(name, wires))
        return (Copper(wires, vias, off, tuple(sorted(wide.items())), kept.whole),
                Copper(tuple(_runs(loose[0])), tuple(loose[1])), nets)  # fmt: skip

    def _ended(self, routed: Routed) -> Routed:
        self.shown = routed
        return routed

    @property
    def said(self) -> Kept:
        """What stayed, and why the rest did not, once it is routed."""
        was, now = _long(self.was.wires), _long(self.shown.wires)
        there: dict[tuple[str, str, float], list[BaseGeometry]] = {}
        for w in self.shown.wires:
            on = w.net, w.layer, round(w.width, 6)
            there.setdefault(on, []).append(LineString(w.points).buffer(SLACK))
        laid = {on: unary_union(shapes) for on, shapes in there.items()}
        stayed: dict[str, float] = {}
        for w in self.was.wires:
            if (shape := laid.get((w.net, w.layer, round(w.width, 6)))) is not None:
                same = LineString(w.points).intersection(shape).length
                if same > SPECK:  # and not only crossed
                    stayed[w.net] = stayed.get(w.net, 0.0) + same
        holes, had = ({(v.net, *(round(x, 3) for x in v.at)) for v in vias}
                      for vias in (self.shown.vias, self.was.vias))  # fmt: skip
        new = {net for net in now if now[net] > stayed.get(net, 0.0) + SPECK}
        new |= {net for net, *_ in holes - had}
        again = []
        for net in sorted(new | {n for n in was if stayed.get(n, 0.0) < was[n] - SPECK},
                          key=natural):  # fmt: skip
            why = list(self.why.get(net, ()))
            near = sorted((w.removesuffix(IN_WAY) for w in why if w.endswith(IN_WAY)), key=natural)
            why = [w for w in why if not w.endswith(IN_WAY)]
            if near:
                why.append(_listed(near) + (IN_WAY if len(near) == 1 else " are in its way"))
            for how, are in (("moved", "moved"), ("is new", "are new"),
                             ("has another footprint", "have another footprint")):  # fmt: skip
                refs = sorted({ref for pad in self.pads if pad.net == net
                               for ref in [pad.name.rpartition(".")[0]]
                               if self.changed.get(ref) == how}, key=natural)  # fmt: skip
                if refs:
                    why.append(f"{_listed(refs)}, which it joins, {how if len(refs) == 1 else are}")
            if not why and self.gone:
                why = [f"{_listed(self.gone)} left the circuit"]
            again.append(f"{net}: {'; '.join(why) or 'what it joins is not joined'}")
        return Kept({net: (stayed.get(net, 0.0), mm) for net, mm in was.items()},
                    (len(holes & had), len(had)), tuple(again))  # fmt: skip
