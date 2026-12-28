"""Paths, measured: what the copper a current is said to go through comes to.

``path(jack, switch, regulator, current=1 * A)`` says the way a current goes, and a
build that routes the board measures each stretch of it on the board that is written:
its tracks and vias as they are. Nothing is changed for what is found, and nothing
found is a problem: ``Routed.paths`` has it. A measurement never stops a build: one
that raises is a reading that says so (``Reading.failed``).

Before the board is routed, a path's current says how wide the tracks of its nets are
(``widths``): as wide as keeps a track of an outer layer no more than the board's
``rules(rise=)`` warmer for the current (``needed``), and no narrower than its
``rules(track=)``. Each reading has what its own path's current needs, and says so
where the narrowest of the tracks it found is narrower.

A stretch is one net between two ends, each end every pad its part has on the net, taken
as one point, or the pads of the pin alone where the path names a pin. A part named
whole that is on the net by several pins is said to be in the reading: the figure is for
a current that all of them share, and is less than the one for the pin it goes to where
that is farther than another. Its resistance is that of the net's tracks between them,
as a network: a track of length L and width w is ρ·L/(w·t), with ρ of copper at 20 °C
and t the thickness the board's ``rules`` give its copper, and tracks in parallel count
as in parallel. A pad joins everything joined to it with no resistance of its own. A
via joins its two layers through its barrel, a resistance of ρ·L/(π·(d + t)·t), with L
the board's thickness, d its hole and t the thickness ``rules(plating=)`` gives its
plating: the copper across the barrel as KiCad's via calculator has it. A reading has
the via on the way of least resistance with the least copper across (``Reading.via``),
and says where that is less than the copper across a track the path's current needs,
which IPC-2152 asks of a via; nothing is changed for it. A barrel is no length of track
and not in the narrowest width.

A track is where its middle line is, and is as long as that line; one no longer than a
tenth of a micrometre is no copper. Two points of a layer are one place where they are
no more than a tenth of a micrometre apart, and so are two that are each one place with
a third. A line passes through a point where it is no further than that from it, and
its point nearest is then one place with that one. What joins:

1. Two tracks of one layer, where an end of each is at one place.
2. An end of a track to another track of its layer part way along it: where the point
   of that track's middle line nearest the end is more than a tenth of a micrometre
   from each of that track's ends, and the end is no further from that point than
   half that track's width. They are joined at that point.
3. Two tracks of one layer whose middle lines cross, where they cross, if that is
   more than a tenth of a micrometre from each end of both.
4. A track to a pad or a via with copper on its layer, where the track's middle line
   touches that copper: at the point of the line within the copper nearest the pad's
   own place, which is where its hole is, or its middle where it has none, and for a
   via its middle. Where pieces of track that lie within the copper join several such
   points to each other, the pad is joined to the nearest of them alone, so a track
   that comes into a pad in pieces counts as far as the one track would.
5. A pad or a via to another pad or via, where the copper of the two touches on a
   layer both have copper on.

Every track is cut at each end of a track of its layer, and at each point of 2, 3 and
4 on its layer, that its middle line passes through, and is joined there to every other
track cut there. Nothing else joins: not two ends
near each other that are not at one place, not an end beside the end of another track,
and not a track whose copper reaches a pad, a via or another track that its middle line
stays off.

Copper laid twice is one strip: of the pieces of track on one layer between the same
two places, the widest is the piece. Tracks side by side that are not on one line are
two, however near.

The length and the narrowest width are of the way of least resistance between the
ends, and the drop is the resistance times the path's whole current, parts side by side
being one end. Ends that are one piece of copper, with no track between them, are
joined, at nothing.

The resistance of a pour is not measured. Ends that no track joins have no figure in
ohms, and where their net has a pour that is said. Where tracks join them and the net
has a pour as well, the figure is at most what the stretch is. What a part is between
its own pads is not counted.

The neck of a stretch is measured through all the copper of its net, its pours as
they fill among it (``pkidl.neck``): the least total width of copper there is to cut
to part its two ends, on every layer, which for one chain of tracks is the narrowest
of them. A reading has it, the pieces of copper the cut goes across with where each
is and what it is of, and what the pours were measured on, and says where the neck
is narrower than the path's current needs. A via's barrel is in it, cut round at pi
times its drill. A neck whose measuring raises is said to be not measured, with what
was raised (``Reading.neck_failed``), and the rest of the reading is as it is without
one.
"""

