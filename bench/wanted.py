"""What must be so of a board that is made for another target, read off the finished board.

``retarget.toml`` has the points of each task in words, which are all that anybody is told. Those
with ``by = "program"`` are checked here, for every arm alike and by the numbers the words have:
``CHECKS`` has one function a point, which gives why the board misses it, or nothing. The others
are for an eye that does not know whose board it is.

Distances are in millimetres on the board. A part's body is what its footprint draws of it, on the
fabrication layer or the silkscreen, whichever takes more room.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from functools import cached_property, partial
from itertools import permutations

from shapely import unary_union
from shapely.affinity import translate
from shapely.geometry import LineString, MultiPoint, Point, Polygon, box
from shapely.geometry.base import BaseGeometry

from pkidl.edge import _arc, shape
from pkidl.footprint import board_xy, pad_at
from pkidl.importer import _property
from pkidl.measure import filled
from pkidl.placement import _pad_copper
from pkidl.sexpr import Node, find, find_all

XY = tuple[float, float]
TOP, BOTTOM, LEFT, RIGHT = (0, -1), (0, 1), (-1, 0), (1, 0)  # a side of a footprint as it is drawn
INCH = 25.4
NEAR = 5.0  # how far a label may be from what it names
TALL = 0.8  # the least height of a name that can be read
SCREW = 3.2  # half of what KiCad draws round an M3 hole: a head, a nut or a standoff, 5.5 mm wide


@dataclass(frozen=True)
class Pad:
    number: str
    at: XY
    copper: Polygon
    net: str


@dataclass(frozen=True)
class Part:
    ref: str
    node: Node
    back: bool
    pads: tuple[Pad, ...]
    drawn: dict[str, Polygon]  # the box round what is drawn of it, by the kind of layer

    @cached_property
    def body(self) -> BaseGeometry:
        """The part and its pads: all the room it takes."""
        found = [self.drawn[k] for k in ("Fab", "SilkS") if k in self.drawn]
        most = max(found or [*self.drawn.values()], key=lambda p: p.area, default=Polygon())
        return unary_union([most, *(p.copper for p in self.pads)])

    def pad(self, number: str) -> Pad:
        return next(p for p in self.pads if p.number == number)

    def on(self, net: str) -> list[Pad]:
        return [p for p in self.pads if p.net == net]

    def way(self, side: XY) -> XY:
        """The direction on the board of a *side* of the footprint as it is drawn."""
        x, y = side
        (ax, ay), (bx, by) = (
            board_xy(self.node, *p) for p in ((0, 0), (x, -y if self.back else y))
        )
        return bx - ax, by - ay


@dataclass(frozen=True)
class Word:
    """A word printed on a silkscreen: its middle, the room it takes and its face."""

    text: str
    at: XY
    room: Polygon
    back: bool
    tall: float


@dataclass
class Seen:
    """A finished board, whose pours KiCad has filled, and the circuit's parts on it."""

    board: Node
    outline: Polygon
    refs: frozenset[str]
    holes: tuple[XY, ...] = ()
    parts: dict[str, Part] = field(init=False)

    def __post_init__(self) -> None:
        self.parts = {p.ref: p for p in map(_part, find_all(self.board, "footprint"))
                      if p.ref in self.refs}  # fmt: skip

    def __getitem__(self, ref: str) -> Part:
        return self.parts[ref]

    def others(self, *but: str) -> list[Part]:
        return [p for ref, p in sorted(self.parts.items()) if ref not in but]

    @cached_property
    def sides(self) -> list[LineString]:
        """The straight sides of the outline."""
        ring = list(self.outline.simplify(0.02).exterior.coords)
        lines = [LineString(ab) for ab in zip(ring, ring[1:], strict=False)]
        return [line for line in lines if line.length > 3]

    @cached_property
    def words(self) -> list[Word]:
        return list(_words(self.board))

    @cached_property
    def _covered(self) -> dict[bool, BaseGeometry]:
        """What a name on each face is lost under: the parts there, and pads that go through."""
        out = {}
        for back in (False, True):
            hides: list[BaseGeometry] = []
            for p in self.parts.values():
                if p.back == back:
                    # The meter is drawn smaller than it is but for its courtyard.
                    hides.append(p.drawn["CrtYd"] if p.ref == "PA1" else p.body)
                for pad, node in zip(p.pads, find_all(p.node, "pad"), strict=True):
                    if str(node[2]) != "smd":
                        hides.append(pad.copper)
            out[back] = unary_union(hides)
        return out

    def named(self, words: Iterable[str], back: bool | None) -> list[Word]:
        """Where one of *words* can be read on a face, or on either where *back* is None."""
        return [w for w in self.words
                if w.text in words and back in (None, w.back) and w.tall >= TALL - 0.005
                and self.outline.intersection(w.room).area >= 0.9 * w.room.area
                and self._covered[w.back].intersection(w.room).area <= 0.1 * w.room.area
                ]  # fmt: skip

    @cached_property
    def copper(self) -> list[tuple[str, str, BaseGeometry]]:
        """Each track, via and piece of a pour, with its face (``*`` for both) and its net."""
        out = []
        for kind in ("segment", "arc", "via"):
            for item in find_all(self.board, kind):
                net = str((find(item, "net") or [""])[-1])
                if kind == "via":
                    at, size = _at(item, "at"), float(_node(item, "size")[1])
                    out.append(("*", net, Point(at).buffer(size / 2)))
                    continue
                points = [_at(item, k) for k in ("start", "mid", "end") if find(item, k)]
                line = LineString(_arc(*points) if len(points) == 3 else points)
                out.append((str(_node(item, "layer")[1]), net,
                            line.buffer(float(_node(item, "width")[1]) / 2)))  # fmt: skip
        return out + self.pours

    @cached_property
    def pours(self) -> list[tuple[str, str, BaseGeometry]]:
        out = []
        for zone in find_all(self.board, "zone"):
            net = str((find(zone, "net_name") or find(zone, "net") or [""])[-1])
            out += [(layer, net, piece.buffer(0)) for layer, piece in filled(zone)]
        return out


