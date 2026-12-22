"""Place footprint reference designators, and labels, where they can be read.

Each footprint's Reference goes to the first of a few spots around its courtyard (above,
below, left, right, then where the library put it) whose text box is clear of copper
pads, of vias with their solder mask open, of silkscreen graphics and text already on
that side, of the other parts on that side where that is asked, and of the board edge.
A reference with no clear spot moves to the fab layer: it stays in the assembly
drawing, off the silkscreen.

A label goes by the pin or the part it labels, and gets its place before the references
do (``place_labels``).

Text size is estimated from KiCad's stroke font: at most the height per character,
plus the stroke. Boxes are axis-aligned; a rotated pad or graphic is taken
by its bounding box, which is conservative.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from itertools import pairwise
from typing import TYPE_CHECKING

from shapely import box as area
from shapely.geometry import Polygon
from shapely.prepared import prep

from pkidl.circuit import natural
from pkidl.footprint import board_xy, pad_at
from pkidl.sexpr import Node, find, find_all, num

if TYPE_CHECKING:
    from pkidl.board import Point

Box = tuple[float, float, float, float]  # x0, y0, x1, y1
MIN_TEXT = 0.8  # mm: the smallest reference height tried, the Slice minimum
NEAR = 4.0  # mm beyond a part's courtyard that its reference may go
# mm: the heights a label is tried at, the largest first, and the width of its lines. JLCPCB
# asks for 1.0 and 0.15 or more, and PCBWay for 0.8 and 0.15 (capability pages, 2026-12-22).
SIZES = (1.0, 0.9, MIN_TEXT)
STROKE = 0.15
GAP = 0.25  # mm between a label and what it keeps off
STEP = 0.25  # mm between the places tried for a label
LEADING = 0.05  # mm between a part's labels, one above another
WORD = 0.35  # of the height: the least between two labels in one line of text
TURNED = 1.0  # mm further from its pins a level label may be before a turned one is better
_GRAPHICS = ("fp_line", "fp_rect", "fp_circle", "fp_arc", "fp_poly")


def reference(fp: Node) -> Node | None:
    """A placed footprint's Reference, as the property it is."""
    return next((p for p in find_all(fp, "property") if p[1] == "Reference"), None)


def _side(layer: str) -> str:
    return "B" if layer.startswith("B.") else "F"


def _grow(b: Box, d: float) -> Box:
    return (b[0] - d, b[1] - d, b[2] + d, b[3] + d)


def _contains(outer: Box, b: Box) -> bool:
    return outer[0] <= b[0] and b[2] <= outer[2] and outer[1] <= b[1] and b[3] <= outer[3]


def _overlap(a: Box, b: Box) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _off(a: Box, b: Box) -> float:
    """How far apart two boxes are, along x or along y, the larger: 0 where they meet."""
    return max(a[0] - b[2], b[0] - a[2], a[1] - b[3], b[1] - a[3], 0.0)


def _union(boxes: list[Box]) -> Box:
    return (min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes))  # fmt: skip


def _readable(box: Box, near: list[Box], own: Box | None, others: list[Box], gap: float) -> bool:
    """Whether a text in *box* is clear of what is *near*, and of the bodies of *others*,
    with none of those nearer to it than its *own* part's."""
    if any(_overlap(_grow(box, gap), o) for o in near):
        return False
    return own is None or all(_off(box, b) >= max(gap, _off(box, own)) for b in others)


def _inside(outline: Box | Polygon, edge: float) -> Callable[[Box], bool]:
    """Whether a box is on the board, *edge* or more from its outline."""
    if isinstance(outline, Polygon):
        within = prep(outline.buffer(-edge))
        return lambda b: within.contains(area(*b))
    x0, y0, x1, y1 = outline
    return lambda b: _contains((x0 + edge, y0 + edge, x1 - edge, y1 - edge), b)


def text_box(text: str, at: Point, size: float, thickness: float, angle: float) -> Box:
    """The axis-aligned box of a one-line text centred at *at*, rotated by *angle*."""
    w = len(text) * size * 1.0 + thickness
    h = size + thickness
    r = math.radians(angle)
    bw = abs(w * math.cos(r)) + abs(h * math.sin(r))
    bh = abs(w * math.sin(r)) + abs(h * math.cos(r))
    return (at[0] - bw / 2, at[1] - bh / 2, at[0] + bw / 2, at[1] + bh / 2)