from __future__ import annotations

import heapq
import math
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import Any

import numpy as np
import shapely
from shapely.geometry import Point as SPoint
from shapely.ops import nearest_points

from pkidl.circuit import Circuit
from pkidl.fill import _layers, _net, _num, _on, _pours, _xy
from pkidl.footprint import pad_at
from pkidl.intent import PLATING, Path, Rules, Stretch
from pkidl.neck import Necks, Piece
from pkidl.sexpr import Node
from pkidl.units import Current, Length, Rise, mil

RHO = 1.72e-8  # ohm metres: copper at 20 °C
_NEAR = 1e-6  # millimetres: a point this near copper is within it
# Millimetres: two points no further apart are one place, and a track no longer is no
# copper. A router's file is in tenths of a micrometre, and two points of it one tenth
# apart are that far apart here to within the arithmetic, which the picometre is for.
_SAME = 1e-4 + 1e-9
THICK = Length(1_600_000)  # how thick a board is where nothing says, as pkidl's boards are


@dataclass(frozen=True)
class Barrel:
    """A via's barrel: where the via is, its hole, and the copper across the barrel in
    square millimetres (``rules(plating=)``). *needs* is the copper across a track
    that a path's current needs, the width it needs times the copper's thickness:
    IPC-2152 asks at least that of a via."""

    at: tuple[Length, Length]
    hole: Length
    area: float
    needs: float | None = None

    def __str__(self) -> str:
        x, y = (round(v.mm, 3) for v in self.at)
        return f"the via at ({x:g}, {y:g}), its hole {self.hole}, has {self.area:.3g} mm² across"