Check = Callable[[Seen], str]


# Reading the board


def _node(item: Node, key: str) -> Node:
    found = find(item, key)
    assert found is not None, f"{item[0]} without {key}"
    return found


def _at(item: Node, key: str) -> XY:
    at = _node(item, key)
    return float(at[1]), float(at[2])


def _part(fp: Node) -> Part:
    at = _node(fp, "at")
    back = str(_node(fp, "layer")[1]) == "B.Cu"
    # The pads of a footprint on a board are as they lie on its face, and turned with it.
    turn = float(at[3]) if len(at) > 3 else 0.0
    unturned = [_unturned(pad, turn) for pad in find_all(fp, "pad")]
    copper = _pad_copper([*fp[:2], *unturned], 0, 0, 0, False)
    pads = []
    for pad, (number, local) in zip(find_all(fp, "pad"), copper, strict=True):
        corners = [
            board_xy(fp, x / 1e6, y / 1e6) for x, y in local.simplify(1000).exterior.coords
        ]  # to a micrometre
        net = find(pad, "net")
        pads.append(Pad(number, pad_at(fp, pad), Polygon(corners), str(net[-1]) if net else ""))
    drawn: dict[str, list[XY]] = {}
    for item in fp[2:]:
        if not isinstance(item, list) or not str(item[0]).startswith("fp_") or item[0] == "fp_text":
            continue
        layer = find(item, "layer")
        if layer is not None and (kind := str(layer[1]).partition(".")[2]) in ("Fab", "SilkS",
                                                                              "CrtYd"):  # fmt: skip
            drawn.setdefault(kind, []).extend(_points(item))
    boxes = {kind: box(*MultiPoint(pts).bounds) for kind, pts in drawn.items()}
    placed = {kind: Polygon([board_xy(fp, x, y) for x, y in b.exterior.coords])
              for kind, b in boxes.items() if b.area > 0}  # fmt: skip
    return Part(_property(fp, "Reference"), fp, back, tuple(pads), placed)


def _unturned(pad: Node, by: float) -> Node:
    """*pad* with its angle in its footprint, where the board's file has it on the board."""
    at = _node(pad, "at")
    angle = (float(at[3]) if len(at) > 3 else 0.0) - by
    return [[at[0], at[1], at[2], angle] if n is at else n for n in pad]


def _points(item: Node) -> list[XY]:
    if item[0] == "fp_circle":
        (x, y), r = _at(item, "center"), math.dist(_at(item, "center"), _at(item, "end"))
        return [(x - r, y - r), (x + r, y + r)]
    points = [_at(item, k) for k in ("start", "mid", "end") if find(item, k)]
    if len(points) == 3:
        points = _arc(points[0], points[1], points[2])
    return points + [(float(p[1]), float(p[2])) for p in find_all(find(item, "pts") or [], "xy")]