def line_box(
    text: str, at: Point, size: float, thickness: float, angle: float, justify: str, mirror: bool
) -> Box:
    """The box of a one-line text with its end *justify*, or its middle, at *at*, with room
    under the line for a letter that hangs below it. *mirror* is a text on the back."""
    shown = re.sub(r"~\{([^}]*)\}", r"\1", text)  # KiCad's mark for a bar over a name
    w = len(shown) * size + thickness
    start = {"left": 0.0, "right": -w}.get(justify, -w / 2)
    hangs = size / 3 if set(shown) & set("gjpqy_,;()[]{}|@$Q") else 0.0
    down = (-(size + thickness) / 2, (size + thickness) / 2 + hangs)
    r = math.radians(angle)
    cos, sin, way = math.cos(r), math.sin(r), -1 if mirror else 1
    corners = [(at[0] + way * u * cos + v * sin, at[1] - way * u * sin + v * cos)
               for u in (start, start + w) for v in down]  # fmt: skip
    return _union([(x, y, x, y) for x, y in corners])


def _graphic_boxes(fp: Node, layer_suffix: str) -> list[tuple[str, Box]]:
    """(side, box) of a placed footprint's graphics on layers ending *layer_suffix*."""
    out = []
    for g in fp[1:]:
        if not (isinstance(g, list) and g and str(g[0]) in _GRAPHICS):
            continue
        layer = find(g, "layer")
        if layer is None or not str(layer[1]).endswith(layer_suffix):
            continue
        pts: list[tuple[float, float]] = []
        for key in ("start", "mid", "end", "center"):
            v = find(g, key)
            if v is not None:
                pts.append((float(v[1]), float(v[2])))
        pts_node = find(g, "pts")
        if pts_node is not None:
            pts += [(float(p[1]), float(p[2])) for p in find_all(pts_node, "xy")]
        center = find(g, "center")
        if str(g[0]) == "fp_circle" and center is not None and len(pts) == 2:
            cx, cy = float(center[1]), float(center[2])
            r = math.dist(*pts)
            pts += [(cx - r, cy - r), (cx + r, cy + r)]
        board = [board_xy(fp, x, y) for x, y in pts]
        if board:
            xs, ys = [p[0] for p in board], [p[1] for p in board]
            out.append((_side(str(layer[1])), (min(xs), min(ys), max(xs), max(ys))))
    return out


def silk_box(fp: Node) -> Box | None:
    """The bounding box of a placed footprint's silkscreen graphics, either side."""
    boxes = [b for _, b in _graphic_boxes(fp, ".SilkS")]
    return _union(boxes) if boxes else None


def _fp_text_boxes(fp: Node) -> list[tuple[str, Box]]:
    """A placed footprint's own visible silkscreen text (``fp_text user``)."""
    out = []
    for t in find_all(fp, "fp_text"):
        at, layer = find(t, "at"), find(t, "layer")
        if at is None or layer is None or not str(layer[1]).endswith("SilkS") or find(t, "hide"):
            continue
        effects = find(t, "effects")
        font = find(effects, "font") if effects is not None else None
        size_node = find(font, "size") if font is not None else None
        size = float(size_node[1]) if size_node is not None else 1.0
        angle = float(at[3]) if len(at) > 3 else 0.0
        pos = board_xy(fp, float(at[1]), float(at[2]))
        out.append((_side(str(layer[1])), text_box(str(t[2]), pos, size, 0.15, angle)))
    return out


