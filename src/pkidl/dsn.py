"""Write a Specctra DSN file for an autorouter, and read its SES routes back.

The DSN is written from the board pkidl assembled, not from KiCad. Each placed
footprint becomes its own image whose pins already carry their final position,
rotation and layer, and every component is placed unrotated on the front. So the
router never applies a rotation or a back-side mirror of its own, and nothing
depends on how it would.

Coordinates: DSN is in micrometres, y up; KiCad is in millimetres, y down. SES
routes come back in tenths of a micrometre (``resolution um 10``).

The router's output is not trusted: the routes are written into the board and
KiCad's DRC judges the result.
"""

from __future__ import annotations

import math
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from shapely.geometry import Polygon

from pkidl.board import Point
from pkidl.fill import _slit
from pkidl.project import NetClass
from pkidl.sexpr import Node, find, find_all, parse

VIA = "Via[0-1]_{d}:{h}_um"
COARSE = 0.01  # mm: how far a curve may be from the straight lines a router is given


def via_padstack(diameter: float, drill: float) -> str:
    """The DSN padstack name of a through via, sizes in mm."""
    return VIA.format(d=round(diameter * 1000), h=round(drill * 1000))


def via_size(padstack: str) -> tuple[float, float]:
    """(diameter, drill) in mm of a padstack named by ``via_padstack``."""
    sizes = padstack.removeprefix("Via[0-1]_").removesuffix("_um").split(":")
    return float(sizes[0]) / 1000, float(sizes[1]) / 1000


def _q(s: str) -> str:
    return '"' + s.replace('"', "") + '"'


def _n(x: float) -> str:
    """Micrometres, to the 0.1 um the DSN declares."""
    s = f"{x:.1f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def _rot(x: float, y: float, deg: float) -> tuple[float, float]:
    """KiCad's rotation: counter-clockwise on screen, y down."""
    r = math.radians(deg)
    return x * math.cos(r) + y * math.sin(r), -x * math.sin(r) + y * math.cos(r)


def _roundrect(w: float, h: float, r: float, segments: int = 4) -> list[tuple[float, float]]:
    """Outline of a w x h rectangle with radius-r corners, centred on the origin."""
    pts = []
    for cx, cy, a0 in ((w / 2 - r, -h / 2 + r, 270), (w / 2 - r, h / 2 - r, 0),
                       (-w / 2 + r, h / 2 - r, 90), (-w / 2 + r, -h / 2 + r, 180)):  # fmt: skip
        for i in range(segments + 1):
            a = math.radians(a0 + 90 * i / segments)
            # Through the corner's outer bound, so the polygon never undercuts the pad.
            k = r / math.cos(math.radians(45 / segments)) if 0 < i < segments else r
            pts.append((cx + k * math.cos(a), cy + k * math.sin(a)))
    return pts


@dataclass(frozen=True)
class _Pin:
    padstack: str
    name: str
    x: float  # um, image-local, y up
    y: float


def _pad_offset(pad: Node, angle: float) -> tuple[float, float]:
    """Where *pad*'s copper sits from its hole, in um, y up: a drill's (offset)."""
    drill = find(pad, "drill")
    off = find(drill, "offset") if drill is not None else None
    if off is None:
        return 0.0, 0.0
    x, y = _rot(float(off[1]) * 1000, float(off[2]) * 1000, angle)
    return x, -y