def _words(board: Node) -> Iterable[Word]:
    """Each word of each text that is on a silkscreen, a part's own among them."""
    texts = [(t, 1, None) for t in find_all(board, "gr_text")]
    for fp in find_all(board, "footprint"):
        texts += [(t, 2, fp) for t in (*find_all(fp, "fp_text"), *find_all(fp, "property"))]
    for text, where, fp in texts:
        layer, at = find(text, "layer"), find(text, "at")
        if layer is None or at is None or str(layer[1]) not in ("F.SilkS", "B.SilkS"):
            continue
        effects = find(text, "effects") or []
        if any(_hidden(n) for n in (text, effects)):
            continue
        said = str(text[where])
        if fp is not None:
            said = said.replace("${REFERENCE}", _property(fp, "Reference"))
            said = said.replace("%R", _property(fp, "Reference"))
        size = find(find(effects, "font") or [], "size") or [0, 1, 1]
        high, wide = float(size[1]), float(size[2])
        turn = math.radians(float(at[3]) if len(at) > 3 else 0.0)
        justify = {str(j) for j in (find(effects, "justify") or [])[1:]}
        way = -1 if "mirror" in justify else 1
        x0, y0 = (float(at[1]), float(at[2])) if fp is None else (
            board_xy(fp, float(at[1]), float(at[2])))  # fmt: skip
        lines = said.replace("\\n", "\n").split("\n")
        for i, line in enumerate(lines):
            down = (i - (len(lines) - 1) / 2) * 1.6 * high
            start = 0.0 if "left" in justify else -len(line) * wide * (
                1 if "right" in justify else 0.5)  # fmt: skip
            for word in re.finditer(r"[^\s/|]+", line):
                a, b = (start + n * wide for n in word.span())

                def on(u: float, v: float, turn=turn, way=way, x0=x0, y0=y0) -> XY:
                    return (x0 + way * u * math.cos(turn) + v * math.sin(turn),
                            y0 - way * u * math.sin(turn) + v * math.cos(turn))  # fmt: skip

                top, foot = down - high / 2, down + high / 2
                room = [on(*p) for p in ((a, top), (b, top), (b, foot), (a, foot))]
                yield Word(word[0].strip(":;,.()[]").upper(), on((a + b) / 2, down), Polygon(room),
                           str(layer[1]) == "B.SilkS", high)  # fmt: skip


def _hidden(item: Node) -> bool:
    said = find(item, "hide")
    return "hide" in [str(n) for n in item if not isinstance(n, list)][1:] or (
        said is not None and str(said[-1]) != "no")  # fmt: skip


# The points


def every(*checks: Check) -> Check:
    """All of *checks*: what is told is what each finds."""
    return lambda s: "; ".join(why for check in checks if (why := check(s)))


def either(*checks: Check) -> Check:
    def check(s: Seen) -> str:
        found = [c(s) for c in checks]
        return "" if "" in found else " and ".join(found)

    return check


def pin_label(ref: str, number: str, *words: str, face: str = "") -> Check:
    """One of *words* can be read by a pin: it is nearer to it than to any other pin of the part.
    It is on the part's face, on that of the part *face*, or on either where that is ``*``."""

    def check(s: Seen) -> str:
        part = s[ref]
        pin = part.pad(number)
        for w in s.named(words, None if face == "*" else s[face or ref].back):
            if w.room.distance(pin.copper) <= NEAR:
                others = [math.dist(w.at, p.at) for p in part.pads if p.number not in ("", number)]
                if math.dist(w.at, pin.at) < min(others):
                    return ""
        return f"{ref}.{number} has no {' or '.join(words)} by it that can be read"

    return check


def part_label(ref: str, rivals: Iterable[str], *words: str) -> Check:
    """One of *words* can be read by a part, on its face, and none of *rivals* is as near to it."""

    def check(s: Seen) -> str:
        for w in s.named(words, s[ref].back):
            if w.room.distance(s[ref].body) <= NEAR:
                mid = Point(w.at)
                if all(mid.distance(s[r].body) > mid.distance(s[ref].body) for r in rivals
                       if r != ref):  # fmt: skip
                    return ""
        return f"{ref} has no {' or '.join(words)} by it that can be read"

    return check


def near(a: str, a_pins: str, b: str, b_pins: str, within: float) -> Check:
    """The gap between a pad of *a* and one of *b* is no more than *within*. Pins by their numbers,
    with spaces between; none is any of them."""

    def check(s: Seen) -> str:
        def pads(ref: str, pins: str) -> list[Pad]:
            return [p for p in s[ref].pads if not pins or p.number in pins.split()]

        gap = min(p.copper.distance(q.copper) for p in pads(a, a_pins) for q in pads(b, b_pins))
        return "" if gap <= within else f"{a} is {gap:.1f} mm from {b}"

    return check


def one_each(caps: Iterable[str], pins: Iterable[tuple[str, str]], within: float) -> Check:
    """Each of *pins* has one of *caps* for itself, whose pin 1 is no more than *within* off."""

    def check(s: Seen) -> str:
        asked = list(pins)
        for some in permutations(caps, len(asked)):
            if not any(near(c, "1", *pin, within)(s) for c, pin in zip(some, asked, strict=True)):
                return ""
        said = ", ".join(f"{ref}.{n}" for ref, n in asked)
        return f"not each of {said} has a capacitor of its own within {within:g} mm"

    return check


def same_face(*refs: str) -> Check:
    def check(s: Seen) -> str:
        backs = [r for r in refs if s[r].back]
        return "" if len(backs) in (0, len(refs)) else f"{', '.join(backs)} on the other face"

    return check


def clear_of_screws(radius: float, ground: str) -> Check:
    """No pad, body or copper but *ground*'s within *radius* of the middle of a mounting hole, on
    either face."""

    def check(s: Seen) -> str:
        under = []
        for hole in s.holes:
            head = Point(hole).buffer(radius - 0.005)
            where = f"by the hole at ({hole[0]:g}, {hole[1]:g})"
            for p in s.others():
                body = p.drawn["CrtYd"] if p.ref == "PA1" else p.body
                if body.intersects(head):
                    under.append(f"{p.ref} is {body.distance(Point(hole)):.2f} mm {where}")
            nets = {net or "no net" for _, net, c in s.copper if net != ground and
                    c.intersects(head)}  # fmt: skip
            under += [f"copper of {net} is {where}" for net in sorted(nets)]
        return "; ".join(under)

    return check