def _pad_boxes(fp: Node) -> list[tuple[str, Box]]:
    """(side, box) of each pad's copper, which is off its hole by the drill's offset, and
    of its hole, which goes through both sides."""
    out = []
    for pad in find_all(fp, "pad"):
        size, pa, layers = find(pad, "size"), find(pad, "at"), find(pad, "layers")
        if size is None or pa is None or layers is None:
            continue
        w, h = float(size[1]), float(size[2])
        angle = float(pa[3]) if len(pa) > 3 else 0.0
        if round(angle) % 180 == 90:
            w, h = h, w
        elif round(angle) % 90:
            w = h = math.hypot(w, h)
        x, y = pad_at(fp, pad)
        drill = find(pad, "drill")
        if drill is not None:
            across = max(
                (float(v) for v in drill[1:] if not isinstance(v, list) and v != "oval"),
                default=0.0,
            )
            out += [(s, _grow((x, y, x, y), across / 2)) for s in "FB"]
            if (off := find(drill, "offset")) is not None:
                # It turns with the pad: counter-clockwise with y down.
                r, ox, oy = math.radians(angle), float(off[1]), float(off[2])
                x += ox * math.cos(r) + oy * math.sin(r)
                y += oy * math.cos(r) - ox * math.sin(r)
        names = [str(n) for n in layers[1:]]
        sides = [s for s, n in (("F", "F.Cu"), ("B", "B.Cu")) if n in names or "*.Cu" in names]
        out += [(s, (x - w / 2, y - h / 2, x + w / 2, y + h / 2)) for s in sides]
    return out


def _body(fp: Node) -> Box | None:
    """The box around a placed footprint's body: its pads and what is drawn of it on the
    fab layer and the silk, or its courtyard where it has no fab drawing."""
    drawn = _graphic_boxes(fp, ".Fab") or _graphic_boxes(fp, ".CrtYd")
    boxes = [b for _, b in (*drawn, *_graphic_boxes(fp, ".SilkS"), *_pad_boxes(fp))]
    return _union(boxes) if boxes else None


def _face(fp: Node) -> str:
    layer = find(fp, "layer")
    return "F" if layer is None else _side(str(layer[1]))


def _open_via_boxes(via: Node) -> list[tuple[str, Box]]:
    """(side, box) of a via on each face it says its solder mask is open on."""
    at, size, tenting = find(via, "at"), find(via, "size"), find(via, "tenting")
    if at is None or size is None or tenting is None:
        return []
    x, y, r = float(at[1]), float(at[2]), float(size[1]) / 2
    faces = [(s, find(tenting, face)) for s, face in (("F", "front"), ("B", "back"))]
    return [(s, (x - r, y - r, x + r, y + r)) for s, f in faces if f is not None and f[1] == "no"]


def _via_holes(items: list[Node]) -> list[tuple[str, Box]]:
    """(side, box) of each via's hole, which a tented via has too."""
    out = []
    for via in items:
        if isinstance(via, list) and via and via[0] == "via":
            at, drill = find(via, "at"), find(via, "drill")
            assert at is not None and drill is not None
            x, y = float(at[1]), float(at[2])
            out += [(s, _grow((x, y, x, y), float(drill[1]) / 2)) for s in "FB"]
    return out


def _local(fp: Node, bx: float, by: float) -> Point:
    """The inverse of ``board_xy``: a board point in the footprint's own frame."""
    at = find(fp, "at")
    assert at is not None
    x0, y0 = float(at[1]), float(at[2])
    r = math.radians(float(at[3]) if len(at) > 3 else 0.0)
    dx, dy = bx - x0, by - y0
    return (
        round(dx * math.cos(r) - dy * math.sin(r), 4),
        round(dx * math.sin(r) + dy * math.cos(r), 4),
    )


def multiline_box(text: str, at: Point, size: float, thickness: float, angle: float) -> Box:
    """The box of a text of one or more lines centred at *at*."""
    lines = text.split("\n")
    bx0, by0, bx1, by1 = text_box(max(lines, key=len), at, size, thickness, angle)
    grow = (len(lines) - 1) * size * 1.6 / 2  # KiCad's line spacing, about 1.6 x height
    if round(angle) % 180 == 90:
        return (bx0 - grow, by0, bx1 + grow, by1)
    return (bx0, by0 - grow, bx1, by1 + grow)


