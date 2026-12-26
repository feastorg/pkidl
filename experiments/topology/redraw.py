"""The pours and the stitching of a repaired board: as they were, but for what the move changed."""

from __future__ import annotations

import math
from types import SimpleNamespace

import shapely
from copper import NM, Copper
from given import Scene
from hold import THIN
from paper import Move
from shapely.geometry import Polygon
from shapely.geometry.base import BaseGeometry

from pkidl.around import outlines
from pkidl.fill import _layers, _net, _pad_shape
from pkidl.importer import _property
from pkidl.sexpr import Node, find, find_all
from pkidl.stitch import REACH, stitches

ASKED = "asked "  # what the name of a pour that is new begins with: its number is after it
PITCHES = 5, 6, 8, 10, 12, 15, 20, 25, 30  # millimetres: how far apart stitching may be
SLIVER = 0.02  # millimetres: what is narrower is only how two outlines are rounded


def outline(zone: Node) -> Polygon:
    polygon = find(zone, "polygon")
    pts = find(polygon, "pts") if polygon is not None else None
    assert pts is not None
    return Polygon([(float(p[1]), float(p[2])) for p in find_all(pts, "xy")])


def whole(area: BaseGeometry, net: str, layer: str, scene: Scene) -> bool:
    """Whether a pour is the one that has the rest of its layer, and not one round some pads."""
    return scene.topology.rest.get(layer) == net and area.area >= scene.inside.area / 2


def poured(old: Node, new: Node, scene: Scene, move: Move, areas_: dict[str, list[str]]
           ) -> tuple[list[tuple[Node, BaseGeometry]], list[str]]:  # fmt: skip
    """Each pour of the *old* board with its outline on the *new* one, and which are not as they
    were. What has the rest of a layer goes with the board's edge. Round pads the rule draws the
    outlines for where the pads were, and for where they are: what the two differ by is what the
    move changed, and all else of an outline stays, whoever drew it. One that is new is drawn
    round the pads that *areas_* has by its number."""
    zones = [z for z in find_all(old, "zone") if find(z, "keepout") is None]
    areas: dict[int, BaseGeometry] = {}
    asked, fresh = [], []
    for n, zone in enumerate(zones):
        area, net, layer = outline(zone), _net(zone), _layers(zone)[0]
        if whole(area, net, layer, scene):
            areas[n] = _gone(area, move)
            continue
        areas[n] = area
        name = find(zone, "name")
        if name is not None and str(name[1]).startswith(ASKED):
            zone.remove(name)
            fresh.append((n, _round(net, layer, areas_[str(name[1]).removeprefix(ASKED)])))
            continue
        pads = sorted({f"{_property(fp, 'Reference')}.{pad[1]}" for fp in find_all(old, "footprint")
                       for pad in find_all(fp, "pad") if _net(pad) == net and layer in _layers(pad)
                       and area.buffer(SLIVER).covers(_pad_shape(fp, pad))})  # fmt: skip
        if pads:
            asked.append((n, _round(net, layer, pads)))
    gap = max([scene.clearance(p.net.name) for _, p in asked + fresh], default=0.2)
    was, now = (outlines([p for _, p in some], find_all(b, "footprint"), gap)[0]
                for b, some in ((old, asked), (new, asked + fresh)))  # fmt: skip
    said = []
    for (n, pour), a in zip(fresh, now[len(asked) :], strict=True):
        areas[n] = shapely.union_all([Polygon(p) for p in a.pieces])
        said.append(f"{pour.net.name} on {pour.layer}")
    for (n, pour), a, b in zip(asked, was, now, strict=False):
        before, after = (shapely.union_all([Polygon(p) for p in one.pieces]) for one in (a, b))
        less, more = (_thick(x.difference(y)) for x, y in ((before, after), (after, before)))
        if less.is_empty and more.is_empty:
            continue
        said.append(f"{pour.net.name} on {pour.layer}")
        if _thick(before.symmetric_difference(areas[n])).is_empty:
            areas[n] = after
        else:
            areas[n] = _thick(areas[n].difference(less).union(more))
    # Two that were apart are to stay so. Where they lie over each other, one is filled first.
    for i, (n, a) in enumerate(asked):
        for m, b in asked[:i]:
            if a.net.name == b.net.name or a.layer != b.layer:
                continue
            apart = not outline(zones[n]).intersects(outline(zones[m]))
            if apart and areas[n].dwithin(areas[m], gap / 2):
                areas[n] = areas[n].difference(areas[m].buffer(gap))
    return [(zone, areas[n]) for n, zone in enumerate(zones)], said


def _round(net: str, layer: str, pads: list[str]) -> SimpleNamespace:
    """A pour as the rule that draws outlines has one."""
    return SimpleNamespace(net=SimpleNamespace(name=net), layer=layer, source="",
                           min_thickness=THIN, around=tuple(pads))  # fmt: skip


def _thick(area: BaseGeometry) -> BaseGeometry:
    return area.buffer(-SLIVER, join_style="mitre").buffer(SLIVER, join_style="mitre")


def _gone(area: Polygon, move: Move) -> Polygon:
    """*area* with the corners that go with the board's edge gone."""
    way = [(round(x * NM), round(y * NM)) for x, y in area.exterior.coords]
    if all(move.moved(p) == p for p in way):
        return area
    return Polygon([(x / NM, y / NM) for x, y in map(move.moved, way)])


def stitched(old: Node, new: list, scene: Scene, copper: Copper) -> list[tuple[str, tuple]]:
    """The vias that the *new* board lacks to be stitched as closely as the *old* one was, for
    each net that is poured on more than one layer."""
    on = {(net, layer) for layer, net in scene.topology.rest.items()}
    on |= {(p[1], p[2]) for p in scene.topology.pours}
    nets = sorted({n for n, a in on if any(n == m and a != b for m, b in on)})
    whole = shapely.polygonize([*getattr(copper.edges, "geoms", [copper.edges])]).geoms
    before = shapely.transform(max(whole, key=lambda p: p.area), lambda c: c / NM)
    out = []
    for net in nets:
        every = next((e for e in PITCHES if not _lacking(old, net, before, scene, e)), None)
        if every is not None:
            out += [(net, p) for p in _lacking(new, net, scene.inside, scene, every)]
    return out


def _lacking(board: Node | list, net: str, inside: BaseGeometry, scene: Scene, every: float
             ) -> list[tuple]:  # fmt: skip
    rules = scene.copper.rules
    assert rules is not None
    items = [n for n in board if isinstance(n, list)]
    clear = {"": rules.hole / NM} | {c.net: scene.clearance(c.net)
                                     for c in scene.copper.corners.values() if c.part}  # fmt: skip
    vias = [n for n in items if str(n[0]) == "via" and _net(n) == net]
    at = [tuple(float(v) for v in find(v, "at")[1:3]) for v in vias]  # type: ignore[index]
    out: list[tuple] = []
    for p in stitches(items, net, inside, rules.edge / NM, clear, every=every,  # type: ignore[arg-type]
                      diameter=scene.via[0], clearance=scene.clearance(net)):  # fmt: skip
        if all(math.dist(p, q) > REACH * every for q in (*at, *out)):
            out.append(p)
    return out