def _along(shape: BaseGeometry, way: XY) -> tuple[float, float]:
    """From where to where *shape* goes in the direction *way*."""
    x, y = zip(*shape.convex_hull.exterior.coords, strict=True)
    said = [a * way[0] + b * way[1] for a, b in zip(x, y, strict=True)]
    return min(said), max(said)


def opens_out(ref: str, side: XY, within: float) -> Check:
    """The *side* of a part, by which it is plugged into, is at an edge of the board or over it,
    faces out, and has nothing before it."""

    def check(s: Seen) -> str:
        part = s[ref]
        way = part.way(side)
        mid = part.body.envelope.centroid
        ray = LineString([mid, (mid.x + way[0] * 500, mid.y + way[1] * 500)])
        cut = ray.intersection(s.outline.exterior)
        here = mid.x * way[0] + mid.y * way[1]
        end = _along(part.body, way)[1] - here
        if cut.is_empty:
            return f"{ref} is off the board"
        gap = mid.distance(cut) - end
        if gap > within:
            return f"{ref} opens {gap:.1f} mm from the edge it faces"
        across = (-way[1], way[0])
        lo, hi = _along(part.body, across)
        off = mid.x * across[0] + mid.y * across[1]
        corners = [(mid.x + way[0] * u + across[0] * v, mid.y + way[1] * u + across[1] * v)
                   for u, v in ((end, lo - off), (end, hi - off), (end + 10, hi - off),
                                (end + 10, lo - off))]  # fmt: skip
        front = Polygon(corners).buffer(-0.05)
        before = [p.ref for p in s.others(ref) if p.back == part.back and p.body.intersects(front)]
        return f"{', '.join(before)} before the opening of {ref}" if before else ""

    return check


def _row(s: Seen, ref: str) -> list[XY]:
    return [p.at for p in s[ref].pads if p.number]


def _beside(s: Seen, ref: str, within: float) -> list[int]:
    """The sides of the outline a part's row of pins lies along, no more than *within* from it."""
    found = []
    for i, side in enumerate(s.sides):
        (ax, ay), (bx, by) = side.coords
        ux, uy = (bx - ax) / side.length, (by - ay) / side.length
        far = [abs((x - ax) * uy - (y - ay) * ux) for x, y in _row(s, ref)]
        run = [(x - ax) * ux + (y - ay) * uy for x, y in _row(s, ref)]
        if (max(far) <= within + 0.005 and max(far) - min(far) < 0.3 and min(run) > -0.5
                and max(run) < side.length + 0.5):  # fmt: skip
            found.append(i)
    return found


def along_an_edge(ref: str, within: float) -> Check:
    """A connector's row of pins lies along an edge of the board, no more than *within* from it."""
    return lambda s: "" if _beside(s, ref, within) else (
        f"no edge of the board is within {within:g} mm of all the pins of {ref}")  # fmt: skip


def on_another_edge(a: str, b: str, side: XY, within: float) -> Check:
    """The pins of *b* are along an edge of the board, and not the one *a* opens over."""

    def check(s: Seen) -> str:
        way = s[a].way(side)
        for i in _beside(s, b, within):
            (ax, ay), (bx, by) = s.sides[i].coords
            mid = s.outline.centroid
            out = ((ax + bx) / 2 - mid.x, (ay + by) / 2 - mid.y)
            dx, dy = bx - ax, by - ay
            level = abs(dx * way[0] + dy * way[1]) < 0.02 * s.sides[i].length
            if not (level and out[0] * way[0] + out[1] * way[1] > 0):
                return ""
        return f"{b} is not along an edge other than the one {a} opens over"

    return check


def apart(a: Iterable[str], b: Iterable[str], gap: float) -> Check:
    """Bodies *gap* or more apart, on one face, each of *a* from each of *b*."""

    def check(s: Seen) -> str:
        found = [(s[x].body.distance(s[y].body), x, y) for x in a for y in b
                 if x != y and s[x].back == s[y].back]  # fmt: skip
        far, x, y = min(found, default=(math.inf, "", ""))
        return "" if far >= gap - 0.005 else f"{x} is {far:.1f} mm from {y}"

    return check


def middles_apart(a: str, b: str, least: float) -> Check:
    def check(s: Seen) -> str:
        far = s[a].body.centroid.distance(s[b].body.centroid)
        return "" if far >= least - 0.005 else f"{a} and {b} are {far:.1f} mm apart"

    return check