def _obstacles(items: list[Node], include_references: bool = True) -> list[tuple[str, Box]]:
    """(side, box) of everything a silkscreen text must keep off: pads, vias with
    their mask open, silk graphics, footprint and board silk text."""
    obstacles: list[tuple[str, Box]] = []
    for fp in items:
        if isinstance(fp, list) and fp and str(fp[0]) == "footprint":
            obstacles += _pad_boxes(fp)
            obstacles += _graphic_boxes(fp, ".SilkS")
            obstacles += _fp_text_boxes(fp)
            prop = reference(fp) or []
            layer, pat = find(prop, "layer"), find(prop, "at")
            if (
                include_references
                and layer is not None
                and pat is not None
                and str(layer[1]).endswith("SilkS")
            ):
                angle = float(pat[3]) if len(pat) > 3 else 0.0
                pos = board_xy(fp, float(pat[1]), float(pat[2]))
                obstacles.append(
                    (_side(str(layer[1])), text_box(str(prop[2]), pos, 1.0, 0.15, angle))
                )
    for t in items:
        if isinstance(t, list) and t and str(t[0]) == "via":
            obstacles += _open_via_boxes(t)
        if not (isinstance(t, list) and t and str(t[0]) == "gr_text"):
            continue
        at, layer, effects = find(t, "at"), find(t, "layer"), find(t, "effects")
        font = find(effects, "font") if effects is not None else None
        size_node = find(font, "size") if font is not None else None
        size = float(size_node[1]) if size_node is not None else 1.0
        if at is None or layer is None or not str(layer[1]).endswith("SilkS"):
            continue
        angle = float(at[3]) if len(at) > 3 else 0.0
        where = (float(at[1]), float(at[2]))
        justify = (find(effects, "justify") if effects is not None else None) or []
        end = next((str(j) for j in justify if j in ("left", "right")), "")
        if end:
            box = line_box(str(t[1]), where, size, 0.15, angle, end, "mirror" in justify)
        else:
            box = multiline_box(str(t[1]), where, size, 0.15, angle)
        obstacles.append((_side(str(layer[1])), box))
    return obstacles


def nearest_clear_spot(
    items: list[Node],
    text: str,
    near: Point,
    outline: Box,
    *,
    layer: str = "F.SilkS",
    size: float = 1.0,
    thickness: float = 0.15,
    gap: float = 0.25,
    edge: float = 0.5,
    step: float = 0.5,
) -> Point | None:
    """The spot nearest *near*, on a *step* grid, where *text* fits clear of everything.

    For a board text placed by the layout (a title or source label), so a placement
    change cannot leave it over a part.
    """
    obstacles = [o for s, o in _obstacles(items) if s == _side(layer)]
    x0, y0, x1, y1 = outline
    inside = (x0 + edge, y0 + edge, x1 - edge, y1 - edge)
    nx, ny = int((x1 - x0) / step) + 1, int((y1 - y0) / step) + 1
    grid = [
        (round(x0 + i * step, 3), round(y0 + j * step, 3)) for i in range(nx) for j in range(ny)
    ]
    for spot in sorted(grid, key=lambda p: (math.dist(p, near), p)):
        box = multiline_box(text, spot, size, thickness, 0.0)
        if not (
            inside[0] <= box[0]
            and box[2] <= inside[2]
            and inside[1] <= box[1]
            and box[3] <= inside[3]
        ):
            continue
        if not any(_overlap(_grow(box, gap), o) for o in obstacles):
            return spot
    return None


