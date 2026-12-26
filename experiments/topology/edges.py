"""Parts at an edge of the board: how far the body of one stands over it, and which side is its
front.

A body is what the footprint draws of it for the fabrication, or its courtyard if it has no such
drawing, or its silk. Which side is the front is only said where something says it: a line that
the footprint marks as the board's edge, an area that pkidl has noted for the part, or a body that
goes well past the pads on one side and on no other, as a socket's does whose pins are behind it.
"""

from __future__ import annotations

import math
import re
from collections.abc import Collection

import shapely
from copper import NM, Copper
from shapely.geometry.base import BaseGeometry

from pkidl.annotations import fit, shipped
from pkidl.footprint import library_form
from pkidl.importer import _property
from pkidl.placement import Box, _item_box, _moved, _Shape, _shape, _turn, _turned
from pkidl.sexpr import Node, find, find_all

SIDES = {"left": (0, -1), "top": (1, -1), "right": (2, 1), "bottom": (3, 1)}  # end of a box, out
FACES = {"left": (-1, 0), "up": (0, -1), "right": (1, 0), "down": (0, 1)}
OF_EDGE = {"left": "left", "right": "right", "top": "up", "bottom": "down"}
DRAWN = {"Fab": "drawing", "CrtYd": "courtyard", "SilkS": "silk"}  # where a body is looked for
AT = 1 * NM  # a body no further than this from an edge is at it
PAST = 2 * NM  # a body so much further past the pads on one side than on the others has its front
MARK = re.compile(r"\b(pcb|board)('s)?\s+edge\b|\bedge of (the )?(pcb|board)\b", re.I)
Front = tuple[str, str, float | None]  # a side, what says so, and how far it goes over the edge
Stood = tuple[str, int, str | None]  # an edge, how far inside it a body stood, its front's way


def _drawings(fp: Node) -> list[tuple[Node, str]]:
    some = [n for n in fp[2:] if isinstance(n, list) and str(n[0]).startswith("fp_")]
    return [(n, str(on[1])) for n in some if (on := find(n, "layer")) is not None]


def body(fp: Node) -> tuple[_Shape, str]:
    """The box round the body of a footprint, and what it is read from."""
    for layer, called in DRAWN.items():
        boxes = [b for item, on in _drawings(fp) if on.endswith(f".{layer}")
                 and item[0] != "fp_text" and (b := _item_box(item)) is not None]  # fmt: skip
        if boxes and _size(box := _round(boxes)):
            return _Shape((), box, False), called
    return _Shape((), _shape(fp).box, False), "pads"


def _round(boxes: Collection[Box]) -> Box:
    x0, y0, x1, y1 = zip(*boxes, strict=True)
    return min(x0), min(y0), max(x1), max(y1)


def _size(box: Box) -> bool:
    return box[2] > box[0] and box[3] > box[1]


def front(fp: Node, name: str) -> Front | None:
    """Which side of the footprint is the part's front, as it is drawn there, if that is known."""
    copper = [b for _, b in _shape(fp).copper]
    if not copper:
        return None
    pads, box = _round(copper), body(fp)[0].box
    lines = []
    for text, layer in _drawings(fp):
        if text[0] != "fp_text" or not MARK.search(str(text[2])):
            continue
        at = find(text, "at")
        assert at is not None
        x, y = (float(v) * NM for v in at[1:3])
        for line, on in _drawings(fp):
            if line[0] != "fp_line" or on != layer or (b := _item_box(line)) is None:
                continue
            i = 0 if b[0] == b[2] else 1  # which way the line is from the pads
            if b[i] == b[i + 2] and 2 * (b[3 - i] - b[1 - i]) >= box[3 - i] - box[1 - i]:
                out = 2 * b[i] > pads[i] + pads[i + 2]
                side = [*SIDES][i + 2 * out]
                over = (box[i + 2] - b[i] if out else b[i] - box[i]) / NM
                off = math.hypot(max(b[0] - x, x - b[2], 0), max(b[1] - y, y - b[3], 0))
                lines.append((abs(over) < 0.01, off, side, over))
    # A line that is only the body's own outline is the mark if there is no other for it to be.
    if lines and (not min(lines)[0] or len({side for *_, side, _ in lines}) == 1):
        *_, side, over = min(lines)
        return side, "its footprint marks the board's edge", over
    note = shipped().get(name.rpartition(":")[2])
    try:
        areas = fit(note, fp) if note else {}
    except ValueError:  # another part of that name
        areas = {}
    for area, b in areas.items():
        if (found := _past(b, pads, 0)) is not None:
            return found[0], f"its {area} is there", None
    if (found := _past(box, pads, PAST)) is not None:
        return found[0], f"its body goes {found[1] / NM:.1f} mm past its pads there", None
    return None


