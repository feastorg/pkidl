"""A small board to add to: two headers, four lines between them that go round a resistor, and
ground on both faces. ``python experiments/topology/added/made.py OUT.kicad_pcb`` writes it."""

from __future__ import annotations

import shutil
import sys
from itertools import pairwise
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from judge import ROOT, read

from pkidl import Board
from pkidl.footprint import Placement, footprint_path, place
from pkidl.sexpr import dumps, find, parse

LIKE = ROOT / "build" / "start" / "motor-driver-revised"  # its header, rules and footprints
COPPER = ("footprint", "segment", "arc", "via", "zone")
HEADER, RESISTOR = "Pin_Headers:Pin_Header_Straight_1x06", "Resistors_SMD:R_0805_HandSoldering"
PARTS = [
    ("J1", HEADER, 104, 104, 0, ["IN", "A", "B", "C", "+3V3", "GND"]),
    ("J2", HEADER, 136, 104, 0, ["OUT", "A", "B", "C", "+3V3", "GND"]),
    ("R1", RESISTOR, 120, 104, 0, ["IN", "OUT"]),
]
TRACKS = [
    ("IN", [(104, 104), (118.65, 104)]),
    ("OUT", [(121.35, 104), (136, 104)]),
    ("A", [(104, 106.54), (136, 106.54)]),
    ("B", [(104, 109.08), (136, 109.08)]),
    ("C", [(104, 111.62), (136, 111.62)]),
    ("+3V3", [(104, 114.16), (136, 114.16)]),
]


def main(out: Path) -> None:
    board = Board()
    corners = [(100, 100), (140, 100), (140, 121), (100, 121)]
    for a, b in pairwise([*corners, corners[0]]):
        board.items.append(parse(
            f'(gr_line (start {a[0]} {a[1]}) (end {b[0]} {b[1]}) (stroke (width 0.05) '
            '(type solid)) (layer "Edge.Cuts"))'))  # fmt: skip
    for ref, name, x, y, turn, nets in PARTS:
        lib = parse((LIKE / "inputs" / "footprints" / footprint_path(name)).read_text())
        on = {str(n): net for n, net in enumerate(nets, 1)}
        board.items.append(place(lib, Placement(name, ref, ref, x, y, turn, False, nets=on)))
    for net, way in TRACKS:
        for a, b in pairwise(way):
            board.track(a, b, 0.2, net, "F.Cu")
    for layer in ("F.Cu", "B.Cu"):
        board.zone("GND", layer, corners, clearance=0.2, thermal_gap=0.2, thermal_bridge=0.5,
                   min_thickness=0.25)  # fmt: skip
    head = [n for n in read(LIKE / "before.kicad_pcb") if not isinstance(n, list) or not (
        str(n[0]) in COPPER or find(n, "layer") is not None)]  # fmt: skip
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(dumps([*head, *board.items]) + "\n")
    shutil.copy(LIKE / "before.kicad_pro", out.with_suffix(".kicad_pro"))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
