"""Reach: whether a track as wide as a path needs can come to each pin the path goes to.

A path's track is as wide as its current needs (``pkidl.paths.widths``), and at a pin of
fine pitch that can be wider than the room between the pads beside it. No router can then
bring it in, however long it tries. ``tight`` finds those pins before one is run.

A track ends at the middle of a pad, or at its hole, which is where a router brings it. The
widest that can leave the pad by one of its four sides is twice what is left, once the
clearance is taken off, between the way from there straight out to that side and the
nearest copper that is not of its net; the widest that can leave it is the most of the
four, on any layer the pad has copper on. Where the track goes from there is the
router's to find, and is not looked at. A pad is taken as ``pkidl.fill`` takes it.

Freerouting 2.5.0 keeps a hair more than the clearance: to a pad with 0.5 mm of room it
brought a track 0.496 mm wide and not one of 0.498 mm (2026-12-22). ``HAIR`` is that, and
is taken off the room each side of a track.
"""

from __future__ import annotations

import math
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass

from shapely.geometry import LineString
from shapely.geometry.base import BaseGeometry

from pkidl.circuit import natural
from pkidl.fill import _copper, _layers, _net, _pad_shape
from pkidl.footprint import pad_at
from pkidl.intent import Rules
from pkidl.sexpr import Node, find, find_all
from pkidl.units import Length

HAIR = 0.002  # mm: what a router keeps to over the clearance

Point = tuple[float, float]
Copper = tuple[BaseGeometry, float]  # what a track keeps clear of, and by how much


@dataclass(frozen=True)
class Tight:
    """A pin a path goes to that a track of the path's width cannot come to: the pin, its
    net, how *wide* the path's track is, and the *most* one that can leave it is."""

    pin: str
    net: str
    wide: Length
    most: Length

    def __str__(self) -> str:
        room = (f"has room for a track {self.most} wide at the most" if self.most > Length(0)
                else "has no room for a track")  # fmt: skip
        return (f"{self.pin} {room}, and the path on {self.net} needs {self.wide}: no such "
                "track can reach it. A larger rise=, a smaller clearance= or thicker "
                "copper= would let one")  # fmt: skip


@dataclass(frozen=True)
class _Pad:
    """A pad a path goes to: its middle, its copper, and the point straight out from the
    middle at each of its four sides."""

    pin: str
    net: str
    layers: tuple[str, ...]
    at: Point
    copper: BaseGeometry
    sides: tuple[Point, ...]


def tight(
    items: list[Node], wide: Mapping[str, Length], ends: Mapping[str, Collection[str]],
    rules: Rules, hole_clearance: float,
) -> list[Tight]:  # fmt: skip
    """Each pin among a board's *items*, its parts placed, that a track as *wide* as its
    net's path cannot come to: *ends* is the pads (``U1.4``) the paths on each net go to.
    Copper is kept as far from other nets' as *rules* say, and *hole_clearance*
    millimetres from an unplated hole."""
    others = {(net, layer): _others(items, net, layer, rules.clearance.mm, hole_clearance)
              for net in wide for layer in ("F.Cu", "B.Cu")}  # fmt: skip
    found: dict[str, Tight] = {}
    for pad in _pads(items, wide, ends):
        most = max(_room(LineString([pad.at, side]), others[pad.net, layer])
                   for layer in pad.layers for side in pad.sides)  # fmt: skip
        if most < wide[pad.net] and (pad.pin not in found or most < found[pad.pin].most):
            found[pad.pin] = Tight(pad.pin, pad.net, wide[pad.net], most)
    return list(found.values())


def _pads(items: list[Node], wide: Collection[str], ends: Mapping[str, Collection[str]]
          ) -> list[_Pad]:  # fmt: skip
    """The pads the paths on the nets in *wide* go to, in the order of their names."""
    found = []
    for fp in items:
        if str(fp[0]) != "footprint":
            continue
        ref = next(str(p[2]) for p in find_all(fp, "property") if p[1] == "Reference")
        for pad in find_all(fp, "pad"):
            net, pin = _net(pad), f"{ref}.{pad[1]}"
            layers = tuple(n for n in ("F.Cu", "B.Cu") if n in _layers(pad))
            if net not in wide or pin not in ends.get(net, ()) or not layers:
                continue
            at, shape = pad_at(fp, pad), _pad_shape(fp, pad)
            node = find(pad, "at")
            angle = math.radians(float(node[3]) if node is not None and len(node) > 3 else 0.0)
            far = shape.length  # further than any side of it
            sides = []
            for turn in range(4):
                a = -angle + turn * math.pi / 2
                ray = LineString([at, (at[0] + far * math.cos(a), at[1] + far * math.sin(a))])
                inside = ray.intersection(shape)
                x, y = max(inside.coords, key=lambda p: math.dist(p[:2], at))[:2]
                sides.append((float(x), float(y)))
            found.append(_Pad(pin, net, layers, at, shape, tuple(sides)))
    return sorted(found, key=lambda p: (natural(p.pin), p.at))


def _others(items: list[Node], net: str, layer: str, clearance: float, hole: float
            ) -> list[Copper]:  # fmt: skip
    """What a track of *net* on *layer* keeps clear of."""
    return [(shape, max(clearance, own, hole if of and str(of[1][2]) == "np_thru_hole" else 0))
            for on, shape, own, of in _copper(items, layer) if on != net]  # fmt: skip


def _room(line: LineString, others: Sequence[Copper]) -> Length:
    """How wide a track along *line* can be, to the whole micrometre below."""
    room = min((shape.distance(line) - gap - HAIR for shape, gap in others), default=math.inf)
    return Length(max(0, math.floor(min(room, 1000.0) * 2000 + 1e-6)) * 1000)