@dataclass(frozen=True)
class Reading:
    """One stretch of a path as the routed board has it: the resistance of its tracks
    in ohms, the length and the narrowest width of the way of least resistance through
    them, and the drop in volts at the path's current. None of each where no track
    joins its ends, and no width where its ends are one piece of copper with no track
    between. *poured* is whether its net has a pour on the board: a pour's resistance
    is not measured, so no figure in ohms or volts has one in it. *failed* is why it
    could not be measured, where measuring it raised. *current* is the path's, and
    *needs* how wide a track is to carry it (``needed``): where the narrowest is
    narrower, that is said, and nothing is changed for it.

    *neck* is the least total width of copper there is to cut to part its two ends,
    through all the copper of its net on every layer, tracks, pads, vias and pours as
    they fill (``pkidl.neck``): nothing wide where no copper joins the ends, and None
    where the ends are one piece of copper or it was not measured. A via's barrel is
    in it, cut round at pi times its drill. *across* is each piece of copper its cut
    goes across, the widest first, with where it is and what it is of, and *filled*
    what the pours among it were measured on: KiCad's fill, pkidl's model of it, or
    nothing where the net has no pour or the board no fill of it. Where the neck is
    narrower than *needs*, that is said. *neck_failed* is why the neck could not be
    measured, where measuring it raised: the neck is then None, and every other figure
    is what it is without a neck. *ways_in* is how the track comes in to each pin of its
    ends that has no room for one as wide as *needs* (``pkidl.reach``). *carried* is
    whether a pour said round some parts takes in both its ends: its tracks are then not
    held to what the current needs, and its neck is."""

    stretch: Stretch
    ohms: float | None = None
    length: Length | None = None
    narrowest: Length | None = None
    volts: float | None = None
    poured: bool = False
    failed: str = ""
    current: Current | None = None
    needs: Length | None = None
    neck: Length | None = None
    across: tuple[Piece, ...] = ()
    filled: str = ""
    neck_failed: str = ""
    via: Barrel | None = None
    ways_in: tuple[str, ...] = ()
    carried: bool = False

    def __str__(self) -> str:
        net = self.stretch.net
        if self.failed:
            return f"{self.stretch}: could not be measured: {self.failed}"
        # A pour whose fill was looked at has a neck; its resistance has no figure.
        unmeasured = "whose resistance is not measured" if self.filled else "which is not measured"
        if self.ohms is None or self.volts is None or self.length is None:
            pour = f"; {net} has a pour, {unmeasured}" if self.poured else ""
            if self.neck is not None and not self.neck.nm and self.filled:
                pour = f"; {net} has a pour, which does not join them either, on {self.filled}"
            return f"{self.stretch}: not joined by track{pour}{self._necked()}"
        figures = f"{_figure(self.ohms, 'Ω')}, {_figure(self.volts, 'V')}"
        if self.narrowest is None:
            how = "through the barrel of a via" if self.via else "at one place"
            return (f"{self.stretch}: joined {how}, with no track between: {figures}"
                    f"{self._necked()}")  # fmt: skip
        most, pour = "", ""
        if self.poured:
            most, pour = "at most ", f": {net} has a pour as well, {unmeasured}"
        short = ""
        if self.needs is not None and self.narrowest < self.needs and not self.carried:
            short = f" where {self.current} needs {self.needs}"
        # One chain of tracks has its narrowest for a neck, which is said already.
        said = self.neck == self.narrowest and len(self.across) == 1 and not self.filled
        several = "".join(
            f"; {part} is on {net} by pins {', '.join(on[:-1])} and {on[-1]}, taken as one"
            for part in self.stretch.whole
            if (on := [p.number for end in self.stretch.ends for p in end if p.part == part])
        )
        return (f"{self.stretch}: {round(self.length.mm, 1):g} mm of track, {self.narrowest} "
                f"at its narrowest{short}, {most}{figures}{pour}{self._through()}"
                f"{'' if said else self._necked()}{several}"
                + "".join(f"; {way}" for way in self.ways_in))  # fmt: skip

    def _through(self) -> str:
        """What is said of the via with the least copper on the way: nothing where there
        is none, or where it has as much as a track for the current needs."""
        via = self.via
        if via is None or via.needs is None or via.area >= via.needs:
            return ""
        return f"; {via} where {self.current} needs {via.needs:.3g} mm²"

    def _necked(self) -> str:
        """What is said of its neck, after the rest: nothing where it has none."""
        if self.neck_failed:
            return f"; its neck could not be measured: {self.neck_failed}"
        if not self.neck or not self.across:
            return ""
        # Not held to what a track for the current needs: that is of a long track with
        # no plane near, and a neck is often a millimetre long between a pad and a pour,
        # and warms by what it joins as well as by its own width. Nothing here reckons
        # what a short neck may carry. A pour said round parts is there to carry it, and
        # what it comes to is said beside what a track would have.
        widest = self.across[0]
        x, y = (round(v.mm, 3) for v in widest.at)
        where = f"{widest.of} at ({x:g}, {y:g}) on {widest.layer}"
        pieces = f" in {len(self.across)} pieces, the widest {widest.width}"
        on = f", on {self.filled}" if self.filled else ""
        less = ""
        if self.carried and self.needs is not None and self.neck < self.needs:
            less = f" where {self.current} needs {self.needs}"
        return (f"; a neck of {self.neck}{less}{pieces if len(self.across) > 1 else ','} "
                f"of {where}{on}")  # fmt: skip


@dataclass(frozen=True)
class Measured:
    """A path as the routed board has it: each of its stretches, in order."""

    path: Path
    stretches: tuple[Reading, ...]

    @property
    def ohms(self) -> float | None:
        """The resistance of the stretches that are measured, together: None where
        none is."""
        found = [r.ohms for r in self.stretches if r.ohms is not None]
        return sum(found) if found else None

    @property
    def volts(self) -> float | None:
        """The drop over them at the path's current."""
        return None if self.ohms is None else self.ohms * self.path.current.a

    @property
    def unmeasured(self) -> int:
        """How many of its stretches have no figure."""
        return sum(r.ohms is None for r in self.stretches)

    def __str__(self) -> str:
        at = f" ({self.path.source})" if self.path.source else ""
        ohms, volts = self.ohms, self.volts
        if ohms is None or volts is None:
            total = "no figure: its one stretch is not measured"
            if len(self.stretches) != 1:
                total = f"no figure: none of its {len(self.stretches)} stretches is measured"
        else:
            most = "at most " if any(r.poured for r in self.stretches if r.ohms is not None) else ""
            total = (f"{most}{_figure(ohms, 'Ω')} of track, {_figure(volts, 'V')} at "
                     f"{self.path.current}")  # fmt: skip
            if self.unmeasured:
                total += f", {self.unmeasured} of its {len(self.stretches)} stretches not in it"
        return "\n".join([f"{self.path}{at}: {total}", *(f"  {r}" for r in self.stretches)])


