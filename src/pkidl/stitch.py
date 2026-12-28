"""Stitching vias: vias on one net that join its pours on the two faces, placed after
routing where nothing else is.

``stitches`` is what a build puts in for ``Board.stitch``: from the pours of a routed
board as they fill, on a grid and beside it where the grid is taken, with a via for each
piece of pour that only a via would join. ``stitch_points`` is the grid alone, for a
board whose pours are not drawn yet.

A via is put only where, grown by the clearance, it touches no other copper: no pad of
any net, as a via is not put in a pad, no hole, no track or via of another net, and no
via of its own. Pads are as ``pkidl.fill`` has them, each where its copper is.
"""

from __future__ import annotations

import math
from collections.abc import Collection, Mapping
from dataclasses import dataclass

from shapely import prepare
from shapely.geometry import Point as SPoint
from shapely.geometry import Polygon
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union

from pkidl.board import Point
from pkidl.fill import _copper, _grow, _joined, _net, _on, _outline, _parts, _pours, _xy, fills
from pkidl.footprint import pad_at
from pkidl.sexpr import Node, find, find_all

FACES = ("F.Cu", "B.Cu")
# How far from a via a place with room for one may be, as a share of how far apart they are.
# The middle of a square of a grid is 0.71 of its pitch from the corners, and a place of the
# grid that is taken is 1 from the next: between the two, so that one is made up for and a
# via a little off the grid is not.
REACH = 0.8
_ROUND = 0.001  # mm: a via's place is written to this, so a room is drawn in by it
_SPECK = 1e-6  # square millimetres: less room than this is none


@dataclass(frozen=True)
class Stitched:
    """The vias that stitch *net*'s pours on the two faces, each by where it is."""

    net: str
    vias: tuple[Point, ...]

    def __str__(self) -> str:
        if not self.vias:
            return f"no via stitches the pours of {self.net}: nowhere is there room for one"
        n = len(self.vias)
        return f"{n} {'via stitches' if n == 1 else 'vias stitch'} the pours of {self.net}"


def _taken(
    items: list[Node], net: str, r: float, clearance: float, keep_from: Mapping[str, float]
) -> BaseGeometry:
    """Where the middle of a via of radius *r* on *net* cannot be for what else is on the
    board, each net's copper kept *clearance* from, or what *keep_from* says of it."""

    def keep(other: str, own: float = 0.0) -> float:
        return r + max(keep_from.get(other, clearance), own)

    grown = [_grow(shape, keep(other, own))
             for layer in FACES for other, shape, own, pad in _copper(items, layer)
             if other != net or pad is not None]  # fmt: skip
    for item in items:
        if str(item[0]) == "via" and _net(item) == net:  # no two drills touch
            size = find(item, "size")
            assert size is not None
            grown.append(_grow(SPoint(_xy(item, "at")), r + float(size[1]) / 2 + clearance))
        for pad in find_all(item, "pad") if str(item[0]) == "footprint" else ():
            # The hole as well: its pad's copper can be off it, or there can be none.
            drill = find(pad, "drill")
            across = [float(v) for v in drill[1:]
                      if not isinstance(v, list) and str(v) != "oval"] if drill else []  # fmt: skip
            if across:
                hole = SPoint(pad_at(item, pad))
                grown.append(_grow(hole, max(across) / 2 + keep(_net(pad))))
    return unary_union(grown)


def _polygons(shape: BaseGeometry) -> list[Polygon]:
    return [p for p in getattr(shape, "geoms", [shape]) if isinstance(p, Polygon)]


def _grid(room: BaseGeometry, box: Collection[float], pitch: float) -> list[Point]:
    """The points of a grid *pitch* apart over *box* that are in *room*."""
    x0, y0, x1, y1 = box
    prepare(room)
    return [p for i in range(math.ceil((x1 - x0) / pitch - 0.5))
            for j in range(math.ceil((y1 - y0) / pitch - 0.5))
            if room.covers(SPoint(p := (round(x0 + (i + 0.5) * pitch, 3),
                                        round(y0 + (j + 0.5) * pitch, 3))))]  # fmt: skip


