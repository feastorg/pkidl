"""All the copper of a board, made from its topology.

``python experiments/topology/make.py strip BOARD DIR`` writes what the maker may be given:
``DIR/bare.kicad_pcb``, with no track, via or pour, its rules beside it, and
``DIR/bare.topology``. ``make BARE TOPOLOGY -o NEW`` takes only those, and writes the board with
its copper. KiCad then fills it. ``--any`` leaves the tracks at any angle. It exits with 1 if a
strand could not be drawn, and names each with what is too near.
"""

from __future__ import annotations

import argparse
import copy
import json
import sys
import time
from collections import Counter, defaultdict
from collections.abc import Iterable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import shapely
from copper import NM, Copper, load
from eighths import drawn, spared
from given import HELD, Run, Scene, set_out, strip, told
from grow import Growth
from hold import THIN, Holder
from judge import read
from pull import Puller
from shapely.geometry import LineString, Point, Polygon
from shapely.geometry.base import BaseGeometry
from topology import Topology, parse

from pkidl import Board
from pkidl.around import outlines
from pkidl.fill import _net, _slit
from pkidl.importer import _property
from pkidl.intent import EVERY
from pkidl.sexpr import Node, Sym, dumps, find, find_all, num
from pkidl.stitch import stitches

WITHIN = 0.3  # millimetres: how far into a pour a strand goes that ends in one
TRIES = 6  # how often the pours are looked at, and the strands moved for them


# Pours


def joined(board: Node, t: Topology) -> Node:
    """*board* with each pad of a net that is poured told how it joins the pours: as the topology
    has it, and by nothing if it names the pad in none."""
    hows: dict[str, set[str]] = defaultdict(set)
    poured = {p[1] for p in t.pours} | {*t.rest.values()}
    odd = set()  # the pads whose spokes are not as wide as the pour's others
    for _, net, layer, pads, _ in t.pours:
        for name, how in pads:
            hows[name.partition("~")[0]].add(how)
            if how != "solid" and float(how) != bridge(t, net, layer):
                odd.add(name.partition("~")[0])
    out: list[Any] = []
    for node in copy.deepcopy(list(board)):
        for pad in find_all(node, "pad") if isinstance(node, list) else ():
            if _net(pad) not in poured:
                continue
            name = f"{_property(node, 'Reference')}.{pad[1]}"
            how = hows.get(name)
            pad[:] = [k for k in pad if not (isinstance(k, list) and str(k[0]) in (
                "zone_connect", "thermal_bridge_width"))]  # fmt: skip
            said = 0 if not how else 2 if "solid" in how else 1
            pad.append([Sym("zone_connect"), Sym(str(said))])
            if said == 1 and how and name in odd:
                pad.append([Sym("thermal_bridge_width"), num(max(map(float, how)))])
        out.append(node)
    return out


def pours(board: Node, scene: Scene, vias: bool) -> dict[str, list[tuple[str, str, Polygon]]]:
    """The outlines of each pour that the topology names, but for what has the rest of a layer:
    round its pads, and round its *vias* that carry, by the rule of ``pkidl.around``."""
    t = scene.topology
    stand: Node = [Sym("footprint"), "vias", [Sym("layer"), "F.Cu"], [Sym("at"), num(0), num(0)],
                   [Sym("property"), "Reference", "VIA"]]  # fmt: skip
    number: dict[str, str] = {}
    on = {v for v, _, carries, _ in t.vias if carries} | {p for x in t.pours for p, _ in x[3]}
    for name, net in ((n, s.net) for n, s in scene.spots.items() if vias):
        if name in on and scene.spots[name].kind == "via":
            x, y = next(iter(scene.spots[name].at.values()))
            number[name] = f"VIA.{len(number)}"
            size = num(scene.via[0])
            stand.append([Sym("pad"), number[name][4:], Sym("thru_hole"), Sym("circle"),
                          [Sym("at"), num(x), num(y)], [Sym("size"), size, size],
                          [Sym("layers"), "*.Cu"], [Sym("net"), net]])  # fmt: skip
    asked: list[Any] = []
    names = []
    for name, net, layer, pads, _ in t.pours:
        rest = t.rest.get(layer) == net
        some = {p.partition("~")[0] for p, how in pads
                if p in scene.copper.corners and (how == "solid" or not rest)}  # fmt: skip
        through = [p for p, _ in pads] + [v for v, *_, to in t.vias if name in to]
        some |= {number[v] for v in through if v in number and not rest}
        if some:
            names.append(name)
            asked.append(
                SimpleNamespace(
                    net=SimpleNamespace(name=net),
                    layer=layer,
                    source="",
                    min_thickness=THIN,
                    around=tuple(sorted(some)),
                )
            )
    clearance = max((scene.clearance(p.net.name) for p in asked), default=0.2)
    drawn, cannot = outlines(asked, [*find_all(board, "footprint"), stand], clearance)
    if cannot:
        raise ValueError("; ".join(cannot))
    return {name: [(one.pour.net.name, one.pour.layer, Polygon(p)) for p in one.pieces]
            for name, one in zip(names, drawn, strict=True)}  # fmt: skip