def _past(box: Box, pads: Box, least: int) -> tuple[str, int] | None:
    """The one side on which the *box* goes past the *pads*, by so much more than on the others."""
    far = sorted(((out * (box[i] - pads[i]), side) for side, (i, out) in SIDES.items()),
                 reverse=True)  # fmt: skip
    return (far[0][1], far[0][0]) if far[0][0] > max(far[1][0], 0) + least else None


def faces(side: str, rot: float, back: bool) -> str | None:
    """Which way a *side* of a footprint is on the board, with the part so turned."""
    if rot % 90:
        return None
    to = _turn(*FACES[OF_EDGE[side]], int(rot) % 360, back)
    return next(way for way, step in FACES.items() if step == to)


def edge_at(rim: BaseGeometry, side: str, box: Box) -> int:
    """Where the board ends on that *side* beside the *box*: in a notch, that is its bottom."""
    i, _ = SIDES[side]
    low, high = [*rim.bounds[:2]], [*rim.bounds[2:]]
    low[1 - i % 2], high[1 - i % 2] = box[1 - i % 2] + 1, box[3 - i % 2] - 1
    some = rim.intersection(shapely.box(*low, *high))
    return round((rim if some.is_empty else some).bounds[i])


def inset(rim: BaseGeometry, side: str, box: Box) -> int:
    """How far inside that edge the *box* is; less than 0 if it is over it."""
    i, out = SIDES[side]
    return out * (edge_at(rim, side, box) - box[i])


def by_edge(side: str, far: float) -> str:
    """Such a distance inside an edge, in words."""
    how = f"{abs(far) / NM:.2f} mm {'over' if far < 0 else 'inside'}"
    return f"{how if abs(far) >= 5000 else 'at'} the {side} edge"


def needs(shape: _Shape, box: Box, side: str, margin: int, free: Collection[str] = ()
          ) -> tuple[int, str]:  # fmt: skip
    """How far inside a straight edge the *box* of a body has to be for each pad of the *shape* to
    keep the *margin*, but for those that are *free* of it; and the pad that it is for."""
    i, out = SIDES[side]
    some = [(margin - out * (box[i] - pad[i]), n) for n, pad in shape.copper if n not in free]
    return max(some, default=(-math.inf, ""))  # type: ignore[return-value]


def made_for(fp: Node) -> set[str]:
    """The pads that are made to be at the edge of a board: half holes, and those that are pushed
    into a socket."""
    return {str(p[1]) for p in find_all(fp, "pad") if p[2] == "connect"
            or ((kind := find(p, "property")) and kind[1] == "pad_prop_castellated")}  # fmt: skip


def stood(board: Node, c: Copper, refs: Collection[str]) -> dict[str, Stood]:
    """At which edge each of *refs* stands on the *board*, of those that are at one."""
    out = {}
    for fp in find_all(board, "footprint"):
        ref = _property(fp, "Reference")
        if ref not in refs or ref not in c.poses:
            continue
        x, y, rot, on = c.poses[ref]
        lib, back = library_form(fp), on == "B.Cu"
        box = _moved(_turned(body(lib)[0], rot, back).box, round(x), round(y))
        far, side = min((inset(c.edges, side, box), side) for side in SIDES)
        if far <= AT:
            known = front(lib, str(fp[1]))
            out[str(ref)] = side, far, known and faces(known[0], rot, back)
    return out