def breadboard(a: str, b: str, least: float, most: float, edge: float) -> tuple[Check, Check]:
    """Two rows of pins that go into one breadboard, and leave a hole free beside each pin, which
    is not under the board: a row is no more than *edge* in from the edge beside it."""

    def rows(s: Seen) -> tuple[float, float, float]:
        """The sine of the angle between them, how far apart they are, and how far out of step."""
        p, q = _row(s, a), _row(s, b)
        ux, uy = ((p[-1][i] - p[0][i]) / math.dist(p[0], p[-1]) for i in (0, 1))
        vx, vy = ((q[-1][i] - q[0][i]) / math.dist(q[0], q[-1]) for i in (0, 1))
        dx, dy = q[0][0] - p[0][0], q[0][1] - p[0][1]
        return abs(ux * vy - uy * vx), abs(dx * uy - dy * ux), dx * ux + dy * uy

    def grid(s: Seen) -> str:
        turned, far, step = rows(s)
        if turned > 0.01:
            return f"the rows of {a} and {b} are not parallel"
        off = [abs(v - round(v / 2.54) * 2.54) for v in (far, step)]
        return (
            ""
            if max(off) <= 0.1
            else (f"{a} and {b} are {far / 2.54:.2f} by {step / 2.54:.2f} steps of 0.1 inch apart")
        )

    def span(s: Seen) -> str:
        turned, far, _ = rows(s)
        if turned > 0.01:
            return f"the rows of {a} and {b} are not parallel"
        if not least - 0.1 <= far <= most + 0.1:
            return f"the rows are {far / INCH:.2f} inch apart"
        for ref, other in ((a, b), (b, a)):
            row, across = _row(s, ref), LineString([_row(s, other)[0], _row(s, other)[-1]])
            for x, y in row:
                foot = across.interpolate(across.project(Point(x, y)))
                # Square to the row, away from the other one.
                (px, py), (qx, qy) = row[0], row[-1]
                nx, ny = -(qy - py) / math.dist(row[0], row[-1]), (qx - px) / math.dist(
                    row[0], row[-1])  # fmt: skip
                if nx * (x - foot.x) + ny * (y - foot.y) < 0:
                    nx, ny = -nx, -ny
                cut = LineString([(x, y), (x + nx * 500, y + ny * 500)]).intersection(
                    s.outline.exterior)  # fmt: skip
                if cut.is_empty:
                    return f"{ref} is off the board"
                if (gap := Point(x, y).distance(cut)) > edge + 0.005:
                    return f"{ref} is {gap:.1f} mm in from the edge beside it"
        return ""

    return grid, span


def strip_clear(ref: str, half: float, under: str) -> Check:
    """No part is within *half* of the line of a header's pins on the face the part *under* is not
    on, where the plastic of the header is, with the board plugged in."""

    def check(s: Seen) -> str:
        row = _row(s, ref)
        far = max(math.dist(p, q) for p in row for q in row)
        end = next((p, q) for p in row for q in row if math.dist(p, q) == far)
        strip = LineString(end).buffer(half - 0.005, cap_style="square")
        found = [p.ref for p in s.others(ref)
                 if p.back != s[under].back and p.body.intersects(strip)]  # fmt: skip
        return f"{', '.join(found)} in the way of the strip of {ref}" if found else ""

    return check


def _antenna(s: Seen) -> Polygon:
    return s["U1"].drawn["CrtYd"]


def antenna_out(s: Seen) -> str:
    """The end of the module with the antenna is at the edge it faces, or over it."""
    way = s["U1"].way(TOP)
    mid = _antenna(s).centroid
    out, back = (
        LineString([mid, (mid.x + way[0] * by, mid.y + way[1] * by)]) for by in (500, -500)
    )
    cut = out.intersection(s.outline.exterior)
    if cut.is_empty:  # past the edge already, where the board is behind it
        return "" if back.intersects(s.outline.exterior) else "the antenna of U1 is off the board"
    gap = mid.distance(cut) - (_along(_antenna(s), way)[1] - (mid.x * way[0] + mid.y * way[1]))
    return "" if gap <= 1.005 else f"the antenna of U1 is {gap:.1f} mm in from the edge it faces"


def antenna_clear(s: Seen) -> str:
    # Its whole length, from one edge of the board to the other.
    own, (x, y) = _antenna(s), s["U1"].way(RIGHT)
    beside = [translate(own, x * by, y * by) for by in (-100, 100)]
    across = unary_union([own, *beside]).convex_hull.intersection(s.outline)
    area = unary_union([own, across]).buffer(-0.01)
    out = sorted({net or "no net" for _, net, c in s.copper if c.intersects(area)})
    out += [p.ref for p in s.others("U1") if p.body.intersects(area)]
    return f"under, over or beside the antenna of U1: {', '.join(out)}" if out else ""


def nearest_own(pairs: dict[str, str]) -> Check:
    """Each light is nearer to the part it tells of than to any other of those."""

    def check(s: Seen) -> str:
        wrong = []
        for light, of in pairs.items():
            mid = s[light].body.centroid
            if min(pairs.values(), key=lambda r: mid.distance(s[r].body.centroid)) != of:
                wrong.append(f"{light} is nearer to another connector than to {of}")
        return "; ".join(wrong)

    return check