def place_references(
    items: list[Node],
    outline: Box | Polygon,
    *,
    gap: float = 0.25,
    edge: float = 0.5,
    keep: frozenset[str] = frozenset(),
    legible: bool = False,
) -> dict[str, str]:
    """Move each footprint's Reference (refs in *keep* excepted) to a readable spot.

    *items* are the board's footprints, texts and vias; *outline* the board's outline, or its
    bounding box. With *legible*, as a build asks, a reference is also off
    the holes of vias, on no other part's body, which hides it once the part is there,
    and no nearer to one than to its own, which it would name; a small one's lines are no
    thinner than can be printed. Returns, per reference moved off the silkscreen, the fab
    layer it went to.
    """
    footprints = [i for i in items if isinstance(i, list) and i and str(i[0]) == "footprint"]
    obstacles = _obstacles(items, include_references=False)
    if legible:
        obstacles += _via_holes(items)
    inside = _inside(outline, edge)
    bodies = [(fp, _face(fp), box) for fp in footprints
              if legible and (box := _body(fp)) is not None]  # fmt: skip
    moved: dict[str, str] = {}
    thin = STROKE if legible else MIN_TEXT * 0.15
    for fp in footprints:
        prop = reference(fp)
        if prop is None:
            continue
        ref = str(prop[2])
        layer = find(prop, "layer")
        if (
            ref in keep
            or layer is None
            or not str(layer[1]).endswith("SilkS")
            or find(prop, "hide")
        ):
            continue
        side = _side(str(layer[1]))
        effects = find(prop, "effects")
        font = find(effects, "font") if effects is not None else None
        size_node = find(font, "size") if font is not None else None
        thick_node = find(font, "thickness") if font is not None else None
        size = float(size_node[1]) if size_node is not None else 1.0
        thick = float(thick_node[1]) if thick_node is not None else 0.15
        pat = find(prop, "at")
        assert pat is not None
        angle = float(pat[3]) if len(pat) > 3 else 0.0
        here = board_xy(fp, float(pat[1]), float(pat[2]))
        court = [b for s, b in _graphic_boxes(fp, ".CrtYd")]
        own = next((b for part, _, b in bodies if part is fp), None)
        around = _union(court) if court else own
        cx0, cy0, cx1, cy1 = (*here, *here) if around is None else around
        near = [o for s, o in obstacles if s == side]
        others = [b for part, s, b in bodies if s == side and part is not fp]

        placed = False
        # At the library's size first, then at the Slice minimum text height.
        for sz, th_ in ((size, thick), (min(size, MIN_TEXT), min(thick, thin))):
            w0, h0, w1, h1 = text_box(ref, (0.0, 0.0), sz, th_, angle)
            tw, th = w1 - w0, h1 - h0
            mx, my = (cx0 + cx1) / 2, (cy0 + cy1) / 2
            left, right = cx0 - gap - tw / 2, cx1 + gap + tw / 2
            above, below = cy0 - gap - th / 2, cy1 + gap + th / 2
            spots = [(mx, above), (mx, below), (left, my), (right, my), here, (mx, my),
                     (left, above), (right, above), (left, below), (right, below)]  # fmt: skip
            for spot in spots:
                box = text_box(ref, spot, sz, th_, angle)
                if inside(box) and _readable(box, near, own, others, gap):
                    lx, ly = _local(fp, *spot)
                    pat[1], pat[2] = num(lx), num(ly)
                    if sz != size and size_node is not None and thick_node is not None:
                        size_node[1], size_node[2], thick_node[1] = num(sz), num(sz), num(th_)
                    obstacles.append((side, box))
                    placed = True
                    break
            if placed:
                break
        if not placed:
            # Last, the nearest clear spot within reach of the part, at the minimum size.
            sz, th_ = min(size, MIN_TEXT), min(thick, thin)
            centre = ((cx0 + cx1) / 2, (cy0 + cy1) / 2)
            reach = max(cx1 - cx0, cy1 - cy0) / 2 + NEAR
            steps = int(2 * reach / 0.25) + 1
            grid = [(round(centre[0] - reach + i * 0.25, 3), round(centre[1] - reach + j * 0.25, 3))
                    for i in range(steps) for j in range(steps)]  # fmt: skip
            for spot in sorted(grid, key=lambda q: (math.dist(q, centre), q)):
                box = text_box(ref, spot, sz, th_, angle)
                if inside(box) and _readable(box, near, own, others, gap):
                    lx, ly = _local(fp, *spot)
                    pat[1], pat[2] = num(lx), num(ly)
                    if size_node is not None and thick_node is not None:
                        size_node[1], size_node[2], thick_node[1] = num(sz), num(sz), num(th_)
                    obstacles.append((side, box))
                    placed = True
                    break
        if not placed:
            fab = f"{side}.Fab"
            layer[1] = fab
            moved[ref] = fab
    return moved


