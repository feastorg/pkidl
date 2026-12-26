"""Pours round some parts: ``board.pour("VIN", layer="F.Cu", around=[q1, q3, c115])``.

``outlines`` works out where each is once the parts are placed. Nothing of it is kept from
one build to the next: the same parts in the same places give the same outlines.

An outline is the hull of the net's pads on what the pour is said round, on its layer, each
grown by the clearance. Each pad of the net in it joins it solidly, with no relief: it is
there to carry a current, and a spoke is half a millimetre wide. The fill keeps clear of
whatever else is in it, as any pour does.

The router keeps other nets' tracks out of it (``held``), but for room by each of their pads
for a via to the other face. Where that leaves a connection unmade it is let across.

Two of different nets that come within the clearance of each other share the room between
them: each part of it goes to the one whose pads are nearer. So each keeps its own pads and
what is nearest them, whatever order they are said in. What one loses by it is said
(``Around.said``), and which of its pads are no longer joined by it.
"""

from __future__ import annotations

import math
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass

import numpy as np
import shapely
from shapely.geometry import LineString, Polygon
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union

from pkidl.board import Point
from pkidl.circuit import natural
from pkidl.dsn import Wire
from pkidl.fill import _copper, _ref, _slit
from pkidl.intent import Pour
from pkidl.sexpr import Node

_STEP = 0.1  # mm: the grid on which it is asked whose pads are nearer
_ROUND = 0.01  # mm: a curve of an outline is this near where it is
_SPECK = 0.01  # square millimetres: less than this is nothing lost


@dataclass(frozen=True)
class Around:
    """A pour round some parts as the board has it: the outline of each of its *pieces*; the
    *pads* of its net, as ``Q1.5``, that each piece of what fills in them takes in; and what
    is to be *said* of it."""

    pour: Pour
    pieces: tuple[tuple[Point, ...], ...]
    pads: tuple[frozenset[str], ...]
    said: tuple[str, ...] = ()


def outlines(
    pours: Sequence[Pour], footprints: list[Node], clearance: float
) -> tuple[list[Around], list[str]]:
    """Where each of *pours* is on a board with these *footprints* placed and its copper
    *clearance* apart; and each that cannot be drawn, as a
    sentence."""
    problems: list[str] = []
    shapes: list[BaseGeometry] = []
    own: list[dict[str, BaseGeometry]] = []
    drawn: list[Pour] = []
    for pour in pours:
        pads = _named(footprints, pour)
        without = [str(of) for of in pour.around if not any(_is(name, str(of)) for name in pads)]
        if without:
            at = f" ({pour.source})" if pour.source else ""
            problems += [f"{pour}{at}: {of} has no pad of {pour.net} on {pour.layer}"
                         for of in without]  # fmt: skip
            continue
        drawn.append(pour)
        own.append(pads)
        shapes.append(unary_union([s.buffer(clearance) for s in pads.values()]).convex_hull)
    apart = clearance + 2 * _ROUND  # an outline is written that near where it is
    cut = list(shapes)
    lost: list[dict[str, float]] = [{} for _ in drawn]
    for i, a in enumerate(drawn):
        for j, b in enumerate(drawn[:i]):
            if a.net == b.net or a.layer != b.layer:
                continue
            room = shapes[i].buffer(apart / 2).intersection(shapes[j].buffer(apart / 2))
            if room.is_empty:
                continue
            near = _nearer(list(own[i].values()), list(own[j].values()), room)
            for k, other, theirs in ((i, b, room.difference(near)), (j, a, near)):
                # Less the slivers the smoothing left along the edge of the room.
                theirs = theirs.buffer(-_STEP).buffer(_STEP)
                less = cut[k].difference(theirs.buffer(apart / 2))
                gone = shapes[k].intersection(theirs).area
                if gone > _SPECK:
                    name = str(other.net)
                    lost[k][name] = lost[k].get(name, 0.0) + gone
                cut[k] = less
    # What the grid leaves nearer than the clearance, the one said later gives way in.
    for i, a in enumerate(drawn):
        for j, b in enumerate(drawn[:i]):
            if a.net != b.net and a.layer == b.layer:
                cut[i] = cut[i].difference(cut[j].buffer(apart))
    found = []
    for pour, shape, whole, pads, to in zip(drawn, cut, shapes, own, lost, strict=True):
        on = _named(footprints, pour, every=True)
        pieces = [p for p in _polygons(shape) if any(p.intersects(s) for s in pads.values())]
        pieces.sort(key=lambda p: (-round(p.area, 6), p.bounds))
        # What fills of it: other nets' pads can part an outline that is in one piece.
        others = [s.buffer(max(clearance, asked)) for net, s, asked, of
                  in _copper(footprints, pour.layer) if net != pour.net.name]  # fmt: skip
        thin = pour.min_thickness / 2
        fills = unary_union(pieces).difference(unary_union(others)).buffer(-thin).buffer(thin)
        takes: list[frozenset[str]] = []
        for part in sorted(_polygons(fills), key=lambda p: (-round(p.area, 6), p.bounds)):
            names = frozenset(n for n, s in on.items() if part.intersects(s))
            if names & set(pads) and not any(names <= had for had in takes):
                takes.append(names)
        found.append(Around(pour, tuple(tuple(_ring(p)) for p in pieces), tuple(takes),
                            _said(pour, whole.area, to, takes, set(pads))))  # fmt: skip
    return found, problems