def needed(current: Current, rise: Rise, copper: Length) -> Length:
    """How wide a track of an outer layer is to carry *current* and be no more than
    *rise* warmer for it, in copper *copper* thick: up to the next whole micrometre.

    It is Brooks and Adam's fit to the charts of IPC-2152 for an outer layer, as the
    source of KiCad's master branch has it (``common/track_width_calculations.cpp``
    and ``pcb_calculator/tracks_width_versus_current_formula.md``, read 2026-11-19),
    and not as KiCad 10.0.8's calculator reckons: that is by IPC-2221, and gives a
    narrower track. ΔT = 215.3 · I² · W^-1.15 · Th^-1, with the
    current I in amps, the rise ΔT in °C, and the width W and the thickness Th in
    mils, so W = (215.3 · I² / (ΔT · Th)) ^ (1 / 1.15). 1.5 A at 10 °C in 1 oz copper
    is 0.562 mm. A track of an inner layer warms more for the same current, and is
    not what this says.

    The fit is to IPC-2152's data, and nothing here says where it stops holding: a
    width is given for any current, however large. A current, a rise or a thickness
    that is not more than nothing is refused."""
    if current <= Current(0):
        raise ValueError(f"needed(): {current} is not a current to carry")
    if rise <= Rise(0):
        raise ValueError(f"needed(): {rise} is not a rise")
    if copper <= Length(0):
        raise ValueError(f"needed(): {copper} is not a thickness")
    thick = copper / mil
    wide = (215.3 * current.a**2 / (rise.degrees * thick)) ** (1 / 1.15)
    return Length(math.ceil(wide * mil.nm / 1000) * 1000)


def carried(paths: Sequence[Path], circuit: Circuit) -> dict[str, Current]:
    """The most any of *paths* carries on each net that is the net of a stretch of one,
    by the net's name in *circuit*: the largest of their currents, not their sum."""
    most: dict[str, Current] = {}
    for path in paths:
        for stretch in path.stretches(circuit)[0]:
            net = stretch.net.name
            most[net] = max(most.get(net, path.current), path.current)
    return most


def widths(paths: Sequence[Path], circuit: Circuit, rules: Rules) -> dict[str, Length]:
    """How wide the tracks of each net are that *paths* make wider than the board's
    *rules* have a track, by the net's name in *circuit*, in the order of the names.

    A net that is the net of a stretch of a path is as wide as the path's current
    needs (``needed``), and one on stretches of several paths as wide as the largest
    of their currents needs: not their sum. A net no path goes through, and one whose
    current needs no more than ``rules(track=)``, is not among them."""
    wide = {net: needed(current, rules.rise, rules.copper)
            for net, current in carried(paths, circuit).items()}  # fmt: skip
    return {net: wide[net] for net in sorted(wide) if wide[net] > rules.track}


def _figure(value: float, unit: str) -> str:
    """A resistance or a drop to three figures, written out with no exponent: in
    thousandths of its unit where that is under a thousand of them, in ones where
    that is, and in thousands of it otherwise. What is no number is refused:
    ``measured`` makes a reading of nothing else."""
    if not math.isfinite(value):
        raise ValueError(f"{value} is not a figure")
    for scale, prefix in ((1e-3, "m"), (1.0, "")):
        if (shown := float(f"{value / scale:.3g}")) < 1000:
            return f"{_plain(shown)} {prefix}{unit}"
    return f"{_plain(float(f'{value / 1000:.3g}'))} k{unit}"


def _plain(shown: float) -> str:
    return f"{Decimal(repr(shown)).normalize():f}"


@dataclass(frozen=True)
class _Tracks:
    """The tracks of one net as resistors: each piece of track between two places
    something joins it, as (node, node, length, width) in millimetres; which node each
    pad is, by its name, a name once for each pad that has it; the node a node is one
    with; and the barrel of each via, as its node on the front, its node on the back,
    where it is and its hole, in millimetres."""

    pieces: list[tuple[int, int, float, float]]
    pads: dict[str, list[int]]
    group: list[int]
    barrels: list[tuple[int, int, float, float, float]] = field(default_factory=list)

    def root(self, i: int) -> int:
        while self.group[i] != i:
            self.group[i] = self.group[self.group[i]]
            i = self.group[i]
        return i

    def join(self, one: int, two: int) -> None:
        self.group[self.root(one)] = self.root(two)