def stitch_points(
    items: list[Node],
    net: str,
    outline: list[Point],
    *,
    pitch: float,
    diameter: float,
    clearance: float,
    edge: float,
    keep_from: dict[str, float] | None = None,
    avoid: list[list[Point]] | None = None,
    fill_gap: float = 0.625,
) -> list[Point]:
    """Grid points, *pitch* apart, where a *diameter* via on *net* fits.

    *items* are the board's footprints, tracks and vias; *outline* is the board
    edge as a closed polygon. A net in *keep_from* is kept that far from. No via goes
    inside, or within *clearance* of, an *avoid* polygon (a keepout). And none goes where
    its net's pour, taken to be over the whole board on both layers, would not reach it
    on both: *fill_gap* is the pour's clearance plus half its minimum width, and of what
    it leaves only the largest piece is counted, as the fill drops an island.
    """
    r, board = diameter / 2, Polygon(outline)
    room = board.buffer(-(r + edge)).difference(
        unary_union([_taken(items, net, r, clearance, keep_from or {}),
                     *(_grow(Polygon(a), r + clearance) for a in avoid or [])]))  # fmt: skip
    for layer in FACES:
        others = [_grow(s, fill_gap) for n, s, _, _ in _copper(items, layer) if n != net]
        pour = board.difference(unary_union(others))
        room = room.intersection(max(_polygons(pour), key=lambda p: p.area, default=Polygon()))
    return _grid(room, board.bounds, pitch)


def stitches(
    items: list[Node],
    net: str,
    outline: Polygon,
    edge: float,
    clearances: dict[str, float] | None = None,
    *,
    every: float,
    diameter: float,
    clearance: float,
) -> list[Point]:
    """Where vias *diameter* across join *net*'s pours on the two faces of a routed board,
    *every* mm apart at the most where there is room. *items*, *outline*, *edge* and
    *clearances* are as for ``pkidl.fill.fills``; *clearance* is the rules'.

    A via has all its copper in a piece of pour on each face. Between each two pieces
    that lie over each other the vias are on one grid, and then wherever a via fits
    further than ``REACH`` of *every* from one. A piece no pad or via holds, which the
    fill would drop, is kept by the via that joins it to one that is held; two such pieces are not
    joined to each other alone."""
    r = diameter / 2
    nodes, of, vias = _on(items, net)
    pieces = fills(items, outline, edge, clearances, islands=net)
    parts, whole = _parts(_pours(items), pieces, net, nodes, of)
    root, _, _ = _joined(nodes, of, parts, whole)
    barred = [_grow(_outline(z), r) for z in items if str(z[0]) == "zone"
              and (rules := find(z, "keepout")) is not None
              and (said := find(rules, "vias")) is not None
              and str(said[1]) == "not_allowed"]  # fmt: skip
    keep = {n: max(clearance, c) for n, c in (clearances or {}).items()}
    taken = unary_union([_taken(items, net, r, clearance, keep), *barred])
    rooms: dict[tuple[int, int], BaseGeometry] = {}
    inner = [(layer, part.buffer(-r - _ROUND)) for layer, part in parts]
    for i, (_, front) in ((i, f) for i, f in enumerate(inner) if f[0] == FACES[0]):
        front = front.difference(taken.buffer(_ROUND))
        for j, (_, back) in ((j, b) for j, b in enumerate(inner) if b[0] == FACES[1]):
            if front.intersects(back) and (room := front.intersection(back)).area > _SPECK:
                rooms[i, j] = room

    held = {root(i) for i in of}  # what a pad is joined to, and then what a via joins to it
    used: list[tuple[int, int]] = []
    while more := [
        ij for ij in rooms
        if ij not in used and any(root(len(nodes) + k) in held for k in ij)
    ]:  # fmt: skip
        used += more
        held |= {root(len(nodes) + k) for ij in more for k in ij}

    reach, apart = REACH * every, diameter + clearance
    found: list[Point] = []
    for i, j in sorted(used):
        room = rooms[i, j]
        # On a grid of the sheet, so that an edge that moves takes no via with it.
        x0, y0, x1, y1 = outline.bounds
        sheet = (math.floor(x0 / every) * every, math.floor(y0 / every) * every, x1, y1)
        at = _grid(room, sheet, every)
        there = [nodes[v][1][FACES[0]] for v in sorted(vias)]
        rest = room.difference(unary_union(
            [_grow(SPoint(p), max(reach, apart)) for p in at]
            + [_grow(dot.centroid, reach) for dot in there
               if dot.intersects(parts[i][1]) and dot.intersects(parts[j][1])]))  # fmt: skip
        while bits := [p for p in _polygons(rest) if p.area > _SPECK]:
            bit = min(bits, key=lambda p: (-round(p.area, 6), p.bounds))
            mid = bit.centroid if bit.covers(bit.centroid) else bit.representative_point()
            p = (round(mid.x, 3), round(mid.y, 3))
            at.append(p)
            rest = rest.difference(_grow(SPoint(p), max(reach, apart)))
        found += at
    return found