@dataclass(frozen=True)
class Printed:
    """A label where it goes, as ``Board.text`` takes it: *justify* is the end of the
    text that is at *at*, or empty for its middle."""

    text: str
    at: Point
    layer: str
    size: float
    angle: float
    justify: str

    @property
    def box(self) -> Box:
        return line_box(self.text, self.at, self.size, STROKE, self.angle, self.justify,
                        self.layer.startswith("B."))  # fmt: skip


@dataclass(frozen=True)
class _Row:
    """Pins of one part in a line, along x or along y, each its number, its label and its
    place; how near another pin of the part is along the line; and the sides of the part
    that are the line's own: both, where it is the only one."""

    along_x: bool
    pins: tuple[tuple[str, str, Point], ...]
    pitch: float
    own: tuple[int, ...]  # -1 the left or the top, 1 the right or the bottom


def _pins(fp: Node) -> dict[str, Point]:
    """Where each numbered pad of a placed footprint is, the first of those that share
    a number."""
    found: dict[str, Point] = {}
    for pad in find_all(fp, "pad"):
        if pad[1]:
            found.setdefault(str(pad[1]), pad_at(fp, pad))
    return found


def _rows(fp: Node, texts: Mapping[str, str], body: Box) -> list[_Row]:
    """The pins of a placed footprint that have a label, in lines: the one or two its
    pads are in, or for a part with pads on all sides, those along each side."""
    pins = _pins(fp)
    xs, ys = sorted({round(p[0], 1) for p in pins.values()}), sorted(
        {round(p[1], 1) for p in pins.values()})  # fmt: skip
    fewer_ys = (len(ys), xs[0] - xs[-1]) <= (len(xs), ys[0] - ys[-1])
    lines: dict[tuple[bool, float], list[str]] = {}
    for number in texts:
        x, y = pins[number]
        along_x = fewer_ys
        if min(len(xs), len(ys)) > 2:
            along_x = min(y - ys[0], ys[-1] - y) < min(x - xs[0], xs[-1] - x)
        lines.setdefault((along_x, round(y if along_x else x, 1)), []).append(number)
    rows = []
    for (along_x, across), numbers in sorted(lines.items(), key=lambda line: line[0]):
        run = 0 if along_x else 1
        there = sorted({round(p[run], 2) for p in pins.values()})
        pitch = min((b - a for a, b in pairwise(there) if b - a > 0.2), default=math.inf)
        low, high = across - body[1 - run], body[3 - run] - across
        only = len(ys if along_x else xs) == 1
        own = (-1, 1) if only else (-1,) if low <= high else (1,)
        rows.append(_Row(along_x, tuple((n, texts[n], pins[n]) for n in numbers), pitch, own))
    return rows


@dataclass
class _Room:
    """What a label by one part has to keep off, on the part's face."""

    fp: Node
    body: Box
    layer: str
    inside: Callable[[Box], bool]
    taken: list[Box]  # pads, holes, silk
    others: list[Box]  # the bodies of other parts
    gap: float

    def clear(self, box: Box, way: Box, printed: Iterable[Printed]) -> bool:
        """Whether a text can be in *box*, with no part between it and its own, which
        is the *way* from the part's body to the end of the text."""
        room = _grow(box, self.gap)
        return (self.inside(box) and not any(_overlap(room, t) for t in self.taken)
                and not any(_overlap(room, b) or _overlap(way, b) for b in self.others)
                and not any(_overlap(_grow(box, LEADING), p.box) for p in printed))  # fmt: skip