def cooled(ref: str, number: str, net: str, vias: int, reach: float, area: float) -> Check:
    """*vias* or more of *net*, in a pad or no more than *reach* from it, go to one piece of a pour
    of *area* or more on the other face."""

    def check(s: Seen) -> str:
        pad = unary_union([p.copper for p in s[ref].pads if p.number == number]).buffer(
            reach + 0.005)  # fmt: skip
        there = "F.Cu" if s[ref].back else "B.Cu"
        found = [c for face, of, c in s.copper
                 if face == "*" and of == net and pad.contains(c.centroid)]  # fmt: skip
        if len(found) < vias:
            return f"{len(found)} vias of {net} at the pad under {ref}"
        pieces = [
            p.area
            for face, of, p in s.pours
            if (face, of) == (there, net) and sum(p.intersects(c) for c in found) >= vias
        ]
        big = max(pieces, default=0.0)
        return "" if big >= area else f"the vias under {ref} go to {big:.0f} mm² of {net}"

    return check


def spread(ref: str, number: str, area: float, within: float) -> Check:
    """There is *area* or more of copper of a pad's net, both faces together, no more than *within*
    from the pad."""

    def check(s: Seen) -> str:
        pad = s[ref].pad(number)
        near_it = pad.copper.buffer(within)
        got = 0.0
        for face in ("F.Cu", "B.Cu"):
            has = [c for on, net, c in s.copper if net == pad.net and on == face]
            if face == ("B.Cu" if s[ref].back else "F.Cu"):
                has.append(pad.copper)
            got += unary_union(has).intersection(near_it).area
        return "" if got >= area else f"{ref} has {got:.0f} mm² of copper to cool it"

    return check


def spokes(net: str) -> Check:
    """No pad of *net* is joined to a pour all round, where an iron could not heat it: the pour is
    against no more than half of the way round."""

    def check(s: Seen) -> str:
        found = set()
        for p in s.others():
            for pad in p.on(net):
                ring = pad.copper.buffer(0.2).difference(pad.copper.buffer(0.1))
                for face in ("F.Cu", "B.Cu"):
                    pour = unary_union([c for on, of, c in s.pours if (on, of) == (face, net)])
                    if pour.intersection(ring).area > 0.5 * ring.area:
                        found.add(f"{p.ref}.{pad.number}")
        return f"solid in the pour: {', '.join(sorted(found))}" if found else ""

    return check


def not_under(under: str, refs: Iterable[str] | None = None) -> Check:
    """No other part, or none of *refs*, is on the face of *under* within its outline."""

    def check(s: Seen) -> str:
        part = s[under]
        area = part.drawn["CrtYd"].buffer(-0.05)
        found = [p.ref for p in s.others(under) if (refs is None or p.ref in set(refs))
                 and p.back == part.back and p.body.intersects(area)]  # fmt: skip
        return f"{', '.join(found)} under {under}" if found else ""

    return check


def on_the_board(ref: str) -> Check:
    """All the outline of a part is on the board."""

    def check(s: Seen) -> str:
        off = s[ref].drawn["CrtYd"].difference(s.outline.buffer(0.05)).area
        return "" if off == 0 else f"{ref} reaches past the edge"

    return check


def _all_near(within: float, *said: tuple[str, str, str, str]) -> Check:
    return every(*(near(*one, within) for one in said))


_GRID, _SPAN = breadboard("P1", "P2", 0.3 * INCH, 0.9 * INCH, 2.2)
_JST = partial(opens_out, side=TOP, within=2.0)
_XT30 = partial(opens_out, side=LEFT, within=2.0)
_FANS = ("P3", "P4", "P5", "P6")  # of fan
_ESP = {"P1": ("VCC 3V3 3.3V", "GPIO13 IO13 13", "GPIO12 IO12 12", "GPIO14 IO14 14",
               "GPIO16 IO16 16", "EN CH_PD CH-PD CH", "ADC A0 A", "RST RESET"),
        "P2": ("GND G", "GPIO15 IO15 15", "GPIO2 IO2 2", "GPIO0 IO0 0", "GPIO4 IO4 4",
               "GPIO5 IO5 5", "RXD RX", "TXD TX")}  # fmt: skip
_PLUGS = ("P1", "P2", "P3", "P4", "P5")  # of motor-driver
_BRIDGE = ("R2", "R3", "R4", "R5", "R6", "R7")
_INPUT = ("C106", "C115")  # of solar-charger