def _pad_shapes(pad: Node, angle: float) -> list[str]:
    """DSN shape primitives for *pad*, in um about the pad's hole (its centre), y up."""
    kind, shape = str(pad[2]), str(pad[3])
    cx, cy = _pad_offset(pad, angle)
    size = find(pad, "size")
    assert size is not None
    w, h = float(size[1]) * 1000, float(size[2]) * 1000
    layers_node = find(pad, "layers")
    assert layers_node is not None
    names = [str(n) for n in layers_node[1:]]
    if "*.Cu" in names or kind == "thru_hole":
        layers = ["F.Cu", "B.Cu"]
    else:
        layers = [n for n in ("F.Cu", "B.Cu") if n in names]

    def poly(pts: list[tuple[float, float]]) -> str:
        out = []
        for x, y in pts:
            rx, ry = _rot(x, y, angle)
            out.append(f"{_n(rx + cx)} {_n(-ry + cy)}")
        return "  ".join(out)

    shapes = []
    for layer in layers:
        if shape == "circle":
            at = f" {_n(cx)} {_n(cy)}" if (cx, cy) != (0.0, 0.0) else ""
            shapes.append(f"(circle {layer} {_n(w)}{at})")
        elif shape == "oval":
            d = min(w, h)
            half = (max(w, h) - d) / 2
            a, b = ((-half, 0), (half, 0)) if w >= h else ((0, -half), (0, half))
            shapes.append(f"(path {layer} {_n(d)}  {poly([a, b])})")
        elif shape == "rect" and angle % 90 == 0:
            ww, hh = (w, h) if angle % 180 == 0 else (h, w)
            x0, y0, x1, y1 = cx - ww / 2, cy - hh / 2, cx + ww / 2, cy + hh / 2
            shapes.append(f"(rect {layer} {_n(x0)} {_n(y0)} {_n(x1)} {_n(y1)})")
        elif shape in ("rect", "roundrect"):
            ratio = find(pad, "roundrect_rratio")
            r = float(ratio[1]) * min(w, h) if shape == "roundrect" and ratio is not None else 0
            pts = _roundrect(w, h, r) if r else [(-w / 2, -h / 2), (w / 2, -h / 2),
                                                 (w / 2, h / 2), (-w / 2, h / 2)]  # fmt: skip
            shapes.append(f"(polygon {layer} 0  {poly(pts + pts[:1])})")
        else:
            raise ValueError(f"pad shape {shape!r} is not supported")
    return shapes