def _in_line(
    row: _Row, side: int, angle: float, out: float, size: float, room: _Room,
    done: Mapping[str, Printed],
) -> dict[str, Printed]:  # fmt: skip
    """The labels of *row* that fit in one line, *out* from the part's body on *side*,
    level or turned."""
    run = 0 if row.along_x else 1
    start = room.body[(1 if side < 0 else 3) - run]
    edge = start + side * (room.gap + out)
    back = room.layer.startswith("B.")
    fits: dict[str, Printed] = {}
    for number, text, pin in row.pins:
        if row.along_x and not angle:
            w = line_box(text, (0, 0), size, STROKE, 0, "", back)
            if w[2] - w[0] + size * WORD > row.pitch:
                return {}  # it would run into the next, or be over another pin
            label = Printed(text, (pin[0], round(edge - (w[3] if side < 0 else w[1]), 3)),
                            room.layer, size, 0, "")  # fmt: skip
        elif row.along_x:  # read upwards, on either face
            label = Printed(text, (pin[0], round(edge, 3)), room.layer, size, -90 if back else 90,
                            "left" if side < 0 else "right")  # fmt: skip
        else:  # level, and seen from the back it is read the other way
            label = Printed(text, (round(edge, 3), pin[1]), room.layer, size, 0,
                            "left" if (side > 0) != back else "right")  # fmt: skip
        box = label.box
        way = _union([box, (box[0], start, box[2], start) if row.along_x
                      else (start, box[1], start, box[3])])  # fmt: skip
        if not room.clear(box, way, [*done.values(), *fits.values()]):
            continue
        # Past another pin of the part it would be that one's label, unless it has one.
        line = _grow((*pin, *pin), 0.2)
        line = _union([line, (pin[0], edge, pin[0], edge) if row.along_x
                       else (edge, pin[1], edge, pin[1])])  # fmt: skip
        if all(n == number or n in done or not (line[0] < x < line[2] and line[1] < y < line[3])
               for n, (x, y) in _pins(room.fp).items()):  # fmt: skip
            fits[number] = label
    return fits


def _best_line(
    row: _Row, sides: Iterable[int], size: float, room: _Room, done: Mapping[str, Printed],
    middle: Point,
) -> dict[str, Printed]:  # fmt: skip
    """The line that fits the most labels of *row*: of those, the one nearest its pins,
    level before turned, and toward the *middle* of the board."""
    found: list[tuple[tuple[float, ...], dict[str, Printed]]] = []
    run = 1 if row.along_x else 0
    for side in sides:
        for angle in (0, 90) if row.along_x else (0,):
            for step in range(int(NEAR / STEP) + 1):
                fits = _in_line(row, side, angle, step * STEP, size, room, done)
                if fits:
                    number, label = next(iter(fits.items()))
                    pin = next(p for n, _, p in row.pins if n == number)
                    far = abs(label.at[run] - pin[run]) + (TURNED if angle else 0)
                    key = (-len(fits), round(far, 3), round(math.dist(label.at, middle), 3))
                    found.append((key, fits))
                if len(fits) == len(row.pins):
                    break
    return min(found, key=lambda f: f[0])[1] if found else {}


def _by_pins(
    rows: list[_Row], size: float, room: _Room, middle: Point
) -> tuple[dict[str, Printed], int]:
    """The labels of a part's pins at *size*, and how many lines they are in: each line of
    pins whole on a side of its own where it fits, and then on either side, as many
    together as fit."""
    done: dict[str, Printed] = {}
    left = []
    lines = len(rows)
    for row in rows:
        fits = _best_line(row, row.own, size, room, done, middle)
        if len(fits) == len(row.pins):
            done |= fits
        else:
            left.append(row)
    for row in left:
        lines -= 1
        while row.pins and (fits := _best_line(row, (-1, 1), size, room, done, middle)):
            done |= fits
            lines += 1
            row = replace(row, pins=tuple(p for p in row.pins if p[0] not in fits))
    return done, lines


def _by_part(text: str, size: float, room: _Room) -> Printed | None:
    """The place for a part's label nearest its body, by the middle of a side first, and
    nearer to it than to any other part."""
    x0, y0, x1, y1 = room.body
    mx, my = (x0 + x1) / 2, (y0 + y1) / 2
    b = line_box(text, (0, 0), size, STROKE, 0, "", room.layer.startswith("B."))
    steps = [i * STEP for i in range(int(NEAR / STEP) + 1)]
    spots = []
    for out in steps:
        d = room.gap + out
        for half, level in (((x1 - x0) / 2, True), ((y1 - y0) / 2, False)):
            for along in (s * i * STEP for i in range(int(half / STEP) + 1) for s in (1, -1)):
                spots += [(out + abs(along) / 2, d, spot) for spot in (
                    [(mx + along, y0 - d - b[3]), (mx + along, y1 + d - b[1])] if level
                    else [(x1 + d - b[0], my + along), (x0 - d - b[2], my + along)])]  # fmt: skip
    for _, d, (x, y) in sorted(spots, key=lambda s: s[0]):
        label = Printed(text, (round(x, 3), round(y, 3)), room.layer, size, 0, "")
        if room.clear(label.box, _grow(label.box, d - 1e-3), ()):
            return label
    return None