def _tracks(items: list[Node], net: str) -> _Tracks:
    """The tracks of *net* among a board's *items* as resistors (see the module)."""
    nodes, of, vias = _on(items, net)
    group = list(range(len(nodes)))  # a pad or a via is a node; a track's are made below
    found = _Tracks([], {}, group)
    for i in of:
        found.pads.setdefault(nodes[i][0], []).append(i)
    # A via is a node on each face, and its barrel joins the two.
    back: dict[int, int] = {}
    drilled = [item for item in items if str(item[0]) == "via" and _net(item) == net]
    for i, item in zip(sorted(vias), drilled, strict=True):
        back[i] = len(group)
        group.append(len(group))
        found.barrels.append((i, back[i], *_xy(item, "at"), _num(item, "drill")))

    def face(i: int, layer: str) -> int:
        """The node of pad or via *i* on *layer*."""
        return back.get(i, i) if layer == "B.Cu" else i

    # Each pad and via: its node, its own place and its copper on each layer.
    lumps = [(i, SPoint(pad_at(*of[i])) if i in of else next(iter(nodes[i][1].values())).centroid,
              nodes[i][1]) for i in sorted({*of, *vias})]  # fmt: skip
    # Two of them are joined where their copper touches on a layer both have.
    for layer in sorted({layer for _, _, copper in lumps for layer in copper}):
        there = [(face(i, layer), copper[layer]) for i, _, copper in lumps if layer in copper]
        shapes = np.array([shape for _, shape in there])
        for n, (i, shape) in enumerate(there):
            for m in np.flatnonzero(shapely.distance(shapes[n + 1 :], shape) <= _NEAR):
                found.join(there[n + 1 + m][0], i)
    segments = [(a, b, wide, layer)
                for a, b, wide, layer in (
                    (_xy(item, "start"), _xy(item, "end"), _num(item, "width"), _layers(item)[0])
                    for item in items if str(item[0]) == "segment" and _net(item) == net)
                if math.dist(a, b) > _SAME]  # fmt: skip
    if not segments:
        return found
    # The places: each point looked up is one with every point looked up before it
    # that is no further from it than a place is wide.
    cells: dict[tuple[str, int, int], list[tuple[float, float, int]]] = {}

    def node(layer: str, x: float, y: float) -> int:
        cx, cy = math.floor(x / _SAME), math.floor(y / _SAME)
        near = [(math.hypot(px - x, py - y), n)
                for dx in (-1, 0, 1) for dy in (-1, 0, 1)
                for px, py, n in cells.get((layer, cx + dx, cy + dy), ())]  # fmt: skip
        near = [(off, n) for off, n in near if off <= _SAME]
        if not near:
            group.append(len(group))
            near = [(1.0, len(group) - 1)]
        for _, other in near[1:]:
            found.join(other, near[0][1])
        if min(off for off, _ in near) > 0:
            cells.setdefault((layer, cx, cy), []).append((x, y, near[0][1]))
        return near[0][1]

    layers = np.array([layer for *_, layer in segments])
    lines = shapely.linestrings([[a, b] for a, b, *_ in segments])
    # Every point where something joins a track, by layer, and what is joined there
    # that is not on the track: an end beside it, as (the end, the point).
    points: dict[str, list[tuple[float, float]]] = {}
    beside: list[tuple[tuple[float, float], str, float, float]] = []
    for layer in sorted(set(layers)):
        on = np.flatnonzero(layers == layer)
        start = np.array([segments[k][0] for k in on])
        along = np.array([segments[k][1] for k in on]) - start
        wide = np.array([segments[k][2] for k in on])
        long = np.hypot(along[:, 0], along[:, 1])
        ends = np.concatenate([start, start + along])
        here = points.setdefault(layer, [(float(x), float(y)) for x, y in ends])
        for n in range(len(on)):
            ux, uy = along[n] / long[n]
            # Each end on the layer: how far along this track the nearest point of its
            # middle line is, and how far off that line the end is.
            off = ends - start[n]
            far = off[:, 0] * ux + off[:, 1] * uy
            aside = np.abs(off[:, 0] * uy - off[:, 1] * ux)
            between = (far > _SAME) & (far < long[n] - _SAME)
            for m in np.flatnonzero(between & (aside <= wide[n] / 2 + _NEAR)):
                x, y = (float(v) for v in start[n] + far[m] * np.array([ux, uy]))
                here.append((x, y))
                beside.append(((float(ends[m][0]), float(ends[m][1])), layer, x, y))
            # Each later track on the layer: where the two middle lines cross, as how
            # far along this one and how far along that one.
            gap, theirs = start[n + 1 :] - start[n], along[n + 1 :]
            with np.errstate(divide="ignore", invalid="ignore"):
                turn = ux * theirs[:, 1] - uy * theirs[:, 0]
                mine = (gap[:, 0] * theirs[:, 1] - gap[:, 1] * theirs[:, 0]) / turn
                reach = (gap[:, 0] * uy - gap[:, 1] * ux) / turn * long[n + 1 :]
                cross = ((mine > _SAME) & (mine < long[n] - _SAME)
                         & (reach > _SAME) & (reach < long[n + 1 :] - _SAME))  # fmt: skip
            for m in np.flatnonzero(cross):
                x, y = (float(v) for v in start[n] + mine[m] * np.array([ux, uy]))
                here.append((x, y))
    # A pad or a via: for each track whose middle line is within its copper, the point
    # of the line there nearest the pad's own place.
    for _, place, copper in lumps:
        for layer, shape in copper.items():
            for k in np.flatnonzero((layers == layer) & shapely.intersects(lines, shape)):
                point = nearest_points(shapely.intersection(lines[k], shape), place)[0]
                points[layer].append((point.x, point.y))
    # Every track is cut at each of those points its middle line passes through: at
    # the point of the line nearest it, which is one place with it. Each cut is how
    # far along the track it is, its node and where it is.
    cuts: list[list[tuple[float, int, float, float]]] = []
    every = {layer: np.array(here) for layer, here in points.items()}
    for a, b, _, layer in segments:
        spots = every[layer]
        length = math.dist(a, b)
        ux, uy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
        off = spots - np.array(a)
        far = np.clip(off[:, 0] * ux + off[:, 1] * uy, 0.0, length)
        away = np.hypot(off[:, 0] - far * ux, off[:, 1] - far * uy)
        cut = []
        for m in np.flatnonzero(away <= _SAME):
            x, y = a[0] + float(far[m]) * ux, a[1] + float(far[m]) * uy
            cut.append((float(far[m]), node(layer, x, y), x, y))
        cuts.append(sorted(cut))
    ends = [(node(layer, ex, ey), node(layer, x, y)) for (ex, ey), layer, x, y in beside]
    # The pieces between the cuts, each between two places, so none is of no length.
    # Copper laid twice is one strip: of the pieces on a layer between the same two
    # places, the widest.
    marks: list[tuple[int, str, float, float]] = []  # each cut: its node, layer and place
    whole: list[tuple[int, int]] = []  # each piece, as its two cuts among those
    laid: dict[tuple[str, frozenset[int]], tuple[int, int, float, float]] = {}
    for (_, _, wide, layer), cut in zip(segments, cuts, strict=True):
        first = len(marks)
        marks += [(n, layer, x, y) for _, n, x, y in cut]
        for m, ((at0, one, *_), (at1, two, *_)) in enumerate(
            zip(cut, cut[1:], strict=False), first
        ):
            if found.root(one) == found.root(two):
                continue
            whole.append((m, m + 1))
            key = (layer, frozenset((found.root(one), found.root(two))))
            if key not in laid or laid[key][3] < wide:
                laid[key] = (one, two, at1 - at0, wide)
    found.pieces.extend(laid.values())
    for one, two in ends:
        found.join(one, two)
    # A pad or a via is joined to the track within its copper at one place: of the cuts
    # within it that pieces of track within it join to each other, the nearest its own.
    was = [found.root(n) for n, *_ in marks]
    where = shapely.points([(x, y) for _, _, x, y in marks])
    on = np.array([layer for _, layer, _, _ in marks])
    joins = []
    for i, place, copper in lumps:
        for layer, shape in copper.items():
            within = (on == layer) & (shapely.distance(where, shape) <= _NEAR)
            together = {was[m]: was[m] for m in np.flatnonzero(within)}

            def head(x: int, together: dict[int, int] = together) -> int:
                while together[x] != x:
                    x = together[x]
                return x

            for one, two in whole:
                if within[one] and within[two]:
                    together[head(was[one])] = head(was[two])
            off = shapely.distance(where, place)
            nearest: dict[int, int] = {}
            for m in np.flatnonzero(within):
                if (h := head(was[m])) not in nearest or off[m] < off[nearest[h]]:
                    nearest[h] = int(m)
            joins += [(marks[m][0], face(i, layer)) for m in nearest.values()]
    for one, two in joins:
        found.join(one, two)
    return found