def held(
    planes: Iterable[tuple[str, str, Sequence[Point]]], nets: Collection[str],
    footprints: list[Node], clearance: float, track: float, via: float,
) -> list[Wire]:  # fmt: skip
    """Strokes across each of *planes* of *nets*, for a router to keep other nets' tracks
    out of it: as wide as a *track*, and nearer each other than one fits between with its
    *clearance*. There are none by a pad of another net, where there is room for a *via* to
    lead it out to the other face. They are no copper of the board."""
    pitch = track + 0.9 * (track + 2 * clearance)
    found = []
    for net, layer, ring in planes:
        if net not in nets:
            continue
        others = [s.buffer(via + 2 * clearance) for of_net, s, _, of in _copper(footprints, layer)
                  if of_net != net and of is not None]  # fmt: skip
        inner = Polygon(ring).buffer(0).difference(unary_union(others)).buffer(-track / 2)
        if inner.is_empty:
            continue
        x0, y0, x1, y1 = inner.bounds
        for k in range(math.ceil((y1 - y0) / pitch)):
            y = y0 + (k + 0.5) * pitch
            across = inner.intersection(LineString([(x0 - 1, y), (x1 + 1, y)]))
            for piece in getattr(across, "geoms", [across]):
                if isinstance(piece, LineString) and piece.length > track:
                    ends = [(round(x, 3), round(v, 3)) for x, v in piece.coords]
                    found.append(Wire(net, layer, track, [ends[0], ends[-1]]))
    return found


def _is(pad: str, of: str) -> bool:
    """Whether *pad*, ``Q1.5``, is of *of*, a part or a pin."""
    return pad == of or pad.partition(".")[0] == of


def _named(footprints: list[Node], pour: Pour, every: bool = False) -> dict[str, BaseGeometry]:
    """The copper of each pad of the pour's net on its layer that is on what it is said
    round, or on anything with *every*."""
    names = [str(of) for of in pour.around]
    found: dict[str, BaseGeometry] = {}
    for net, shape, _, of in _copper(footprints, pour.layer):
        if of is None or net != pour.net.name:
            continue
        name = f"{_ref(of[0])}.{of[1][1]}"
        if every or any(_is(name, n) for n in names):
            found[name] = unary_union([found[name], shape]) if name in found else shape
    return dict(sorted(found.items(), key=lambda kv: natural(kv[0])))


def _nearer(a: list[BaseGeometry], b: list[BaseGeometry], room: BaseGeometry) -> BaseGeometry:
    """What of *room* is nearer to one of *a* than to any of *b*, asked of the middle of
    each square of a grid ``_STEP`` across, with the steps between them smoothed."""
    x0, y0, x1, y1 = (round(v / _STEP) for v in room.bounds)
    xs, ys = np.arange(x0 - 1, x1 + 1), np.arange(y0 - 1, y1 + 1)
    at = np.array([(x, y) for x in xs for y in ys])
    squares = shapely.box(*(at * _STEP).T, *((at + 1) * _STEP).T)
    squares, middles = squares[(there := shapely.intersects(squares, room))], (at + 0.5)[there]
    dots = shapely.points(middles * _STEP)
    mine = shapely.distance(dots, unary_union(a)) <= shapely.distance(dots, unary_union(b))
    return unary_union(list(squares[mine])).simplify(_STEP).buffer(0).intersection(room)


def _said(
    pour: Pour, whole: float, lost: dict[str, float], takes: list[frozenset[str]], pads: set[str]
) -> tuple[str, ...]:
    """What it gave up to another, and whether it is in pieces, as a sentence each."""
    at = f" ({pour.source})" if pour.source else ""
    said = []
    if lost:
        to = " and ".join(f"{mm2:.1f} mm² to that of {net}" for net, mm2 in sorted(lost.items()))
        said.append(f"{pour}{at} gives up {to}, whose pads are nearer, of the {whole:.1f} mm² "
                    "it was")  # fmt: skip
    left = sorted(pads - frozenset().union(*takes), key=natural)
    apart = [sorted(t & pads, key=natural) for t in takes] + [[pad] for pad in left]
    if len(apart) > 1:
        each = " apart from ".join(", ".join(names) for names in apart)
        said.append(f"{pour}{at} is in {len(apart)} pieces, with other nets' pads and pours "
                    f"between: {each}")  # fmt: skip
    return tuple(said)


def _polygons(shape: BaseGeometry) -> list[Polygon]:
    return [p for p in getattr(shape, "geoms", [shape])
            if isinstance(p, Polygon) and not p.is_empty]  # fmt: skip


def _ring(piece: Polygon) -> list[Point]:
    few = piece.simplify(_ROUND)
    ring = [
        (round(x, 3), round(y, 3)) for x, y in _slit(few if isinstance(few, Polygon) else piece)
    ]
    k = ring.index(min(ring))
    return ring[k:] + ring[:k]