CHECKS: dict[str, dict[str, Check]] = {
    "esp12-breakout": {
        "grid": _GRID,
        "span": _SPAN,
        "strips": every(strip_clear("P1", 1.27, "U1"), strip_clear("P2", 1.27, "U1")),
        "antenna-edge": antenna_out,
        "antenna-clear": antenna_clear,
        "supply": every(*(pin_label(ref, "1", *_ESP[ref][0].split(), face="U1") for ref in _ESP)),
        "names": every(*(pin_label(ref, str(n), *names.split(), face="U1")
                         for ref, pins in _ESP.items() for n, names in enumerate(pins, 1)
                         if n > 1)),
    },
    "usb2serial": {
        "socket": opens_out("P1", BOTTOM, 0.5),
        "header": on_another_edge("P1", "P3", BOTTOM, 3.0),
        "volts": every(pin_label("P2", "1", "5V", "+5V"),
                       pin_label("P2", "3", "3V3", "3.3V", "+3V3", "+3.3V")),
        "names": every(*(pin_label("P3", n, *w) for n, w in (
            ("1", ("DTR",)), ("2", ("RXD", "RX")), ("3", ("TXD", "TX")), ("4", ("VCC",)),
            ("5", ("CTS",)), ("6", ("GND",)))), *(
            part_label(r, ("D1", "D2", "D3", "P3"), *w) for r, w in (
                ("D1", ("PWR", "POWER")), ("D2", ("TX", "TXD")), ("D3", ("RX", "RXD"))))),
        "one-face": same_face("D1", "D2", "D3", "P2"),
        "crystal": every(near("X1", "1", "U2", "7", 5), near("X1", "2", "U2", "8", 5),
                         near("C6", "1", "X1", "1", 5), near("C8", "1", "X1", "2", 5)),
        "regulator": every(either(near("C1", "1", "U1", "3", 5), near("C3", "1", "U1", "3", 5)),
                           near("C5", "1", "U1", "2", 5)),
        "bridge-supply": near("C7", "1", "U2", "4", 5),
    },
    "SparkFun": {
        "battery-out": _JST("J1"),
        "load-out": _JST("J2"),
        "plugs": every(part_label("J1", ("J1", "J2"), "BATT", "BATTERY", "IN", "VIN"),
                       part_label("J2", ("J1", "J2"), "LOAD", "OUT", "VOUT"),
                       pin_label("J1", "2", "+"), pin_label("J2", "2", "+")),
        "header-names": every(*(pin_label("J3", n, *w, face="*") for n, w in (
            ("1", ("VOUT", "OUT")), ("2", ("OFF",)), ("3", ("PUSH",)), ("4", ("BTN",)),
            ("5", ("VIN", "IN")), ("6", ("GND",))))),
        "one-face": same_face("J1", "J2", "SW1", "D2", "D3"),
        "button": apart(["SW1"], ["J1", "J2"], 3),
        "screws": clear_of_screws(SCREW, "GND"),
        "decoupling": every(*(either(near("C3", "1", u, "5", 5), near("C4", "1", u, "5", 5))
                              for u in ("U2", "U3", "U4"))),
    },
    "qrp-swr-meter": {
        "panel": same_face("PA1", "SW1", "SW2"),
        "meter": every(on_the_board("PA1"), not_under("PA1")),
        "cables": middles_apart("P1", "P2", 15),
        "names": every(
            part_label("P1", ("P1", "P2"), "TX", "TRX"),
            part_label("P2", ("P1", "P2"), "ANT", "ANTENNA"),
            either(*(every(either(*(pin_label("SW1", n, "OPERATE") for n in one)),
                           either(*(pin_label("SW1", n, "TUNE") for n in two)))
                     for one, two in (("14", "36"), ("36", "14")))),
            either(*(every(pin_label("SW2", one, "REF", "REFLECTED", "REV"),
                           pin_label("SW2", two, "FWD", "FORWARD"))
                     for one, two in ("13", "31"))),
            part_label("R10", ("R9", "R10"), "FWD", "FORWARD"),
            part_label("R9", ("R9", "R10"), "REF", "REFLECTED", "REV")),
        "heat": every(apart(_BRIDGE, _BRIDGE, 1.0), apart(["D1", "D2"], _BRIDGE, 2.0)),
        "detectors": every(either(*(near("D1", "2", r, "", 15) for r in ("R2", "R4", "R3", "R5"))),
                           either(near("D2", "2", "R6", "1", 15), near("D2", "2", "R7", "1", 15))),
        "solder": spokes("GNDREF"),
        "screws": clear_of_screws(SCREW, "GNDREF"),
    },
    "motor-driver": {
        "edges": every(*(along_an_edge(r, 5) for r in ("P2", "P3", "P4", "P5"))),
        "one-face": same_face(*_PLUGS, "P6", "SW1", "SW2", "D1", "D2"),
        "battery": every(part_label("P2", _PLUGS, "BATT", "BATTERY"),
                         pin_label("P2", "1", "+"), pin_label("P2", "2", "-")),
        "names": every(*(part_label(r, _PLUGS, *w) for r, w in (
            ("P1", ("ICSP",)), ("P3", ("MOTOR",)), ("P4", ("IMU",)), ("P5", ("FTDI", "SERIAL")))),
            part_label("SW1", ("SW1", "SW2"), "RESET", "RST"),
            part_label("SW2", ("SW1", "SW2"), "USER")),
        "screws": clear_of_screws(3.0, "GND"),
        "supply": near("C5", "1", "U1", "23 24", 5),
        "pump": _all_near(5, ("C7", "1", "U1", "1"), ("C6", "1", "U1", "3"), ("C6", "2", "U1", "2"),
                          ("C8", "1", "U1", "7"), ("C9", "1", "U1", "9")),
        "heat": cooled("U1", "EP", "GND", 5, 1.0, 400),
        "processor": every(near("Y1", "1", "IC1", "8", 10), near("Y1", "3", "IC1", "7", 10),
                           near("C1", "1", "IC1", "4 6", 5)),
    },
    "solar-charger": {
        "plugs-out": every(_XT30("J103"), _XT30("J104")),
        "thermistor": opens_out("J101", BOTTOM, 2.0),
        "plugs": every(*(part_label(r, ("J101", "J103", "J104"), *w) for r, w in (
            ("J103", ("PANEL", "SOLAR", "PV")), ("J104", ("BATTERY", "BATT")))),
            *(pin_label(r, n, w) for r in ("J103", "J104") for n, w in (("1", "+"), ("2", "-")))),
        "names": every(same_face("D103", "D104"),
                       part_label("J101", ("J101", "J103", "J104"), "TEMP", "THERM", "NTC"),
                       part_label("D103", ("D103", "D104"), "CHG", "CHARGE"),
                       part_label("D104", ("D103", "D104"), "DONE", "FULL")),
        "input": every(
            *(either(*(every(near(c, "1", q, "5", 5), same_face(c, q)) for c in _INPUT))
              for q in ("Q101", "Q103")),
            *(either(*(every(near(c, "2", q, "1 2 3", 10), same_face(c, q)) for c in _INPUT))
              for q in ("Q102", "Q104"))),
        "loop": every(*(either(*(near(low, "5", high, "1 2 3", 5) for high in ("Q101", "Q103")))
                        for low in ("Q102", "Q104")),
                      either(*(near("L101", "1", q, "1 2 3", 10) for q in ("Q101", "Q103"))),
                      near("L101", "2", "R110", "2", 10), near("L101", "2", "R113", "1", 10)),
        "gates": _all_near(20, *(("U101", "15", q, "4") for q in ("Q101", "Q103")),
                           *(("U101", "13", q, "4") for q in ("Q102", "Q104"))),
        "controller": every(
            _all_near(5, ("C102", "2", "U101", "1"), ("C103", "1", "U101", "6 7"),
                      ("C107", "1", "U101", "12"), ("C105", "2", "U101", "16"),
                      ("C109", "1", "U101", "9"), ("C109", "2", "U101", "10")),
            cooled("U101", "17", "GND", 4, 0, 0)),
        "diode": spread("D101", "2", 645, 25),
    },
    "fan": {
        "fans": every(*(along_an_edge(r, 8) for r in ("P1", *_FANS))),
        "programmer": along_an_edge("P2", 8),
        "lights": every(nearest_own({"D1": "P3", "D2": "P4", "D3": "P5", "D4": "P6"}),
                        same_face("SW1", "D1", "D2", "D3", "D4")),
        "knob": apart(["SW1"], ["P1", "P2", *_FANS, "C7"], 5),
        "names": every(*(part_label(r, _FANS, f"FAN{n}", n)
                         for n, r in zip("1234", _FANS, strict=True)),
                       part_label("P1", ("P1", "P2", *_FANS), "HOST"),
                       pin_label("P2", "1", "1", "MCLR", "VPP")),
        "screws": clear_of_screws(SCREW, "GND"),
        "processor": every(one_each(("C2", "C8", "C9"), (("U1", "13"), ("U1", "28")), 6),
                           near("C12", "1", "U1", "20", 6)),
        "regulator": every(either(*(near(c, "1", "U2", "1", 5)
                                    for c in ("C1", "C3", "C4", "C5", "C6"))),
                           either(*(near(c, "1", "U2", "3", 5) for c in ("C2", "C8", "C9")))),
    },
}  # fmt: skip


def checked(source: str, points: list[dict], board: Node, given: dict, refs: Iterable[str]
            ) -> dict[str, dict]:  # fmt: skip
    """What each of *points* comes to on a finished *board*: ``so`` is whether it holds, or None
    for one that is left to an eye, and ``why`` is what of it does not. *given* is the target's
    outline and holes. A point that cannot be read off a board, one with a part missing say, does
    not hold."""
    try:
        seen = Seen(board, shape(given["outline"]), frozenset(refs),
                    tuple((h["at"][0], h["at"][1]) for h in given["holes"]))  # fmt: skip
    except (AssertionError, ValueError, IndexError) as e:
        seen, broken = None, f"the board cannot be read: {e}"
    found = {}
    for point in points:
        if point["by"] == "eye":
            found[point["id"]] = {"so": None}
            continue
        if seen is None:
            why = broken
        else:
            try:
                why = CHECKS[source][point["id"]](seen)
            except KeyError as e:
                why = f"{e.args[0]} is not on the board"
        found[point["id"]] = {"so": not why, **({"why": why} if why else {})}
    return found