def bridge(t: Topology, net: str, layer: str) -> float:
    """How wide most of the spokes of *net*'s pour on *layer* are."""
    some = Counter(how for _, n, on, pads, _ in t.pours if (n, on) == (net, layer)
                   for _, how in pads if how != "solid")  # fmt: skip
    return float(max(some, key=lambda w: (some[w], w))) if some else 0.5


def goals(board: Node, scene: Scene) -> dict[str, BaseGeometry]:
    """Where each strand that ends in a pour may end: well within it, and off other nets' pads."""
    out = {}
    drawn = pours(board, scene, vias=False)
    corners = scene.copper.corners
    for name, net, layer, pads, _ in scene.topology.pours:
        for p in (p for p, _ in pads if p not in corners and name in drawn):
            others = [shapely.transform(c.shapes[layer], lambda c: c / NM).buffer(
                          scene.clearance(net) + WITHIN)
                      for c in corners.values()
                      if c.part and layer in c.shapes and c.net != net]  # fmt: skip
            area = shapely.union_all([q for *_, q in drawn[name]]).buffer(-WITHIN)
            area = area.difference(shapely.union_all(others))
            if not area.is_empty:
                out[p] = area
    return out


def trimmed(runs: Iterable[Run], ends: dict[str, BaseGeometry]) -> list[Run]:
    """*runs*, those that end in a pour only as far as into it."""
    out = []
    for r in runs:
        for k in (0, 1):
            if (area := ends.get(r.ends[k])) is not None:
                way = r.way if k else r.way[::-1]
                inner = LineString(way).intersection(area)
                far = min((LineString(way).project(Point(p))
                           for p in shapely.get_coordinates(inner)), default=None)  # fmt: skip
                if far is not None:
                    way = shapely.get_coordinates(
                        shapely.ops.substring(LineString(way), 0, far))  # fmt: skip
                    r.way = way if k else way[::-1]
        if len(r.way) > 1:
            out.append(r)
    return out


# The board


def written(board: Node, scene: Scene, holder: Holder, runs: list[Run]) -> Node:
    """*board* with its copper on it."""
    t = scene.topology
    new = Board()
    for r in runs:
        points = [(round(float(x), 6), round(float(y), 6)) for x, y in r.way]
        for a, b in zip(points, points[1:], strict=False):
            if a != b:
                new.track(a, b, r.width, r.net, r.layer)
    for s in scene.spots.values():
        if s.kind == "via":
            x, y = next(iter(s.at.values()))
            new.via((round(float(x), 6), round(float(y), 6)), *scene.via, s.net)
    rules = scene.copper.rules
    assert rules is not None
    x0, y0, x1, y1 = scene.inside.bounds
    said: dict[str, Any] = {"min_thickness": THIN}
    for layer, net in t.rest.items():
        gap = scene.clearance(net)
        new.zone(net, layer, [(x0, y0), (x1, y0), (x1, y1), (x0, y1)], clearance=gap,
                 thermal_gap=gap, thermal_bridge=bridge(t, net, layer), **said)  # fmt: skip
    for some in pours(board, scene, vias=True).values():
        for net, layer, area in some:
            gap = scene.clearance(net)
            for part in shapely.get_parts(holder.cut(net, layer, area)):
                new.zone(net, layer, _slit(part), priority=1, clearance=gap,
                         thermal_gap=gap, thermal_bridge=bridge(t, net, layer), **said)  # fmt: skip
    for n, bar in enumerate(holder.bars):
        ring = [(round(float(x), 4), round(float(y), 4))
                for x, y in shapely.get_coordinates(bar.shape)[:-1]]  # fmt: skip
        new.rule_area(f"bar {n + 1}", bar.layer, ring, tracks=True, vias=True)
    done = [*board, *new.items]
    on = Counter(net for _, net in {*t.rest.items(), *((p[2], p[1]) for p in t.pours)})
    nets = {c.net for c in scene.copper.corners.values() if c.part}
    clearances = {"": rules.hole / NM} | {n: scene.clearance(n) for n in nets}
    for net in sorted(n for n, k in on.items() if k > 1):
        more = Board()
        items = [n for n in done if isinstance(n, list)]
        for p in stitches(items, net, scene.inside, rules.edge / NM, clearances, every=EVERY.mm,
                          diameter=scene.via[0], clearance=scene.clearance(net)):  # fmt: skip
            more.via(p, *scene.via, net)
        done += more.items
    return done