def place_labels(
    items: list[Node],
    labels: Mapping[str, Mapping[str, str]],
    outline: Box | Polygon,
    *,
    gap: float = GAP,
    edge: float = 0.5,
    there: Iterable[Printed] = (),
) -> tuple[list[Printed], list[tuple[str, str]]]:
    """Where each of *labels* goes on the silkscreen: per reference, a text by pin number,
    or by ``""`` for the part itself. Gives them, and the reference and number of each
    with no clear place.

    A label is by what it labels, on the part's face, off pads, holes, silk, other
    parts' bodies and the edge. References are not kept off: they are placed after. The
    labels of a line of pins are in a line, each by its pin. They are all of one size:
    of ``SIZES``, the one that fits the most, in the fewest lines, and of those the
    largest. *there* is labels that have their places already, to keep off.

    ``strips`` is the room they take: with every other part clear of it, they go to the
    same places, however many parts there are.
    """
    footprints = {str(ref[2]): i for i in items if isinstance(i, list) and i
                  and i[0] == "footprint" and (ref := reference(i)) is not None}  # fmt: skip
    obstacles = _obstacles(items, include_references=False)
    obstacles += _via_holes(items)
    bodies = [(i, _face(i), b) for i in items if isinstance(i, list) and i
              and i[0] == "footprint" and (b := _body(i)) is not None]  # fmt: skip
    inside = _inside(outline, edge)
    x0, y0, x1, y1 = outline.bounds if isinstance(outline, Polygon) else outline
    middle = ((x0 + x1) / 2, (y0 + y1) / 2)
    before = [*there]
    printed = [*before]
    missed = []

    def room(ref: str) -> _Room:
        fp = footprints[ref]
        face, body = _face(fp), _body(fp)
        assert body is not None  # a part with a pin has a pad
        taken = [b for s, b in obstacles if s == face]
        taken += [p.box for p in printed if p.layer[0] == face]
        others = [b for other, s, b in bodies if s == face and other is not fp]
        return _Room(fp, body, f"{face}.SilkS", inside, taken, others, gap)

    for ref in sorted(labels, key=natural):
        texts = {n: labels[ref][n] for n in sorted(labels[ref], key=natural) if n}
        if not texts:
            continue
        free = room(ref)
        rows = _rows(free.fp, texts, free.body)
        tries = [_by_pins(rows, size, free, middle) for size in SIZES]
        # Of several as good, the first: the largest.
        best, _ = max(tries, key=lambda t: (len(t[0]), -t[1]))
        printed += best.values()
        missed += [(ref, n) for n in texts if n not in best]
    for ref in sorted(labels, key=natural):
        if "" in labels[ref]:
            free = room(ref)
            found = (_by_part(labels[ref][""], size, free) for size in SIZES)
            if (label := next((f for f in found if f is not None), None)) is not None:
                printed.append(label)
            else:
                missed.append((ref, ""))
    return printed[len(before) :], missed


def strips(fp: Node, printed: Iterable[Printed], *, gap: float = GAP) -> list[Box]:
    """The room *printed*, labels of the placed footprint *fp*, take beside it: a box on
    each side of its body that has any, from the body to *gap* past the longest."""
    body = _body(fp)
    assert body is not None  # as in place_labels
    sides: dict[int, list[Box]] = {}
    for label in printed:
        b = label.box
        off = (body[0] - b[2], body[1] - b[3], b[0] - body[2], b[1] - body[3])
        sides.setdefault(off.index(max(off)), []).append(_grow(b, gap))
    found = []
    for side, boxes in sorted(sides.items()):
        box = list(_union(boxes))
        box[(side + 2) % 4] = body[side]
        found.append((box[0], box[1], box[2], box[3]))
    return found