def _between(
    tracks: _Tracks, one: Sequence[int], two: Sequence[int], thick: float,
    through: float = 1.6, plating: float = PLATING.mm,
) -> tuple[float, float, float, int | None] | None:  # fmt: skip
    """What the tracks are between two ends, each the nodes of its pads taken as one
    point: the resistance in ohms with copper *thick* millimetres thick, and the
    length and the narrowest width, in millimetres, of the way of least resistance,
    and which of the barrels on that way has the least copper across (``_barrel``),
    None where it goes through none. A barrel is *through* millimetres long, the
    board's thickness, plated *plating* thick. Nothing of each where the ends are one
    piece of copper with no track or barrel between them. None where the tracks do
    not join them."""
    first, last = -1, -2  # the two ends, each as one node
    if {tracks.root(i) for i in one} & {tracks.root(i) for i in two}:
        return 0.0, 0.0, 0.0, None
    ends = {tracks.root(i): first for i in one} | {tracks.root(i): last for i in two}
    # Each resistor as (node, node, ohms, length, narrowest width, (the least area of a
    # barrel in it, which barrel)), and at each node the resistors that end there. A
    # barrel is no length of track and no width.
    ways: dict[int, tuple[int, int, float, float, float, tuple[float, int]]] = {}
    at: dict[int, set[int]] = {}
    resistors = [(a, b, RHO * (long / 1000) / ((wide / 1000) * (thick / 1000)), long, wide,
                  (math.inf, -1)) for a, b, long, wide in tracks.pieces]  # fmt: skip
    for k, (a, b, _, _, hole) in enumerate(tracks.barrels):
        area = _barrel(hole, plating)
        resistors.append((a, b, RHO * (through / 1000) / (area / 1e6), 0.0, math.inf, (area, k)))
    for a, b, ohms, long, wide, least in resistors:
        a, b = (ends.get(r, r) for r in (tracks.root(a), tracks.root(b)))
        if a != b:
            at.setdefault(a, set()).add(len(ways))
            at.setdefault(b, set()).add(len(ways))
            ways[len(ways)] = (a, b, ohms, long, wide, least)
    # Less of it, and the same between the ends: a dead end carries nothing and is
    # taken off, and two resistors that meet at a node nothing else is on are one.
    count, spare = len(ways), [x for x in at if x >= 0]
    while spare:
        x = spare.pop()
        if x < 0 or len(at.get(x, ())) not in (1, 2):
            continue
        gone = at.pop(x)
        over = [ways.pop(w) for w in gone]
        far = [a if b == x else b for a, b, *_ in over]
        for y in far:
            at[y] -= gone
        if len(far) == 2 and far[0] != far[1]:
            (_, _, r0, long0, wide0, least0), (_, _, r1, long1, wide1, least1) = over
            ways[count] = (far[0], far[1], r0 + r1, long0 + long1, min(wide0, wide1),
                           min(least0, least1))  # fmt: skip
            for y in far:
                at[y].add(count)
            count += 1
        spare += far
    # The way of least resistance from the first end, to everything it reaches.
    best: dict[int, tuple[float, float, float, tuple[float, int]]] = {}
    queue: list[tuple[float, float, float, tuple[float, int], int]] = [
        (0.0, 0.0, math.inf, (math.inf, -1), first)]  # fmt: skip
    while queue:
        r, long, narrow, least, here = heapq.heappop(queue)
        if here in best:
            continue
        best[here] = (r, long, narrow, least)
        for a, b, more, further, wide, less in (ways[w] for w in at.get(here, ())):
            to = a if b == here else b
            if to not in best:
                heapq.heappush(queue, (r + more, long + further, min(narrow, wide),
                                       min(least, less), to))  # fmt: skip
    if last not in best:
        return None
    # The resistance of the network between the ends: one amp in at the first and out
    # at the last, which is held at nought, and the first end's voltage is the ohms.
    index = {x: n for n, x in enumerate(x for x in best if x != last)}
    g = np.zeros((len(index), len(index)))
    for x in index:
        for a, b, r, *_ in (ways[w] for w in at[x]):
            g[index[x], index[x]] += 1 / r
            if (to := a if b == x else b) != last:
                g[index[x], index[to]] -= 1 / r
    amps = np.zeros(len(index))
    amps[index[first]] = 1.0
    _, long, narrow, (_, k) = best[last]
    return float(np.linalg.solve(g, amps)[index[first]]), long, narrow, None if k < 0 else k