def _cut(span: tuple[float, float], holes: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """*span* less every interval in *holes*."""
    spans = [span]
    for h0, h1 in holes:
        spans = [s for a, b in spans for s in ((a, min(b, h0)), (max(a, h1), b)) if s[1] > s[0]]
    return spans


def _copper_keepouts(
    fp: Node, rot: float, pad_boxes: list[tuple[float, float, float, float]]
) -> list[str]:
    """Keepouts for a footprint's copper polygons (a net tie's bridge, say): the router
    sees pads, not graphics, and would route other nets across them.

    An axis-aligned rectangle is written less the pads that span it, so its own pads
    stay reachable; any other polygon is written whole. In image um, y up.
    """
    out = []
    for g in find_all(fp, "fp_poly"):
        layer = find(g, "layer")
        pts_node = find(g, "pts")
        if layer is None or str(layer[1]) not in ("F.Cu", "B.Cu") or pts_node is None:
            continue
        pts = []
        for xy in find_all(pts_node, "xy"):
            lx, ly = _rot(float(xy[1]), float(xy[2]), rot)
            pts.append((lx * 1000, -ly * 1000))
        xs, ys = sorted({round(x, 1) for x, _ in pts}), sorted({round(y, 1) for _, y in pts})
        if len(pts) != 4 or len(xs) != 2 or len(ys) != 2:
            coords = " ".join(f"{_n(x)} {_n(y)}" for x, y in pts + pts[:1])
            out.append(f'(keepout "" (polygon {layer[1]} 0 {coords}))')
            continue
        # Subtract, along one axis, each pad spanning the rectangle across the other.
        e = 0.5  # um: rotation leaves the pads' edges a hair off the rectangle's
        across_x = [(b[1], b[3]) for b in pad_boxes if b[0] <= xs[0] + e and b[2] >= xs[1] - e]
        across_y = [(b[0], b[2]) for b in pad_boxes if b[1] <= ys[0] + e and b[3] >= ys[1] - e]
        if across_x or not across_y:  # pads stacked in y: cut y spans
            for a, b in _cut((ys[0], ys[1]), across_x):
                out.append(
                    f'(keepout "" (rect {layer[1]} {_n(xs[0])} {_n(a)} {_n(xs[1])} {_n(b)}))'
                )
        else:  # pads side by side in x: cut x spans
            for a, b in _cut((xs[0], xs[1]), across_y):
                out.append(
                    f'(keepout "" (rect {layer[1]} {_n(a)} {_n(ys[0])} {_n(b)} {_n(ys[1])}))'
                )
    return out


def _lengths(node: Node) -> list[float]:
    """The lengths a ``(size ...)`` or ``(drill ...)`` has: two for an oval."""
    found = []
    for value in node[1:]:
        try:
            found.append(float(str(value)))
        except ValueError:  # "oval", or an (offset ...) inside a drill
            continue
    return found


def write_dsn(
    path: Path,
    footprints: list[Node],
    outline: list[Point],
    netclasses: list[NetClass],
    members: dict[str, list[str]],
    *,
    edge_clearance: float = 0.5,
    hole_clearance: float = 0.25,
    only: set[str] | None = None,
    fixed: tuple[list[Wire], list[Via]] = ([], []),
    class_clearances: dict[tuple[str, str], float] | None = None,
    areas: list[tuple[str, list[Point]]] | None = None,
    planes: list[tuple[str, str, list[Point]]] | None = None,
    cutouts: Sequence[Sequence[Point]] = (),
    avoid: Mapping[str, float] | None = None,
    loose: tuple[Sequence[Wire], Sequence[Via]] = ((), ()),
    wired: Collection[str] = (),
) -> Path:
    """Write *path* for routing *footprints* (placed board nodes) inside *outline*.

    *outline* is the board edge as a closed polygon in board millimetres, and *cutouts*
    the closed polygons cut out of the board within it; the router is kept
    *edge_clearance* from both. Netclasses and their members are as given to
    ``pkidl.project.write_project``: the first is Default.

    The router's boundary is the outline's convex hull, that far in. What the hull has
    and the board has not, each notch and each cut-out, is a keepout on every layer,
    wider all round by what *edge_clearance* is more than the first class's clearance,
    which the router keeps from a keepout. A notch is not left to the boundary: from a
    pad whose copper reaches over its boundary Freerouting 2.5.0 lays a track outside
    it, and says nothing. Raises ``ValueError`` where nothing of the hull is that far in.

    An unplated hole is a keepout on every layer: a circle as wide as the hole or as
    its pad, whichever is wider, since such a pad can have a ring round the hole that
    is on no net; for a pad with corners, as wide as it is from corner to corner. The
    router keeps a net's clearance from a keepout, and never less than the first
    class's (Freerouting 2.5.0, measured). Where *hole_clearance*, what KiCad asks
    between copper and a hole (0.25 mm unless a project says), is more than the first
    class's clearance, the circle is wider by the rest.

    With *only*, just those nets are routed; every pin stays an obstacle. *fixed* routes
    (as ``read_ses`` returns them) are written as protected wiring: the router keeps
    them and routes around them. *loose* ones are wiring it starts from and may move or
    take up. *class_clearances* sets the router's clearance between two classes' nets,
    in mm, over their own. *areas* are keepouts no track or via may enter on their
    layer: (layer, polygon in board mm). *planes* are pours the router may connect
    through: (net, layer, hole-free polygon in board mm), as ``pkidl.fill.prefill``
    makes them; route with ``plane_as_obstacle`` so other nets keep out of them. Those
    of the nets in *wired* are written as wiring and not as planes, which other nets may
    cross all the same: Freerouting 2.5.0 reaches a plane on the front by the front
    alone, and never up from the back by a via. A curve of either has no more corners
    than keep it within ``COARSE`` of where it is (``_fewer``). On each layer of *avoid*
    a track costs the router that many times its length, whichever way it runs.
    """
    padstacks: dict[str, list[str]] = {}
    images: list[str] = []
    places: list[str] = []
    nets: dict[str, list[str]] = {}

    for fp in footprints:
        ref = next(p[2] for p in find_all(fp, "property") if p[1] == "Reference")
        at = find(fp, "at")
        assert at is not None
        x0, y0 = float(at[1]), float(at[2])
        rot = float(at[3]) if len(at) > 3 else 0.0
        pins: list[_Pin] = []
        keepouts: list[str] = []
        pad_boxes: list[tuple[float, float, float, float]] = []
        seen: dict[str, int] = {}
        for pad in find_all(fp, "pad"):
            pa = find(pad, "at")
            assert pa is not None
            lx, ly = _rot(float(pa[1]), float(pa[2]), rot)
            x, y = lx * 1000, -ly * 1000
            if str(pad[2]) == "np_thru_hole":
                drill, size = find(pad, "drill"), find(pad, "size")
                assert drill is not None
                ring = _lengths(size) if size is not None else []
                if len(ring) == 2 and str(pad[3]) not in ("circle", "oval"):
                    ring = [math.hypot(*ring)]  # a pad with corners, by its diagonal
                across = max(_lengths(drill) + ring)
                more = max(0.0, hole_clearance - netclasses[0].clearance)
                keepouts.append(f'(keepout "" (circle signal {_n((across + 2 * more) * 1000)} '
                                f"{_n(x)} {_n(y)}))")  # fmt: skip
                continue
            angle = float(pa[3]) if len(pa) > 3 else 0.0
            size = find(pad, "size")
            assert size is not None
            w, h = float(size[1]) * 1000, float(size[2]) * 1000
            if round(angle) % 180 == 90:
                w, h = h, w
            ox, oy = _pad_offset(pad, angle)
            pad_boxes.append((x + ox - w / 2, y + oy - h / 2, x + ox + w / 2, y + oy + h / 2))
            shapes = _pad_shapes(pad, angle)
            key = "|".join(shapes)
            name = next((n for n, s in padstacks.items() if "|".join(s) == key), None)
            if name is None:
                name = f"Pad{len(padstacks)}"
                padstacks[name] = shapes
            number = str(pad[1])
            # Pads sharing a number are one pin electrically; DSN pin names are unique.
            k = seen.get(number, 0)
            seen[number] = k + 1
            pin_name = number if k == 0 else f"{number}@{k}"
            pins.append(_Pin(name, pin_name, x, y))
            net = find(pad, "net")
            if net is not None:
                nets.setdefault(str(net[1]), []).append(f"{ref}-{pin_name}")
        keepouts += _copper_keepouts(fp, rot, pad_boxes)
        body = [f"(pin {p.padstack} {_q(p.name)} {_n(p.x)} {_n(p.y)})" for p in pins] + keepouts
        images.append(f"    (image {_q(ref)}\n" + "".join(f"      {b}\n" for b in body) + "    )")
        places.append(
            f"    (component {_q(ref)}\n"
            f"      (place {_q(ref)} {_n(x0 * 1000)} {_n(-y0 * 1000)} front 0)\n    )"
        )

    via_names = {}
    for c in netclasses:
        name = via_padstack(c.via_diameter, c.via_drill)
        via_names[c.name] = name
        padstacks.setdefault(
            name, [f"(circle {layer} {_n(c.via_diameter * 1000)})" for layer in ("F.Cu", "B.Cu")]
        )
    for v in [*fixed[1], *loose[1]]:  # these may be sizes no netclass uses
        diameter = via_size(v.padstack)[0]
        padstacks.setdefault(
            v.padstack, [f"(circle {layer} {_n(diameter * 1000)})" for layer in ("F.Cu", "B.Cu")]
        )

    default = netclasses[0]
    board = Polygon(outline)
    hull = board.convex_hull
    assert isinstance(hull, Polygon)
    notches = hull.difference(board)
    off = [g for g in getattr(notches, "geoms", [notches]) if g.area > 1e-9]
    inside = _inset(hull, edge_clearance, outline[0], board.exterior.is_ccw)
    if not inside:
        raise ValueError(f"no part of the board is {edge_clearance:g} mm in from its edge")
    beyond = max(0.0, edge_clearance - default.clearance)
    cut = [part for g in [*off, *map(Polygon, cutouts)] for part in _widened(g, beyond)]

    def closed(ring: Sequence[Point]) -> str:
        return "  ".join(f"{_n(x * 1000)} {_n(-y * 1000)}" for x, y in [*ring, ring[0]])

    lines = [
        f"(pcb {_q(path.name)}",
        "  (parser",
        '    (string_quote ")',
        "    (space_in_quoted_tokens on)",
        '    (host_cad "pkidl")',
        '    (host_version "0.1")',
        "  )",
        "  (resolution um 10)",
        "  (unit um)",
        "  (structure",
        "    (layer F.Cu (type signal) (property (index 0)))",
        "    (layer B.Cu (type signal) (property (index 1)))",
        *_avoiding(avoid or {}),
        f"    (boundary (path pcb 0  {closed(inside)}))",
        *(f'    (keepout "" (polygon signal 0  {closed(part)}))' for part in cut),
        *(f'    (keepout "" (polygon {layer} 0  {closed(poly)}))'
          for layer, whole in areas or [] for poly in _fewer(whole)),
        *(f"    (plane {_q(net)} (polygon {layer} 0  {closed(poly)}))"
          for net, layer, whole in planes or [] if net not in wired
          for poly in _fewer(whole)),
        f"    (via {_q(via_names[default.name])})",
        f"    (rule (width {_n(default.track_width * 1000)}) "
        f"(clearance {_n(default.clearance * 1000)}))",
        "  )",
        "  (placement",
        *places,
        "  )",
        "  (library",
        *images,
        *(f"    (padstack {_q(name)}\n" + "".join(f"      (shape {s})\n" for s in shapes)
          + "      (attach off)\n    )" for name, shapes in padstacks.items()),
        "  )",
        "  (network",
    ]  # fmt: skip
    for net in sorted(nets):
        if len(nets[net]) > 1 and (only is None or net in only):
            lines.append(f"    (net {_q(net)} (pins {' '.join(sorted(nets[net]))}))")
    routed = {n for n in nets if len(nets[n]) > 1 and (only is None or n in only)}
    classed: set[str] = set()
    for c in netclasses[1:]:
        classed |= set(members.get(c.name, []))
    written: set[str] = set()
    for c in netclasses:
        names = sorted(routed - classed if c is default else routed & set(members.get(c.name, [])))
        if not names:
            continue
        written.add(c.name)
        width, clearance = _n(c.track_width * 1000), _n(c.clearance * 1000)
        lines.append(
            f"    (class {_q(c.name)} {' '.join(_q(n) for n in names)}\n"
            f"      (circuit (use_via {_q(via_names[c.name])}))\n"
            f"      (rule (width {width}) (clearance {clearance}))\n"
            "    )"
        )
    for (a, b), clearance in (class_clearances or {}).items():
        if a in written and b in written:
            lines.append(f"    (class_class (classes {_q(a)} {_q(b)}) "
                         f"(rule (clearance {_n(clearance * 1000)})))")  # fmt: skip
    lines += ["  )", "  (wiring"]
    for net, layer, whole in planes or []:
        lines += [f"    (wire (polygon {layer} 0  {closed(poly)}) (net {_q(net)}) (type protect))"
                  for poly in _fewer(whole) if net in wired]  # fmt: skip
    laid = [("protect", *fixed), ("normal", *loose)]
    for how, w in ((how, w) for how, wires, _ in laid for w in wires):
        pts = " ".join(f"{_n(x * 1000)} {_n(-y * 1000)}" for x, y in w.points)
        lines.append(f"    (wire (path {w.layer} {_n(w.width * 1000)} {pts}) (net {_q(w.net)}) "
                     f"(type {how}))")  # fmt: skip
    for how, v in ((how, v) for how, _, vias in laid for v in vias):
        lines.append(f"    (via {_q(v.padstack)} {_n(v.at[0] * 1000)} {_n(-v.at[1] * 1000)} "
                     f"(net {_q(v.net)}) (type {how}))")  # fmt: skip
    lines += ["  )", ")"]
    path.write_text("\n".join(lines) + "\n")
    return path


def _avoiding(layers: Mapping[str, float]) -> list[str]:
    """Freerouting's settings for a track to cost so many times its length on *layers*.
    They stand before the planes: after one, Freerouting 2.5.0 reads neither them nor what
    follows them, the nets among it, and says that it left nothing unmade. What they do
    not say is off, so each stage is said; the command line has the last word."""
    if not layers:
        return []
    return [
        "    (autoroute_settings",
        "      (fanout on)",
        "      (autoroute on)",
        "      (postroute on)",
        "      (vias on)",
        *(f"      (layer_rule {layer} (active on) (preferred_direction_trace_costs {_n(cost)}) "
          f"(against_preferred_direction_trace_costs {_n(cost)}))"
 for layer, cost in sorted(layers.items())),
        "    )",
    ]  # fmt: skip


def _fewer(ring: Sequence[Point]) -> list[Sequence[Point]]:
    """The polygon *ring*, which may go round holes by slits, with the corners of its curves
    that ``COARSE`` can spare left out; one with none to spare is itself. A pour's fill
    goes round every pad and track by fine arcs, 27 000 corners on a board of 26 parts,
    and Freerouting 2.5.0 takes ten times as long over all of them (2026-12-22)."""
    few = Polygon(ring).buffer(0).simplify(COARSE)
    parts = [[(round(x, 4), round(y, 4)) for x, y in _slit(p)]
             for p in getattr(few, "geoms", [few]) if not p.is_empty]  # fmt: skip
    return list(parts) if 0 < sum(map(len, parts)) < len(ring) else [ring]


def _inset(hull: Polygon, d: float, start: Point, ccw: bool) -> list[Point]:
    """The convex *hull* moved in by *d*, wound as *ccw* says from the corner nearest
    *start*; empty where nothing is left of it. A curve has no more corners than keep it
    within ``COARSE`` of where it is, and only ever outside it: a pad as near the edge as
    it may be is then inside, and from one that is not Freerouting may leave the board.
    It keeps more than that from its boundary itself."""
    exact = hull.buffer(-d, join_style="mitre")
    if exact.is_empty:
        return []
    inner = exact.simplify(COARSE)
    if not inner.covers(exact):
        inner = hull.buffer(COARSE - d, join_style="mitre").simplify(COARSE)
    assert isinstance(inner, Polygon)
    pts = [(round(x, 6), round(y, 6)) for x, y in inner.exterior.coords[:-1]]
    if inner.exterior.is_ccw != ccw:
        pts.reverse()
    first = min(range(len(pts)), key=lambda i: (math.dist(pts[i], start), pts[i]))
    return pts[first:] + pts[:first]


def _widened(off: Polygon, d: float) -> list[list[Point]]:
    """What is *off* the board, wider all round by *d*, as outlines of one polygon each.
    Board that the widening closes in, as a peninsula with a narrow neck, is a hole in
    one, which its outline goes round by a slit (``pkidl.fill._slit``). A curve has no
    more corners than keep it within twice ``COARSE`` of where it is, and only ever
    outside it."""
    exact = off.buffer(d, join_style="mitre")
    few = exact.simplify(COARSE)
    if not few.covers(exact):
        few = off.buffer(d + COARSE, join_style="mitre").simplify(COARSE)
    parts = [g for g in getattr(few, "geoms", [few]) if not g.is_empty]
    return sorted(([(round(x, 6), round(y, 6)) for x, y in _slit(g)] for g in parts), key=min)


@dataclass(frozen=True)
class Wire:
    net: str
    layer: str
    width: float  # mm
    points: list[Point]  # board mm, y down


@dataclass(frozen=True)
class Via:
    net: str
    padstack: str
    at: Point


def read_ses(path: Path) -> tuple[list[Wire], list[Via]]:
    """The routed wires and vias of a Specctra session file, in board millimetres."""
    session = parse(path.read_text())
    routes = find(session, "routes")
    assert routes is not None
    res = find(routes, "resolution")
    scale = 1000 * (float(res[2]) if res is not None else 1)  # units per mm
    network = find(routes, "network_out")
    wires: list[Wire] = []
    vias: list[Via] = []
    for net in find_all(network, "net") if network is not None else []:
        name = str(net[1])
        for wire in find_all(net, "wire"):
            p = find(wire, "path")
            if p is None:  # an area it was given, and not a track
                continue
            coords = [float(v) for v in p[3:] if not isinstance(v, list)]
            pts = [(round(coords[i] / scale, 6), round(-coords[i + 1] / scale, 6))
                   for i in range(0, len(coords), 2)]  # fmt: skip
            wires.append(Wire(name, str(p[1]), float(p[2]) / scale, pts))
        for via in find_all(net, "via"):
            vias.append(
                Via(
                    name,
                    str(via[1]),
                    (round(float(via[2]) / scale, 6), round(-float(via[3]) / scale, 6)),
                )
            )
    return wires, vias
