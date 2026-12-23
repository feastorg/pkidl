"""What has to be written down of a pour for it to be made again.

``python experiments/topology/record.py`` reads the pours of boards that were laid out by hand,
with no hull of pkidl's. It keeps of each pour only its net, its layer, and the pads and vias
it joins, draws them again by today's rule (``pkidl.around``), and writes the boards for KiCad.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace
from types import SimpleNamespace
from typing import Any

from controls import OUT, _at, _xy
from judge import ROOT, bench, read
from shapely.geometry import Point

from pkidl import Board
from pkidl.around import outlines
from pkidl.fill import _layers, _net, _pad_shape, solidly
from pkidl.importer import _property
from pkidl.measure import _pours, filled
from pkidl.sexpr import Node, Sym, dumps, find, find_all, num

CLEARANCE = 0.2  # millimetres: the rules of both boards
JOINS = 2e-3  # millimetres: a pour this near a pad is joined to it
FREE = {
    "motor-driver": ROOT / "build/attempts/motor-driver-free-1/check/finished.kicad_pcb",
    "usb-parallel": ROOT / "build/attempts/usb-parallel-free-1/check/finished.kicad_pcb",
    **{name: ROOT / f"build/bench/calibration/{name}-free-1/check/finished.kicad_pcb"
       for name in ("motor-driver-revised", "solar-charger-revised")},
}  # fmt: skip


# The pads that KiCad says have too few spokes once the pours are drawn again. A build of
# pkidl's asks it the same, and joins them without a relief.
SOLID = {"motor-driver": ("U1.8", "U1.16"), "motor-driver-revised": ("P2.2",)}
BRIDGE = {"solar-charger-revised": 1.2}  # millimetres: the spokes the source asks for


@dataclass(frozen=True)
class Held:
    """The record of one pour. One that holds the *rest* of its layer has no pads named."""

    net: str
    layer: str
    pads: frozenset[str] = frozenset()
    vias: frozenset[tuple[float, float]] = frozenset()
    rest: bool = False


def _name(fp: Node, pad: Node) -> str:
    return f"{_property(fp, 'Reference')}.{pad[1]}"


def record(board: Node) -> list[Held]:
    """Each pour of *board*, by what its fill touches."""
    found = []
    for zone in _pours(board):
        net = _net(zone)
        rest = find(zone, "priority") is None or float(_at(zone, "priority")[1]) == 0
        for layer in _layers(zone):
            fills = [p.buffer(0) for on, p in filled(zone) if on == layer]
            if rest:
                found.append(Held(net, layer, rest=True))
                continue
            pads = {_name(fp, pad) for fp in find_all(board, "footprint")
                    for pad in find_all(fp, "pad") if _net(pad) == net and layer in _layers(pad)
                    and any(f.distance(_pad_shape(fp, pad)) < JOINS for f in fills)}  # fmt: skip
            vias = {_xy(v, "at") for v in find_all(board, "via") if _net(v) == net
                    and any(f.distance(Point(_xy(v, "at"))) < 0.2 for f in fills)}  # fmt: skip
            found.append(Held(net, layer, frozenset(pads), frozenset(vias)))
    return found


def redrawn(old: Node, held: Iterable[Held], solid: Iterable[str] = (), bridge: float = 0.5
            ) -> Node:  # fmt: skip
    """*old* with its pours drawn from what is *held* of them, and all else as it was.
    The pads that are *solid* join every pour without a relief,
    and the spokes of every other relief are *bridge* wide."""
    held = list(held)
    vias = [v for v in find_all(old, "via")]
    # A via is a pad to the rule: one of a part that stands for them all.
    stand = [Sym("footprint"), "vias", [Sym("layer"), "F.Cu"], [Sym("at"), num(0), num(0)],
             [Sym("property"), "Reference", "VIA"]]  # fmt: skip
    number = {}
    for i, v in enumerate(vias):
        number[_xy(v, "at")] = f"VIA.{i}"
        stand.append([Sym("pad"), str(i), Sym("thru_hole"), Sym("circle"), _at(v, "at"),
                      [Sym("size"), _at(v, "size")[1], _at(v, "size")[1]],
                      [Sym("drill"), _at(v, "drill")[1]], [Sym("layers"), "*.Cu"],
                      [Sym("net"), _net(v)]])  # fmt: skip
    asked: list[Any] = [
        SimpleNamespace(net=SimpleNamespace(name=h.net), layer=h.layer, source="",
                        min_thickness=0.25, around=(*sorted(h.pads),
                                                    *(number[v] for v in sorted(h.vias))))
        for h in held if not h.rest
    ]  # fmt: skip
    drawn, cannot = outlines(asked, [*find_all(old, "footprint"), stand], CLEARANCE)
    assert not cannot, cannot
    new = Board()
    xs = [_xy(e, k) for kind in ("gr_line", "gr_arc") for e in find_all(old, kind)
          if _at(e, "layer")[1] == "Edge.Cuts" for k in ("start", "end")]  # fmt: skip
    x0, y0 = (min(p[i] for p in xs) for i in (0, 1))
    x1, y1 = (max(p[i] for p in xs) for i in (0, 1))
    same: dict[str, Any] = {"clearance": CLEARANCE, "thermal_gap": CLEARANCE}
    for h in held:
        if h.rest:
            box = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
            new.zone(h.net, h.layer, box, thermal_bridge=bridge, **same)
    for one in drawn:
        for piece in one.pieces:
            new.zone(one.pour.net.name, one.pour.layer, list(piece), priority=1, solid=True,
                     **same)  # fmt: skip
    gone = {id(z) for z in _pours(old)}
    return [*solidly([n for n in old if id(n) not in gone], list(solid)), *new.items]


def write(board: Node, name: str, what: str) -> None:
    out = OUT / "record"
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{name}-{what}-drc.json").unlink(missing_ok=True)
    (out / f"{name}-{what}.kicad_pcb").write_text(dumps(board) + "\n")
    bench.project(name, out / f"{name}-{what}.kicad_pro")
    print(out / f"{name}-{what}.kicad_pcb")


def main() -> None:
    for name, path in FREE.items():
        old = read(path)
        held = record(old)
        for h in held:
            joins = "the rest" if h.rest else f"{sorted(h.pads)} and {len(h.vias)} vias"
            print(name, h.net, h.layer, joins)
        gone = {id(z) for z in _pours(old) if _net(z) != "GND"}
        write([n for n in old if id(n) not in gone], name, "none")
        write(redrawn(old, held), name, "pads")
        if name in SOLID:
            write(redrawn(old, held, SOLID[name]), name, "solid")
        if name in BRIDGE:
            write(redrawn(old, held, bridge=BRIDGE[name]), name, "spokes")
        if any(h.vias for h in held):
            less = [replace(h, vias=frozenset()) for h in held if h.pads or h.rest]
            write(redrawn(old, less), name, "novias")


if __name__ == "__main__":
    main()
