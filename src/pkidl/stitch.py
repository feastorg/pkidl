"""Stitching vias: a grid of vias on one net, placed after routing where nothing else is.

A via is put only where, grown by the clearance, it touches no other copper: no pad of
any net, as a via is not put in a pad, no hole, no track or via of another net, and no
via of its own. Pads are as ``pkidl.fill`` has them, each where its copper is. It must
lie inside *outline* by *edge*. Whether the pours then reach it is for the zone fill;
check the filled board.
"""

from __future__ import annotations

import math
from collections.abc import Collection, Mapping

from shapely import prepare
from shapely.geometry import Point as SPoint
from shapely.geometry import Polygon
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union

from pkidl.board import Point
from pkidl.fill import _copper, _grow, _net, _xy
from pkidl.footprint import pad_at
from pkidl.sexpr import Node, find, find_all

FACES = ("F.Cu", "B.Cu")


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