def made(bare: Node, copper: Copper, t: Topology, via: tuple[float, float], any_angle: bool = True
         ) -> tuple[Node, list[str], list[Run]]:  # fmt: skip
    """The board with its copper, what is not as it should be in it, and the strands that were to
    be at multiples of 45 degrees and are not."""
    scene = Scene.of(copper, t, via)
    board = joined(bare, t)
    ends = goals(board, scene)
    set_out(scene, ends)
    ends = {n: a for n, a in ends.items() if scene.spots[n].kind == "end"}
    areas: dict[tuple[str, str], BaseGeometry] = {}
    for some in pours(board, scene, vias=False).values():
        for net, layer, area in some:
            areas[net, layer] = areas.get((net, layer), Polygon()).union(area)
    holder = Holder(scene, board, {k: a for k, a in areas.items() if t.rest.get(k[1]) != k[0]})
    said: list[str] = []
    wrong: list[str] = []
    left: list[Run] = []
    if not scene.runs:
        wrong = holder.amend()[0]
    for n in range(TRIES if scene.runs else 0):
        Growth(scene, ends).run(0.5 if n else 0.0)
        puller = Puller(scene)
        puller.run()
        if holder.amend()[1] and n < TRIES - 1:
            continue
        # Only once the pours have all that they need, since it costs as much as the rest.
        left = (spared if any_angle else drawn)(puller)
        said = [f"{r.net} from {r.ends[0]} to {r.ends[1]} on {r.layer} is {by:.3f} mm too near "
                f"{what}" for r, what, by in puller.short()]  # fmt: skip
        wrong, passages = holder.amend()
        if not passages:
            break
    runs = [r for r in scene.runs if not r.name.startswith(HELD)]
    return written(board, scene, holder, trimmed(runs, ends)), said + wrong, left


def via_of(path: Path) -> tuple[float, float]:
    """How wide the rules beside the board have a via, and its drill."""
    said = json.loads(path.with_suffix(".kicad_pro").read_text())
    (one,) = (c for c in said["net_settings"]["classes"] if c["name"] == "Default")
    return one["via_diameter"], one["via_drill"]


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    does = parser.add_subparsers(dest="does", required=True)
    one = does.add_parser("strip", help="write what the maker may be given")
    one.add_argument("board", type=Path)
    one.add_argument("to", type=Path)
    two = does.add_parser("make", help="make the copper")
    two.add_argument("bare", type=Path)
    two.add_argument("topology", type=Path)
    two.add_argument("-o", dest="out", type=Path, required=True)
    two.add_argument("--any", action="store_true", help="leave the tracks at any angle")
    a = parser.parse_args(argv)
    if a.does == "strip":
        a.to.mkdir(parents=True, exist_ok=True)
        (a.to / "bare.kicad_pcb").write_text(dumps(strip(read(a.board))) + "\n")
        project = a.board.with_suffix(".kicad_pro").read_text()
        (a.to / "bare.kicad_pro").write_text(project.replace(f"{a.board.stem}.", "bare."))
        (a.to / "bare.topology").write_text(told(load(a.board)))
        return 0
    start = time.monotonic()
    bare = read(a.bare)
    if any(find(bare, kind) for kind in ("segment", "arc", "via")):
        raise ValueError(f"{a.bare} has copper on it")
    new, said, left = made(bare, load(a.bare), parse(a.topology.read_text()), via_of(a.bare), a.any)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(dumps(new) + "\n")
    project = a.bare.with_suffix(".kicad_pro").read_text()
    a.out.with_suffix(".kicad_pro").write_text(project.replace("bare.", f"{a.out.stem}."))
    a.out.with_name(f"{a.out.stem}-drc.json").unlink(missing_ok=True)
    said_ = [
        f"at another angle: {r.net} from {r.ends[0]} to {r.ends[1]} on {r.layer}" for r in left
    ]
    print("".join(f"{line}\n" for line in (*said_, *said)), end="")
    print(f"made in {time.monotonic() - start:.1f} s, {len(said)} wrong")
    return 1 if said else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