def _barrel(hole: float, plating: float) -> float:
    """The copper across a via's barrel, in square millimetres, as KiCad's via
    calculator has it: pi times the hole and the plating, times the plating, the hole
    being the finished one."""
    return math.pi * (hole + plating) * plating


def measured(
    items: list[Node], paths: Sequence[Path], circuit: Circuit, copper: Length, rise: Rise,
    fill: tuple | None = None, *, thickness: Length = THICK,
    plating: Length = PLATING, ways_in: Mapping[str, str] | None = None,
    carried: Collection[Stretch] = (),
) -> tuple[Measured, ...]:  # fmt: skip
    """Each of *paths* as a routed board's *items* have it (see the module), their
    stretches found in *circuit* and the board's copper *copper* thick. Each reading
    has how wide a track its path's current needs to warm by no more than *rise*, and
    the neck of its stretch through all the copper of its net (``pkidl.neck``): a
    zone the board has KiCad's fill of is measured on that, and one it has none of on
    pkidl's model of its fill where *fill* is given, which is what
    ``pkidl.fill.fills`` takes after the items. *ways_in* is how a track comes in to each
    pin it was laid narrower for, by the pin's name, and *carried* are the stretches a pour
    said round some parts takes in both ends of. It does not raise for what the board
    is: a stretch whose measuring raises has a reading that says what was raised."""
    poured = {_net(zone) for zone in _pours(items)}
    nets: dict[str, _Tracks] = {}
    necks = Necks(items, fill)

    def read(stretch: Stretch, amps: float) -> Reading:
        net = stretch.net.name
        if net not in nets:
            nets[net] = _tracks(items, net)
        one, two = ([i for pin in end for i in nets[net].pads.get(str(pin), ())]
                    for end in stretch.ends)  # fmt: skip
        between = _between(nets[net], one, two, copper.mm, thickness.mm, plating.mm)
        # The neck is measured by itself: where measuring it raises, whatever it is,
        # the figures for the tracks are what they are without it.
        cut: dict[str, Any] = {}
        try:
            neck = necks.between(net, *([str(pin) for pin in end] for end in stretch.ends))
            if neck is not None:
                cut = {"neck": neck.width, "across": neck.across, "filled": neck.filled}
        except Exception as e:
            cut = {"neck_failed": f"{type(e).__name__}: {e}"}
        if between is None:
            return Reading(stretch, poured=net in poured, **cut)
        ohms, long, narrow, k = between
        if not math.isfinite(ohms) or (long and not math.isfinite(narrow)):
            raise ArithmeticError(f"its resistance comes out as {ohms:g}")
        via = None
        if k is not None:
            *_, x, y, hole = nets[net].barrels[k]
            via = Barrel((Length(round(x * 1_000_000)), Length(round(y * 1_000_000))),
                         Length(round(hole * 1_000_000)), _barrel(hole, plating.mm))  # fmt: skip
        return Reading(stretch, ohms, Length(round(long * 1_000_000)),
                       Length(round(narrow * 1_000_000)) if long else None,
                       ohms * amps, net in poured, **cut, via=via)  # fmt: skip

    found = []
    for path in paths:
        readings = []
        needs = needed(path.current, rise, copper)
        for stretch in path.stretches(circuit)[0]:
            try:
                reading = read(stretch, path.current.a)
            except Exception as e:  # whatever it is, the board is still written
                reading = Reading(stretch, poured=stretch.net.name in poured,
                                  failed=f"{type(e).__name__}: {e}")  # fmt: skip
            via = None if reading.via is None else replace(reading.via, needs=needs.mm * copper.mm)
            into = tuple((ways_in or {})[str(pin)] for end in stretch.ends for pin in end
                         if str(pin) in (ways_in or {}))  # fmt: skip
            readings.append(replace(reading, current=path.current, needs=needs, via=via,
                                    ways_in=into, carried=stretch in carried))  # fmt: skip
        found.append(Measured(path, tuple(readings)))
    return tuple(found)
