"""pkidl.placement: where each part goes, worked out from what a board file said.

Where a pad ends up is read back through ``pkidl.footprint.place``, which is what puts a
footprint on a board, and not from the solver's own arithmetic.
"""

import math
import random
import re
import sys
from dataclasses import replace
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest

from pkidl import Board, Edge, Side, align, area, decouple, inside, keepout, mm, place, row
from pkidl.circuit import Circuit
from pkidl.fill import _pad_shape
from pkidl.footprint import Placement, pad_xy, pads
from pkidl.footprint import place as put
from pkidl.intent import Apart, Keepout, Label, canonical
from pkidl.intent import apart as keep_apart
from pkidl.placement import Pose, Problem, Solution, _shape, _Solver, _turned
from pkidl.sexpr import Node, dumps, parse
from pkidl.silk import Printed, place_labels
from pkidl.units import Length

HERE = "test_pkidl_placement.py"


def _footprint(name: str, body: str, *pad: str) -> Node:
    return parse(f'(footprint "{name}" (layer "F.Cu")\n'
                 f'  (property "Reference" "REF**" (at 0 0) (layer "F.SilkS"))\n'
                 f'  (property "Value" "{name}" (at 0 0) (layer "F.Fab"))\n'
                 f"  {body}\n  " + "\n  ".join(pad) + ")")  # fmt: skip


def _line(x0: float, y0: float, x1: float, y1: float) -> str:
    return (f"(fp_line (start {x0} {y0}) (end {x1} {y1}) (stroke (width 0.05) (type solid)) "
            '(layer "F.CrtYd"))')  # fmt: skip


def _smd(number: int, x: float, y: float, w: float, h: float, angle: str = "") -> str:
    return (f'(pad "{number}" smd rect (at {x} {y}{angle}) (size {w} {h}) '
            '(layers "F.Cu" "F.Mask" "F.Paste"))')  # fmt: skip


LIBRARY = {
    # A header: four pins in holes, 2.54 mm apart along +x from pin 1 at the origin, in a
    # courtyard 11.12 by 3.5 mm drawn as four lines.
    "Conn:H": _footprint(
        "H",
        " ".join(_line(*ends) for ends in [(-1.75, -1.75, 9.37, -1.75), (9.37, -1.75, 9.37, 1.75),
                                           (9.37, 1.75, -1.75, 1.75), (-1.75, 1.75, -1.75, -1.75)]),
        *(f'(pad "{n + 1}" thru_hole circle (at {2.54 * n} 0) (size 1.7 1.7) (drill 1) '
          '(layers "*.Cu" "*.Mask"))' for n in range(4)),
    ),
    # The same header drawn on end: its pins along +y.
    "Conn:V": _footprint(
        "V",
        " ".join(_line(*ends) for ends in [(-1.75, -1.75, 1.75, -1.75), (1.75, -1.75, 1.75, 9.37),
                                           (1.75, 9.37, -1.75, 9.37), (-1.75, 9.37, -1.75, -1.75)]),
        *(f'(pad "{n + 1}" thru_hole circle (at 0 {2.54 * n}) (size 1.7 1.7) (drill 1) '
          '(layers "*.Cu" "*.Mask"))' for n in range(4)),
    ),
    # A resistor: pads 1 mm either side of the origin, in a courtyard 3.6 by 1.8 mm drawn
    # as a polygon.
    "Device:R": _footprint(
        "R",
        "(fp_poly (pts (xy -1.8 -0.9) (xy 1.8 -0.9) (xy 1.8 0.9) (xy -1.8 0.9)) "
        '(stroke (width 0.05) (type solid)) (fill no) (layer "F.CrtYd"))',
        _smd(1, -1, 0, 1, 1.2),
        _smd(2, 1, 0, 1, 1.2),
    ),
    # A module: pads 1 and 2 down its left side, 3 and 4 up its right, pad 5 below them
    # turned on end and reaching 4 mm under the origin; its body is drawn on the
    # fabrication layer, 4 mm of it above the pads. 10 by 8 mm, its middle at (4, 0).
    "RF:M": _footprint(
        "M",
        "(fp_rect (start -1 -4) (end 9 3) (stroke (width 0.1) (type solid)) (fill no) "
        '(layer "F.Fab"))',
        _smd(1, 0, 0, 2, 1),
        _smd(2, 0, 2, 2, 1),
        _smd(3, 8, 2, 2, 1),
        _smd(4, 8, 0, 2, 1),
        _smd(5, 4, 3, 2, 1, " 90"),
    ),
    # A mark: no pads, a courtyard circle of radius 1.5 mm.
    "Mech:Dot": _footprint(
        "Dot",
        "(fp_circle (center 0 0) (end 1.5 0) (stroke (width 0.05) (type solid)) (fill no) "
        '(layer "F.CrtYd"))',
    ),
    # A test point: one pad 1 mm square, and nothing drawn around it.
    "Test:TP": _footprint("TP", "", _smd(1, 0, 0, 1, 1)),
    # A pin in a hole whose copper, 1 mm square, is 1 mm along +x from the hole.
    "Test:Off": _footprint(
        "Off",
        "",
        '(pad "1" thru_hole rect (at 0 0) (size 1 1) (drill 0.4 (offset 1 0)) '
        '(layers "*.Cu" "*.Mask"))',
    ),
    # A square part: pads 1 mm either side of the origin in a courtyard 3 mm square.
    "Device:Q": _footprint(
        "Q",
        "(fp_rect (start -1.5 -1.5) (end 1.5 1.5) (stroke (width 0.05) (type solid)) (fill no) "
        '(layer "F.CrtYd"))',
        _smd(1, -1, 0, 1, 1),
        _smd(2, 1, 0, 1, 1),
    ),
    # A sensor, 8 by 6 mm: pad 1 is 1 mm in from one long side and pad 2 1 mm in from
    # the other, both on its centre line.
    "Sensor:K": _footprint(
        "K",
        "(fp_rect (start -4 -5) (end 4 1) (stroke (width 0.05) (type solid)) (fill no) "
        '(layer "F.CrtYd"))',
        _smd(1, 0, 0, 1, 1),
        _smd(2, 0, -4, 1, 1),
    ),
    # A diode with one pad, 2 by 1 mm, turned 45 degrees.
    "Device:D": _footprint("D", "", _smd(1, 0, 0, 2, 1, " 45")),
    # A chip whose footprint lists its pads out of order: 10, then 2, then 3, in a row
    # 4 mm apart, in a courtyard 12 by 4 mm.
    "Chip:Z": _footprint(
        "Z",
        "(fp_rect (start -2 -2) (end 10 2) (stroke (width 0.05) (type solid)) (fill no) "
        '(layer "F.CrtYd"))',
        _smd(10, 0, 0, 1, 1),
        _smd(2, 4, 0, 1, 1),
        _smd(3, 8, 0, 1, 1),
    ),
    # A mounting hole: 2 mm across, unplated, with no number.
    "Mech:Hole": _footprint(
        "Hole",
        "",
        '(pad "" np_thru_hole circle (at 0 0) (size 2 2) (drill 2) (layers "*.Cu" "*.Mask"))',
    ),
    # A sliver with no pads: a courtyard 0.2 by 1 mm.
    "Mech:Sliver": _footprint(
        "Sliver",
        "(fp_rect (start -0.1 -0.5) (end 0.1 0.5) (stroke (width 0.05) (type solid)) (fill no) "
        '(layer "F.CrtYd"))',
    ),
    # A footprint with nothing drawn and no pads.
    "Mech:Nothing": _footprint("Nothing", ""),
}  # fmt: skip
_KINDS = {"P": "Conn:H", "R": "Device:R", "U": "RF:M", "F": "Mech:Dot", "T": "Test:TP",
          "Q": "Device:Q", "K": "Sensor:K", "D": "Device:D", "H": "Mech:Hole",
          "N": "Mech:Nothing", "V": "Conn:V", "Z": "Chip:Z", "O": "Test:Off",
          "S": "Mech:Sliver"}  # fmt: skip


def _board(**parts: str) -> Board:
    """A board 30 mm square, from (100, 50) to (130, 80), and its parts: each a reference
    and the nets of its pads in order, its footprint by its first letter."""
    listed = [{"ref": ref, "value": ref, "footprint": _KINDS[ref[0]],
               "pads": {str(n): net for n, net in enumerate(nets.split(), 1)}}
              for ref, nets in parts.items()]  # fmt: skip
    nets = sorted({net for part in listed for net in part["pads"].values()})
    return Board(circuit=Circuit({"parts": listed, "nets": nets}), library=dict(LIBRARY),
                 extent=(100.0, 50.0, 130.0, 80.0))  # fmt: skip


def _pads(board: Board, solution: Solution, ref: str) -> dict[str, tuple[float, float]]:
    """Where *ref*'s pads are once its footprint is put on the board as *solution* says."""
    part, pose = board[ref], solution.poses[ref]
    placed = put(board.library[part.footprint],
                 Placement(part.footprint, ref, part.value, pose.x.mm, pose.y.mm, pose.rot,
                           pose.back))  # fmt: skip
    return {str(pad[1]): pad_xy(placed, str(pad[1])) for pad in pads(placed)}


def _copper(placed: Node) -> dict[str, tuple[float, ...]]:
    """The box round the copper of each pad of a footprint put on a board, as the model
    of the pour has it, which was checked against KiCad's fill."""
    return {str(pad[1]): tuple(round(v, 6) for v in _pad_shape(placed, pad).bounds)
            for pad in pads(placed)}  # fmt: skip


def _copper_of(board: Board, solution: Solution, ref: str) -> tuple[float, ...]:
    """The box round the copper of *ref*'s first pad, where *solution* puts the part."""
    part, pose = board[ref], solution.poses[ref]
    placed = put(board.library[part.footprint],
                 Placement(part.footprint, ref, part.value, pose.x.mm, pose.y.mm, pose.rot,
                           pose.back))  # fmt: skip
    return _copper(placed)["1"]


def _line_no() -> int:
    """The line this is called on; the statement above it is on ``_line_no() - 1``."""
    return sys._getframe(1).f_lineno


def _told(solution: Solution) -> list[str]:
    return [str(problem) for problem in solution.problems]


@pytest.mark.parametrize(
    ("edge", "nearest", "along"),
    [
        (Edge.LEFT, lambda x, y: x - 100, lambda x, y: y - 50),
        (Edge.RIGHT, lambda x, y: 130 - x, lambda x, y: y - 50),
        (Edge.TOP, lambda x, y: y - 50, lambda x, y: x - 100),
        (Edge.BOTTOM, lambda x, y: 80 - y, lambda x, y: x - 100),
    ],
)
def test_against_an_edge_a_part_lies_along_it_its_pads_inset_and_centred(edge, nearest, along):
    board = _board(P1="A B C D")
    board.place(board["P1"], against=edge, inset=2 * mm)
    solution = board.solve()
    assert solution.ok and solution.free == () and solution.problems == ()
    at = _pads(board, solution, "P1").values()
    # Every pin is 2 mm from the edge: the header lies along it.
    assert [nearest(x, y) for x, y in at] == pytest.approx([2.0] * 4)
    # The pins are 2.54 mm apart along it, about the middle of the 30 mm edge.
    assert sorted(along(x, y) for x, y in at) == pytest.approx([11.19, 13.73, 16.27, 18.81])
    assert f"P1: centred along the {edge.value} edge" in solution.chosen


def test_inset_is_to_the_centres_of_the_pads_nearest_the_edge():
    # The module's top row of pads is 2 mm from the top edge; turned over, pad 5 is.
    board = _board(U1="A B C D GND")
    board.place(board["U1"], against=Edge.TOP, inset=2 * mm)
    at = _pads(board, board.solve(), "U1")
    assert [at[n][1] for n in "12345"] == [52.0, 54.0, 54.0, 52.0, 55.0]
    board = _board(U1="A B C D GND")
    board.place(board["U1"], against=Edge.TOP, inset=2 * mm, facing=Edge.BOTTOM)
    at = _pads(board, board.solve(), "U1")
    assert [at[n][1] for n in "12345"] == [55.0, 53.0, 53.0, 55.0, 52.0]


def test_with_no_inset_the_outline_touches_the_edge():
    board = _board(P1="A B C D", U1="E F G H GND", R1="J K", FID1="")
    board.place(board["P1"], against=Edge.RIGHT)
    board.place(board["U1"], against=Edge.BOTTOM, facing=Edge.TOP)
    board.place(board["R1"], against=Edge.TOP)
    board.place(board["FID1"], against=Edge.LEFT)
    solution = board.solve()
    assert solution.ok
    # The header's courtyard is 1.75 mm out from its pins.
    assert {x for x, _ in _pads(board, solution, "P1").values()} == {128.25}
    # The module's outline is as far down as pad 5 reaches, turned on end: 1 mm past its
    # centre, which the body drawn on the fabrication layer stops level with.
    assert _pads(board, solution, "U1")["5"] == (115.0, 79.0)
    # The resistor's courtyard, a polygon, is 0.9 mm out from its pads.
    assert _pads(board, solution, "R1") == {"1": (114.0, 50.9), "2": (116.0, 50.9)}
    # A part with no pads is its outline: a circle of radius 1.5 mm.
    assert solution.poses["FID1"] == Pose(Length(101_500_000), Length(65_000_000))


def test_a_part_with_no_pads_is_inset_to_its_outline():
    board = _board(FID1="")
    board.place(board["FID1"], against=Edge.LEFT, inset=2 * mm)
    board.place(board["FID1"], against=Edge.BOTTOM, inset=1 * mm)
    assert board.solve().poses == {"FID1": Pose(Length(103_500_000), Length(77_500_000))}


def test_two_edges_make_a_corner():
    board = _board(R1="A B")
    board.place(board["R1"], against=Edge.LEFT, inset=2 * mm)
    board.place(board["R1"], against=Edge.TOP, inset=3 * mm)
    solution = board.solve()
    assert solution.ok
    assert _pads(board, solution, "R1") == {"1": (102.0, 53.0), "2": (104.0, 53.0)}
    # Nothing is centred, and which edge it lies along is chosen and said.
    assert solution.chosen == (
        "R1: turned 0 degrees, of 0, 90, 180, 270, for the shortest connections",
    )


@pytest.mark.parametrize("side", [Side.FRONT, Side.BACK])
@pytest.mark.parametrize(
    ("edge", "up"),
    [
        (Edge.TOP, lambda x, y: -y),
        (Edge.LEFT, lambda x, y: -x),
        (Edge.BOTTOM, lambda x, y: y),
        (Edge.RIGHT, lambda x, y: x),
    ],
)
def test_facing_turns_the_side_that_is_up_in_the_library_to_that_edge(edge, up, side):
    board = _board(U1="A B C D GND")
    board.place(board["U1"], against=Edge.TOP, facing=edge, side=side)
    solution = board.solve()
    assert solution.ok and solution.poses["U1"].back is (side is Side.BACK)
    at = _pads(board, solution, "U1")
    # Pads 1 and 4 are the row nearer the top of the footprint, 2 and 3 the row under it
    # and 5 lower still; towards the edge faced they come in that order, 2 and 1 mm apart.
    heights = [up(*at[n]) for n in "14235"]
    assert heights == pytest.approx([heights[0]] * 2 + [heights[0] - 2] * 2 + [heights[0] - 3])
    # Seen from the front, pad 1 is to the left of pad 4 with the part the right way up
    # on the front, and to the right of it on the back.
    across = {Edge.TOP: lambda x, y: x, Edge.LEFT: lambda x, y: -y,
              Edge.BOTTOM: lambda x, y: -x, Edge.RIGHT: lambda x, y: y}[edge]  # fmt: skip
    assert across(*at["4"]) - across(*at["1"]) == pytest.approx(-8 if side is Side.BACK else 8)
    assert not any("turned" in note for note in solution.chosen)


def test_between_two_parts_is_midway_between_their_middles_both_ways():
    board = _board(R1="A B", R2="C D", U1="E F G H GND")
    r1, r2, u1 = board.parts("R1", "R2", "U1")
    board.place(r1, against=Edge.LEFT, inset=2 * mm)
    board.place(r1, against=Edge.TOP, inset=3 * mm)
    board.place(r2, against=Edge.RIGHT, inset=4 * mm)
    board.place(r2, against=Edge.BOTTOM, inset=7 * mm)
    board.place(u1, between=(r2, r1), facing=Edge.TOP)
    solution = board.solve()
    assert solution.ok
    # The resistors' middles are at (103, 53) and (125, 73); the module's, 4 mm right of
    # its pad 1, is at (114, 63).
    assert _pads(board, solution, "R2") == {"1": (124.0, 73.0), "2": (126.0, 73.0)}
    assert _pads(board, solution, "U1")["1"] == (110.0, 63.0)


def _module_at_the_top(**parts: str) -> Board:
    """The module against the top edge, the right way up: its pads 1 to 4 at (111, 54),
    (111, 56), (119, 56) and (119, 54), its outline from (110, 50) to (120, 58)."""
    board = _board(U1="A B D C GND", **parts)
    board.place(board["U1"], against=Edge.TOP, facing=Edge.TOP)
    return board


def test_near_a_pin_is_the_nearest_place_clear_of_the_other_parts():
    board = _module_at_the_top(R1="VCC A")
    board.place(board["R1"], near=board["U1"].pin(1), within=3 * mm)
    solution = board.solve()
    assert solution.ok
    assert _pads(board, solution, "U1")["1"] == (111.0, 54.0)
    # Beside the module, its courtyard touching the module's outline at x = 110: its pad
    # on the pin's net 0.8 mm inside its courtyard, 1.8 mm from the pin.
    assert _pads(board, solution, "R1") == {"1": (107.2, 54.0), "2": (109.2, 54.0)}
    assert "R1: 1.8 mm from U1.1, turned 0 degrees" in solution.chosen


def test_which_way_round_is_the_way_that_makes_the_connections_shortest():
    board = _module_at_the_top(R1="A VCC")
    board.place(board["R1"], near=board["U1"].pin(1), within=3 * mm)
    solution = board.solve()
    # The same place, turned round: pad 1 is now the one on the pin's net.
    assert _pads(board, solution, "R1") == {"1": (109.2, 54.0), "2": (107.2, 54.0)}
    assert "R1: 1.8 mm from U1.1, turned 180 degrees" in solution.chosen


def test_on_the_back_a_part_may_sit_under_one_on_the_front():
    board = _module_at_the_top(R1="VCC A")
    board.place(board["R1"], near=board["U1"].pin(1), within=3 * mm, side="back")
    solution = board.solve()
    assert solution.ok and solution.poses["R1"].back and not solution.poses["U1"].back
    assert _pads(board, solution, "R1") == {"1": (109.0, 54.0), "2": (111.0, 54.0)}
    assert "R1: 0 mm from U1.1, turned 0 degrees" in solution.chosen


def test_a_part_with_no_place_near_enough_is_reported_and_not_placed():
    board = _module_at_the_top(R1="VCC A")
    board.place(board["R1"], near=board["U1"].pin(1), within=1.7 * mm)
    line = _line_no() - 1
    solution = board.solve()
    assert not solution.ok and solution.free == () and set(solution.poses) == {"U1"}
    assert _told(solution) == [
        "R1 has no place within 1.7 mm of U1.1 that is on the front of the board and clear "
        "of the other parts: the nearest is 1.8 mm from it, with U1 and the board's edge in "
        f"the way ({HERE}:{line})"
    ]
    assert solution.problems[0].parts == ("R1",)
    assert solution.problems[0].statements == board.statements(about="R1")


def test_near_a_part_is_near_any_of_its_pads():
    board = _module_at_the_top(R1="VCC C")
    board.place(board["R1"], near=board["U1"], within=3 * mm)
    solution = board.solve()
    # 1.8 mm from pad 1 on the left or pad 4 on the right; pad 4 is on its net.
    assert _pads(board, solution, "R1") == {"1": (122.8, 54.0), "2": (120.8, 54.0)}
    assert "R1: 1.8 mm from U1, turned 180 degrees" in solution.chosen


def test_a_part_placed_near_keeps_clear_of_the_ones_placed_before_it():
    board = _module_at_the_top(R1="VCC A", R2="VCC A")
    for r in board.parts("R1", "R2"):
        board.place(r, near=board["U1"].pin(1), within=3 * mm)
    solution = board.solve()
    assert solution.ok
    # R1 has the nearest place; R2 the next, its courtyard touching R1's from above.
    assert _pads(board, solution, "R1") == {"1": (107.2, 54.0), "2": (109.2, 54.0)}
    assert _pads(board, solution, "R2") == {"1": (107.2, 52.2), "2": (109.2, 52.2)}


def test_a_part_with_holes_takes_both_faces():
    def tried(within: Length, side: str) -> tuple[Board, Solution]:
        board = _board(P1="A B C D", R1="VCC A")
        board.place(board["P1"], against=Edge.TOP, inset=5 * mm)
        board.place(board["R1"], near=board["P1"].pin(1), within=within, side=side)
        return board, board.solve()

    # The header's courtyard is 1.75 mm out from pin 1, and the resistor's pad 0.8 mm
    # inside its own: on either face the nearest it gets is 2.6 mm, in 0.1 mm steps.
    for side in ("front", "back"):
        board, solution = tried(2.5 * mm, side)
        assert _told(solution) == [
            f"R1 has no place within 2.5 mm of P1.1 that is on the {side} of the board and "
            "clear of the other parts: the nearest is 2.6 mm from it, with P1 and the board's "
            f"edge in the way ({HERE}:{_line_no() - 10})"
        ]
        board, solution = tried(2.6 * mm, side)
        assert solution.ok and solution.poses["R1"].back is (side == "back")
        assert "R1: 2.6 mm from P1.1, turned 0 degrees" in solution.chosen


def test_a_part_is_turned_to_meet_what_it_connects_to_once_that_is_placed():
    def header(nets: str) -> tuple[dict[str, tuple[float, float]], Solution]:
        board = _board(P1=nets, U1="A B D C GND")
        board.place(board["P1"], against=Edge.LEFT, inset=2 * mm)
        board.place(board["U1"], against=Edge.RIGHT, facing=Edge.TOP)
        solution = board.solve()
        assert solution.ok
        return _pads(board, solution, "P1"), solution

    # The module's A is above its B, both level with the header. P1 is placed before U1,
    # with nothing to be near; it is turned on the second pass, when the module is there.
    at, solution = header("A X Y B")
    assert at["1"][1] < at["4"][1]
    assert "P1: turned 270 degrees, of 90, 270, for the shortest connections" in solution.chosen
    at, solution = header("B X Y A")
    assert at["1"][1] > at["4"][1]
    assert "P1: turned 90 degrees, of 90, 270, for the shortest connections" in solution.chosen


def test_align_holds_when_first_pins_are_whole_grid_steps_apart():
    board = _board(P1="A B C D", P2="E F G H")
    p1, p2 = board.parts("P1", "P2")
    board.place(p1, against=Edge.LEFT, inset=2 * mm)
    board.place(p2, against=Edge.RIGHT, inset=2 * mm)
    board.align(p1, p2, grid=2 * mm)
    solution = board.solve()
    assert solution.ok
    assert _pads(board, solution, "P1")["1"] == (102.0, 68.81)
    assert _pads(board, solution, "P2")["1"] == (128.0, 68.81)


def test_align_that_does_not_hold_is_reported_with_how_far_off_and_moves_nothing():
    board = _board(P1="A B C D", P2="E F G H")
    p1, p2 = board.parts("P1", "P2")
    board.place(p1, against=Edge.LEFT, inset=2 * mm)
    board.place(p2, against=Edge.RIGHT, inset=2 * mm)
    placed = board.solve().poses
    board.align(p1, p2, grid=2.54 * mm)
    line = _line_no() - 1
    solution = board.solve()
    assert not solution.ok and solution.poses == placed
    assert _told(solution) == [
        "align(P1, P2, grid=2.54 mm) does not hold: P1 and P2 are 26 mm apart across the "
        f"board, 10.2 steps ({HERE}:{line}, {HERE}:{line - 3}, {HERE}:{line - 2})"
    ]
    assert solution.problems[0].parts == ("P1", "P2")


def test_align_is_checked_along_the_board_too():
    # P2's pins are P1's in the other order, so it is turned the other way to meet them:
    # their first pins are 26 mm apart across and 7.62 mm apart along.
    board = _board(P1="A B C D", P2="D C B A")
    p1, p2 = board.parts("P1", "P2")
    board.place(p1, against=Edge.LEFT, inset=2 * mm)
    board.place(p2, against=Edge.RIGHT, inset=2 * mm)
    board.align(p1, p2, grid=2 * mm)
    assert [p.text for p in board.solve().problems] == [
        "align(P1, P2, grid=2 mm) does not hold: P1 and P2 are 7.62 mm apart along the "
        "board, 3.81 steps"
    ]
    board.align(p1, p2, grid=1.27 * mm)  # a second grid they do not meet across
    board.align(p1, p2, grid=0.02 * mm)  # and one they meet both ways
    assert [p.text for p in board.solve().problems] == [
        "align(P1, P2, grid=1.27 mm) does not hold: P1 and P2 are 26 mm apart across the "
        "board, 20.5 steps",
        "align(P1, P2, grid=2 mm) does not hold: P1 and P2 are 7.62 mm apart along the "
        "board, 3.81 steps",
    ]


def test_a_part_put_in_two_places_is_reported_with_both_lines_and_not_placed():
    board = _board(P1="A B C D", P2="E F G H", U1="J K L M GND")
    p1, p2, u1 = board.parts("P1", "P2", "U1")
    board.place(p1, against=Edge.LEFT, inset=2 * mm)
    board.place(p2, against=Edge.RIGHT, inset=2 * mm)
    board.place(u1, between=(p1, p2), facing=Edge.TOP)
    board.place(u1, against=Edge.LEFT)
    board.place(u1, against=Edge.TOP)
    line = _line_no() - 2
    solution = board.solve()
    # In the top left corner its pad 1 is at x = 101; between the headers, at 111.
    assert _told(solution) == [
        f"U1 is put in two places 10 mm apart across the board ({HERE}:{line}, {HERE}:{line - 1})"
    ]
    assert set(solution.poses) == {"P1", "P2"} and solution.free == ()
    assert solution.problems[0].statements == (board.statements()[3], board.statements()[2])


@pytest.mark.parametrize(
    ("edge", "pad"),
    # The marks' middles are at (102.5, 53.5) and (128.5, 75.5), and midway is (115.5,
    # 64.5), off the middle of the board both ways. The module's pad 1 is 1 mm in from
    # its left side, 4 mm down from its top and 4 mm left of its middle.
    [(Edge.TOP, (111.5, 54.0)), (Edge.BOTTOM, (111.5, 76.0)),
     (Edge.LEFT, (101.0, 64.5)), (Edge.RIGHT, (121.0, 64.5))],
)  # fmt: skip
def test_with_an_edge_the_edge_says_how_far_and_between_where_along_it(edge, pad):
    board = _board(FID1="", FID2="", U1="J K L M GND")
    fid1, fid2, u1 = board.parts("FID1", "FID2", "U1")
    board.place(fid1, against=Edge.LEFT, inset=1 * mm)
    board.place(fid1, against=Edge.TOP, inset=2 * mm)
    board.place(fid2, against=Edge.RIGHT)
    board.place(fid2, against=Edge.BOTTOM, inset=3 * mm)
    board.place(u1, between=(fid1, fid2), against=edge, facing=Edge.TOP)
    solution = board.solve()
    assert solution.ok, _told(solution)
    assert _pads(board, solution, "U1")["1"] == pad
    assert not any(note.startswith("U1: centred") for note in solution.chosen)


def test_opposite_edges_put_a_part_in_two_places():
    board = _board(R1="A B")
    board.place(board["R1"], against=Edge.TOP, inset=2 * mm)
    board.place(board["R1"], against=Edge.BOTTOM, inset=2 * mm)
    assert [p.text for p in board.solve().problems] == [
        "R1 is put in two places 26 mm apart along the board"
    ]


@pytest.mark.parametrize(("facing", "side"), [(Edge.TOP, None), (None, Side.BACK)])
def test_a_part_nothing_says_where_to_put_is_reported_and_not_placed(facing, side):
    board = _board(U1="A B C D GND")
    board.place(board["U1"], facing=facing, side=side)
    line = _line_no() - 1
    solution = board.solve()
    assert _told(solution) == [
        f"U1 is not placed across the board: nothing says where ({HERE}:{line})"
    ]
    assert solution.poses == {} and solution.free == () and not solution.ok


def test_a_part_that_does_not_fit_is_placed_where_it_was_said_and_reported():
    board = _board(P1="A B C D")
    board.place(board["P1"], against=Edge.LEFT, inset=0.5 * mm)
    board.place(board["P1"], against=Edge.BOTTOM, inset=1 * mm)
    line = _line_no() - 1
    solution = board.solve()
    assert not solution.ok
    # Turned to lie along the left edge or the bottom, its courtyard is 1.75 mm out from
    # its pins either way.
    assert _pads(board, solution, "P1")["1"] == (100.5, 79.0)
    assert _told(solution) == [
        "P1 does not fit on the board: it reaches 0.75 mm past the bottom edge "
        f"({HERE}:{line - 1}, {HERE}:{line})",
        "P1 does not fit on the board: it reaches 1.25 mm past the left edge "
        f"({HERE}:{line - 1}, {HERE}:{line})",
    ]


@pytest.mark.parametrize(
    ("edge", "names"),
    [(Edge.RIGHT, "right"), (Edge.TOP, "top")],
)
def test_past_which_edge_a_part_reaches_is_named(edge, names):
    board = _board(R1="A B")
    board.place(board["R1"], against=edge, inset=0.5 * mm)
    assert [p.text for p in board.solve().problems] == [
        f"R1 does not fit on the board: it reaches 0.4 mm past the {names} edge"
    ]


# A module's body, up in its footprint, is 3.5 mm past the copper of its pads 1 and 4,
# whose centres are 4 mm in from the end of it.
@pytest.mark.parametrize("face", ["front", "back"])
@pytest.mark.parametrize(
    ("edge", "inside"),
    [
        (Edge.LEFT, lambda x, y: x - 100),
        (Edge.RIGHT, lambda x, y: 130 - x),
        (Edge.TOP, lambda x, y: y - 50),
        (Edge.BOTTOM, lambda x, y: 80 - y),
    ],
)
def test_a_part_overhangs_an_edge_by_what_is_said_or_as_far_as_its_copper_allows(
    edge, inside, face
):
    def pad(how: Length | bool, rules: bool = True) -> tuple[float, Solution]:
        board = _ruled(U1="A B C D E") if rules else _board(U1="A B C D E")
        board.annotate(board["U1"], sides={"body": Edge.TOP})
        board.place(board["U1"], against=edge, outward="body", overhang=how, side=face)
        solution = board.solve()
        assert _told(solution) == []
        return inside(*_pads(board, solution, "U1")["1"]), solution

    assert pad(2 * mm)[0] == pytest.approx(2)
    in_from, solution = pad(True)
    assert in_from == pytest.approx(1)  # half the pad, and the rules' 0.5 mm
    assert f"U1: 3 mm past the {edge.value} edge, as far as its copper allows" in solution.chosen
    assert pad(True, rules=False)[0] == pytest.approx(0.5)  # its copper on the edge


def test_an_overhang_that_puts_a_pad_too_near_the_edge_is_told_the_most_it_can_be():
    def told(far: float, rules: bool = True) -> list[str]:
        board = _ruled(U1="A B C D E") if rules else _board(U1="A B C D E")
        board.place(board["U1"], against=Edge.RIGHT, facing=Edge.RIGHT, overhang=far * mm)
        return [p.text for p in board.solve().problems]

    kept = "and the rules keep copper 0.5 mm from it"
    assert told(3) == []
    assert told(3.2) == [
        f"U1.1 is 0.3 mm from the board's edge, {kept}: overhang= can be 3 mm at the most"
    ]
    assert told(6) == [
        f"U1.1 is on or past the board's edge, {kept}: overhang= can be 3 mm at the most"
    ]
    assert told(3.5, rules=False) == []
    assert told(3.6, rules=False) == [
        "U1.1 is on or past the board's edge: overhang= can be 3.5 mm at the most"
    ]
    assert told(20) == ["U1 is wholly off the board: overhang= can be 3 mm at the most"]


def test_a_part_with_no_body_past_its_copper_cannot_overhang():
    # A test point is its pad: as far out as its copper allows is in from the edge.
    board = _ruled(T1="A")
    board.place(board["T1"], against=Edge.LEFT, facing=Edge.LEFT, overhang=True)
    solution = board.solve()
    assert solution.ok
    assert "T1: 0.5 mm in from the left edge, to keep its copper 0.5 mm from it" in solution.chosen
    board = _ruled(T1="A")
    board.place(board["T1"], against=Edge.LEFT, facing=Edge.LEFT, overhang=0.1 * mm)
    assert [p.text for p in board.solve().problems] == [
        "T1.1 is on or past the board's edge, and the rules keep copper 0.5 mm from it: "
        "it cannot overhang the left edge"
    ]


def test_a_part_overhangs_the_edge_it_is_said_to_and_no_other():
    board = _ruled(U1="A B C D E")
    board.place(board["U1"], against=Edge.TOP, facing=Edge.TOP, overhang=2 * mm, along=4 * mm)
    assert [p.text for p in board.solve().problems] == [
        "U1 does not fit on the board: it reaches 1 mm past the left edge"
    ]
    # In a corner it is held to the other edge, and may be past both where both say.
    board = _ruled(K1="A B")
    board.place(board["K1"], against=Edge.TOP, facing=Edge.TOP, overhang=True)
    board.place(board["K1"], against=Edge.LEFT, overhang=3 * mm)
    solution = board.solve()
    assert _told(solution) == []
    assert _pads(board, solution, "K1")["2"] == pytest.approx((101, 51))


def test_an_overhang_needs_to_know_which_side_of_the_part_is_out():
    board = _ruled(U1="A B C D E")
    board.place(board["U1"], against=Edge.TOP, overhang=True)
    assert (
        "U1 overhangs the top edge and nothing says which way round it is: give outward= "
        "the side of it that does, or facing= an edge"
    ) in [p.text for p in board.solve().problems]
    board.place(board["U1"], facing=Edge.TOP)
    assert board.solve().ok


def test_a_part_with_no_pads_overhangs_by_a_distance_and_stays_on_the_board():
    def told(how: Length | bool) -> list[str]:
        board = _ruled(F1="")
        board.place(board["F1"], against=Edge.LEFT, facing=Edge.LEFT, overhang=how)
        return [p.text for p in board.solve().problems]

    assert told(2 * mm) == []  # a circle 3 mm across
    assert told(3 * mm) == ["F1 is wholly off the board"]
    assert told(True) == [
        "F1 has no pads to say how far past the left edge it can be: give overhang= a distance"
    ]


def test_an_overhanging_part_is_found_a_place_after_another_and_inside_an_area():
    board = _ruled(R1="A B", U1="C D E F G")
    board.place(board["R1"], against=Edge.TOP, along=4 * mm)
    board.place(board["U1"], against=Edge.TOP, facing=Edge.TOP, overhang=2 * mm, after=board["R1"])
    board.inside(board.area(Edge.TOP, share=1 / 2), [board["U1"]])
    solution = board.solve()
    assert _told(solution) == []
    x, y = _pads(board, solution, "U1")["1"]
    assert y == pytest.approx(52) and x >= 106.8


def test_an_overhanging_part_may_be_over_what_is_cut_out_of_its_edge_and_its_pads_not():
    def told(cut: tuple[float, float, float, float], far: float) -> list[str]:
        made = _board(U1="A B C D E")
        board = Board(circuit=made.circuit, library=made.library)
        board.outline([{"type": "gr_rect", "start": (100, 50), "end": (130, 80)},
                       {"type": "gr_rect", "start": cut[:2], "end": cut[2:]}])  # fmt: skip
        board.rules(track=0.25 * mm, clearance=0.2 * mm)
        board.place(board["U1"], against=Edge.TOP, facing=Edge.TOP, overhang=far * mm)
        return [p.text for p in board.solve().problems]

    # A notch 1 mm deep in the top edge takes that much off how far its pads can go,
    # and nothing off where its body can be. The edge is the box's, as for against=.
    assert told((108, 50, 122, 51), 2) == []
    (problem,) = told((108, 50, 122, 51), 2.5)
    assert problem == ("U1.1 is on or past the board's edge, and the rules keep copper 0.5 mm "
                       "from it: overhang= can be 2 mm at the most")  # fmt: skip
    # A slot inside the board is past no edge.
    (problem,) = told((114, 50.5, 116, 51), 2)
    assert problem.startswith("U1 does not fit on the board: it reaches")


def test_parts_on_one_face_may_touch_and_not_overlap():
    def tried(inset: Length, side: str | None = None) -> Solution:
        board = _board(R1="A B", R2="C D")
        board.place(board["R1"], against=Edge.LEFT)
        board.place(board["R2"], against=Edge.LEFT, inset=inset, side=side)
        return board.solve()

    said = _line_no() - 4

    # R1's courtyard is from the edge to 1.8 mm in; R2's is 0.9 mm out from its pads.
    assert tried(2.7 * mm).ok
    solution = tried(2.699999 * mm)
    assert _told(solution) == [f"R1 and R2 overlap ({HERE}:{said}, {HERE}:{said + 1})"]
    assert solution.problems[0].parts == ("R1", "R2") and set(solution.poses) == {"R1", "R2"}
    # On the other face it is clear of it.
    assert tried(1 * mm, side="back").ok
    assert not tried(1 * mm, side="front").ok


def test_a_part_with_holes_overlaps_a_part_on_either_face():
    for side in ("front", "back"):
        board = _board(P1="A B C D", R1="E F")
        board.place(board["P1"], against=Edge.LEFT)
        board.place(board["R1"], against=Edge.LEFT, side=side)
        assert [p.text for p in board.solve().problems] == ["P1 and R1 overlap"]


def test_parts_nothing_places_are_left_free_and_named():
    board = _board(P1="A B C D", R2="E F", R10="G H")
    board.place(board["P1"], against=Edge.LEFT)
    solution = board.solve()
    assert solution.free == ("R2", "R10") and solution.problems == ()
    assert set(solution.poses) == {"P1"} and not solution.ok
    assert _board().solve() == Solution({}, (), (), ())


def test_a_part_placed_by_one_that_nothing_places_is_reported():
    board = _board(U1="A B C D GND", R1="VCC A", P1="E F G H", P2="J K L M")
    u1, r1, p1, p2 = board.parts("U1", "R1", "P1", "P2")
    board.place(r1, near=u1.pin(1), within=3 * mm)
    board.place(p1, between=(u1, p2))
    board.place(p2, against=Edge.RIGHT)
    solution = board.solve()
    assert _told(solution) == [
        f"P1 is placed by U1, which nothing places ({HERE}:{_line_no() - 4})",
        f"R1 is placed by U1, which nothing places ({HERE}:{_line_no() - 6})",
    ]
    assert solution.free == ("U1",) and set(solution.poses) == {"P2"}


def test_parts_placed_by_each_other_are_reported():
    board = _board(R1="A B", R2="A C", R3="B C")
    r1, r2, r3 = board.parts("R1", "R2", "R3")
    board.place(r1, near=r2, within=3 * mm)
    board.place(r2, near=r3, within=3 * mm)
    board.place(r3, near=r1, within=3 * mm)
    solution = board.solve()
    assert [p.text for p in solution.problems] == [
        "R1 is placed by R2, which is placed by it in turn",
        "R2 is placed by R3, which is placed by it in turn",
        "R3 is placed by R1, which is placed by it in turn",
    ]
    assert solution.poses == {} and solution.free == ()


def test_a_part_placed_by_one_that_could_not_be_placed_is_reported():
    board = _board(U1="A B C D GND", R1="VCC A", P1="E F G H", P2="J K L M")
    u1, r1, p1, p2 = board.parts("U1", "R1", "P1", "P2")
    board.place(u1, facing=Edge.TOP)
    board.place(r1, near=u1.pin(1), within=3 * mm)
    board.place(p1, between=(u1, p2))
    board.place(p2, against=Edge.RIGHT)
    solution = board.solve()
    assert _told(solution) == [
        f"P1 is placed by U1, which is not placed ({HERE}:{_line_no() - 4})",
        f"R1 is placed by U1, which is not placed ({HERE}:{_line_no() - 6})",
        f"U1 is not placed across the board: nothing says where ({HERE}:{_line_no() - 8})",
    ]
    assert set(solution.poses) == {"P2"} and solution.free == ()


@pytest.mark.parametrize("beside", ["against", "between"])
def test_near_is_solved_alone(beside):
    board = _board(U1="A B C D GND", R1="VCC A", P1="E F G H", P2="J K L M")
    u1, r1, p1, p2 = board.parts("U1", "R1", "P1", "P2")
    board.place(p1, against=Edge.LEFT)
    board.place(p2, against=Edge.RIGHT)
    board.place(u1, against=Edge.TOP, facing=Edge.TOP)
    board.place(r1, near=u1.pin(1), within=3 * mm)
    line = _line_no() - 1
    if beside == "against":
        board.place(r1, against=Edge.BOTTOM)
    else:
        board.place(r1, between=(p1, p2))
    solution = board.solve()
    assert _told(solution) == [
        "R1: near= is solved alone: one near=, and no against= or between= beside it "
        f"({HERE}:{line}, {HERE}:{line + (3 if beside == 'against' else 5)})"
    ]
    assert "R1" not in solution.poses

    board = _module_at_the_top(R1="VCC A")
    board.place(board["R1"], near=board["U1"].pin(1), within=3 * mm)
    board.place(board["R1"], near=board["U1"].pin(2), within=3 * mm)
    assert [p.text for p in board.solve().problems] == [
        "R1: near= is solved alone: one near=, and no against= or between= beside it"
    ]


def test_statements_that_conflict_are_the_problems_and_nothing_is_placed():
    board = _board(P1="A B C D", R1="E F")
    board.place(board["P1"], against=Edge.LEFT, inset=1 * mm)
    board.place(board["P1"], against=Edge.LEFT, inset=2 * mm)
    line = _line_no() - 1
    board.place(board["R1"], against=Edge.TOP)
    solution = board.solve()
    assert solution == Solution({}, (), (Problem(("P1",), str(board.conflicts()[0])),), ())
    assert _told(solution) == [
        f"P1: inset from the left edge is 1 mm ({HERE}:{line - 1}) and 2 mm ({HERE}:{line})"
    ]
    # A conflict is found before the board is looked at.
    off_board = Board(circuit=board.circuit)
    off_board.add(*board.statements())
    assert off_board.solve() == solution


def _a_breakout() -> tuple[Board, list]:
    """A module between two headers with a strap on each side of it, the 3 mm of the
    module above its pads kept clear on both faces and a mark between them on its own,
    as statements not yet added to the board."""
    board = _board(P1="A B VCC GND", P2="C D VCC GND", U1="A B D C GND", R1="VCC A", R2="VCC C")
    board.rails("VCC", "GND")
    p1, p2, u1, r1, r2 = board.parts("P1", "P2", "U1", "R1", "R2")
    antenna, mark = board.annotate(u1, antenna=((-1 * mm, -4 * mm), (9 * mm, -1 * mm)),
                                   mark=((3 * mm, 0 * mm), (5 * mm, 1 * mm)))  # fmt: skip
    said = [
        place(p1, against=Edge.LEFT, inset=2 * mm),
        place(p2, against=Edge.RIGHT, inset=2 * mm),
        align(p1, p2, grid=2 * mm),
        place(u1, between=(p1, p2), facing=Edge.TOP),
        place(r1, near=u1.pin_on(r1.signal_net), within=3 * mm, side="back"),
        place(r2, near=u1.pin_on(r2.signal_net), within=3 * mm),
        place(r2, side=Side.BACK),
        keepout(antenna, copper=True, both_sides=True),
        keepout(mark, copper=True),
    ]
    return board, said


def test_a_whole_board_is_placed():
    board, said = _a_breakout()
    board.add(*said)
    solution = board.solve()
    assert solution.ok, _told(solution)
    assert list(solution.poses) == ["P1", "P2", "R1", "R2", "U1"]
    at = {ref: _pads(board, solution, ref) for ref in solution.poses}
    # The module in the middle, each header with its pins beside the module's pads on
    # their nets, and each strap's pad on the pad it biases, from the back, its other
    # pad towards the other strap's: they are on one rail, 4 mm apart.
    assert at["U1"] == {"1": (111.0, 65.0), "2": (111.0, 67.0), "3": (119.0, 67.0),
                        "4": (119.0, 65.0), "5": (115.0, 68.0)}  # fmt: skip
    assert at["P1"]["1"] == (102.0, 61.19) and at["P1"]["4"] == (102.0, 68.81)
    assert at["P2"]["1"] == (128.0, 61.19) and at["P2"]["4"] == (128.0, 68.81)
    assert at["R1"] == {"1": (113.0, 65.0), "2": (111.0, 65.0)}
    assert at["R2"] == {"1": (117.0, 65.0), "2": (119.0, 65.0)}
    assert solution.poses["R1"].back and solution.poses["R2"].back
    assert solution.chosen == (
        "P1: centred along the left edge",
        "P1: turned 270 degrees, of 90, 270, for the shortest connections",
        "P2: centred along the right edge",
        "P2: turned 270 degrees, of 90, 270, for the shortest connections",
        "R1: 0 mm from U1.1, turned 180 degrees",
        "R2: 0 mm from U1.4, turned 0 degrees",
    )
    # What is kept clear, in the order it was written in: above the module's pads, the
    # straps' courtyards 0.1 mm below it, and the mark.
    assert _areas(solution) == [
        ('U1.area("antenna")', (110.0, 61.0, 120.0, 64.0), True, True),
        ('U1.area("mark")', (114.0, 65.0, 116.0, 66.0), True, False),
    ]


def test_the_order_statements_are_added_in_never_matters():
    _, said = _a_breakout()
    found = set()
    shuffled = random.Random(0)
    orders = [said, said[::-1], *(shuffled.sample(said, len(said)) for _ in range(40))]
    for order in orders:
        board, _ = _a_breakout()
        board.add(*order)
        solution = board.solve()
        found.add((tuple(solution.poses.items()), solution.free, solution.problems,
                   solution.chosen, solution.keepouts))  # fmt: skip
    assert len(found) == 1
    # And what does not hold is told the same way, in the same order.
    told = set()
    wrong = [*said, place(said[0].part, against=Edge.TOP, inset=0.5 * mm),
             align(said[0].part, said[1].part, grid=2.54 * mm)]  # fmt: skip
    for order in (wrong, wrong[::-1], wrong[4:] + wrong[:4]):
        board, _ = _a_breakout()
        board.add(*order)
        told.add(tuple(_told(board.solve())))
    assert len(told) == 1 and len(next(iter(told))) > 1


def test_solving_moves_nothing_and_adds_nothing():
    board, said = _a_breakout()
    board.add(*said)
    before, statements = dumps(board.sexpr()), board.statements()
    assert board.solve() == board.solve()
    assert dumps(board.sexpr()) == before and board.statements() == statements


def test_a_board_with_no_outline_or_a_part_with_no_footprint_is_refused():
    board = _board(P1="A B C D")
    board.place(board["P1"], against=Edge.LEFT)
    board.extent = None
    with pytest.raises(ValueError, match="a board is placed on once its outline is drawn"):
        board.solve()
    board = _board(P1="A B C D")
    del board.library["Conn:H"]
    with pytest.raises(ValueError, match="P1: no footprint 'Conn:H' to place"):
        board.solve()


def test_a_problem_gives_a_line_once_however_many_statements_it_made():
    board = _board(R1="A B", R2="A B")
    for ref in ("R1", "R2"):
        board.place(board[ref], against=Edge.LEFT)
    assert _told(board.solve()) == [f"R1 and R2 overlap ({HERE}:{_line_no() - 1})"]


def test_a_pad_turned_in_its_footprint_takes_the_room_it_covers():
    board = _board(D1="A")
    board.place(board["D1"], against=Edge.LEFT)
    solution = board.solve()
    assert solution.ok
    # 2 by 1 mm at 45 degrees is (2 + 1) / sqrt(2) = 2.1213 mm across and along, so its
    # middle is half that in from the edge its corner touches.
    assert _pads(board, solution, "D1")["1"] == pytest.approx((101.06066, 65.0), abs=1e-6)


def test_an_unplated_hole_takes_both_faces_too():
    for side in ("front", "back"):
        board = _board(H1="", R1="A B")
        board.place(board["H1"], against=Edge.LEFT)
        board.place(board["R1"], against=Edge.LEFT, side=side)
        assert [p.text for p in board.solve().problems] == ["H1 and R1 overlap"]


def test_a_footprint_with_nothing_drawn_is_a_point():
    board = _board(N1="")
    board.place(board["N1"], against=Edge.TOP)
    solution = board.solve()
    assert solution.ok
    assert solution.poses == {"N1": Pose(Length(115_000_000), Length(50_000_000))}


def test_on_the_back_a_part_is_mirrored_and_its_up_side_still_faces_where_it_was_said():
    board = _board(U1="A B C D E")
    board.place(board["U1"], against=Edge.TOP, inset=5 * mm, facing=Edge.TOP, side="back")
    solution = board.solve()
    assert solution.ok and solution.poses["U1"].back
    # Pads 1 and 4 are still the ones nearest the top edge, with the body above them;
    # seen from the front pad 1 is now on the right.
    assert _pads(board, solution, "U1") == {"1": (119.0, 55.0), "2": (119.0, 57.0),
                                            "3": (111.0, 57.0), "4": (111.0, 55.0),
                                            "5": (115.0, 58.0)}  # fmt: skip


def test_a_placement_that_goes_round_is_kept_where_it_has_the_fewest_problems(monkeypatch):
    def solved() -> Solution:
        board = _board(K1="X A", R1="A B", T1="C")
        board.place(board["K1"], against=Edge.TOP)
        board.place(board["R1"], near=board["K1"].pin(1), within=2 * mm)
        board.place(board["T1"], against=Edge.BOTTOM)  # which stays where it is
        return board.solve()

    said = _line_no() - 4
    # With pad 1 towards the middle of the board the resistor fits 1.8 mm below it. The
    # sensor's pad 2 is on the resistor's net, so the sensor is then turned to bring it
    # nearer; that puts pad 1 a millimetre from the top edge, deep in the sensor's own
    # outline, where the resistor has no place; and with no resistor the sensor has no
    # reason to be turned. It goes round those two for ever. Both hold what was said,
    # and the one that places the resistor is kept, and said to have been.
    solution = solved()
    assert solution.ok
    assert _pads(board := _board(K1="X A", R1="A B", T1="C"), solution, "K1")["1"] == (115.0, 55.0)
    assert solution.poses["R1"] == Pose(Length(115_000_000), Length(57_800_000), 270)
    assert solution.chosen[-1] == (
        "K1 and R1: each is placed by where the others are, and they go round 2 placements; "
        "kept as in the one with the fewest problems, the first of them"
    )
    del board
    # Twice over it is the same: nothing of it hangs on which pass it was stopped at.
    assert solved() == solution
    # A placement still moving when the passes run out, and not yet come round, is a
    # problem of the parts that moved, with what is said of them.
    monkeypatch.setattr("pkidl.placement._PASSES", 2)  # two dozen, as shipped
    (unsettled, lost) = solved().problems
    assert str(unsettled) == (
        "the placement does not settle: K1 and R1 still moved on pass 2, each placed by "
        f"where the others are ({HERE}:{said - 1}, {HERE}:{said})"
    )
    assert unsettled.parts == ("K1", "R1") and lost.parts == ("R1",)


def test_the_placement_kept_of_a_round_is_the_one_with_least_wrong_once_all_are_placed():
    # Found by trying boards: it goes round four placements. Two of them have the
    # module a millimetre off the top edge, which shows only once every part is placed;
    # counted while placing, the first of the four looked as good as the third.
    board = _board(Q2="E E", R1="E Z", R3="X A", R4="D E", U1="G E A A D")
    u1, r1, r3 = board.parts("U1", "R1", "R3")
    board.place(u1, against=Edge.TOP, inset=3 * mm)
    board.place(r1, near=u1.pin(3), within=3 * mm, side="back")
    board.place(board["Q2"], near=r1.pin(1), within=2 * mm)
    board.place(r3, near=u1.pin(3), within=2 * mm)
    board.place(board["R4"], near=r3.pin(2), within=3 * mm)
    solution = board.solve()
    assert "they go round 4 placements" in solution.chosen[-1]
    assert [p.parts for p in solution.problems] == [("Q2",)]
    assert not any("does not fit" in p.text for p in solution.problems)
    assert solution.poses["U1"] == Pose(Length(119_000_000), Length(56_000_000), 180)


def test_two_parts_that_take_each_others_place_every_pass_are_kept_as_first_placed():
    # Two resistors on one net, each nearest the other where the other was, with a hole
    # between the two places by the module's pin: they swap sides of it on every pass.
    board = _board(U1="A B C D E", R1="A Y", R2="A Z")
    board.place(board["U1"], centre=True, facing=Edge.TOP)
    board.hole("Mech:Hole", (109, 65))
    board.place(board["R1"], near=board["U1"].pin(1), within=4 * mm)
    board.place(board["R2"], near=board["U1"].pin(1), within=6 * mm)
    solution = board.solve()
    assert solution.ok and set(solution.poses) == {"U1", "R1", "R2"}
    assert solution.chosen[-1].startswith("R1 and R2: each is placed by where the others are")
    # The module does not move and is not named.
    at = {ref: _pads(board, solution, ref)["1"] for ref in ("R1", "R2")}
    assert at == {"R1": (109.1, 63.2), "R2": (109.1, 66.8)}  # as on the first pass


def test_the_placement_kept_of_a_round_is_put_back_whole_whichever_pass_it_was():
    # Found by trying boards: after one pass that is not gone back to, this one goes
    # round two placements, the first with two parts that have no place and the second
    # with one. The second is kept, though the pass it stopped on was the first again.
    board = _board(U1="A B C D E", R1="Z A", K1="B D", R2="X Y", R3="E D", R4="E Z")
    u1, r1 = board["U1"], board["R1"]
    board.place(u1, against=Edge.TOP)
    board.hole("Mech:Hole", (117, 65))
    board.place(r1, near=u1.pin(3), within=3 * mm)
    board.place(board["K1"], near=u1.pin(3), within=2 * mm)
    board.place(board["R2"], near=r1, within=1.5 * mm)
    board.place(board["R3"], near=u1.pin(1), within=3 * mm)
    board.place(board["R4"], near=r1, within=3 * mm)
    solution = board.solve()
    assert [p.parts for p in solution.problems] == [("R2",)]
    assert {ref: (pose.x.mm, pose.y.mm, pose.rot) for ref, pose in solution.poses.items()} == {
        "K1": (121.0, 56.0, 270), "R1": (119.0, 59.8, 90), "R3": (108.2, 54.0, 0),
        "R4": (119.0, 63.4, 90), "U1": (111.0, 54.0, 0),
    }  # fmt: skip
    # What is said of it is of that placement too: where each part of it is.
    assert "R4: 1.6 mm from R1, turned 90 degrees" in solution.chosen
    assert solution.chosen[-1].startswith("K1, R1, R3, R4 and U1: each is placed by where")
    assert "they go round 2 placements" in solution.chosen[-1]


def test_a_square_part_against_an_edge_is_turned_any_way_round():
    board = _board(Q1="A B", T1="A")
    board.place(board["Q1"], against=Edge.LEFT)
    board.place(board["T1"], against=Edge.RIGHT)
    solution = board.solve()
    assert solution.ok
    # Pad 1 is turned towards the point on its net at the far edge.
    assert _pads(board, solution, "Q1") == {"1": (102.5, 65.0), "2": (100.5, 65.0)}
    assert ("Q1: turned 180 degrees, of 0, 90, 180, 270, for the shortest connections"
            in solution.chosen)  # fmt: skip


def test_one_place_given_twice_to_the_nanometre_is_one_place():
    board = _board(FID1="", FID2="", R1="A B")
    board.place(board["FID1"], against=Edge.LEFT, inset=1 * mm)
    board.place(board["FID2"], against=Edge.RIGHT, inset=Length(1))
    # The marks' middles are an odd number of nanometres apart, so midway between them
    # is on a half nanometre: 15.5 mm from the left edge, as near as can be said. Two
    # edges make a corner, which holds the resistor to between= both ways: the marks
    # are half way down the board, and its pads 1 mm either side of that.
    board.place(board["R1"], between=(board["FID1"], board["FID2"]), against=Edge.LEFT,
                inset=15.5 * mm, facing=Edge.LEFT)  # fmt: skip
    board.place(board["R1"], against=Edge.TOP, inset=14 * mm)
    solution = board.solve()
    assert solution.ok, _told(solution)
    assert _pads(board, solution, "R1")["1"] == pytest.approx((115.5, 66.0), abs=1e-6)
    assert _pads(board, solution, "R1")["2"] == pytest.approx((115.5, 64.0), abs=1e-6)


@pytest.mark.parametrize(
    ("edge", "pin", "turned"),
    [(Edge.LEFT, (100.5, 65.0), 0), (Edge.TOP, (115.0, 50.5), 90),
     (Edge.RIGHT, (129.5, 65.0), 0), (Edge.BOTTOM, (115.0, 79.5), 90)],
)  # fmt: skip
def test_a_part_placed_near_stays_on_the_board(edge, pin, turned):
    board = _board(T1="A", R1="B C")
    board.place(board["T1"], against=edge)
    board.place(board["R1"], near=board["T1"].pin(1), within=2 * mm, side="back")
    solution = board.solve()
    assert solution.ok, _told(solution)
    assert _pads(board, solution, "T1")["1"] == pin
    # Under the point, on the other face, the resistor's pad would be on the point's.
    # Its courtyard is 0.8 mm past its pad and the edge is 0.5 mm from the point.
    at = _pads(board, solution, "R1").values()
    assert min(math.dist(pad, pin) for pad in at) == pytest.approx(0.3, abs=1e-6)
    assert f"R1: 0.3 mm from T1.1, turned {turned} degrees" in solution.chosen


def test_a_part_with_holes_placed_near_one_on_the_back_keeps_clear_of_it():
    board = _board(P1="A B C D", R1="E F")
    board.place(board["R1"], against=Edge.BOTTOM, side="back")
    board.place(board["P1"], near=board["R1"].pin(1), within=3 * mm)
    solution = board.solve()
    assert solution.ok, _told(solution)
    # The resistor's courtyard is 0.9 mm above its pads and the header's 1.75 mm below
    # its pins: 2.65 mm, and 2.7 mm in steps of 0.1 mm.
    assert "P1: 2.7 mm from R1.1, turned 0 degrees" in solution.chosen


def test_within_is_as_the_crow_flies():
    def tried(within: Length) -> Solution:
        board = _board(T1="A", R1="B C")
        board.place(board["T1"], against=Edge.LEFT)
        board.place(board["T1"], against=Edge.TOP)
        board.place(board["R1"], near=board["T1"].pin(1), within=within, side="back")
        return board.solve()

    # In the corner the resistor's pad is 0.3 mm from the point one way and 0.4 mm the
    # other: 0.5 mm from it.
    solution = tried(0.5 * mm)
    assert solution.ok and "R1: 0.5 mm from T1.1, turned 0 degrees" in solution.chosen
    assert [p.text for p in tried(0.4 * mm).problems] == [
        "R1 has no place within 0.4 mm of T1.1 that is on the back of the board and clear of "
        "the other parts: the nearest is 0.5 mm from it, with the board's edge in the way"
    ]


def test_align_holds_a_nanometre_either_side_of_a_whole_step():
    for inset in (2_299_999, 2_300_000, 2_300_001):
        board = _board(P1="A B C D", P2="E F G H")
        board.place(board["P1"], against=Edge.LEFT, inset=2.3 * mm)
        board.place(board["P2"], against=Edge.RIGHT, inset=Length(inset))
        board.align(board["P1"], board["P2"], grid=2.54 * mm)
        solution = board.solve()
        # 30 - 2.3 - 2.3 = 25.4 mm: ten steps.
        assert solution.ok, _told(solution)


def test_align_is_by_first_pins():
    board = _board(U1="A B C D E", R1="F G")
    board.place(board["U1"], against=Edge.TOP, facing=Edge.TOP)
    board.place(board["R1"], against=Edge.BOTTOM, inset=2 * mm)
    board.align(board["U1"], board["R1"], grid=3 * mm)
    solution = board.solve()
    at = {ref: _pads(board, solution, ref) for ref in ("U1", "R1")}
    # Pin 1 to pin 1 is 3 mm across and 24 mm along; the last pins are 1 mm across.
    assert at["U1"]["1"] == (111.0, 54.0) and at["R1"]["1"] == (114.0, 78.0)
    assert at["U1"]["5"] == (115.0, 57.0) and at["R1"]["2"] == (116.0, 78.0)
    assert solution.ok, _told(solution)


def _areas(solution: Solution) -> list[tuple[str, tuple[float, ...], bool, bool]]:
    """Each area kept clear: which, its box on the board in millimetres, and whether it
    is kept clear on the front and on the back."""
    return [(str(k.statement.area), tuple(v.mm for v in k.box), k.front, k.back)
            for k in solution.keepouts]  # fmt: skip


@pytest.mark.parametrize("edge", list(Edge))
@pytest.mark.parametrize("side", ["front", "back"])
@pytest.mark.parametrize("both", [False, True])
def test_an_area_kept_clear_goes_where_its_part_goes(edge, side, both):
    board = _board(U1="A B D C GND")
    u1 = board["U1"]
    # From the middle of pad 1 to the middle of pad 5.
    (area,) = board.annotate(u1, corner=((0 * mm, 0 * mm), (4 * mm, 3 * mm)))
    board.place(u1, against=edge, facing=edge, side=side)
    said = board.keepout(area, copper=True, both_sides=both)
    solution = board.solve()
    assert solution.ok, _told(solution)
    at = _pads(board, solution, "U1")
    xs, ys = sorted([at["1"][0], at["5"][0]]), sorted([at["1"][1], at["5"][1]])
    assert _areas(solution) == [('U1.area("corner")', (xs[0], ys[0], xs[1], ys[1]),
                                 both or side == "front", both or side == "back")]  # fmt: skip
    assert solution.keepouts[0].statement == said


@pytest.mark.parametrize(("side", "both", "pads", "chose"), [
    # On the module's face the nearest place is left of the area: 2 mm further than the
    # 1.8 mm it is with nothing kept clear.
    ("front", False, {"1": (105.2, 54.0), "2": (107.2, 54.0)}, "3.8 mm from U1.1, turned 0"),
    # On the other face nothing is kept clear, and it is on the pin as it would be.
    ("back", False, {"1": (109.0, 54.0), "2": (111.0, 54.0)}, "0 mm from U1.1, turned 0"),
    # Kept clear there too, it is still on the pin, turned out of the area: the least
    # turn that does it is a quarter, its other pad down the board.
    ("back", True, {"1": (111.0, 56.0), "2": (111.0, 54.0)}, "0 mm from U1.1, turned 90"),
])  # fmt: skip
def test_a_part_looking_for_a_place_keeps_out_of_an_area_kept_clear_on_its_face(
    side, both, pads, chose
):
    board = _module_at_the_top(R1="VCC A")
    # A strip 2 mm wide down the left of the module's outline: (108, 50) to (110, 58).
    (area,) = board.annotate(board["U1"], beside=((-3 * mm, -4 * mm), (-1 * mm, 4 * mm)))
    board.keepout(area, copper=True, both_sides=both)
    board.place(board["R1"], near=board["U1"].pin(1), within=5 * mm, side=side)
    solution = board.solve()
    assert solution.ok, _told(solution)
    assert _areas(solution) == [('U1.area("beside")', (108.0, 50.0, 110.0, 58.0), True, both)]
    assert _pads(board, solution, "R1") == pads
    assert f"R1: {chose} degrees" in solution.chosen


def _under_the_module(within: Length, side: str) -> tuple[Board, Solution, int]:
    """A strap looking for a place at the module's pin 1, where the top of the module is
    kept clear on both faces down to the lower edge of that pad: (110, 50) to (120, 54.5)."""
    board = _module_at_the_top(R1="VCC A")
    (area,) = board.annotate(board["U1"], antenna=((-1 * mm, -4 * mm), (9 * mm, 0.5 * mm)))
    board.keepout(area, copper=True, both_sides=True)
    board.place(board["R1"], near=board["U1"].pin(1), within=within, side=side)
    return board, board.solve(), _line_no() - 1


def test_a_part_looking_for_a_place_goes_no_nearer_than_what_is_kept_clear():
    board, solution, _ = _under_the_module(1.3 * mm, "back")
    assert solution.ok, _told(solution)
    assert _areas(solution) == [('U1.area("antenna")', (110.0, 50.0, 120.0, 54.5), True, True)]
    # Below the area and touching it: its courtyard ends 0.8 mm past its pad, so the pad
    # is 1.3 mm below the pin it would otherwise be on.
    assert _pads(board, solution, "R1") == {"1": (111.0, 57.3), "2": (111.0, 55.3)}
    assert "R1: 1.3 mm from U1.1, turned 90 degrees" in solution.chosen


def test_a_part_with_no_place_out_of_what_is_kept_clear_is_reported_with_the_keepout():
    board, solution, line = _under_the_module(1.2 * mm, "back")
    assert _told(solution) == [
        "R1 has no place within 1.2 mm of U1.1 that is on the back of the board and clear "
        "of the other parts and of what is kept clear: the nearest is 1.3 mm from it "
        f"({HERE}:{line}, {HERE}:{line - 1})"
    ]
    assert solution.problems[0].parts == ("R1",) and "R1" not in solution.poses
    near, kept = board.statements(about="R1")[0], solution.keepouts[0].statement
    assert solution.problems[0].statements == (near, kept)
    # On the front it is the module that leaves it no place, and the keepout is not named.
    board, solution, line = _under_the_module(1.7 * mm, "front")
    assert _told(solution) == [
        "R1 has no place within 1.7 mm of U1.1 that is on the front of the board and clear "
        "of the other parts: the nearest is 1.8 mm from it, with U1 and the board's edge in "
        f"the way ({HERE}:{line})"
    ]
    assert solution.problems[0].statements == board.statements(about="R1")


def test_only_what_is_kept_clear_on_the_parts_face_is_named_for_its_having_no_place():
    board = _module_at_the_top(R1="VCC A")
    u1 = board["U1"]
    antenna, mark = board.annotate(u1, antenna=((-1 * mm, -4 * mm), (9 * mm, 0.5 * mm)),
                                   mark=((3 * mm, 0 * mm), (5 * mm, 1 * mm)))  # fmt: skip
    on_the_front = board.keepout(mark, copper=True)
    on_both = board.keepout(antenna, copper=True, both_sides=True)
    near = board.place(board["R1"], near=u1.pin(1), within=1.2 * mm, side="back")
    solution = board.solve()
    assert [k.statement for k in solution.keepouts] == [on_the_front, on_both]
    assert solution.problems[0].statements == (near, on_both)


def _over_a_strap(within: Length) -> tuple[Board, Solution, int]:
    """A header, which takes both faces, looking for a place at pin 1 of a strap on the
    back, where a strip 2 mm deep above the strap's outline is kept clear on the back
    alone: (107, 76.2) to (123, 78.2)."""
    board = _board(P1="A B C D", R1="E F")
    r1 = board["R1"]
    board.place(r1, against=Edge.BOTTOM, side="back")
    (area,) = board.annotate(r1, above=((-8 * mm, 0.9 * mm), (8 * mm, 2.9 * mm)))
    board.keepout(area, copper=True)
    board.place(board["P1"], near=r1.pin(1), within=within)
    return board, board.solve(), _line_no() - 1


def test_a_part_with_holes_keeps_out_of_what_is_kept_clear_on_either_face():
    board, solution, _ = _over_a_strap(5 * mm)
    assert solution.ok, _told(solution)
    assert _areas(solution) == [('R1.area("above")', (107.0, 76.2, 123.0, 78.2), False, True)]
    # Above the strip and touching it, 2 mm further than the 2.7 mm it is from the strap
    # with nothing kept clear.
    assert _pads(board, solution, "P1")["4"] == (114.0, 74.4)
    assert "P1: 4.7 mm from R1.1, turned 0 degrees" in solution.chosen


def test_a_part_with_holes_with_no_place_names_what_is_kept_clear_on_the_other_face():
    board, solution, line = _over_a_strap(4.6 * mm)
    assert _told(solution) == [
        "P1 has no place within 4.6 mm of R1.1 that is on the front of the board and clear "
        "of the other parts and of what is kept clear: the nearest is 4.7 mm from it, with "
        f"the board's edge and R1 in the way ({HERE}:{line}, {HERE}:{line - 1})"
    ]
    assert solution.problems[0].statements == (board.statements(about="P1")[0],
                                               solution.keepouts[0].statement)  # fmt: skip


@pytest.mark.parametrize(("ref", "side", "both", "kept_out"), [
    ("R1", "front", False, True),
    ("R1", "back", False, False),
    ("R1", "back", True, True),
    # A part with holes is on both faces.
    ("P1", "back", False, True),
])  # fmt: skip
def test_a_part_given_a_place_in_an_area_kept_clear_is_reported_and_stays(
    ref, side, both, kept_out
):
    board = _board(U1="A B D C GND", **{ref: "E F G H" if ref == "P1" else "E F"})
    u1, part = board.parts("U1", ref)
    board.place(u1, against=Edge.BOTTOM, facing=Edge.TOP)
    # The 8 mm of board above the module's outline: (110, 64) to (120, 72).
    (area,) = board.annotate(u1, antenna=((-1 * mm, -12 * mm), (9 * mm, -4 * mm)))
    said = board.keepout(area, copper=True, both_sides=both)
    line = _line_no() - 1
    board.place(part, against=Edge.TOP, inset=15 * mm, side=side)
    solution = board.solve()
    assert _areas(solution) == [('U1.area("antenna")', (110.0, 64.0, 120.0, 72.0), True, both)]
    assert {y for _, y in _pads(board, solution, ref).values()} == {65.0}
    assert solution.ok is not kept_out
    told = (f"{ref} is in U1's antenna area, which is kept clear of copper "
            f"({HERE}:{line}, {HERE}:{line + 2})")  # fmt: skip
    assert _told(solution) == ([told] if kept_out else [])
    if kept_out:
        assert solution.problems[0].parts == (ref, "U1")
        assert solution.problems[0].statements == (said, *board.statements(about=ref))


def test_an_area_of_a_part_that_is_not_placed_is_nowhere():
    board = _board(U1="A B D C GND")
    u1 = board["U1"]
    (area,) = board.annotate(u1, antenna=((-1 * mm, -4 * mm), (9 * mm, -1 * mm)))
    board.keepout(area, copper=True)
    # Keeping an area of it clear does not say where the part goes.
    solution = board.solve()
    assert solution.free == ("U1",) and not solution.poses and not solution.problems
    assert solution.keepouts == ()
    board.place(u1, against=Edge.LEFT)
    board.place(u1, against=Edge.RIGHT)
    solution = board.solve()
    assert len(solution.problems) == 1 and not solution.poses and solution.keepouts == ()


def test_an_area_is_where_the_board_being_solved_has_it():
    other = _board(U1="A B D C GND")
    (theirs,) = other.annotate(other["U1"], antenna=((-1 * mm, -4 * mm), (9 * mm, -1 * mm)))
    board = _module_at_the_top()
    # Here the area is the box between the pads: (111, 54) to (119, 56).
    board.annotate(board["U1"], antenna=((0 * mm, 0 * mm), (8 * mm, 2 * mm)))
    board.add(keepout(theirs, copper=True))
    assert _areas(board.solve()) == [('U1.area("antenna")', (111.0, 54.0, 119.0, 56.0),
                                      True, False)]  # fmt: skip


def _a_point_with_a_strap(**parts: str) -> Board:
    """The module at the top, and a test point 5 mm in from the left edge beside its
    pad 1, at (105, 54), with a strap looking for a place at it."""
    board = _module_at_the_top(T1="X", R1="X VCC", **parts)
    t1, r1 = board.parts("T1", "R1")
    board.place(t1, against=Edge.LEFT, inset=5 * mm)
    board.place(t1, against=Edge.TOP, inset=4 * mm)
    board.place(r1, near=t1, within=3 * mm)
    return board


def test_a_part_that_looks_for_a_place_looks_once_those_given_one_are_placed():
    board = _a_point_with_a_strap()
    # With nothing kept clear the strap is right of the point, its courtyard touching
    # it, and reaches to x = 109.1.
    assert _pads(board, board.solve(), "R1") == {"1": (106.3, 54.0), "2": (108.3, 54.0)}
    # The strip left of the module starts at x = 108. R1 comes before U1 by its
    # reference and still looks after U1 is placed: it goes left of the point.
    (area,) = board.annotate(board["U1"], beside=((-3 * mm, -4 * mm), (-1 * mm, 4 * mm)))
    board.keepout(area, copper=True)
    solution = board.solve()
    assert solution.ok, _told(solution)
    assert _pads(board, solution, "R1") == {"1": (103.7, 54.0), "2": (101.7, 54.0)}
    assert "R1: 1.3 mm from T1, turned 180 degrees" in solution.chosen


def test_an_area_of_a_part_that_looks_for_its_place_is_not_kept_out_of_but_reported():
    def tried(keep: bool) -> tuple[Solution, int]:
        board = _board(T1="X", R1="X VCC", U1="A B D C GND")
        t1, r1, u1 = board.parts("T1", "R1", "U1")
        board.place(t1, against=Edge.LEFT, inset=15 * mm)
        board.place(r1, near=t1, within=3 * mm)
        board.place(u1, near=t1, within=12 * mm)
        # 10 mm all round the module's outline.
        (area,) = board.annotate(u1, around=((-11 * mm, -14 * mm), (19 * mm, 14 * mm)))
        if keep:
            board.keepout(area, copper=True)
        return board.solve(), _line_no() - 1

    (without, _), (solution, line) = tried(False), tried(True)
    # R1 found its place before U1 had one, and U1 looks for room for its outline and
    # not for its area: nothing moves, and what is in the area is said.
    assert without.ok and solution.poses == without.poses
    assert _told(solution) == [
        "R1 is in U1's around area, which is kept clear of copper "
        f"({HERE}:{line}, {HERE}:{line - 5})",
        "T1 is in U1's around area, which is kept clear of copper "
        f"({HERE}:{line}, {HERE}:{line - 6})",
    ]


def _xs(board: Board, solution: Solution, *refs: str) -> list[float]:
    """Where the pads of *refs* are across the board, part by part, each from the left."""
    return [x for ref in refs for x in sorted(x for x, _ in _pads(board, solution, ref).values())]


def test_a_row_spreads_its_parts_along_an_edge_with_equal_gaps_the_ends_too():
    # Three resistors, 3.6 mm each, along a 30 mm edge: four gaps of 4.8 mm.
    board = _board(R1="A B", R2="C D", R3="E F")
    board.row(board.parts("R1..R3"), along=Edge.BOTTOM)
    solution = board.solve()
    assert solution.ok and solution.free == ()
    # Each lies along the edge, its courtyard touching it, 0.9 mm out from its pads.
    assert {y for ref in ("R1", "R2", "R3") for _, y in _pads(board, solution, ref).values()} == {
        79.1
    }
    assert _xs(board, solution, "R1", "R2", "R3") == pytest.approx(
        [105.6, 107.6, 114.0, 116.0, 122.4, 124.4]
    )


def test_a_row_is_in_the_order_its_parts_are_named_whatever_their_sizes():
    # A resistor, a 3 mm square part and a resistor: 10.2 mm, and four gaps of 4.95 mm.
    board = _board(R1="A B", Q1="C D", R2="E F")
    board.add(row([board["R2"], board["Q1"], board["R1"]], along=Edge.TOP))
    solution = board.solve()
    assert solution.ok
    assert [solution.poses[ref].x.mm for ref in ("R2", "Q1", "R1")] == pytest.approx(
        [106.75, 115.0, 123.25]
    )
    assert {solution.poses[ref].y.mm for ref in ("R1", "R2")} == {50.9}


@pytest.mark.parametrize(("edge", "x"), [(Edge.LEFT, 100.9), (Edge.RIGHT, 129.1)])
def test_a_row_along_a_side_runs_from_the_top_down(edge, x):
    board = _board(R1="A B", R2="C D", R3="E F")
    board.row(board.parts("R1..R3"), along=edge)
    solution = board.solve()
    assert solution.ok
    assert [(solution.poses[ref].x.mm, solution.poses[ref].y.mm) for ref in ("R1", "R2", "R3")] == [
        pytest.approx((x, y)) for y in (56.6, 65.0, 73.4)
    ]
    assert all(solution.poses[ref].rot in (90, 270) for ref in ("R1", "R2", "R3"))


def test_a_row_with_a_pitch_has_its_parts_that_far_apart_about_the_middle_of_the_edge():
    board = _board(R1="A B", R2="C D", R3="E F")
    board.row(board.parts("R1..R3"), along=Edge.TOP, pitch=5 * mm, inset=2 * mm)
    solution = board.solve()
    assert solution.ok
    assert [solution.poses[ref].x.mm for ref in ("R1", "R2", "R3")] == [110.0, 115.0, 120.0]
    # Inset is to the pads, as it is for one part against an edge.
    assert {y for ref in ("R1", "R2", "R3") for _, y in _pads(board, solution, ref).values()} == {
        52.0
    }


def test_a_row_does_not_depend_on_when_it_was_said_and_places_what_is_placed_by_it():
    def said(board: Board) -> list:
        p1, p2 = board.parts("P1", "P2")
        return [row([p1, p2], along=Edge.BOTTOM),
                place(board["U1"], between=(p1, p2), against=Edge.TOP),
                place(board["R1"], near=p1.pin(1), within=4 * mm)]  # fmt: skip

    first, second = (_board(P1="A B C D", P2="E F G H", U1="A E C G GND", R1="A X")
                     for _ in range(2))  # fmt: skip
    first.add(*said(first))
    second.add(*reversed(said(second)))
    solution = first.solve()
    assert solution.ok and solution == second.solve()
    # Two headers 11.12 mm long: three gaps of 2.5867 mm, to the nanometre below, and
    # the pins 1.75 mm in from each header's courtyard, whichever way round it is.
    assert _xs(first, solution, "P1", "P2") == pytest.approx(
        [start + 2.54 * n for start in (104.336667, 118.043333) for n in range(4)], abs=2e-6
    )


def test_a_row_too_long_for_its_edge_is_said_and_none_of_it_is_placed():
    board = _board(P1="A B C D", P2="E F G H", P3="J K L M", R1="A X")
    board.row(board.parts("P1..P3"), along=Edge.BOTTOM)
    line = _line_no() - 1
    board.place(board["R1"], against=Edge.TOP)
    solution = board.solve()
    assert not solution.ok and list(solution.poses) == ["R1"] and solution.free == ()
    assert _told(solution) == [
        'row(P1, P2, P3, along=Edge.BOTTOM, pitch="even") does not fit: its parts are '
        f"33.36 mm along the bottom edge, which is 30 mm ({HERE}:{line})"
    ]
    assert solution.problems[0].parts == ("P1", "P2", "P3")


def test_a_row_and_another_place_for_one_of_its_parts_are_held_together():
    board = _board(R1="A B", R2="C D", R3="E F")
    board.row(board.parts("R1..R3"), along=Edge.BOTTOM)
    line = _line_no() - 1
    # The left edge puts R1 4.8 mm from where the row has it.
    board.place(board["R1"], against=Edge.LEFT)
    board.place(board["R3"], near=board["R2"], within=3 * mm)
    assert _told(board.solve()) == [
        f"R1 is put in two places 4.8 mm apart across the board ({HERE}:{line}, {HERE}:{line + 3})",
        f"R3: near= is solved alone: one near=, and no row() beside it ({HERE}:{line + 4}, "
        f"{HERE}:{line})",
    ]


def test_the_parts_of_a_row_are_turned_the_same_way_for_the_rows_shortest_connections():
    # A header along the top with its pins A to D from the left, and under it a row of
    # three resistors. R1 and R2 have a pad nearer its pin turned 0 degrees; R3 alone
    # would turn 180, to bring its pad 2 nearer D.
    def board() -> Board:
        board = _board(P1="A B C D", R1="X A", R2="B Y", R3="Z D")
        board.place(board["P1"], against=Edge.TOP, facing=Edge.TOP)
        board.row(board.parts("R1..R3"), along=Edge.BOTTOM)
        return board

    solution = board().solve()
    assert solution.ok
    assert [solution.poses[ref].rot for ref in ("R1", "R2", "R3")] == [0, 0, 0]
    assert solution.chosen == (
        "P1: centred along the top edge",
        'row(R1, R2, R3, along=Edge.BOTTOM, pitch="even"): turned 0 degrees, of 0, 180, for '
        "the shortest connections",
    )
    # With each resistor's nets the other way round, the row is turned the other way.
    turned = _board(P1="A B C D", R1="A X", R2="Y B", R3="D Z")
    turned.place(turned["P1"], against=Edge.TOP, facing=Edge.TOP)
    turned.row(turned.parts("R1..R3"), along=Edge.BOTTOM)
    solution = turned.solve()
    assert solution.ok
    assert [solution.poses[ref].rot for ref in ("R1", "R2", "R3")] == [180, 180, 180]
    # A part of the row that faces an edge keeps to it, and the rest are turned together.
    faced = board()
    faced.place(faced["R3"], facing=Edge.BOTTOM)
    solution = faced.solve()
    assert solution.ok
    assert [solution.poses[ref].rot for ref in ("R1", "R2", "R3")] == [0, 0, 180]
    assert _xs(faced, solution, "R3") == pytest.approx([122.4, 124.4])


def test_a_part_of_a_row_lies_along_the_rows_edge_whatever_other_edge_it_is_against():
    # Three headers down the left edge are 33.36 mm, on end; the first is against the
    # top edge as well, which does not leave any of them lying across the board.
    board = _board(P1="A B C D", P2="E F G H", P3="J K L M")
    board.row(board.parts("P1..P3"), along=Edge.LEFT)
    board.place(board["P1"], against=Edge.TOP)
    assert [p.text for p in board.solve().problems] == [
        'row(P1, P2, P3, along=Edge.LEFT, pitch="even") does not fit: its parts are 33.36 mm '
        "along the left edge, which is 30 mm"
    ]


def test_a_row_holds_a_part_drawn_on_end_beside_one_drawn_across():
    # A resistor, 3.6 mm long as drawn, and a header drawn on end, 11.12 mm long once it
    # lies along the edge: three gaps of 5.0933 mm.
    board = _board(R1="A B", V1="C D E F")
    board.row(board.parts("R1", "V1"), along=Edge.BOTTOM)
    solution = board.solve()
    assert solution.ok
    assert solution.poses["R1"].rot in (0, 180) and solution.poses["V1"].rot in (90, 270)
    header = _pads(board, solution, "V1").values()
    assert {y for _, y in header} == {78.25}
    assert sorted(x for x, _ in header) == pytest.approx(
        [115.536667 + 2.54 * n for n in range(4)], abs=2e-6
    )
    assert _xs(board, solution, "R1") == pytest.approx([105.893333, 107.893333], abs=2e-6)
    assert solution.chosen == (
        'row(R1, V1, along=Edge.BOTTOM, pitch="even"): turned 0 degrees from how each part '
        "lies along the edge, of 0, 180, for the shortest connections",
    )


def test_a_part_in_rows_along_two_edges_is_said_to_be_in_two_places():
    board = _board(R1="A B", R2="C D", R3="E F", R4="G H", R5="J K")
    board.row(board.parts("R1..R3"), along=Edge.BOTTOM)
    board.row(board.parts("R1", "R4", "R5"), along=Edge.LEFT)
    solution = board.solve()
    # R1 lies along the edge of the first row it is in, and the other row goes on
    # without it.
    assert [p.text for p in solution.problems] == [
        "R1 is put in two places 4.8 mm apart across the board"
    ]
    assert sorted(solution.poses) == ["R2", "R3", "R4", "R5"]


def test_what_a_turn_a_row_does_not_take_would_run_into_is_not_said():
    # The module is not the same about its middle, so each way round puts it somewhere
    # else against the top edge; only the way the row is turned is reported.
    board = _board(U1="A B C D GND", U2="E F G H GND")
    board.row(board.parts("U1", "U2"), along=Edge.BOTTOM, inset=1 * mm)
    board.place(board["U1"], against=Edge.TOP)
    assert [p.text for p in board.solve().problems] == [
        "U1 is put in two places 22 mm apart along the board"
    ]


def test_a_row_with_a_pitch_that_runs_past_its_edge_is_said_and_none_of_it_is_placed():
    # Middles 14 mm apart about the middle of a 30 mm edge: the outer two are 1 mm
    # from its ends, and half a resistor is 1.8 mm.
    board = _board(R1="A B", R2="C D", R3="E F")
    board.row(board.parts("R1..R3"), along=Edge.BOTTOM, pitch=14 * mm)
    solution = board.solve()
    assert solution.poses == {} and [p.text for p in solution.problems] == [
        "row(R1, R2, R3, along=Edge.BOTTOM, pitch=14 mm) does not fit: at that pitch R1 "
        "reaches 0.8 mm past the end of the bottom edge"
    ]
    # A header and a resistor 20 mm apart are 27.36 mm from end to end, which is less
    # than the edge; the header's middle is 5 mm from the end and half of it is 5.56 mm.
    board = _board(P1="A B C D", R1="E F")
    board.row(board.parts("P1", "R1"), along=Edge.BOTTOM, pitch=20 * mm)
    solution = board.solve()
    assert solution.poses == {} and [p.text for p in solution.problems] == [
        "row(P1, R1, along=Edge.BOTTOM, pitch=20 mm) does not fit: at that pitch P1 reaches "
        "0.56 mm past the end of the bottom edge"
    ]


def test_a_row_is_turned_for_its_connections_to_the_rest_of_the_board_not_to_itself():
    # R1's pad on A is nearer the header's pin turned 0 degrees, by 2 mm. R1 and R2
    # share a net whose pads would be nearer each other turned 180, by more.
    board = _board(P1="A B C D", R1="N A", R2="Y N", R3="Z W")
    board.place(board["P1"], against=Edge.TOP, facing=Edge.TOP)
    board.row(board.parts("R1..R3"), along=Edge.BOTTOM)
    solution = board.solve()
    assert solution.ok
    assert [solution.poses[ref].rot for ref in ("R1", "R2", "R3")] == [0, 0, 0]


@pytest.mark.parametrize("edge", [Edge.TOP, Edge.BOTTOM, Edge.LEFT, Edge.RIGHT])
@pytest.mark.parametrize("side", [Side.FRONT, Side.BACK])
def test_in_a_row_a_header_drawn_on_end_has_its_pin_1_at_the_same_end_as_one_drawn_across(
    edge, side
):
    board = _board(P1="A B C D", V1="E F G H")
    board.row(board.parts("P1", "V1"), along=edge)
    for part in board.parts("P1", "V1"):
        board.place(part, side=side)
    solution = board.solve()
    assert solution.ok
    along = 0 if edge in (Edge.TOP, Edge.BOTTOM) else 1
    runs = []
    for ref in ("P1", "V1"):
        at = _pads(board, solution, ref)
        runs.append(at["4"][along] - at["1"][along])
    # Each header's pins run 7.62 mm along the edge, and both the same way.
    assert [abs(run) for run in runs] == pytest.approx([7.62, 7.62])
    assert runs[0] * runs[1] > 0


def test_centre_puts_the_middle_of_a_parts_outline_at_the_middle_of_the_board():
    # The module's outline is 10 by 8 mm with its middle 4 mm right of its origin.
    board = _board(U1="A B C D GND", Q1="E F")
    board.place(board["U1"], centre=True)
    solution = board.solve()
    assert solution.poses == {"U1": Pose(Length(111_000_000), Length(65_000_000))}
    assert solution.free == ("Q1",) and solution.problems == ()
    assert solution.chosen == (
        "U1: turned 0 degrees, of 0, 90, 180, 270, for the shortest connections",
    )
    # It is one place: an edge as well is another.
    board.place(board["U1"], against=Edge.LEFT)
    (problem,) = board.solve().problems
    assert problem.text.startswith("U1 is put in two places ")
    assert problem.statements == board.statements()
    # And a part that looks for a place near something is not also at the centre.
    board = _board(U1="A B C D GND", Q1="E F")
    board.place(board["U1"], against=Edge.TOP)
    board.place(board["Q1"], near=board["U1"], within=3 * mm, centre=True)
    assert [p.text for p in board.solve().problems] == [
        "Q1: near= is solved alone: one near=, and no centre=True beside it"
    ]


@pytest.mark.parametrize(
    ("edge", "beyond"),
    [
        (Edge.TOP, lambda x, y: 63.25 - y),
        (Edge.BOTTOM, lambda x, y: y - 66.75),
        (Edge.LEFT, lambda x, y: 109.44 - x),
        (Edge.RIGHT, lambda x, y: x - 120.56),
    ],
)
def test_toward_an_edge_a_part_is_on_that_side_of_what_it_is_near(edge, beyond):
    # A header at the centre of the board: its courtyard is from 109.44 to 120.56 mm
    # across and from 63.25 to 66.75 mm down. A resistor's pads are 0.8 mm or more in
    # from its own courtyard, so they are that far beyond the header's.
    board = _board(P1="A B C D", R1="B X")
    board.place(board["P1"], centre=True, facing=Edge.TOP)
    board.place(board["R1"], near=board["P1"], within=4 * mm, toward=edge)
    solution = board.solve()
    assert solution.ok
    assert all(beyond(x, y) > 0.8 - 1e-6 for x, y in _pads(board, solution, "R1").values())


def test_a_part_with_no_place_on_the_side_it_is_to_be_on_is_said():
    board = _board(P1="A B C D", R1="B X")
    board.place(board["P1"], against=Edge.BOTTOM)
    board.place(board["R1"], near=board["P1"], within=4 * mm, toward=Edge.BOTTOM)
    line = _line_no() - 1
    assert _told(board.solve()) == [
        "R1 has no place within 4 mm of P1, toward the bottom edge, that is on the front of "
        "the board and clear of the other parts: there is none within 12 mm either, with "
        f"the board's edge in the way ({HERE}:{line})"
    ]


def test_toward_an_edge_a_parts_whole_outline_is_beyond_what_it_is_near():
    # The module at the centre is from 110 to 120 mm across and 61 to 69 mm down, with
    # its pin 1 at (111, 65): 1 mm in from its left side and 4 mm down from its top. The
    # nearest clear place to that pin is beside the module; toward the top edge the
    # test point is above it, the whole of its 1 mm pad.
    board = _board(U1="A B C D GND", T1="A")
    board.place(board["U1"], centre=True, facing=Edge.TOP)
    board.place(board["T1"], near=board["U1"].pin(1), within=5 * mm)
    assert _pads(board, board.solve(), "T1")["1"][0] == pytest.approx(109.5)
    board = _board(U1="A B C D GND", T1="A")
    board.place(board["U1"], centre=True, facing=Edge.TOP)
    board.place(board["T1"], near=board["U1"].pin(1), within=5 * mm, toward=Edge.TOP)
    solution = board.solve()
    assert solution.ok
    assert _pads(board, solution, "T1")["1"] == pytest.approx((111.0, 60.5))


def _rounded(r: float, **parts: str) -> Board:
    """The 30 mm board with its corners rounded to radius *r*."""
    board = _board(**parts)
    board.outline_rounded_rect(100, 50, 130, 80, r)
    return board


def test_a_part_put_in_a_rounded_corner_is_outside_the_outline_and_is_said_to_be():
    # A resistor in the corner of the box around the board. On a board that is that box
    # it fits; with the corner rounded to 4 mm, the resistor's own corner is 4 mm from
    # each edge of the arc's square and so 4 * sqrt(2) - 4 outside the arc.
    def corner(board: Board) -> Solution:
        board.place(board["R1"], against=Edge.LEFT)
        board.place(board["R1"], against=Edge.TOP)
        return board.solve()

    assert corner(_board(R1="A B")).ok
    solution = corner(_rounded(4, R1="A B"))
    (problem,) = solution.problems
    far, where = re.fullmatch(
        r"R1 does not fit on the board: it reaches ([\d.]+) mm outside the outline at (.*)",
        problem.text,
    ).groups()  # pyright: ignore[reportOptionalMemberAccess]
    assert float(far) == pytest.approx(4 * math.sqrt(2) - 4, abs=1e-3)
    assert where == "(100 mm, 50 mm)" and len(problem.statements) == 2
    # It is said, and the part is left where it was put.
    assert "R1" in solution.poses
    # Brought in from the corner, it is inside.
    board = _rounded(4, R1="A B")
    board.place(board["R1"], against=Edge.LEFT, inset=3 * mm)
    board.place(board["R1"], against=Edge.TOP, inset=3 * mm)
    assert board.solve().ok


def test_a_part_that_looks_for_a_place_looks_inside_the_outline():
    # Corners of 10 mm. A resistor near the arc, and a test point to its left: level
    # with the resistor's pad it would be outside the arc, so it goes where it is not.
    board = _rounded(10, R1="A B", T1="Z")
    board.place(board["R1"], against=Edge.LEFT, inset=2.6 * mm)
    board.place(board["R1"], against=Edge.TOP, inset=6 * mm)
    board.place(board["T1"], near=board["R1"], within=3 * mm, toward=Edge.LEFT)
    solution = board.solve()
    assert solution.ok
    x, y = _pads(board, solution, "T1")["1"]
    assert x <= 101.3 + 1e-6 and y > 56.0
    # On the box around that board the nearest place is level with the pad.
    box = _board(R1="A B", T1="Z")
    box.place(box["R1"], against=Edge.LEFT, inset=2.6 * mm)
    box.place(box["R1"], against=Edge.TOP, inset=6 * mm)
    box.place(box["T1"], near=box["R1"], within=3 * mm, toward=Edge.LEFT)
    assert _pads(box, box.solve(), "T1")["1"] == pytest.approx((101.3, 56.0))


def test_a_part_over_a_mounting_hole_is_said_and_one_that_looks_for_a_place_avoids_it():
    board = _board(U1="A B C D GND", T1="A")
    hole = board.hole("Mech:Hole", (115, 65))
    assert (hole.label, hole.footprint, hole.x.mm, hole.y.mm) == ("Hole at (115, 65)", "Mech:Hole",
                                                                  115, 65)  # fmt: skip
    assert board.fixed == [hole]
    board.place(board["U1"], centre=True)
    line = _line_no() - 1
    solution = board.solve()
    assert _told(solution) == [f"U1 is over Hole at (115, 65) ({HERE}:{line})"]
    assert not solution.ok and "U1" in solution.poses
    # Without the hole, the nearest clear place to the module's pin 1 is on its left,
    # level with the pin. A hole there, 2 mm across, sends the test point elsewhere.
    board = _board(U1="A B C D GND", T1="A")
    board.hole("Mech:Hole", (109, 65))
    board.place(board["U1"], centre=True, facing=Edge.TOP)
    board.place(board["T1"], near=board["U1"].pin(1), within=5 * mm)
    solution = board.solve()
    assert solution.ok
    # The hole is from 108 to 110 mm across and 64 to 66 down, and the test point 1 mm.
    x, y = _pads(board, solution, "T1")["1"]
    assert not (107.5 < x < 110.5 and 63.5 < y < 66.5)
    with pytest.raises(ValueError, match="no footprint 'Mech:Nowhere' in the board's library"):
        board.hole("Mech:Nowhere", (0, 0))


def test_what_is_fixed_takes_the_face_it_is_on_unless_it_has_holes_and_turns_as_a_part_does():
    # A resistor's footprint fixed on the back: a part on the front is clear of it, one
    # on the back is not.
    for side, told in ((Side.FRONT, []), (Side.BACK, ["Q1 is over R at (115, 65)"])):
        board = _board(Q1="A B")
        board.hole("Device:R", (115, 65), back=True)
        board.place(board["Q1"], centre=True, side=side)
        assert [p.text for p in board.solve().problems] == told
    # A header fixed across the board is clear of a test point 7 mm above its pins;
    # turned a quarter turn it runs up the board, under the test point.
    for rot, told in ((0, []), (90, ["T1 is over H at (115, 65)"])):
        board = _board(T1="A")
        board.hole("Conn:H", (115, 65), rot=rot)
        board.place(board["T1"], against=Edge.TOP, inset=8 * mm)
        assert [p.text for p in board.solve().problems] == told


def test_a_row_spreads_over_what_mounting_holes_leave_clear_of_its_edge():
    # Holes 2 mm across, 2 mm in from the bottom corners: in the strip the resistors
    # take up, the edge is clear from 103 to 127 mm. Four gaps of 3.3 mm.
    board = _board(R1="A B", R2="C D", R3="E F")
    board.hole("Mech:Hole", (102, 78))
    board.hole("Mech:Hole", (128, 78))
    board.row(board.parts("R1..R3"), along=Edge.BOTTOM)
    solution = board.solve()
    assert solution.ok
    assert _xs(board, solution, "R1", "R2", "R3") == pytest.approx(
        [107.1, 109.1, 114.0, 116.0, 120.9, 122.9]
    )
    assert solution.chosen[-1] == (
        'row(R1, R2, R3, along=Edge.BOTTOM, pitch="even"): over the 24 mm of the bottom edge '
        "that is clear, of 30 mm"
    )
    # Holes further in than the resistors reach leave the whole edge.
    board = _board(R1="A B", R2="C D", R3="E F")
    board.hole("Mech:Hole", (102, 70))
    board.hole("Mech:Hole", (128, 70))
    board.row(board.parts("R1..R3"), along=Edge.BOTTOM)
    solution = board.solve()
    assert _xs(board, solution, "R1", "R2", "R3") == pytest.approx(
        [105.6, 107.6, 114.0, 116.0, 122.4, 124.4]
    )
    assert not any("clear" in line for line in solution.chosen)


def test_a_row_spreads_over_the_straight_of_an_edge_between_rounded_corners():
    # Corners of 4 mm: the bottom edge is straight from 104 to 126 mm. Four gaps of 2.8.
    board = _rounded(4, R1="A B", R2="C D", R3="E F")
    board.row(board.parts("R1..R3"), along=Edge.BOTTOM)
    solution = board.solve()
    assert solution.ok
    assert _xs(board, solution, "R1", "R2", "R3") == pytest.approx(
        [107.6, 109.6, 114.0, 116.0, 120.4, 122.4]
    )


def test_a_row_that_does_not_fit_what_is_clear_is_said_with_how_much_is():
    # Holes at 109 and 121 mm leave 10 mm between them, and 8 mm either side.
    board = _board(R1="A B", R2="C D", R3="E F")
    board.hole("Mech:Hole", (109, 79))
    board.hole("Mech:Hole", (121, 79))
    board.row(board.parts("R1..R3"), along=Edge.BOTTOM)
    solution = board.solve()
    assert solution.poses == {} and [p.text for p in solution.problems] == [
        'row(R1, R2, R3, along=Edge.BOTTOM, pitch="even") does not fit: its parts are 10.8 mm '
        "along what is clear of the bottom edge, which is 10 mm"
    ]


def test_a_row_with_a_pitch_is_about_the_middle_of_what_is_clear():
    # One hole, at the left: the edge is clear from 103 to 130 mm, its middle at 116.5.
    board = _board(R1="A B", R2="C D", R3="E F")
    board.hole("Mech:Hole", (102, 78))
    board.row(board.parts("R1..R3"), along=Edge.BOTTOM, pitch=5 * mm)
    solution = board.solve()
    assert solution.ok
    assert [solution.poses[ref].x.mm for ref in ("R1", "R2", "R3")] == [111.5, 116.5, 121.5]
    # Too far apart for what is clear, though not for the edge.
    board = _board(R1="A B", R2="C D", R3="E F")
    board.hole("Mech:Hole", (102, 78))
    board.row(board.parts("R1..R3"), along=Edge.BOTTOM, pitch=12 * mm)
    assert [p.text for p in board.solve().problems] == [
        "row(R1, R2, R3, along=Edge.BOTTOM, pitch=12 mm) does not fit: at that pitch R1 reaches "
        "0.3 mm past the end of what is clear of the bottom edge"
    ]


def _drawn(x0: float, y0: float, x1: float, y1: float, **parts: str) -> Board:
    """A board whose outline is drawn as four lines between those corners."""
    made = _board(**parts)
    board = Board(circuit=made.circuit, library=made.library)
    corners = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    board.outline({"type": "gr_line", "start": a, "end": b}
                  for a, b in zip(corners, corners[1:] + corners[:1], strict=True))  # fmt: skip
    return board


@pytest.mark.parametrize("edge", [Edge.LEFT, Edge.RIGHT, Edge.TOP, Edge.BOTTOM])
def test_a_plain_board_drawn_where_millimetres_are_not_whole_nanometres_is_still_its_box(edge):
    # 129.54 mm times a million is 129539999.99999999: an outline scaled and not
    # rounded is a hair off its box, and a part touching that edge was outside it.
    board = _drawn(149.86, 96.52, 238.76, 129.54, R1="A B", R2="C D", R3="E F")
    board.place(board["R1"], against=edge)
    board.row(board.parts("R2", "R3"), along=edge, inset=5 * mm)
    solution = board.solve()
    assert solution.problems == ()
    assert not any("clear" in line or "outside" in line for line in solution.chosen)


@pytest.mark.parametrize("rot", [0, 90, 180, 270])
def test_what_is_fixed_is_the_same_size_turned_through_right_angles(rot):
    # A 3 mm part at the centre of the board is from 113.5 mm; a 2 mm hole at 112.5
    # ends there. Touching is not overlapping, whichever way round the hole is.
    board = _board(Q1="A B")
    board.hole("Mech:Hole", (112.5, 65), rot=rot)
    board.place(board["Q1"], centre=True)
    assert board.solve().problems == ()
    # And 1 micrometre further in, it is over it.
    board = _board(Q1="A B")
    board.hole("Mech:Hole", (112.501, 65), rot=rot)
    board.place(board["Q1"], centre=True)
    assert [p.text for p in board.solve().problems] == ["Q1 is over Hole at (112.501, 65)"]


def test_which_hole_a_problem_names_does_not_depend_on_which_was_put_on_the_board_first():
    told = []
    for holes in ([(112, 65), (118, 65)], [(118, 65), (112, 65)]):
        board = _board(U1="A B C D GND")
        for at in holes:
            board.hole("Mech:Hole", at)
        board.place(board["U1"], centre=True, facing=Edge.TOP)
        told.append([p.text for p in board.solve().problems])
    assert told[0] == told[1] == ["U1 is over Hole at (112, 65)"]


def test_a_hole_is_called_by_where_it_is_to_the_nanometre():
    board = _board(Q1="A B")
    assert board.hole("Mech:Hole", (115.1234567, 65.7654321)).label == (
        "Hole at (115.123457, 65.765432)"
    )


def test_a_part_with_no_place_on_a_board_with_holes_is_told_they_are_among_what_it_avoids():
    board = _board(P1="A B C D", R1="B X")
    board.hole("Mech:Hole", (102, 52))
    board.place(board["P1"], against=Edge.BOTTOM)
    board.place(board["R1"], near=board["P1"], within=4 * mm, toward=Edge.BOTTOM)
    assert [p.text for p in board.solve().problems] == [
        "R1 has no place within 4 mm of P1, toward the bottom edge, that is on the front of "
        "the board and clear of the other parts and its holes: there is none within 12 mm "
        "either, with the board's edge in the way"
    ]


def test_a_part_a_hair_outside_a_rounded_corner_is_outside_it():
    # Corners of 4 mm: 0.15 mm short of where the top edge runs straight, the arc is
    # 2.8 micrometres below the box. A test point touching the top of the box there is
    # that far outside the outline, and is said to be.
    board = _rounded(4, T1="A")
    board.place(board["T1"], against=Edge.TOP)
    board.place(board["T1"], against=Edge.LEFT, inset=4.35 * mm)
    (problem,) = board.solve().problems
    far = re.fullmatch(
        r"T1 does not fit on the board: it reaches ([\d.]+) mm outside the outline at "
        r"\(103.85 mm, 50 mm\)",
        problem.text,
    )
    assert far is not None and float(far[1]) == pytest.approx(0.0028, abs=0.0011)
    # Where the edge runs straight it is on the board.
    board = _rounded(4, T1="A")
    board.place(board["T1"], against=Edge.TOP)
    board.place(board["T1"], against=Edge.LEFT, inset=4.5 * mm)
    assert board.solve().ok


def test_a_part_in_a_notch_drawn_on_the_boards_edge_is_off_the_board():
    made = _board(R1="A B")
    board = Board(circuit=made.circuit, library=made.library)
    board.outline([{"type": "gr_rect", "start": (100, 50), "end": (130, 80)},
                   {"type": "gr_rect", "start": (100, 60), "end": (106, 70)}])  # fmt: skip
    board.place(board["R1"], against=Edge.LEFT)
    assert [p.text for p in board.solve().problems] == [
        "R1 does not fit on the board: it reaches 3.2 mm outside the outline at (101.8 mm, 66.8 mm)"
    ]


def _by(solution: Solution) -> dict[str, str]:
    """Which pin each part that looked for a place was put by."""
    return {line.split(":")[0]: line.partition(",")[0].split(" from ")[1]
            for line in solution.chosen if " from " in line}  # fmt: skip


def _supplied(**more: str) -> Board:
    """A module with two pins on VCC (1 and 3) and one on GND at the centre of the
    board, and three capacitors across VCC and GND, which the board says is ground."""
    board = _board(U1="VCC X VCC Y GND", R1="VCC GND", R2="VCC GND", R3="VCC GND", **more)
    board.ground("GND")
    board.place(board["U1"], centre=True, facing=Edge.TOP)
    return board


def test_capacitors_decouple_a_part_one_by_each_of_its_supply_pins():
    board = _supplied()
    board.decouple(board["U1"], board.parts("R1", "R2"), within=3 * mm)
    solution = board.solve()
    assert solution.problems == () and solution.free == ("R3",)
    assert [line.partition(",")[0].split(" from ")[1] for line in solution.chosen
            if " from " in line] == ["U1.1", "U1.3"]  # fmt: skip
    # Each has its own pad on the supply, pad 1, within the distance of its pin: pin 1
    # is at (111, 65), pin 3 at (119, 67). The pad on ground may be anywhere.
    for ref, pin in (("R1", (111.0, 65.0)), ("R2", (119.0, 67.0))):
        assert math.dist(_pads(board, solution, ref)["1"], pin) <= 3
    # Ground has fewer pins on it than the supply here, and that does not matter: the
    # board file said which is ground.
    assert len(board.net("GND").pins()) < len(board.net("VCC").pins())


def test_a_parts_decoupling_is_said_once_so_that_the_order_named_is_the_order():
    # Two statements for one part would leave which capacitor has the first pin to
    # which was written first, or where.
    board = _supplied()
    board.decouple(board["U1"], [board["R1"]], within=3 * mm)
    line = _line_no() - 1
    board.decouple(board["U1"], [board["R2"]], within=3 * mm)
    solution = board.solve()
    assert solution.poses == {} and _told(solution) == [
        f"U1: decoupling is decouple(U1, R1, within=3 mm) ({HERE}:{line}) and "
        f"decouple(U1, R2, within=3 mm) ({HERE}:{line + 2})"
    ]
    # The order named is the order of the pins: the other way round, the other pins.
    swapped = _supplied()
    swapped.decouple(swapped["U1"], swapped.parts("R2", "R1"), within=3 * mm)
    assert _by(swapped.solve()) == {"R2": "U1.1", "R1": "U1.3"}


def test_a_capacitor_with_no_pin_left_is_said_and_is_not_put_by_a_pin_that_has_one():
    board = _supplied()
    board.decouple(board["U1"], board.parts("R1..R3"), within=3 * mm)
    line = _line_no() - 1
    solution = board.solve()
    assert _told(solution) == [
        "decouple(U1, R1, R2, R3, within=3 mm): R3 has no pin of U1 on VCC left: R1 is by "
        f"U1.1 and R2 is by U1.3 ({HERE}:{line})"
    ]
    # It is asked for and not placed; the two with pins are.
    assert sorted(solution.poses) == ["R1", "R2", "U1"] and "R3" not in solution.free
    # The problem is the statement the board file wrote.
    assert solution.problems[0].statements == board.statements()[-1:]


def test_a_capacitor_that_is_not_across_ground_and_one_of_the_parts_supplies_is_said():
    board = _supplied(R4="V2 GND", R5="X Y", R6="GND GND", R7="VCC AGND")
    board.ground("AGND")
    board.decouple(board["U1"], board.parts("R1", "R4", "R5", "R6", "R7"), within=3 * mm)
    solution = board.solve()
    said = "decouple(U1, R1, R4, R5, R6, R7, within=3 mm)"
    assert [p.text for p in solution.problems] == [
        # On ground and a supply the module is not on: it is some other part's.
        f"{said}: R4 is across GND and V2, and U1 is not on V2",
        f"{said}: R5 is across X and Y, neither of them ground",
        f"{said}: R6 is across GND, not ground and one supply",
        # On a supply of the module's and a ground it is not on.
        f"{said}: R7 is across AGND and VCC, and U1 is not on AGND",
    ]
    assert sorted(solution.poses) == ["R1", "U1"]


def test_decoupling_needs_to_be_told_which_net_is_ground():
    board = _board(U1="VCC X VCC Y GND", R1="VCC GND")
    board.rails("VCC")
    board.place(board["U1"], centre=True, facing=Edge.TOP)
    board.decouple(board["U1"], [board["R1"]], within=3 * mm)
    assert [p.text for p in board.solve().problems] == [
        "decouple(U1, R1, within=3 mm): R1 is across GND and VCC, and no net is said to be "
        'ground: say which is, as in ground("GND")'
    ]
    # A ground is a rail, and is given back as the rails are.
    (gnd,) = board.ground("GND")
    assert gnd.is_ground and gnd.is_rail and not board.net("VCC").is_ground
    assert board.solve().problems == ()


def test_decoupling_does_not_depend_on_when_it_was_said_and_is_the_capacitors_one_place():
    def said(board: Board) -> list:
        return [decouple(board["U1"], board.parts("R1", "R2"), within=3 * mm),
                place(board["R3"], near=board["R1"], within=3 * mm)]  # fmt: skip

    first, second = _supplied(), _supplied()
    first.add(*said(first))
    second.add(*reversed(said(second)))
    solution = first.solve()
    assert solution.problems == () and solution == second.solve()
    # A capacitor that decouples a part and is put somewhere else as well is in two
    # places.
    board = _supplied()
    board.decouple(board["U1"], [board["R1"]], within=3 * mm)
    board.place(board["R1"], against=Edge.TOP)
    assert [p.text for p in board.solve().problems] == [
        "R1: near= is solved alone: one near=, and no against= or between= beside it"
    ]


def test_a_decoupling_capacitor_is_within_the_distance_said_of_its_pin_or_has_no_place():
    # Pin 1 is 1 mm inside the module's outline: nothing clear of the module is within
    # 0.3 mm of it.
    board = _supplied()
    said = board.decouple(board["U1"], [board["R1"]], within=0.3 * mm)
    line = _line_no() - 1
    solution = board.solve()
    assert _told(solution) == [
        "R1 has no place within 0.3 mm of U1.1 that is on the front of the board and clear "
        f"of the other parts: the nearest is 1.8 mm from it, with U1 in the way ({HERE}:{line})"
    ]
    # The problem is of the statement the board file wrote, not of what was made of it.
    assert solution.problems[0].statements == (said,)


def test_capacitors_take_a_parts_pins_in_the_order_of_their_numbers():
    # The chip's footprint lists pad 10 before pad 2, and "10" sorts before "2" as
    # text. The first capacitor named has pin 2.
    cap = {"value": "100n", "footprint": "Device:R", "pads": {"1": "VCC", "2": "GND"}}
    listed = [{"ref": "Z1", "value": "Z1", "footprint": "Chip:Z",
               "pads": {"10": "VCC", "2": "VCC", "3": "GND"}},
              {"ref": "R1", **cap}, {"ref": "R2", **cap}]  # fmt: skip
    board = Board(circuit=Circuit({"parts": listed, "nets": ["GND", "VCC"]}),
                  library=dict(LIBRARY), extent=(100.0, 50.0, 130.0, 80.0))  # fmt: skip
    assert [p.number for p in board["Z1"].pins()] == ["10", "2", "3"]
    board.ground("GND")
    board.place(board["Z1"], centre=True, facing=Edge.TOP)
    board.decouple(board["Z1"], board.parts("R1", "R2"), within=4 * mm)
    solution = board.solve()
    assert solution.problems == () and _by(solution) == {"R1": "Z1.2", "R2": "Z1.10"}


def _apart(inset: float, *, rules: bool = True, nets: str = "A B") -> Board:
    """Two test points against the left edge, each a pad 1 mm square and nothing else:
    the first 1 mm in, the second *inset* mm in, so 2 mm is touching."""
    one, two = nets.split()
    board = _board(T1=one, T2=two)
    board.place(board["T1"], against=Edge.LEFT, inset=1 * mm)
    board.place(board["T2"], against=Edge.LEFT, inset=inset * mm)
    if rules:
        board.rules(track=0.25 * mm, clearance=0.2 * mm)
    return board


def test_pads_on_different_nets_closer_than_the_rules_say_are_a_problem():
    solution = _apart(2.1).solve()
    (problem,) = solution.problems
    assert problem.text == "T1.1 is 0.1 mm from T2.1, and the rules keep copper 0.2 mm apart"
    assert problem.parts == ("T1", "T2")
    # It is about both places and the rules, any of which could be what changes.
    assert [str(s) for s in problem.statements] == [
        "place(T1, against=Edge.LEFT, inset=1 mm)",
        "place(T2, against=Edge.LEFT, inset=2.1 mm)",
        "rules(track=0.25 mm, clearance=0.2 mm, edge=0.5 mm)",
    ]
    # Touching is closer than the rules say too, and as far apart as they say is not.
    assert [p.text for p in _apart(2.0).solve().problems] == [
        "T1.1 is 0 mm from T2.1, and the rules keep copper 0.2 mm apart"
    ]
    assert _apart(2.2).solve().problems == ()


def test_pads_may_be_as_close_as_they_like_on_one_net_or_on_a_board_with_no_rules():
    assert _apart(2.1, nets="A A").solve().problems == ()
    assert _apart(2.1, rules=False).solve().problems == ()


def test_a_part_that_looks_for_its_place_keeps_its_pads_as_far_off_as_the_rules_say():
    def gap(rules: bool, nets: str) -> float:
        one, two = nets.split()
        board = _board(T1=one, T2=two)
        board.place(board["T1"], centre=True)
        board.place(board["T2"], near=board["T1"], within=3 * mm)
        if rules:
            board.rules(track=0.25 * mm, clearance=0.2 * mm)
        solution = board.solve()
        assert solution.problems == ()
        (x1, y1), (x2, y2) = _pads(board, solution, "T1")["1"], _pads(board, solution, "T2")["1"]
        return round(math.dist((x1, y1), (x2, y2)) - 1, 6)  # each pad is 1 mm square

    assert gap(False, "A B") == 0  # touching, as two parts may
    assert gap(True, "A B") == 0.2
    assert gap(True, "A A") == 0


def test_a_hole_of_a_part_is_kept_as_far_from_another_parts_pad_as_the_rules_say():
    board = _board(H1="", T1="A")
    # The hole is 2 mm across with its middle 2 mm in, and the pad 1 mm square with its
    # middle 3.6 mm in: 0.1 mm between them.
    board.place(board["H1"], against=Edge.LEFT, inset=2 * mm)
    board.place(board["T1"], against=Edge.LEFT, inset=3.6 * mm)
    board.rules(track=0.25 * mm, clearance=0.2 * mm)
    assert [p.text for p in board.solve().problems] == [
        "a hole of H1 is 0.1 mm from T1.1, and the rules keep copper 0.2 mm apart"
    ]


def _ruled(**parts: str) -> Board:
    board = _board(**parts)
    board.rules(track=0.25 * mm, clearance=0.2 * mm)  # and copper 0.5 mm from the edge
    return board


@pytest.mark.parametrize(
    ("edge", "at"),
    [(Edge.LEFT, (101.0, 65.0)), (Edge.RIGHT, (129.0, 65.0)),
     (Edge.TOP, (115.0, 51.0)), (Edge.BOTTOM, (115.0, 79.0))],
)  # fmt: skip
def test_against_an_edge_is_as_near_it_as_the_rules_let_the_parts_copper_be(edge, at):
    # A test point is a pad 1 mm square and nothing else: on the edge, its copper is.
    board = _ruled(T1="A")
    board.place(board["T1"], against=edge)
    solution = board.solve()
    assert solution.problems == () and _pads(board, solution, "T1") == {"1": at}
    said = f"T1: 0.5 mm in from the {edge.value} edge, to keep its copper 0.5 mm from it"
    assert said in solution.chosen
    # A resistor's courtyard reaches 0.3 mm past its pads, so it comes in 0.2 mm.
    board = _ruled(R1="A B")
    board.place(board["R1"], against=edge)
    said = f"R1: 0.2 mm in from the {edge.value} edge, to keep its copper 0.5 mm from it"
    assert said in board.solve().chosen


def test_a_board_with_no_rules_has_a_part_against_an_edge_on_the_edge():
    board = _board(T1="A")
    board.place(board["T1"], against=Edge.LEFT)
    solution = board.solve()
    assert _pads(board, solution, "T1") == {"1": (100.5, 65.0)}
    assert solution.chosen[0] == "T1: centred along the left edge"


def test_copper_nearer_the_edge_than_the_rules_say_is_a_problem_where_an_inset_puts_it():
    board = _ruled(T1="A")
    board.place(board["T1"], against=Edge.LEFT, inset=0.7 * mm)  # its pad from 0.2 mm in
    (problem,) = board.solve().problems
    assert problem.text == (
        "T1.1 is 0.2 mm from the board's edge, and the rules keep copper 0.5 mm from it"
    )
    assert [str(s) for s in problem.statements] == [
        "place(T1, against=Edge.LEFT, inset=0.7 mm)",
        "rules(track=0.25 mm, clearance=0.2 mm, edge=0.5 mm)",
    ]
    board = _ruled(T1="A")
    board.place(board["T1"], against=Edge.LEFT, inset=1 * mm)
    solution = board.solve()
    # Where it was put, and not said to have been moved there for its copper.
    assert solution.problems == () and _moved_in(solution) == []


def test_a_part_that_looks_for_its_place_keeps_its_copper_from_the_edge():
    def above(ruled: bool) -> Solution:
        # T1's pad is from 1.2 mm in from the top edge: room for a pad 1 mm square
        # between it and the edge, and not for one 0.5 mm from the edge.
        board = _ruled(T1="A", T2="A") if ruled else _board(T1="A", T2="A")
        board.place(board["T1"], against=Edge.TOP, inset=1.7 * mm)
        board.place(board["T2"], near=board["T1"], within=3 * mm, toward=Edge.TOP)
        return board.solve()

    assert above(False).problems == () and "T2" in above(False).poses
    (problem,) = above(True).problems
    assert problem.text.startswith("T2 has no place within 3 mm of T1, toward the top edge,")


def test_a_footprint_with_no_courtyard_or_fabrication_drawing_has_its_body_on_the_silk():
    def drawn(layer: str, x: float, y: float) -> str:
        return (f"(fp_rect (start {-x} {-y}) (end {x} {y}) (stroke (width 0.1) (type solid)) "
                f'(fill no) (layer "{layer}"))')  # fmt: skip

    pad = _smd(1, 0, 0, 1, 1)

    def mm_box(fp: Node) -> tuple[float, ...]:
        return tuple(v / 1_000_000 for v in _shape(fp).box)

    # An older footprint draws its housing on the silk and nowhere else.
    assert mm_box(_footprint("S", drawn("F.SilkS", 3, 2), pad)) == (-3, -2, 3, 2)
    # One with a courtyard is its courtyard, whatever its silk shows.
    both = drawn("F.SilkS", 3, 2) + " " + drawn("F.CrtYd", 1, 1)
    assert mm_box(_footprint("S", both, pad)) == (-1, -1, 1, 1)
    # Text is not a drawing of the part: a value written on the fabrication layer does
    # not make that layer the body's.
    text = '(fp_text value "x" (at 9 9) (layer "F.Fab"))'
    assert mm_box(_footprint("S", text + " " + drawn("F.SilkS", 3, 2), pad)) == (-3, -2, 3, 2)
    assert mm_box(_footprint("S", text, pad)) == (-0.5, -0.5, 0.5, 0.5)


def test_an_arc_of_a_footprints_body_is_all_of_the_arc_and_not_its_three_points():
    def arc(start: tuple[float, float], mid: tuple[float, float], end: tuple[float, float]) -> str:
        return (f"(fp_arc (start {start[0]} {start[1]}) (mid {mid[0]} {mid[1]}) "
                f"(end {end[0]} {end[1]}) (stroke (width 0.05) (type solid)) "
                '(layer "F.CrtYd"))')  # fmt: skip

    def mm_box(fp: Node) -> tuple[float, ...]:
        return tuple(v / 1_000_000 for v in _shape(fp).box)

    pad = _smd(1, 0, 0, 1, 1)
    # Three quarters of a circle of radius 3 about (1, 0), open to the left: it reaches
    # 3 above and below its centre, where its three points reach 2.121.
    k = round(3 * math.sqrt(0.5), 6)
    round_body = arc((1 - k, -k), (4, 0), (1 - k, k))
    assert mm_box(_footprint("S", round_body, pad)) == pytest.approx((1 - k, -3, 4, 3), abs=2e-6)
    # The quarter that closes it bulges left only.
    assert mm_box(_footprint("S", arc((1 - k, -k), (-2, 0), (1 - k, k)), pad)) == pytest.approx(
        (-2, -k, 0.5, k), abs=2e-6
    )
    # Open at the bottom, its sides are where it passes the left and right of its circle,
    # which none of its three points is.
    assert mm_box(_footprint("S", arc((-k, 1 + k), (0, -2), (k, 1 + k)), pad)) == pytest.approx(
        (-3, -2, 3, 1 + k), abs=2e-6
    )
    # Three points in a line are a line.
    assert mm_box(_footprint("S", arc((-2, 1), (0, 1), (3, 1)), pad)) == (-2, -0.5, 3, 1)
    # The LED whose courtyard a resistor's pad was put in (#51): 3.2 mm above and below
    # its centre line, where its ends are 1.55.
    led = parse((Path(__file__).parent.parent / "corpus/t0/nextbusclock_NextBusClockV1"
                 / "footprints/LEDs.pretty/LED-5MM.kicad_mod").read_text())  # fmt: skip
    x0, y0, x1, y1 = mm_box(led)
    assert (y0, y1, x0, x1) == pytest.approx((-3.20039, 3.20039, -1.5, 4.50039), abs=2e-6)


def _off_its_hole(angle: int) -> Node:
    """A footprint of one pad and nothing drawn: a hole at (2, 1) whose copper, 3 by
    1 mm, is 1 mm along the pad and 0.5 mm across it from the hole, the pad turned."""
    return _footprint(
        "Off",
        "",
        f'(pad "1" thru_hole rect (at 2 1 {angle}) (size 3 1) (drill 0.8 (offset 1 0.5)) '
        '(layers "*.Cu" "*.Mask"))',
    )


@pytest.mark.parametrize(
    ("angle", "box"),
    [(0, (1.5, 1.0, 4.5, 2.0)), (90, (2.0, -1.5, 3.0, 1.5)),
     (180, (-0.5, 0.0, 2.5, 1.0)), (270, (1.0, 0.5, 2.0, 3.5))],
)  # fmt: skip
def test_a_pads_copper_is_off_its_hole_by_its_drills_offset_turned_as_the_pad_is(angle, box):
    # KiCad draws the copper about a point the drill's offset from the hole, and turns
    # the offset with the pad: counter-clockwise with y down, so a quarter turn takes
    # 1 mm along +x to 1 mm up the footprint.
    shape = _shape(_off_its_hole(angle))
    assert tuple(v / 1_000_000 for v in shape.copper[0][1]) == box
    # Nothing else is drawn, so the copper is all the footprint is.
    assert tuple(v / 1_000_000 for v in shape.box) == box
    # The pad itself is its hole, which is where it was.
    assert shape.pads == (("1", 2_000_000, 1_000_000),)


@pytest.mark.parametrize("back", [False, True])
@pytest.mark.parametrize("rot", [0, 90, 180, 270])
@pytest.mark.parametrize("angle", [0, 90, 180, 270])
def test_copper_off_its_hole_turns_with_its_footprint_and_is_mirrored_on_the_back(angle, rot, back):
    footprint = _off_its_hole(angle)
    turned = _turned(_shape(footprint), rot, back)
    placed = put(footprint, Placement("Off", "X1", "x", 0.0, 0.0, rot, back))
    there = _copper(placed)["1"]
    assert tuple(v / 1_000_000 for v in turned.copper[0][1]) == there
    assert tuple(v / 1_000_000 for v in turned.box) == there
    assert [(x / 1_000_000, y / 1_000_000) for _, x, y in turned.pads] == [pad_xy(placed, "1")]


def test_copper_off_its_hole_is_where_kicad_has_it_for_a_footprint_turned_or_on_the_back():
    def mm_copper(rot: int, back: bool) -> tuple[float, ...]:
        return tuple(
            v / 1_000_000 for v in _turned(_shape(_off_its_hole(0)), rot, back).copper[0][1]
        )

    # From (1.5, 1) to (4.5, 2) as it is drawn. A quarter turn takes +x up the board.
    assert mm_copper(90, False) == (1.0, -4.5, 2.0, -1.5)
    assert mm_copper(180, False) == (-4.5, -2.0, -1.5, -1.0)
    # On the back it is mirrored top to bottom, and then turned.
    assert mm_copper(0, True) == (1.5, -2.0, 4.5, -1.0)
    assert mm_copper(90, True) == (-2.0, -4.5, -1.0, -1.5)


def test_pads_whose_copper_is_off_their_holes_are_kept_apart_by_their_copper():
    def solved(inset: float) -> Solution:
        # T1's pad is from 4.5 to 5.5 mm in. O1's hole is *inset* in, and its copper
        # from 0.5 to 1.5 mm further in than that.
        board = _ruled(T1="A", O1="B")
        board.place(board["T1"], against=Edge.LEFT, inset=5 * mm)
        board.place(board["O1"], against=Edge.LEFT, inset=inset * mm, facing=Edge.TOP)
        solution = board.solve()
        assert solution.poses["O1"].rot == 0
        return solution

    assert [p.text for p in solved(2.9).problems] == [
        "O1.1 is 0.1 mm from T1.1, and the rules keep copper 0.2 mm apart"
    ]
    assert solved(2.8).problems == ()


def test_a_part_that_looks_for_its_place_keeps_copper_off_its_hole_as_far_off_as_the_rules_say():
    board = _ruled(T1="A", O1="B")
    board.place(board["T1"], centre=True)
    board.place(board["O1"], near=board["T1"], within=3 * mm, toward=Edge.LEFT)
    solution = board.solve()
    assert solution.problems == ()
    ax0, ay0, ax1, ay1 = _copper_of(board, solution, "O1")
    bx0, by0, bx1, by1 = _copper_of(board, solution, "T1")
    apart = math.hypot(max(ax0 - bx1, bx0 - ax1, 0), max(ay0 - by1, by0 - ay1, 0))
    assert apart == pytest.approx(0.2)


@pytest.mark.parametrize("edge", list(Edge))
def test_against_an_edge_copper_off_its_hole_is_as_near_it_as_the_rules_let_copper_be(edge):
    board = _ruled(O1="A")
    board.place(board["O1"], against=edge)
    solution = board.solve()
    assert solution.problems == ()
    x0, y0, x1, y1 = _copper_of(board, solution, "O1")
    near = {Edge.LEFT: x0 - 100, Edge.RIGHT: 130 - x1, Edge.TOP: y0 - 50, Edge.BOTTOM: 80 - y1}
    assert near[edge] == pytest.approx(0.5)
    said = f"O1: 0.5 mm in from the {edge.value} edge, to keep its copper 0.5 mm from it"
    assert said in solution.chosen


def test_copper_off_its_hole_nearer_the_edge_than_the_rules_say_is_a_problem():
    def solved(inset: float) -> Solution:
        # The hole is *inset* in from the right edge and the copper reaches 1.5 mm
        # nearer the edge than the hole.
        board = _ruled(O1="A")
        board.place(board["O1"], against=Edge.RIGHT, inset=inset * mm, facing=Edge.TOP)
        solution = board.solve()
        assert solution.poses["O1"].rot == 0
        return solution

    assert [p.text for p in solved(1.8).problems] == [
        "O1.1 is 0.3 mm from the board's edge, and the rules keep copper 0.5 mm from it"
    ]
    assert solved(2.0).problems == ()


def test_a_placed_parts_outline_is_where_the_part_is_now():
    board = _board(T1="A")
    solver = _Solver(board.circuit, board.library, (100.0, 50.0, 130.0, 80.0), [])
    solver.poses["T1"] = Pose(110 * mm, 60 * mm)
    assert solver._box("T1") == (109_500_000, 59_500_000, 110_500_000, 60_500_000)
    # Asked again once the part has moved, as it is between one pass and the next.
    solver.poses["T1"] = Pose(120 * mm, 60 * mm)
    assert solver._box("T1") == (119_500_000, 59_500_000, 120_500_000, 60_500_000)


def _moved_in(solution: Solution) -> list[str]:
    return [line for line in solution.chosen if " in from " in line]


def test_a_part_is_said_to_be_in_from_an_edge_only_where_it_ends_up_in_from_it():
    # The module's pads are by the side that is down in its footprint, and its drawing
    # reaches 4 mm above them. Turned either way against the top edge, only one way
    # has copper at the edge, and it is the other way that is taken.
    board = _ruled(U1="A B C D E")
    board.place(board["U1"], against=Edge.TOP)
    solution = board.solve()
    assert solution.poses["U1"].rot == 0 and _moved_in(solution) == []
    # Turned the way that has, it is moved in and said to be.
    board = _ruled(U1="A B C D E")
    board.place(board["U1"], against=Edge.TOP, facing=Edge.BOTTOM)
    assert _moved_in(board.solve()) == [
        "U1: 0.5 mm in from the top edge, to keep its copper 0.5 mm from it"
    ]
    # A part that is not placed is not said to be anywhere.
    board = _ruled(T1="A")
    board.place(board["T1"], against=Edge.LEFT)
    board.place(board["T1"], centre=True)
    solution = board.solve()
    assert solution.poses == {} and solution.chosen == ()


def test_by_a_slanted_edge_copper_is_as_far_from_it_as_it_is_and_not_as_its_box_is():
    def by_the_corner(inset: float) -> list[str]:
        # The board's top right corner is cut off at 45 degrees, 6 mm along each edge.
        made = _board(T1="A")
        board = Board(circuit=made.circuit, library=made.library)
        corners = [(100, 50), (124, 50), (130, 56), (130, 80), (100, 80)]
        board.outline({"type": "gr_line", "start": a, "end": b}
                      for a, b in zip(corners, corners[1:] + corners[:1], strict=True))  # fmt: skip
        board.rules(track=0.25 * mm, clearance=0.2 * mm)
        board.place(board["T1"], against=Edge.TOP, inset=inset * mm)
        board.place(board["T1"], against=Edge.RIGHT, inset=inset * mm)
        return [p.text for p in board.solve().problems]

    # The pad's corner is 0.566 mm from the cut: the box 0.5 mm around the pad reaches
    # past the cut, and the pad is still further from it than the rules ask.
    assert by_the_corner(3.9) == []
    assert by_the_corner(3.8) == [
        "T1.1 is 0.424264 mm from the board's edge, and the rules keep copper 0.5 mm from it"
    ]


def test_a_hole_of_a_part_too_near_the_edge_is_called_a_hole():
    board = _ruled(H1="")
    board.place(board["H1"], against=Edge.LEFT, inset=1.2 * mm)  # 2 mm across
    assert [p.text for p in board.solve().problems] == [
        "a hole of H1 is 0.2 mm from the board's edge, and the rules keep copper 0.5 mm from it"
    ]


def _crowded(seed: int, **how: Any) -> Board:
    """A board with a module, a header, a mounting hole and a pad fixed on the back in
    the way, an area of the module kept clear, and six parts each to be near something,
    at distances and on sides picked by *seed*. *how* is what its rules say of how it
    is assembled."""
    import random

    pick = random.Random(seed)
    board = _board(U1="A B C D E", P1="A B C D", R1="A B", R2="B C", R3="C D", T1="A", T2="E",
                   Q1="D E", H1="")  # fmt: skip
    board.rules(track=0.25 * mm, clearance=0.2 * mm, **how)
    board.place(board["U1"], centre=True, facing=pick.choice(list(Edge)))
    board.place(board["P1"], against=pick.choice([Edge.TOP, Edge.BOTTOM]), inset=3 * mm)
    board.place(board["H1"], against=Edge.LEFT, inset=pick.choice([3, 6]) * mm)
    # Fixed on the board: a hole, which is in the way on both faces, and a pad on the
    # back, which is in the way there and not on the front.
    board.hole("Mech:Hole", (pick.choice([110, 121]), pick.choice([60, 71])))
    board.hole("Test:TP", (pick.choice([112, 118]), pick.choice([61, 68])), back=True)
    (beside,) = board.annotate(board["U1"], beside=((-3 * mm, -4 * mm), (-1 * mm, 4 * mm)))
    board.keepout(beside, copper=True, both_sides=pick.random() < 0.5)
    for ref, by in (
        ("R1", "U1"),
        ("R2", "U1"),
        ("R3", "P1"),
        ("T1", "R1"),
        ("T2", "U1"),
        ("Q1", "R3"),
    ):
        near = board[by] if pick.random() < 0.5 else board[by].pin(pick.choice([1, 2]))
        toward = pick.choice([None, None, *Edge])
        within = pick.choice([1.5, 3, 4]) * mm
        if pick.random() < 0.3:
            board.place(board[ref], near=near, within=within, toward=toward, side="back")
        else:
            board.place(board[ref], near=near, within=within, toward=toward)
    return board


def test_the_places_sifted_all_at_once_are_the_ones_found_trying_each_in_turn(monkeypatch):
    """A place near something is looked for among thousands of offsets, sifted together
    by where the part's box would be. Sifting only leaves out places that are not clear,
    so what is found is what trying every offset in turn finds, however many are taken
    at a time."""
    import pkidl.placement as placement

    # Trying each place in turn is slow, and slower the further it looks: where a part
    # has no place, how far off the nearest is is looked for no further than was said.
    monkeypatch.setattr(placement, "_FURTHER", Length(0))
    for seed in range(12):
        monkeypatch.setattr(placement, "_SIFT", False)
        plain = _crowded(seed).solve()
        monkeypatch.setattr(placement, "_SIFT", True)
        for at_a_time in (4096, 97):
            monkeypatch.setattr(placement, "_AT_A_TIME", at_a_time)
            assert _crowded(seed).solve() == plain, (seed, at_a_time)
    # The cases are not all one kind: parts are placed, and some have no place.
    solved = [_crowded(seed).solve() for seed in range(12)]
    assert any(s.problems for s in solved) and sum(len(s.poses) for s in solved) > 50


def _notched(**parts: str) -> Board:
    """A board 60 mm square with a notch 40 mm wide cut 50 mm down from its top edge,
    and its bottom right corner cut off on a slant."""
    made = _board(**parts)
    board = Board(circuit=made.circuit, library=made.library)
    corners = [(100, 50), (110, 50), (110, 100), (150, 100), (150, 50), (160, 50),
               (160, 103), (153, 110), (100, 110)]  # fmt: skip
    board.outline({"type": "gr_line", "start": a, "end": b}
                  for a, b in zip(corners, corners[1:] + corners[:1], strict=True))  # fmt: skip
    return board


def test_places_off_a_drawn_outline_are_sifted_out_and_the_same_places_are_found(monkeypatch):
    import pkidl.placement as placement

    def solved(within: float, toward: Edge, inset: float = 8, up: float = 3) -> Solution:
        board = _notched(T1="A", T2="B", R1="A X", R2="B Y", R3="B Z")
        board.place(board["T1"], against=Edge.LEFT, inset=inset * mm)
        board.place(board["R1"], near=board["T1"], within=within * mm, toward=toward)
        # And a part by the slanted corner, with two that look for places round it.
        board.place(board["T2"], against=Edge.RIGHT, inset=8 * mm)
        board.place(board["T2"], against=Edge.BOTTOM, inset=up * mm)
        board.place(board["R2"], near=board["T2"], within=within * mm, toward=Edge.RIGHT)
        board.place(board["R3"], near=board["T2"], within=within * mm)
        return board.solve()

    # Toward the notch there is no board: each place there was tried in full, one at a
    # time, thousands of them. Sifted by their corners, few are.
    tried = []
    clear = placement._Solver._clear
    monkeypatch.setattr(placement._Solver, "_clear",
                        lambda self, *a, **k: tried.append(1) or clear(self, *a, **k))  # fmt: skip
    assert "R1 has no place within 4 mm of T1, toward the right edge" in str(
        solved(4, Edge.RIGHT).problems
    )
    assert len(tried) < 500
    # And what is found is what trying each in turn finds, by the notch and by the slant.
    monkeypatch.setattr(placement, "_FURTHER", Length(0))
    # The parts they are near are moved a step at a time, so that some of the places
    # found are hard against the notch and the slant.
    cases = [(4, Edge.RIGHT, 8, 3), (8, Edge.BOTTOM, 8, 3), (12, Edge.RIGHT, 8, 3)]
    cases += [(3, Edge.RIGHT, 5 + i / 5, 0.5 + i / 5) for i in range(25)]
    cases += [(3, Edge.BOTTOM, 5 + i / 5, 0.5 + i / 5) for i in range(25)]
    for case in cases:
        monkeypatch.setattr(placement, "_SIFT", False)
        plain = solved(*case)
        monkeypatch.setattr(placement, "_SIFT", True)
        assert solved(*case) == plain, case


def test_what_is_fixed_on_the_back_is_not_in_the_way_of_a_place_on_the_front():
    def beside(fixed: str | None, back: bool = True) -> tuple[float, float]:
        board = _board(T1="A", T2="A")
        board.place(board["T1"], centre=True)
        board.place(board["T2"], near=board["T1"], within=3 * mm)
        if fixed is not None:
            board.hole(fixed, (115, 63.4), back=back)  # over that place, clear of T1
        solution = board.solve()
        assert solution.problems == ()
        return _pads(board, solution, "T2")["1"]

    # The nearest place to T1, at the middle of the board, is the one above it.
    assert beside(None) == (115.0, 64.0)
    # A pad fixed there on the back leaves it free on the front; one fixed on the front,
    # or a hole, which is through both faces, does not.
    assert beside("Test:TP") == (115.0, 64.0)
    assert beside("Test:TP", back=False) != (115.0, 64.0)
    assert beside("Mech:Hole") != (115.0, 64.0)


def _no_place(within: float, **said) -> tuple[Board, str]:
    """A resistor with no place within *within* mm of the first pin of a module at the
    middle of the board, and what the solver says of it."""
    board = _board(U1="A B C D E", R1="A X")
    board.place(board["U1"], centre=True, facing=Edge.TOP)
    board.place(board["R1"], near=board["U1"].pin(1), within=within * mm, **said)
    (problem,) = board.solve().problems
    return board, problem.text


def test_the_distance_said_to_be_the_nearest_is_one_that_would_do():
    for within in (0.3, 1.0, 1.7):
        _, text = _no_place(within)
        off = float(text.split("the nearest is ")[1].split(" mm from it")[0])
        assert off > within
        # Asked for at that distance the part has its place, and a step nearer it has not.
        board = _board(U1="A B C D E", R1="A X")
        board.place(board["U1"], centre=True, facing=Edge.TOP)
        board.place(board["R1"], near=board["U1"].pin(1), within=off * mm)
        assert board.solve().problems == ()
        assert "has no place" in _no_place(round(off - 0.1, 1))[1]

    # A nearest place that is not a whole step off is given to the next step up.
    def by_the_notch(within: float) -> tuple[Problem, ...]:
        board = _notched(T1="A", R1="A X")
        board.place(board["T1"], against=Edge.LEFT, inset=8 * mm)
        board.place(board["R1"], near=board["T1"], within=within * mm, toward=Edge.RIGHT)
        return board.solve().problems

    assert ": the nearest is 20.9 mm from it" in by_the_notch(12)[0].text
    assert by_the_notch(20.9) == () and by_the_notch(20.8) != ()


def test_a_part_with_no_place_three_times_as_far_or_10_mm_off_is_said_to_have_none():
    # Toward the top edge of a module that is against it: no place is on that side, so
    # nothing is in the way of one.
    board = _board(U1="A B C D E", R1="A X")
    board.place(board["U1"], against=Edge.TOP, facing=Edge.TOP)
    board.place(board["R1"], near=board["U1"].pin(1), within=1 * mm, toward=Edge.TOP)
    (problem,) = board.solve().problems
    assert problem.text.endswith(": there is none within 10 mm either")
    # Past 10 mm it looks three times as far as was said, and no further than 30 mm.
    # Said 30 mm or more, it has looked as far as it looks, and says no more.
    for within, reach in ((5, 15), (12, 30), (30, None), (40, None)):
        board = _board(U1="A B C D E", R1="A X")
        board.place(board["U1"], against=Edge.TOP, facing=Edge.TOP)
        board.place(board["R1"], near=board["U1"].pin(1), within=within * mm, toward=Edge.TOP)
        (problem,) = board.solve().problems
        if reach is None:
            assert problem.text.endswith(
                "clear of the other parts: with the board's edge in the way"
            )
        else:
            assert f": there is none within {reach} mm either" in problem.text


def test_what_is_most_in_the_way_is_named_the_three_that_take_the_most_places():
    # Round the module's first pin: the module itself, a mounting hole beside it, and a
    # resistor placed there first. A second resistor further off takes fewer places.
    board = _board(U1="A B C D E", R1="A Y", R2="A Z", T1="A")
    board.place(board["U1"], centre=True, facing=Edge.TOP)
    board.hole("Mech:Hole", (109, 65))
    board.place(board["R1"], near=board["U1"].pin(1), within=4 * mm)
    board.place(board["R2"], near=board["U1"].pin(1), within=6 * mm)
    board.place(board["T1"], near=board["U1"].pin(1), within=1 * mm)
    texts = [p.text for p in board.solve().problems if p.parts == ("T1",)]
    assert len(texts) == 1 and texts[0].endswith(
        ": the nearest is 3.5 mm from it, with U1, Hole at (109, 65) and R1 in the way"
    )
    # One thing in the way is named alone.
    assert _no_place(0.3)[1].endswith(": the nearest is 1.8 mm from it, with U1 in the way")


_NEARER = {Edge.TOP: lambda x, y: -y, Edge.BOTTOM: lambda x, y: y,
           Edge.LEFT: lambda x, y: -x, Edge.RIGHT: lambda x, y: x}  # fmt: skip


@pytest.mark.parametrize("face", [Side.FRONT, Side.BACK])
@pytest.mark.parametrize("edge", list(Edge))
@pytest.mark.parametrize("named", list(Edge))
def test_the_side_of_a_part_named_outward_is_the_one_at_the_edge_it_is_against(named, edge, face):
    board = _board(U1="A B C D GND")
    u1 = board["U1"]
    board.annotate(u1, sides={"plug": named})
    board.place(u1, against=edge, outward="plug", side=face)
    solution = board.solve()
    assert solution.ok and solution.poses["U1"].back is (face is Side.BACK)
    # As the footprint is drawn, pads 1 and 4 are its top row, 1 at the left and 4 at
    # the right, and pad 5 is at its bottom. The pads of the side named are the ones
    # nearest the edge, on either face: they are the same pads of the same part.
    near = {n: _NEARER[edge](*xy) for n, xy in _pads(board, solution, "U1").items()}
    if named is Edge.TOP:
        assert near["1"] == pytest.approx(near["4"]) == pytest.approx(max(near.values()))
    elif named is Edge.BOTTOM:
        assert near["5"] == pytest.approx(max(near.values())) and near["5"] > near["1"] + 2
    elif named is Edge.LEFT:
        assert near["1"] == pytest.approx(near["4"] + 8)
    else:
        assert near["4"] == pytest.approx(near["1"] + 8)
    assert not any("turned" in note for note in solution.chosen)


@pytest.mark.parametrize("face", [Side.FRONT, Side.BACK])
@pytest.mark.parametrize("edge", list(Edge))
def test_the_top_of_a_part_outward_is_the_part_facing_that_edge(edge, face):
    def solved(**how) -> Solution:
        board = _board(U1="A B C D GND")
        board.annotate(board["U1"], sides={"top": Edge.TOP})
        board.place(board["U1"], against=edge, side=face, **how)
        return board.solve()

    assert solved(outward="top").poses == solved(facing=edge).poses


def test_a_side_is_named_once_by_a_side_of_the_footprint_and_asked_for_by_its_name():
    board = _board(U1="A B C D GND", U2="A B C D GND", R1="A B")
    u1, u2, r1 = board.parts("U1", "U2", "R1")
    with pytest.raises(LookupError, match=r"U1 has no side 'plug': name it with annotate\(sides="):
        board.place(u1, against=Edge.LEFT, outward="plug")
    board.annotate(u1, sides={"plug": Edge.LEFT})
    # Every part with the footprint has the side, and no other part has.
    statement = board.place(u2, against=Edge.LEFT, outward="plug")
    assert str(statement) == 'place(U2, against=Edge.LEFT, outward="plug")'
    assert statement.data() == {"place": "U2", "against": "left", "outward": "plug"}
    with pytest.raises(LookupError, match="R1 has no side 'plug'"):
        board.place(r1, against=Edge.TOP, outward="plug")
    with pytest.raises(LookupError, match="U1 has no side 'jack': its footprint .* has plug"):
        board.place(u1, against=Edge.LEFT, outward="jack")
    # Said again the same it stays; said to be another side it is refused. A second
    # side named later is had with the first.
    board.annotate(u2, sides={"plug": Edge.LEFT})
    board.annotate(u2, sides={"lid": Edge.TOP})
    assert (u1.side("plug"), u1.side("lid")) == ("left", "top")
    with pytest.raises(ValueError, match="side wing is left, right, top or bottom"):
        board.circuit.annotate(u1.footprint, {}, sides={"wing": "west"})
    with pytest.raises(TypeError, match="a side's name is a word, such as socket"):
        board.circuit.annotate(u1.footprint, {}, sides={"": "left"})
    with pytest.raises(ValueError, match="has a side plug already, the left"):
        board.annotate(u2, sides={"plug": Edge.TOP})
    with pytest.raises(TypeError, match="side plug is a side of the footprint, such as Edge.LEFT"):
        board.annotate(u1, sides={"plug": "left"})  # type: ignore[dict-item]
    # A side goes to the edge the part is against, in the statement that says which.
    with pytest.raises(ValueError, match="outward= says which side of the part is to an edge"):
        place(u1, near=r1, within=3 * mm, outward="plug")
    with pytest.raises(TypeError, match="outward= takes the name of a side"):
        place(u1, against=Edge.LEFT, outward=Edge.LEFT)  # type: ignore[arg-type]


def test_a_part_said_to_be_two_ways_round_is_reported_with_both_statements():
    board = _board(U1="A B C D GND")
    u1 = board["U1"]
    board.annotate(u1, sides={"plug": Edge.LEFT})
    board.place(u1, against=Edge.LEFT, outward="plug")
    board.place(u1, facing=Edge.LEFT)
    line = _line_no() - 1
    solution = board.solve()
    assert _told(solution) == [
        "U1 is turned 2 ways by what is said of it: 0 degrees and 90 degrees "
        f"({HERE}:{line - 1}, {HERE}:{line})"
    ]
    assert solution.poses["U1"].rot == 0  # as it was said first
    # Said two ways that are one way, it is no problem.
    board = _board(U1="A B C D GND")
    board.annotate(board["U1"], sides={"plug": Edge.LEFT})
    board.place(board["U1"], against=Edge.LEFT, outward="plug")
    board.place(board["U1"], facing=Edge.TOP)
    assert board.solve().ok


def test_a_part_whose_way_round_matters_is_never_turned_by_choice():
    def solved(mark: dict, **how) -> Solution:
        board = _board(U1="A B C D GND", U2="A B C D GND", R1="A B")
        u1, u2, r1 = board.parts("U1", "U2", "R1")
        board.annotate(u1, **mark)
        board.place(u1, against=Edge.TOP, **how)
        board.place(u2, centre=True, facing=Edge.TOP)
        board.place(r1, against=Edge.BOTTOM)
        return board.solve()

    line = _line_no() - 5
    unsaid = (f"U1's way round matters and nothing says it: give facing= an edge, or outward= "
              f"a side of it ({HERE}:{line})")  # fmt: skip
    # Unmarked, the solver turns it as it likes, and says which way it chose.
    assert solved({}).ok and any(note.startswith("U1: turned") for note in solved({}).chosen)
    # Marked, with nothing said: a problem, of the part that has no facing, not of the
    # one with the same footprint that has, nor of a part of another footprint.
    assert _told(solved({"oriented": True})) == [unsaid]
    assert solved({"oriented": True}, facing=Edge.TOP).ok
    # The word says the part has a way round, and not which.
    assert solved({"oriented": True}, facing=Edge.LEFT).ok
    # A part with a side named is such a part, whether or not the side is asked for.
    assert _told(solved({"sides": {"plug": Edge.LEFT}})) == [unsaid]
    assert solved({"sides": {"plug": Edge.LEFT}}, outward="plug").ok
    assert solved({"sides": {"plug": Edge.LEFT}}, facing=Edge.LEFT).ok
    with pytest.raises(TypeError, match="oriented= takes True"):
        solved({"oriented": "yes"})


def test_only_the_part_marked_has_to_say_its_way_round_not_others_with_its_footprint():
    def solved(**mark) -> Solution:
        board = _board(U1="A B C D GND", U2="A B C D GND", R1="A B")
        u1, u2, r1 = board.parts("U1", "U2", "R1")
        board.annotate(u1, **mark)
        board.place(u1, against=Edge.TOP, facing=Edge.TOP)
        board.place(u2, against=Edge.BOTTOM)  # its way round is left to the solver
        board.place(r1, centre=True)
        return board.solve()

    for mark in ({"oriented": True}, {"sides": {"plug": Edge.LEFT}}):
        solution = solved(**mark)
        assert solution.ok and any(note.startswith("U2: turned") for note in solution.chosen)
        assert solution.poses == solved().poses
    # The side is the footprint's, and the other part may ask for it by its name.
    board = _board(U1="A B C D GND", U2="A B C D GND")
    board.annotate(board["U1"], sides={"plug": Edge.LEFT})
    board.place(board["U1"], against=Edge.TOP, outward="plug")
    board.place(board["U2"], against=Edge.BOTTOM, outward="plug")
    assert board.solve().ok
    # Marked itself, it has to say.
    board.annotate(board["U2"], oriented=True)
    assert board.solve().ok
    board = _board(U1="A B C D GND", U2="A B C D GND")
    board.annotate(board["U1"], sides={"plug": Edge.LEFT})
    board.annotate(board["U2"], oriented=True)
    board.place(board["U1"], against=Edge.TOP, outward="plug")
    board.place(board["U2"], against=Edge.BOTTOM)
    assert [p.parts for p in board.solve().problems] == [("U2",)]


def test_a_part_in_a_row_whose_way_round_matters_has_to_be_told_it_too():
    def solved(facing: bool) -> Solution:
        board = _board(U1="A B C D GND", U2="A B C D GND")
        digits = board.parts("U1", "U2")
        for digit in digits:
            board.annotate(digit, oriented=True)
        board.row(digits, along=Edge.TOP)
        for digit in digits if facing else ():
            board.place(digit, facing=Edge.TOP)
        return board.solve()

    assert [p.parts for p in solved(False).problems] == [("U1",), ("U2",)]
    assert all("way round matters" in p.text for p in solved(False).problems)
    assert solved(True).ok


def _span(board: Board, solution: Solution, ref: str, edge: Edge) -> tuple[float, float]:
    """How far along *edge*, from its top end or its left end, *ref*'s outline starts
    and ends."""
    pose = solution.poses[ref]
    x0, y0, x1, y1 = (v / 1_000_000 for v in _shape(board.library[board[ref].footprint]).box)
    # Turned counter-clockwise as the front shows it, y down the board.
    x0, y0, x1, y1 = {0: (x0, y0, x1, y1), 90: (y0, -x1, y1, -x0), 180: (-x1, -y1, -x0, -y0),
                      270: (-y1, x0, -y0, x1)}[int(pose.rot)]  # fmt: skip
    if edge in (Edge.LEFT, Edge.RIGHT):
        return pose.y.mm + y0 - 50, pose.y.mm + y1 - 50
    return pose.x.mm + x0 - 100, pose.x.mm + x1 - 100


def _middle(board: Board, solution: Solution, ref: str, edge: Edge) -> float:
    start, end = _span(board, solution, ref, edge)
    return (start + end) / 2


@pytest.mark.parametrize("edge", list(Edge))
@pytest.mark.parametrize(("along", "at"), [(1 / 3, 10), (0.5, 15), (0.9, 27), (12 * mm, 12),
                                           ("4.5 mm", 4.5)])  # fmt: skip
def test_a_part_against_an_edge_is_as_far_along_it_as_is_said(edge, along, at):
    # The board is 30 mm each way: a share of an edge is that share of 30 mm, from the
    # top end of the left and right edges and the left end of the top and bottom.
    board = _board(R1="A B", U1="A B C D E")
    for part in board.parts("R1", "U1"):
        board.place(part, against=edge, along=along)
    solution = board.solve()
    assert solution.poses.keys() == {"R1", "U1"}  # both, though at one place they overlap
    for ref in ("R1", "U1"):
        assert _middle(board, solution, ref, edge) == pytest.approx(at, abs=1e-6)
    assert not any("centred" in note for note in solution.chosen)
    # And against the edge as it was: with nothing said of where along, centred.
    plain = _board(R1="A B")
    plain.place(plain["R1"], against=edge)
    centred = plain.solve()
    assert _middle(plain, centred, "R1", edge) == pytest.approx(15)
    across = (lambda p: p.x.mm) if edge in (Edge.LEFT, Edge.RIGHT) else (lambda p: p.y.mm)
    assert across(solution.poses["R1"]) == across(centred.poses["R1"])


def test_along_an_edge_is_one_place_and_what_else_says_where_has_to_agree():
    board = _board(T1="A")
    t1 = board["T1"]
    board.place(t1, against=Edge.LEFT, along=1 / 3)
    board.place(t1, against=Edge.LEFT, along=1 / 2)
    line = _line_no() - 1
    assert _told(board.solve()) == [
        f"T1: place along the left edge is 0.3333333333333333 ({HERE}:{line - 1}) and 0.5 "
        f"({HERE}:{line})"
    ]
    # A second edge makes a corner, which is another place along the first.
    board = _board(T1="A")
    board.place(board["T1"], against=Edge.LEFT, along=1 / 3)
    board.place(board["T1"], against=Edge.TOP)
    (problem,) = board.solve().problems
    assert problem.text == "T1 is put in two places 9.5 mm apart along the board"
    # Off the end of the edge it does not fit, and is said not to.
    board = _board(T1="A")
    board.place(board["T1"], against=Edge.LEFT, along=0.0)
    (problem,) = board.solve().problems
    assert problem.text == "T1 does not fit on the board: it reaches 0.5 mm past the top edge"


@pytest.mark.parametrize("edge", list(Edge))
def test_a_part_after_or_before_another_along_an_edge_is_next_to_it_on_that_side(edge):
    def solved(**how) -> tuple[Board, Solution]:
        board = _board(U1="A B C D E", R1="A B")
        beside: dict[str, Any] = {k: board["U1"] for k in how}
        board.place(board["R1"], against=edge, **beside)
        board.place(board["U1"], centre=True, facing=Edge.TOP)  # said after, placed first
        return board, board.solve()

    board, solution = solved(after=True)
    assert solution.ok and f"R1: after U1 along the {edge.value} edge" in solution.chosen
    # The resistor lies along the edge, 3.6 mm long: its near end where the module's
    # outline stops along the edge, as near as two parts may be.
    start, end = _span(board, solution, "U1", edge)
    assert 5 < start < end < 25
    assert _span(board, solution, "R1", edge) == pytest.approx((end, end + 3.6))
    board, solution = solved(before=True)
    assert solution.ok and f"R1: before U1 along the {edge.value} edge" in solution.chosen
    assert _span(board, solution, "R1", edge) == pytest.approx((start - 3.6, start))


def test_after_one_part_and_before_another_is_between_them_and_past_what_is_in_the_way():
    board = _board(T1="A", T2="B", T3="C", R1="A B")
    t1, t2, t3, r1 = board.parts("T1", "T2", "T3", "R1")
    board.place(t1, against=Edge.LEFT, along=5 * mm)
    board.place(t2, against=Edge.LEFT, along=20 * mm)
    board.place(t3, against=Edge.LEFT, after=t1)
    board.place(r1, against=Edge.LEFT, after=t1, before=t2)
    solution = board.solve()
    assert solution.ok
    assert "R1: after T1 and before T2 along the left edge" in solution.chosen
    # The resistor is placed first and is hard after T1, from 5.5 to 9.1 mm; T3, after
    # T1 as well, is the next clear place past the resistor.
    assert _span(board, solution, "R1", Edge.LEFT) == pytest.approx((5.5, 9.1))
    assert _span(board, solution, "T3", Edge.LEFT) == pytest.approx((9.1, 10.1))
    # With no room between them it has no place, and is told so.
    board = _board(T1="A", T2="B", R1="A B")
    t1, t2, r1 = board.parts("T1", "T2", "R1")
    board.place(t1, against=Edge.LEFT, along=5 * mm)
    board.place(t2, against=Edge.LEFT, along=8 * mm)
    board.place(r1, against=Edge.LEFT, after=t1, before=t2)
    line = _line_no() - 1
    solution = board.solve()
    assert _told(solution) == [
        "R1 has no place against the left edge after T1 and before T2 that is on the board "
        f"and clear of the other parts ({HERE}:{line})"
    ]
    assert "R1" not in solution.poses
    # After a part that has no place of its own, it has none either.
    board = _board(T1="A", T2="B")
    board.place(board["T1"], near=board["T2"], within=1 * mm)
    board.place(board["T2"], against=Edge.TOP, after=board["T1"])
    assert "T2 is placed by T1, which is placed by it in turn" in str(board.solve().problems)
    board = _board(K1="A B", T1="A", T2="B")
    board.place(board["K1"], centre=True)
    board.place(board["T1"], near=board["K1"], within=0.1 * mm)  # inside the sensor
    board.place(board["T2"], against=Edge.TOP, after=board["T1"])
    solution = board.solve()
    assert [p.text.split(":")[0] for p in solution.problems if p.parts == ("T2",)] == [
        "T2 is placed by T1, which is not placed"
    ]
    assert solution.poses.keys() == {"K1"}


def test_a_part_put_somewhere_along_an_edge_by_a_corner_is_held_to_after_and_before():
    def solved(**how) -> Solution:
        board = _board(T1="A", T2="B")
        board.place(board["T1"], against=Edge.LEFT)
        beside: dict[str, Any] = {k: board["T1"] for k in how}
        board.place(board["T2"], against=Edge.LEFT, **beside)
        board.place(board["T2"], against=Edge.TOP)  # the top left corner
        return board.solve()

    assert solved(before=True).ok
    (problem,) = solved(after=True).problems
    assert problem.text == "T2 is not after T1 along the left edge where it is put"
    assert problem.parts == ("T2",) and len(problem.statements) == 2


def test_where_along_an_edge_is_said_with_the_edge_and_one_way():
    board = _board(T1="A", T2="B")
    t1, t2 = board.parts("T1", "T2")
    statement = place(t1, against=Edge.RIGHT, after=t2)
    assert str(statement) == "place(T1, against=Edge.RIGHT, after=T2)"
    assert statement.data() == {"place": "T1", "against": "right", "after": "T2"}
    assert statement.mentions() == (t1, t2)
    assert place(t1, against=Edge.TOP, along=0.25).data() == {
        "place": "T1", "against": "top", "along": 0.25,
    }  # fmt: skip
    assert str(place(t1, against=Edge.TOP, along=12 * mm)) == (
        "place(T1, against=Edge.TOP, along=12 mm)"
    )
    # A share written as a fraction is the share, and either end of the edge is one.
    third = place(t1, against=Edge.TOP, along=Fraction(1, 3))
    assert third.along == pytest.approx(1 / 3) and type(third.along) is float
    assert third == place(t1, against=Edge.TOP, along=1 / 3)
    assert type(place(t1, against=Edge.TOP, along=1).along) is float
    assert (
        place(t1, against=Edge.TOP, along=0).along,
        place(t1, against=Edge.TOP, along=1).along,
    ) == (0.0, 1.0)
    for how, error, said in [
        ({"along": 0.5}, ValueError, "along= says where along an edge the part is: give against="),
        ({"after": t2}, ValueError, "after= says where along an edge the part is: give against="),
        ({"near": t2, "within": 1 * mm, "before": t2}, ValueError, "before= says where along"),
        ({"against": Edge.TOP, "along": 0.5, "after": t2}, ValueError, "give one"),
        ({"against": Edge.TOP, "along": 1.5}, ValueError, "a share of the edge, from 0 to 1"),
        ({"against": Edge.TOP, "along": -0.1}, ValueError, "a share of the edge, from 0 to 1"),
        ({"against": Edge.TOP, "along": -1 * mm}, ValueError, "is off the edge"),
        ({"against": Edge.TOP, "along": True}, TypeError, "along= takes a share of the edge"),
        ({"against": Edge.TOP, "along": float("nan")}, ValueError, "a share of the edge"),
        ({"against": Edge.TOP, "along": 12}, ValueError, "a distance has its unit: 12 \\* mm"),
        ({"against": Edge.TOP, "along": Edge.LEFT}, TypeError, "along= takes a share"),
        ({"against": Edge.TOP, "after": t1}, ValueError, "after= T1 is the part itself"),
        ({"against": Edge.TOP, "after": "T2"}, TypeError, "after= takes a part"),
        ({"against": Edge.TOP, "after": t2, "before": t2}, ValueError, "both after and before"),
    ]:
        with pytest.raises(error, match=said):
            place(t1, **how)


def test_what_is_said_of_after_and_before_in_two_statements_is_all_held():
    def solved(first: float, second: float, **how: str) -> tuple[Board, Solution]:
        board = _board(T1="A", T2="B", R1="A B")
        t1, t2, r1 = board.parts("T1", "T2", "R1")
        board.place(t1, against=Edge.LEFT, along=first * mm)
        board.place(t2, against=Edge.LEFT, along=second * mm)
        for word, other in how.items():
            beside: dict[str, Any] = {word: board[other]}
            board.place(r1, against=Edge.LEFT, **beside)
        return board, board.solve()

    # After one part in one statement and before another in the next: between them,
    # and with no room between them no place, as if one statement had said both.
    board, solution = solved(5, 20, after="T1", before="T2")
    assert solution.ok and _span(board, solution, "R1", Edge.LEFT) == pytest.approx((5.5, 9.1))
    board, solution = solved(5, 7, after="T1", before="T2")
    assert [p.text.split(" that is")[0] for p in solution.problems] == [
        "R1 has no place against the left edge after T1 and before T2"
    ]
    assert len(solution.problems[0].statements) == 2 and "R1" not in solution.poses


def test_after_two_parts_is_after_the_further_of_them():
    board = _board(T1="A", T2="B", R1="A B")
    t1, t2, r1 = board.parts("T1", "T2", "R1")
    board.place(t1, against=Edge.LEFT, along=5 * mm)
    board.place(t2, against=Edge.LEFT, along=20 * mm)
    board.place(r1, against=Edge.LEFT, after=t1)
    board.place(r1, against=Edge.LEFT, after=t2)
    solution = board.solve()
    assert solution.ok and _span(board, solution, "R1", Edge.LEFT) == pytest.approx((20.5, 24.1))
    assert "R1: after T1 and after T2 along the left edge" in solution.chosen
    # Whichever is which; and before two parts is before the nearer end of them.
    for words, at in ((("after", "after"), (20.5, 24.1)), (("before", "before"), (0.9, 4.5))):
        for first, second in (("T1", "T2"), ("T2", "T1")):
            board = _board(T1="A", T2="B", R1="A B")
            board.place(board[first], against=Edge.LEFT, along=5 * mm)
            board.place(board[second], against=Edge.LEFT, along=20 * mm)
            for word, other in zip(words, (first, second), strict=True):
                beside: dict[str, Any] = {word: board[other]}
                board.place(board["R1"], against=Edge.LEFT, **beside)
            solution = board.solve()
            assert solution.ok, (words, first)
            assert _span(board, solution, "R1", Edge.LEFT) == pytest.approx(at)


def test_a_part_looked_for_along_an_edge_is_placed_after_those_whose_place_is_given():
    # Whatever the parts are called: the one that looks is clear of the ones that are
    # put, and was on top of T5 when it was placed before it by its name.
    board = _board(T1="A", T5="B", R1="A B")
    t1, t5, r1 = board.parts("T1", "T5", "R1")
    board.place(t1, against=Edge.LEFT, along=5 * mm)
    board.place(t5, against=Edge.LEFT, along=7 * mm)
    board.place(r1, against=Edge.LEFT, after=t1)
    solution = board.solve()
    assert solution.ok and _span(board, solution, "R1", Edge.LEFT) == pytest.approx((7.5, 11.1))
    # And one that looks back from a part: clear of T7, which it sorts before and
    # was ready to be placed before, once T5 was.
    board = _board(T7="A", T5="B", R1="A B")
    t1, t5, r1 = board.parts("T7", "T5", "R1")
    board.place(t1, against=Edge.LEFT, along=5 * mm)
    board.place(t5, against=Edge.LEFT, along=7 * mm)
    board.place(r1, against=Edge.LEFT, before=t5)
    solution = board.solve()
    assert solution.ok and _span(board, solution, "R1", Edge.LEFT) == pytest.approx((0.9, 4.5))


def test_a_part_free_to_turn_is_turned_the_way_that_has_a_place_along_the_edge():
    def solved(second: float, first: str = "A", last: str = "B") -> tuple[Board, Solution]:
        board = _ruled(T1=first, T2=last, Q1="A B")
        t1, t2, q1 = board.parts("T1", "T2", "Q1")
        board.place(t1, against=Edge.LEFT, along=5 * mm)
        board.place(t2, against=Edge.LEFT, along=second * mm)
        board.place(q1, against=Edge.LEFT, after=t1, before=t2)
        return board, board.solve()

    # A part 3 mm square in a gap of 3 mm, on a board whose rules keep pads of different
    # nets apart: it fits some ways round and not others, and is turned a way it fits.
    board, solution = solved(9)
    assert solution.ok and _span(board, solution, "Q1", Edge.LEFT) == pytest.approx((5.5, 8.5))
    # With the nets the other way about, the way that has no place is the last tried:
    # nothing of it is left in what is said.
    board, solution = solved(9, "B", "A")
    assert solution.ok and solution.poses["Q1"].rot == 90
    # Where no way round has a place it is said once, and nothing is said of where
    # the part went, for it went nowhere.
    board, solution = solved(7)
    assert len(solution.problems) == 1 and "Q1" not in solution.poses
    assert not any(note.startswith("Q1") for note in solution.chosen)


def test_the_place_found_along_an_edge_is_clear_of_all_a_place_has_to_be_clear_of():
    def beside(make=_board, hole: tuple | None = None, back: bool = False, **nets: str):
        board = make(T1="A", T2=nets.get("T2", "B"))
        board.place(board["T1"], against=Edge.LEFT, along=5 * mm)
        if hole is not None:
            board.hole(*hole, back=back)
        board.place(board["T2"], against=Edge.LEFT, after=board["T1"])
        return _span(board, board.solve(), "T2", Edge.LEFT)[0]

    assert beside() == pytest.approx(5.5)  # touching, with no rules
    # The board's rules keep pads of different nets 0.2 mm apart, and not pads of one.
    assert beside(_ruled) == pytest.approx(5.7)
    assert beside(_ruled, T2="A") == pytest.approx(5.5)
    # A hole is gone past; a pad fixed on the back only is not in a front part's way.
    assert beside(hole=("Mech:Hole", (100.5, 56.5))) > 6.5
    assert beside(hole=("Test:TP", (100.5, 56.5)), back=True) == pytest.approx(5.5)
    assert beside(hole=("Test:TP", (100.5, 56.5))) == pytest.approx(7)

    def behind(ref: str, nets: str, **how: Any) -> float:
        board = _board(T1="A", **{ref: nets})
        board.place(board["T1"], against=Edge.LEFT, along=5 * mm)
        board.hole("Test:TP", (100.5, 56.5), back=True)
        board.place(board[ref], against=Edge.LEFT, after=board["T1"], **how)
        return _span(board, board.solve(), ref, Edge.LEFT)[0]

    # That pad on the back is in the way of a part on the back, and of one with holes.
    assert behind("T2", "B", side="back") == pytest.approx(7)
    assert behind("P1", "B C") == pytest.approx(7)
    # An area kept clear is gone past too.
    board = _board(U1="A B C D E", T1="A", T2="B")
    u1, t1, t2 = board.parts("U1", "T1", "T2")
    (keep,) = board.annotate(t1, keep=((-0.5 * mm, 0.5 * mm), (0.5 * mm, 3 * mm)))
    board.keepout(keep, copper=True)
    board.place(t1, against=Edge.LEFT, along=5 * mm)
    board.place(t2, against=Edge.LEFT, after=t1)
    assert _span(board, board.solve(), "T2", Edge.LEFT)[0] == pytest.approx(8)
    del u1


def test_before_a_part_is_looked_for_back_from_it_past_what_is_in_the_way():
    board = _board(T1="A", T2="B", T3="C")
    t1, t2, t3 = board.parts("T1", "T2", "T3")
    board.place(t1, against=Edge.LEFT, along=20 * mm)
    board.place(t2, against=Edge.LEFT, along=19 * mm)  # hard before it already
    board.place(t3, against=Edge.LEFT, before=t1)
    solution = board.solve()
    assert solution.ok and _span(board, solution, "T3", Edge.LEFT) == pytest.approx((17.5, 18.5))


def test_a_gap_that_is_just_the_parts_size_and_off_the_grid_is_found():
    board = _board(T1="A", T2="B", T3="C", T5="D")
    t1, t2, t3, t5 = board.parts("T1", "T2", "T3", "T5")
    board.place(t1, against=Edge.LEFT, along=5 * mm)
    board.place(t2, against=Edge.LEFT, along=6.025 * mm)
    board.place(t3, against=Edge.LEFT, along=8.025 * mm)
    board.place(t5, against=Edge.LEFT, after=t1, before=t3)
    solution = board.solve()
    assert solution.ok
    assert _span(board, solution, "T5", Edge.LEFT) == pytest.approx((6.525, 7.525))
    # And one against something fixed on the board, not a part.
    board = _board(T1="A", T3="C", T5="D")
    t1, t3, t5 = board.parts("T1", "T3", "T5")
    board.place(t1, against=Edge.LEFT, along=5 * mm)
    board.hole("Test:TP", (100.5, 56.025))
    board.place(t3, against=Edge.LEFT, along=8.025 * mm)
    board.place(t5, against=Edge.LEFT, after=t1, before=t3)
    solution = board.solve()
    assert solution.ok
    assert _span(board, solution, "T5", Edge.LEFT) == pytest.approx((6.525, 7.525))


def test_a_part_with_no_place_any_way_round_leaves_what_was_said_of_its_row_and_not_of_it():
    # A row at a pitch that does not fit what a hole leaves clear of its edge: neither
    # header is placed, and the row still says how much of the edge it had.
    board = _board(P1="A B C D", P2="A B C D")
    board.hole("Mech:Hole", (104, 51.5))
    board.row(board.parts("P1", "P2"), along=Edge.TOP, pitch=14 * mm)
    solution = board.solve()
    assert solution.poses == {} and solution.problems
    assert (
        "row(P1, P2, along=Edge.TOP, pitch=14 mm): over the 25 mm of the top edge that is "
        "clear, of 30 mm"
    ) in solution.chosen
    assert all(note.startswith("row(") for note in solution.chosen)
    # A part against the top edge and the bottom is in two places down the board and is
    # not placed: nothing is said of where across the board it was centred.
    board = _board(T1="A")
    board.place(board["T1"], against=Edge.TOP)
    board.place(board["T1"], against=Edge.BOTTOM)
    solution = board.solve()
    assert solution.poses == {} and len(solution.problems) == 1 and solution.chosen == ()


def _box_of(board: Board, solution: Solution, ref: str) -> tuple[float, float, float, float]:
    """*ref*'s outline on the board: left, top, right and bottom, from the board's top
    left corner."""
    (x0, x1), (y0, y1) = (_span(board, solution, ref, edge) for edge in (Edge.TOP, Edge.LEFT))
    return x0, y0, x1, y1


@pytest.mark.parametrize(("edge", "share", "room"), [
    (Edge.LEFT, 0.3, (0, 0, 9, 30)), (Edge.RIGHT, 0.5, (15, 0, 30, 30)),
    (Edge.TOP, 0.4, (0, 0, 30, 12)), (Edge.BOTTOM, Fraction(1, 4), (0, 22.5, 30, 30)),
])  # fmt: skip
def test_a_part_inside_an_area_looks_for_its_place_there(edge, share, room):
    # The board is 30 mm each way and the module is at its middle. A resistor by its
    # first pin, left to itself, is 1.8 mm from the pin, in none of these areas.
    def solved(within: float, held: bool) -> tuple[Board, Solution]:
        board = _board(U1="A B C D E", R1="A X")
        board.place(board["U1"], centre=True, facing=Edge.TOP)
        board.place(board["R1"], near=board["U1"].pin(1), within=within * mm)
        if held:
            board.inside(board.area(edge, share=share), [board["R1"]])
        return board, board.solve()

    board, free = solved(20, False)
    x0, y0, x1, y1 = _box_of(board, free, "R1")
    assert not (room[0] <= x0 and room[1] <= y0 and x1 <= room[2] and y1 <= room[3])
    board, solution = solved(20, True)
    assert solution.ok
    x0, y0, x1, y1 = _box_of(board, solution, "R1")
    assert room[0] <= x0 + 1e-6 and room[1] <= y0 + 1e-6
    assert x1 <= room[2] + 1e-6 and y1 <= room[3] + 1e-6
    # As near the pin as the area lets it be: hard against the area's side.
    assert min(abs(x0 - room[0]), abs(y0 - room[1]), abs(x1 - room[2]), abs(y1 - room[3])) < 0.11


def test_a_part_with_no_place_inside_its_area_is_told_the_area_is_in_the_way():
    board = _board(U1="A B C D E", R1="A X")
    board.place(board["U1"], centre=True, facing=Edge.TOP)
    near = board.place(board["R1"], near=board["U1"].pin(1), within=4 * mm)
    held = board.inside(board.area(Edge.BOTTOM, share=1 / 4), [board["R1"]])
    (problem,) = board.solve().problems
    assert problem.text == (
        "R1 has no place within 4 mm of U1.1, inside area(Edge.BOTTOM, share=0.25), that is on "
        "the front of the board and clear of the other parts: the nearest is 8.3 mm from it, "
        "with the edge of its area in the way"
    )
    assert problem.statements == (near, held)
    # Given that distance it has its place, and it is in the area.
    board = _board(U1="A B C D E", R1="A X")
    board.place(board["U1"], centre=True, facing=Edge.TOP)
    board.place(board["R1"], near=board["U1"].pin(1), within=8.3 * mm)
    board.inside(board.area(Edge.BOTTOM, share=1 / 4), [board["R1"]])
    solution = board.solve()
    assert solution.ok and _box_of(board, solution, "R1")[1] >= 22.5 - 1e-6


def test_a_part_whose_place_is_given_outside_its_area_is_said_to_be_outside_it():
    board = _board(U1="A B C D E", T1="A")
    u1, t1 = board.parts("U1", "T1")
    board.place(u1, centre=True, facing=Edge.TOP)
    board.place(t1, against=Edge.LEFT, along=20 * mm)
    corner = board.area(box=((0 * mm, 0 * mm), ("10 mm", 10 * mm)))
    board.inside(corner, [u1, t1])
    line = _line_no() - 1
    assert str(corner) == "area(box=((0 mm, 0 mm), (10 mm, 10 mm)))"
    assert _told(board.solve()) == [
        "T1 is not inside area(box=((0 mm, 0 mm), (10 mm, 10 mm))): it reaches 10.5 mm past "
        f"its bottom side ({HERE}:{line}, {HERE}:{line - 2})",
        "U1 is not inside area(box=((0 mm, 0 mm), (10 mm, 10 mm))): it reaches 10 mm past its "
        f"right side ({HERE}:{line}, {HERE}:{line - 3})",
    ]
    # One that looks for its place along an edge looks inside its area.
    board = _board(T1="A", T2="B")
    t1, t2 = board.parts("T1", "T2")
    board.place(t1, against=Edge.LEFT, along=5 * mm)
    board.place(t2, against=Edge.LEFT, after=t1)
    board.inside(board.area(Edge.BOTTOM, share=1 / 2), [t2])
    solution = board.solve()
    assert solution.ok and _span(board, solution, "T2", Edge.LEFT) == pytest.approx((15, 16))


def test_a_part_in_two_areas_is_in_both(monkeypatch):
    def solved() -> tuple[Board, Solution]:
        board = _board(U1="A B C D E", R1="A X")
        board.place(board["U1"], centre=True, facing=Edge.TOP)
        board.place(board["R1"], near=board["U1"].pin(1), within=14 * mm)
        board.inside(board.area(Edge.LEFT, share=1 / 3), [board["R1"]])
        board.inside(board.area(Edge.BOTTOM, share=1 / 3), [board["R1"]])
        return board, board.solve()

    board, solution = solved()
    x0, y0, x1, y1 = _box_of(board, solution, "R1")
    assert solution.ok and x1 <= 10 + 1e-6 and y0 >= 20 - 1e-6
    # Each place is held to them when it is tried in full, not only when places are
    # sifted: trying each in turn finds the same one.
    monkeypatch.setattr("pkidl.placement._SIFT", False)
    assert solved()[1] == solution


def test_an_area_is_an_edge_and_a_share_or_a_box_and_takes_parts():
    board = _board(T1="A", T2="B")
    t1, t2 = board.parts("T1", "T2")
    third = area(Edge.LEFT, share=Fraction(1, 3))
    assert third == board.area(Edge.LEFT, share=1 / 3)
    assert str(third) == "area(Edge.LEFT, share=0.3333333333333333)"
    assert area(box=((30 * mm, 4 * mm), (1 * mm, "2 mm"))) == area(
        box=((1 * mm, 2 * mm), (30 * mm, 4 * mm))
    )
    statement = inside(third, [t2, t1, t2])
    assert str(statement) == "inside(area(Edge.LEFT, share=0.3333333333333333), T1, T2)"
    assert statement.mentions() == (t1, t2)
    assert statement.data() == {"inside": {"edge": "left", "share": 1 / 3}, "parts": ["T1", "T2"]}
    corner = inside(area(box=((1 * mm, 2 * mm), (30 * mm, 4 * mm))), [t1])
    assert corner.data() == {
        "inside": {"box": [1_000_000, 2_000_000, 30_000_000, 4_000_000]}, "parts": ["T1"]
    }  # fmt: skip
    assert board.add(statement) == (statement,)
    wrong: Any = "left"
    one: Any = t1
    flat: Any = (0 * mm, 0 * mm, 30 * mm, 40 * mm)
    zero = (0 * mm, 0 * mm)
    cases: list[tuple[Any, type, str]] = [
        (lambda: area(), ValueError, "an edge and a share of the board from it, or a box="),
        (lambda: area(Edge.LEFT, share=0.5, box=(zero, (1 * mm, 1 * mm))), ValueError,
         "one of them"),
        (lambda: area(share=0.5, box=(zero, (1 * mm, 1 * mm))), ValueError, "one of them"),
        (lambda: area(box=flat), TypeError, "box= is two opposite corners, as in box="),
        (lambda: area(box=(zero, wrong)), TypeError, "box= is two opposite corners, as in box="),
        (lambda: area(Edge.LEFT), TypeError, "share= is how much of the board from that edge"),
        (lambda: area(Edge.LEFT, share=True), TypeError, "share= is how much"),
        (lambda: area(Edge.LEFT, share=0), ValueError, "more than 0 and no more than 1"),
        (lambda: area(Edge.LEFT, share=1.5), ValueError, "more than 0 and no more than 1"),
        (lambda: area(wrong, share=0.5), TypeError, "area\\(\\) takes an edge"),
        (lambda: area(box=((1 * mm, 1 * mm), (1 * mm, 5 * mm))), ValueError, "with room between"),
        (lambda: area(box=((-1 * mm, 1 * mm), (3 * mm, 5 * mm))), ValueError, "top left"),
        (lambda: inside(wrong, [t1]), TypeError, "inside\\(\\) takes an area of the board"),
        (lambda: inside(third, []), TypeError, "takes the parts that go inside it"),
        (lambda: inside(third, [wrong]), TypeError, "takes the parts that go inside it"),
        (lambda: inside(third, one), TypeError,
         "takes its parts together, as in "
         "inside\\(area\\(Edge.LEFT, share=0.3333333333333333\\), \\[T1\\]\\)"),
    ]  # fmt: skip
    for make, error, said in cases:
        with pytest.raises(error, match=said):
            make()


def test_a_part_near_something_keeps_the_least_distance_said_as_well_as_the_most():
    def solved(**how) -> tuple[Board, Solution]:
        board = _board(U1="A B C D E", R1="A A")
        board.place(board["U1"], centre=True, facing=Edge.TOP)
        board.place(board["R1"], near=board["U1"].pin(1), within=6 * mm, **how)
        return board, board.solve()

    board, near = solved()
    assert any(note.startswith("R1: 1.8 mm from U1.1") for note in near.chosen)
    board, solution = solved(at_least=3 * mm)
    assert solution.ok
    pin = _pads(board, solution, "U1")["1"]
    # Both the resistor's pads are on the pin's net, and neither is nearer it than said.
    apart = sorted(math.dist(pin, at) for at in _pads(board, solution, "R1").values())
    assert apart[0] == pytest.approx(3) and apart[1] > 3
    assert any(note.startswith("R1: 3 mm from U1.1") for note in solution.chosen)
    # With no place between the least and the most it is told both.
    board = _board(U1="A B C D E", R1="A A")
    board.place(board["U1"], centre=True, facing=Edge.TOP)
    board.place(board["R1"], near=board["U1"].pin(1), within=2 * mm, at_least=1.95 * mm,
                toward=Edge.TOP)  # fmt: skip
    (problem,) = board.solve().problems
    assert problem.text.startswith(
        "R1 has no place within 2 mm of U1.1, at least 1.95 mm from it, toward the top edge, "
        "that is on the front of the board and clear of the other parts"
    )
    u1, r1 = board.parts("U1", "R1")
    statement = place(r1, near=u1, within=6 * mm, at_least="2 mm")
    assert str(statement) == "place(R1, near=U1, within=6 mm, at_least=2 mm)"
    for how, said in [
        ({"against": Edge.TOP, "at_least": 1 * mm}, "at_least= is how far at the least"),
        ({"near": u1, "within": 3 * mm, "at_least": 3 * mm}, "less than within= 3 mm"),
        ({"near": u1, "within": 3 * mm, "at_least": 0 * mm}, "more than nothing"),
    ]:
        with pytest.raises(ValueError, match=said):
            place(r1, **how)


@pytest.mark.parametrize("edge", [Edge.LEFT, Edge.RIGHT, Edge.TOP, Edge.BOTTOM])
def test_a_share_of_1_is_the_whole_board(edge):
    whole = area(edge, share=1)
    assert str(whole) == f"area({edge}, share=1)"
    assert whole.within((100, 50, 140, 70)) == (100, 50, 140, 70)


def test_two_areas_that_are_not_the_same_read_differently_and_have_one_order():
    board = _board(T1="A")
    t1 = board["T1"]
    less, more = area(Edge.LEFT, share=0.3331), area(Edge.LEFT, share=0.3334)
    assert less != more
    assert (str(less), str(more)) == (
        "area(Edge.LEFT, share=0.3331)", "area(Edge.LEFT, share=0.3334)"
    )  # fmt: skip
    # Written on one line, they are in the order of what they say, whichever was added
    # first.
    a, b = inside(less, [t1]), inside(more, [t1])
    assert a.source == b.source and a.data() != b.data()
    assert canonical([a, b]) == canonical([b, a]) == [a, b]


@pytest.mark.parametrize(("edge", "side", "at"), [
    (Edge.LEFT, 2, 10), (Edge.RIGHT, 0, 30), (Edge.TOP, 3, 5), (Edge.BOTTOM, 1, 15),
])  # fmt: skip
def test_a_share_of_a_board_that_is_not_square_is_of_its_width_or_of_its_height(edge, side, at):
    # The board is 40 mm across and 20 mm down: a quarter of it from the left or the
    # right is 10 mm, and from the top or the bottom 5 mm.
    board = _drawn(100, 50, 140, 70, U1="A B C D E", R1="A X")
    board.place(board["U1"], centre=True, facing=Edge.TOP)
    board.place(board["R1"], near=board["U1"].pin(1), within=25 * mm)
    board.inside(board.area(edge, share=1 / 4), [board["R1"]])
    solution = board.solve()
    # As near the pin as the area lets it be: hard against the area's side.
    assert solution.ok and _box_of(board, solution, "R1")[side] == pytest.approx(at)


def test_a_part_outside_two_of_its_areas_is_told_of_each():
    # The test point is 1 mm square, at the middle of the top edge.
    board = _board(T1="A")
    t1 = board["T1"]
    board.place(t1, against=Edge.TOP)
    board.inside(board.area(Edge.BOTTOM, share=1 / 4), [t1])
    board.inside(board.area(Edge.LEFT, share=0.2), [t1])
    line = _line_no() - 1
    assert _told(board.solve()) == [
        "T1 is not inside area(Edge.BOTTOM, share=0.25): it reaches 22.5 mm past its top "
        f"side ({HERE}:{line - 1}, {HERE}:{line - 2})",
        "T1 is not inside area(Edge.LEFT, share=0.2): it reaches 9.5 mm past its right "
        f"side ({HERE}:{line}, {HERE}:{line - 2})",
    ]
    board = _board(T1="A")
    t1 = board["T1"]
    board.place(t1, against=Edge.LEFT)
    board.inside(board.area(Edge.RIGHT, share=1 / 2), [t1])
    (problem,) = board.solve().problems
    assert problem.text == (
        "T1 is not inside area(Edge.RIGHT, share=0.5): it reaches 15 mm past its left side"
    )


def test_an_area_said_twice_of_a_part_is_named_once_with_both_statements():
    board = _board(U1="A B C D E", R1="A X", T1="A")
    u1, r1, t1 = board.parts("U1", "R1", "T1")
    board.place(u1, centre=True, facing=Edge.TOP)
    near = board.place(r1, near=u1.pin(1), within=4 * mm)
    against = board.place(t1, against=Edge.TOP)
    bottom = board.area(Edge.BOTTOM, share=1 / 4)
    held = [
        board.inside(bottom, [r1]),
        board.inside(bottom, [r1, t1]),
        board.inside(bottom, [t1]),
    ]
    looking, given = board.solve().problems
    assert looking.text == (
        "R1 has no place within 4 mm of U1.1, inside area(Edge.BOTTOM, share=0.25), that is on "
        "the front of the board and clear of the other parts: the nearest is 8.3 mm from it, "
        "with the edge of its area in the way"
    )
    assert looking.statements == (near, held[0], held[1])
    assert given.text == (
        "T1 is not inside area(Edge.BOTTOM, share=0.25): it reaches 22.5 mm past its top side"
    )
    assert given.statements == (held[1], held[2], against)


def test_the_least_distance_is_from_every_pad_of_a_part_that_a_part_is_near():
    # The resistor's net is on the module's second pin, 2 mm below its first, and the
    # nearer that pin the shorter its tracks: it is no nearer either than said.
    board = _board(U1="A B C D E", R1="B B")
    u1, r1 = board.parts("U1", "R1")
    board.place(u1, centre=True, facing=Edge.TOP)
    board.place(r1, near=u1, within=6 * mm, at_least=3 * mm)
    solution = board.solve()
    assert solution.ok
    apart = sorted(math.dist(a, b) for a in _pads(board, solution, "U1").values()
                   for b in _pads(board, solution, "R1").values())  # fmt: skip
    assert apart[0] == pytest.approx(3)


def test_the_distance_said_to_be_the_nearest_keeps_the_least_distance_said():
    # The area is as high as the resistor lying across the board, level with the pin:
    # its places are a step of 0.1 mm apart to the left of the module, the nearest
    # 1.8 mm from the pin, and none is between 1.85 mm and 1.89 mm from it.
    def solved(within: float) -> tuple[Board, Solution]:
        board = _board(U1="A B C D E", R1="A A")
        board.place(board["U1"], centre=True, facing=Edge.TOP)
        board.place(board["R1"], near=board["U1"].pin(1), within=within * mm,
                    at_least=1.85 * mm)  # fmt: skip
        board.inside(board.area(box=((0 * mm, "14.1 mm"), (30 * mm, "15.9 mm"))), [board["R1"]])
        return board, board.solve()

    (problem,) = solved(1.89)[1].problems
    assert problem.text == (
        "R1 has no place within 1.89 mm of U1.1, at least 1.85 mm from it, inside "
        "area(box=((0 mm, 14.1 mm), (30 mm, 15.9 mm))), that is on the front of the board and "
        "clear of the other parts: the nearest is 1.9 mm from it, with the edge of its area "
        "and U1 in the way"
    )
    board, solution = solved(1.9)
    assert solution.ok
    assert any(note.startswith("R1: 1.9 mm from U1.1") for note in solution.chosen)


_UP = {Edge.TOP: (0, -4), Edge.LEFT: (-4, 0), Edge.BOTTOM: (0, 4), Edge.RIGHT: (4, 0)}


@pytest.mark.parametrize("side", ["front", "back"])
@pytest.mark.parametrize("edge", list(_UP))
def test_a_part_at_a_point_has_its_origin_there_whichever_way_it_faces_on_either_face(edge, side):
    # The sensor's pad 1 is its origin, and its pad 2 is 4 mm up from it as it is drawn.
    # The point is across and down from the board's top left corner, which is at
    # (100, 50), and it is a point of the board as the front shows it: on the back the
    # origin is at the same point, and the side that is up still faces where it is said.
    board = _board(K1="A B")
    said = board.place(board["K1"], at=(15 * mm, "12.5 mm"), facing=edge, side=side)
    assert said.at == (15 * mm, 12.5 * mm)
    solution = board.solve()
    assert solution.ok, _told(solution)
    pose, (dx, dy) = solution.poses["K1"], _UP[edge]
    assert (pose.x.mm, pose.y.mm, pose.back) == (115, 62.5, side == "back")
    assert _pads(board, solution, "K1") == {"1": pytest.approx((115, 62.5)),
                                            "2": pytest.approx((115 + dx, 62.5 + dy))}  # fmt: skip


@pytest.mark.parametrize(
    ("to", "rot"), [((15, 5), 0), ((5, 15), 90), ((15, 25), 180), ((25, 15), 270)]
)
def test_a_part_at_a_point_is_turned_about_its_origin_for_the_shortest_connections(to, rot):
    # Nothing says which way round: the sensor's pad 2 is turned to the test point it
    # connects to, and its origin stays where it was put.
    board = _board(K1="A B", T1="B")
    board.place(board["K1"], at=(15 * mm, 15 * mm))
    board.place(board["T1"], at=(to[0] * mm, to[1] * mm))
    solution = board.solve()
    assert solution.ok, _told(solution)
    pose = solution.poses["K1"]
    assert (pose.x.mm, pose.y.mm, pose.rot) == (115, 65, rot)
    assert _pads(board, solution, "K1")["1"] == pytest.approx((115, 65))
    assert (f"K1: turned {rot} degrees, of 0, 90, 180, 270, for the shortest connections"
            in solution.chosen)  # fmt: skip


@pytest.mark.parametrize(
    ("to", "rot", "origin"),
    [((15, 27), 0, (115, 69)), ((27, 15), 90, (119, 65)), ((15, 3), 180, (115, 61)),
     ((3, 15), 270, (111, 65))],
)  # fmt: skip
def test_a_pin_at_a_point_stays_there_and_the_origin_moves_as_the_part_is_turned(to, rot, origin):
    # The sensor's pad 2 is at the point whichever way round the part is, and pad 1,
    # its origin, goes round it to be near the test point it connects to.
    board = _board(K1="A B", T1="A")
    board.place(board["K1"], at=(15 * mm, 15 * mm), of=board["K1"].pin(2))
    board.place(board["T1"], at=(to[0] * mm, to[1] * mm))
    solution = board.solve()
    assert solution.ok, _told(solution)
    pose = solution.poses["K1"]
    assert (pose.x.mm, pose.y.mm, pose.rot) == (*origin, rot)
    assert _pads(board, solution, "K1") == {"1": pytest.approx(origin),
                                            "2": pytest.approx((115, 65))}  # fmt: skip


@pytest.mark.parametrize("side", ["front", "back"])
@pytest.mark.parametrize("edge", list(_UP))
@pytest.mark.parametrize("pin", [1, 2, 3, 4])
def test_each_pin_of_a_part_can_be_the_one_at_the_point(pin, edge, side):
    # A header's pins are 2.54 mm apart from pin 1 at its origin. Facing the top its
    # pins run to the right on the front and, mirrored, to the left on the back; the
    # other ways are that turned.
    board = _board(P1="A B C D")
    board.place(board["P1"], at=(15 * mm, 15 * mm), of=board["P1"].pin(pin), facing=edge,
                side=side)  # fmt: skip
    solution = board.solve()
    assert [p.text for p in solution.problems] == []
    pads = _pads(board, solution, "P1")
    assert pads[str(pin)] == pytest.approx((115, 65))
    run = 2.54 * (pin - 1) * (-1 if side == "back" else 1)
    dx, dy = {Edge.TOP: (-run, 0), Edge.LEFT: (0, run), Edge.BOTTOM: (run, 0),
              Edge.RIGHT: (0, -run)}[edge]  # fmt: skip
    assert pads["1"] == pytest.approx((115 + dx, 65 + dy))
    pose = solution.poses["P1"]
    assert (pose.x.mm, pose.y.mm) == pytest.approx(pads["1"])


def test_a_point_of_the_board_is_from_the_top_left_of_the_box_around_its_outline():
    # An outline drawn from (20.5, 30.25): the point is from there, not from the page.
    board = _drawn(20.5, 30.25, 60.5, 70.25, K1="A B", P1="A B C D")
    board.place(board["K1"], at=("10mm", "8 mm"), facing=Edge.TOP)
    board.place(board["P1"], at=(20 * mm, 30 * mm), of=board["P1"].pin(2), facing=Edge.TOP)
    solution = board.solve()
    assert solution.ok, _told(solution)
    assert _pads(board, solution, "K1")["1"] == pytest.approx((30.5, 38.25))
    assert _pads(board, solution, "P1")["2"] == pytest.approx((40.5, 60.25))
    assert _pads(board, solution, "P1")["1"] == pytest.approx((40.5 - 2.54, 60.25))


def test_a_place_at_a_point_reads_as_it_was_written_and_is_the_same_however_it_was():
    board = _board(K1="A B", T1="A")
    k1, t1 = board.parts("K1", "T1")
    thing = board.hole("RF:M", (115, 65))
    one = place(k1, at=(15 * mm, "12.5 mm"), facing=Edge.TOP)
    assert str(one) == "place(K1, at=(15 mm, 12.5 mm), facing=Edge.TOP)"
    assert one.data() == {"place": "K1", "at": [15_000_000, 12_500_000], "facing": "top"}
    assert one == place(k1, at=("15mm", 12.5 * mm), facing=Edge.TOP)
    assert one != place(k1, at=(15 * mm, 12.6 * mm), facing=Edge.TOP)
    pin = place(k1, at=(15 * mm, 15 * mm), of=k1.pin(2))
    assert str(pin) == "place(K1, at=(15 mm, 15 mm), of=K1.2)"
    assert pin.data() == {"place": "K1", "at": [15_000_000, 15_000_000], "of": "2"}
    assert pin.mentions() == (k1,)
    on = place(t1, on=thing, at=(8 * mm, 2 * mm), side="back")
    assert str(thing) == "M at (115, 65)"
    assert str(on) == "place(T1, on=M at (115, 65), at=(8 mm, 2 mm), side=Side.BACK)"
    assert on.data() == {
        "place": "T1",
        "on": {"footprint": "RF:M", "x": 115_000_000, "y": 65_000_000, "rot": 0.0,
               "back": False},
        "at": [8_000_000, 2_000_000],
        "side": "back",
    }  # fmt: skip
    # On a thing with no offset is at its origin, and says so.
    assert place(t1, on=thing) == place(t1, on=thing, at=(0 * mm, "0 mm"))
    assert str(place(t1, on=thing)) == "place(T1, on=M at (115, 65), at=(0 mm, 0 mm))"
    assert place(t1, on=thing).mentions() == (t1,)
    # What they say has one order, whatever order it was added in.
    said = [one, pin, on, place(t1, on=thing)]
    assert canonical(said) == canonical(reversed(said))


def test_a_point_is_refused_beside_anything_else_that_says_where_at_the_line_that_says_it():
    board = _board(K1="A B", T1="A", T2="B", P1="A B C D")
    k1, t1, t2, p1 = board.parts("K1", "T1", "T2", "P1")
    thing = board.hole("RF:M", (115, 65))
    at = (15 * mm, 15 * mm)
    cases: list[tuple[dict[str, Any], str]] = [
        ({"against": Edge.LEFT}, "against"),
        ({"between": (t1, t2)}, "between"),
        ({"centre": True}, "centre"),
        ({"near": t1, "within": 2 * mm}, "near"),
        ({"against": Edge.LEFT, "along": 1 / 3}, "against"),
        ({"against": Edge.LEFT, "after": t1}, "against"),
        ({"against": Edge.LEFT, "before": t1}, "against"),
        ({"along": 1 / 3}, "along"),
        ({"after": t1}, "after"),
        ({"before": t1}, "before"),
    ]
    for more, name in cases:
        with pytest.raises(ValueError, match=f"K1: at= says where the part is, and so does "
                                             f"{name}=: give one"):  # fmt: skip
            board.place(k1, at=at, **more)
        with pytest.raises(ValueError, match=f"K1: on= says where the part is, and so does "
                                             f"{name}=: give one"):  # fmt: skip
            board.place(k1, on=thing, **more)
    with pytest.raises(ValueError, match="K1: outward= says which side of the part is to an "
                                         "edge: give against="):  # fmt: skip
        board.place(k1, at=at, outward="socket")
    with pytest.raises(ValueError, match="K1: of= says which pin of the part is at a point: "
                                         "give at= or on="):  # fmt: skip
        board.place(k1, of=k1.pin(1), facing=Edge.TOP)
    with pytest.raises(ValueError, match=r"K1: of= takes a pin of the part itself, such as "
                                         r"K1.pin\(1\), not P1.3"):  # fmt: skip
        board.place(k1, at=at, of=p1.pin(3))
    with pytest.raises(TypeError, match="K1: of= takes a pin of the part, not 2"):
        board.place(k1, at=at, of=2)  # type: ignore[arg-type]
    with pytest.raises(LookupError, match="K1 has no pin 7"):
        board.place(k1, at=at, of=k1.pin(7))
    for bad in ((15, 15), (15 * mm,), (15 * mm, 15 * mm, 15 * mm), 15 * mm, "15 mm", [at]):
        with pytest.raises(TypeError, match="K1: at= takes two lengths, across and down, such "
                                            r"as \(72 \* mm, 76 \* mm\), not "):  # fmt: skip
            board.place(k1, at=bad)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="'15' is not a length"):
        board.place(k1, at=("15", "15 mm"))
    for bad in ("M", thing.label, k1, (115, 65)):
        with pytest.raises(TypeError, match="K1: on= takes something fixed on the board, as "
                                            r"board.fixed\(name\) gives it, not "):  # fmt: skip
            board.place(k1, on=bad)  # type: ignore[arg-type]
    # A thing of another board, or one never put on a board, is not on this one.
    other = _board(K1="A B")
    theirs = other.hole("RF:M", (120, 65))
    with pytest.raises(LookupError, match=r"place\(K1, on=M at \(120, 65\), at=\(0 mm, 0 mm\)\): "
                                          r"M at \(120, 65\) is not fixed on this board, which "
                                          r"has M at \(115, 65\)"):  # fmt: skip
        board.place(k1, on=theirs)
    with pytest.raises(LookupError, match="is not fixed on this board, which has M at"):
        board.add(place(k1, on=theirs, at=at))
    assert board.statements() == ()
    # And a thing taken off the board after it was said is a problem, not a place.
    board.place(t1, on=thing)
    line = _line_no() - 1
    board.fixed.clear()
    solution = board.solve()
    assert _told(solution) == [f"T1 is placed on M at (115, 65), which is not fixed on the "
                               f"board ({HERE}:{line})"]  # fmt: skip
    assert "T1" not in solution.poses


def test_a_part_given_two_points_is_a_conflict_with_both_lines():
    board = _board(K1="A B", T1="A")
    k1 = board["K1"]
    board.place(k1, at=(15 * mm, 15 * mm))
    board.place(k1, at=(15 * mm, 15 * mm), facing=Edge.TOP)  # the same point: no conflict
    assert board.conflicts() == ()
    board.place(k1, at=(15 * mm, 16 * mm))
    line = _line_no() - 1
    (conflict,) = board.conflicts()
    assert str(conflict) == (f"K1: place on the board is (15 mm, 15 mm) ({HERE}:{line - 3}) "
                             f"and (15 mm, 16 mm) ({HERE}:{line})")  # fmt: skip
    solution = board.solve()
    assert [p.text for p in solution.problems] == [str(conflict)] and not solution.poses
    # The same point by another pin is another place, and so is one on a thing.
    board = _board(K1="A B")
    k1 = board["K1"]
    thing = board.hole("Mech:Dot", (115, 65))
    board.place(k1, at=(15 * mm, 15 * mm))
    board.place(k1, at=(15 * mm, 15 * mm), of=k1.pin(2))
    board.place(k1, on=thing)
    assert [str(c).split(f" ({HERE}")[1:] for c in board.conflicts()] == [
        [f":{_line_no() - 4}) and K1.2 at (15 mm, 15 mm)", f":{_line_no() - 3})"],
        [f":{_line_no() - 5}) and (0 mm, 0 mm) on Mech:Dot at (115, 65) turned 0 degrees on "
         "the front", f":{_line_no() - 4})"],
    ]  # fmt: skip
    # Two things of one kind at one place, one on each face or one turned, go by one
    # label and are two things: on each of them is two places.
    for rot, back in ((0, True), (90, False), (22.5, False)):
        board = _board(T1="A")
        t1 = board["T1"]
        one, two = (
            board.hole("Device:R", (115, 65)),
            board.hole("Device:R", (115, 65), rot=rot, back=back),
        )
        assert one.label == two.label and one != two
        board.place(t1, on=one, at=(1 * mm, 0 * mm))
        board.place(t1, on=two, at=(1 * mm, 0 * mm))
        line = _line_no() - 1
        turn = f"{rot:g} degrees on the {'back' if back else 'front'}"
        assert [str(c) for c in board.conflicts()] == [
            "T1: place on the board is (1 mm, 0 mm) on Device:R at (115, 65) turned 0 degrees "
            f"on the front ({HERE}:{line - 1}) and (1 mm, 0 mm) on Device:R at (115, 65) "
            f"turned {turn} ({HERE}:{line})"
        ]
        assert not board.solve().poses


def test_a_point_and_another_place_said_apart_hold_together_or_are_two_places():
    # A test point against the left edge has its middle 0.5 mm in: a point that agrees
    # says how far down as well, and one that does not is a second place.
    board = _board(T1="A")
    board.place(board["T1"], against=Edge.LEFT)
    board.place(board["T1"], at=(0.5 * mm, 4 * mm))
    solution = board.solve()
    assert solution.ok and _pads(board, solution, "T1")["1"] == pytest.approx((100.5, 54))
    board = _board(T1="A")
    board.place(board["T1"], against=Edge.LEFT)
    board.place(board["T1"], at=(5 * mm, 4 * mm))
    line = _line_no() - 1
    assert _told(board.solve()) == [f"T1 is put in two places 4.5 mm apart across the board "
                                    f"({HERE}:{line}, {HERE}:{line - 1})"]  # fmt: skip
    # Near something is looked for, and a point is not.
    for on in (False, True):
        board = _board(T1="A", T2="A")
        thing = board.hole("Mech:Dot", (115, 65))
        board.place(board["T2"], at=(15 * mm, 4 * mm))
        board.place(board["T1"], near=board["T2"], within=3 * mm)
        board.place(board["T1"], at=(5 * mm, 4 * mm), on=thing if on else None)
        line = _line_no() - 1
        assert _told(board.solve()) == [
            "T1: near= is solved alone: one near=, and no at= or on= beside it "
            f"({HERE}:{line - 1}, {HERE}:{line})"
        ]


def test_a_part_at_a_point_is_not_moved_and_what_is_wrong_there_is_said():
    # Off the board.
    board = _board(T1="A")
    board.place(board["T1"], at=(0 * mm, 15 * mm))
    line = _line_no() - 1
    solution = board.solve()
    assert _told(solution) == [f"T1 does not fit on the board: it reaches 0.5 mm past the left "
                               f"edge ({HERE}:{line})"]  # fmt: skip
    assert _pads(board, solution, "T1")["1"] == pytest.approx((100, 65))
    # Over what is fixed there.
    board = _board(T1="A")
    board.hole("Mech:Hole", (115, 65))
    board.place(board["T1"], at=(15.5 * mm, 15 * mm))
    line = _line_no() - 1
    solution = board.solve()
    assert _told(solution) == [f"T1 is over Hole at (115, 65) ({HERE}:{line})"]
    assert _pads(board, solution, "T1")["1"] == pytest.approx((115.5, 65))
    # Overlapping another part.
    board = _board(Q1="A B", Q2="A B")
    board.place(board["Q1"], at=(15 * mm, 15 * mm), facing=Edge.TOP)
    board.place(board["Q2"], at=(17 * mm, 15 * mm), facing=Edge.TOP)
    line = _line_no() - 1
    solution = board.solve()
    assert _told(solution) == [f"Q1 and Q2 overlap ({HERE}:{line - 1}, {HERE}:{line})"]
    assert (solution.poses["Q1"].x.mm, solution.poses["Q2"].x.mm) == (115, 117)
    # Outside an area it is said to be inside.
    board = _board(T1="A")
    board.place(board["T1"], at=(15 * mm, 15 * mm))
    board.inside(board.area(Edge.LEFT, share=1 / 4), [board["T1"]])
    line = _line_no() - 1
    solution = board.solve()
    assert _told(solution) == [
        "T1 is not inside area(Edge.LEFT, share=0.25): it reaches 8 mm past its right side "
        f"({HERE}:{line}, {HERE}:{line - 1})"
    ]
    # A part whose way round matters is still told that nothing says it.
    board = _board(K1="A B")
    board.annotate(board["K1"], oriented=True)
    board.place(board["K1"], at=(15 * mm, 15 * mm))
    assert [p.text for p in board.solve().problems] == [
        "K1's way round matters and nothing says it: give facing= an edge, or outward= a side of it"
    ]


def test_a_pin_the_footprint_has_no_pad_for_is_a_problem_at_a_point_and_the_part_is_not_placed():
    # The chip's footprint has pads 10, 2 and 3, and its circuit a pin 1.
    for on in (False, True):
        board = _board(Z1="A B C", T1="A")
        thing = board.hole("Mech:Dot", (115, 65))
        z1 = board["Z1"]
        board.place(board["T1"], at=(5 * mm, 5 * mm))
        board.place(z1, at=(10 * mm, 10 * mm), of=z1.pin(1), on=thing if on else None)
        line = _line_no() - 1
        solution = board.solve()
        assert _told(solution) == [f"Z1.1 is to be at a point, and Z1's footprint 'Chip:Z' has "
                                   f"no pad 1 ({HERE}:{line})"]  # fmt: skip
        assert list(solution.poses) == ["T1"] and solution.free == ()
    # A pin it has a pad for is placed as ever.
    board = _board(Z1="A B C")
    board.place(board["Z1"], at=(10 * mm, 10 * mm), of=board["Z1"].pin(2), facing=Edge.TOP)
    solution = board.solve()
    assert solution.ok and _pads(board, solution, "Z1")["2"] == pytest.approx((110, 60))


def test_a_fixed_thing_is_had_at_a_place_in_board_millimetres_as_a_hole_is_put_there():
    # 129.54 mm is not 129540000 nm until it is rounded, and it is where the hole is.
    board = _board(T1="A")
    one, two = board.hole("Mech:Hole", (129.54, 55)), board.hole("Mech:Hole", (103, 67.31))
    assert int(129.54 * 1_000_000) != one.x.nm == 129_540_000
    assert board.fixed("Hole", at=(129.54, 55)) is one
    assert board.fixed("Hole", at=(103, 67.31)) is two
    # Lengths are what place(at=) takes, from the board's top left: not this.
    for bad in ((129.54 * mm, 55 * mm), ("129.54 mm", "55 mm"), (129.54, 55 * mm), (True, 55),
                (129.54,), 129.54):  # fmt: skip
        with pytest.raises(TypeError, match=r"fixed\('Hole'\): at= is a place in board "
                                            r"millimetres, as numbers, as board.hole takes "
                                            r"it, such as at=\(125, 55\), not "):  # fmt: skip
            board.fixed("Hole", at=bad)  # pyright: ignore[reportArgumentType]


def test_what_is_fixed_on_the_board_is_had_by_its_name():
    board = _board(T1="A")
    module = board.hole("RF:M", (115, 65), rot=90)
    assert board.fixed("M") is module and board.fixed("RF:M") is module
    assert board.fixed("M at (115, 65)") is module
    with pytest.raises(LookupError, match=r"nothing fixed on the board is 'Hole': there is "
                                          r"M at \(115, 65\)"):  # fmt: skip
        board.fixed("Hole")
    one, two = board.hole("Mech:Hole", (103, 53)), board.hole("Mech:Hole", (127.5, 53))
    assert board.fixed("M") is module
    with pytest.raises(LookupError, match=r"2 things fixed on the board are 'Hole': Hole at "
                                          r"\(103, 53\) and Hole at \(127.5, 53\): say which, "
                                          r"as in fixed\('Hole', at=\(103, 53\)\)"):  # fmt: skip
        board.fixed("Hole")
    assert board.fixed("Hole", at=(103, 53)) is one
    assert board.fixed("Mech:Hole", at=(127.5, 53)) is two
    assert board.fixed("Hole at (127.5, 53)") is two
    with pytest.raises(LookupError, match=r"nothing fixed on the board is 'Hole' at \(1, 2\): "
                                          r"there is Hole at \(103, 53\), M at \(115, 65\) and "
                                          r"Hole at \(127.5, 53\)"):  # fmt: skip
        board.fixed("Hole", at=(1, 2))
    with pytest.raises(LookupError, match="nothing fixed on the board is 'M': nothing is fixed "
                                          "on it"):  # fmt: skip
        _board(T1="A").fixed("M")


def test_what_is_fixed_on_the_board_is_still_a_list_and_is_called_for_one_by_name():
    board = _board(T1="A")
    assert board.fixed == [] and len(board.fixed) == 0 and not board.fixed
    one = board.hole("Mech:Hole", (103, 53))
    two = board.hole("Mech:Hole", (127.5, 53))
    module = board.hole("RF:M", (115, 65))
    assert isinstance(board.fixed, list) and board.fixed == [one, two, module]
    assert len(board.fixed) == 3 and list(board.fixed) == [one, two, module]
    assert [f.label for f in board.fixed] == ["Hole at (103, 53)", "Hole at (127.5, 53)",
                                              "M at (115, 65)"]  # fmt: skip
    assert board.fixed[0] is one and board.fixed[-1] is module and board.fixed[:2] == [one, two]
    assert two in board.fixed and board.fixed.index(module) == 2
    # Called, it is the one that goes by the name, and of several the one at a place.
    assert board.fixed("M") is module
    assert board.fixed("Hole", at=(127.5, 53)) is two and board.fixed("Hole", at=(103, 53)) is one
    with pytest.raises(LookupError, match="2 things fixed on the board are 'Hole'"):
        board.fixed("Hole")
    # A plain list put in its place is called the same way, on a board made with one too.
    board.fixed = [module, two]  # pyright: ignore[reportAttributeAccessIssue]
    assert board.fixed == [module, two] and board.fixed("Hole") is two
    made = Board(fixed=[one, module])  # pyright: ignore[reportArgumentType]
    assert made.fixed == [one, module] and made.fixed("M") is module
    # And it is emptied as a list is: nothing is then fixed, and nothing is had by name.
    board.fixed.clear()
    assert board.fixed == [] and board.solve().problems == ()
    with pytest.raises(LookupError, match="nothing is fixed on it"):
        board.fixed("M")


def _on_the_module(rot: float, back: bool, **parts: str) -> tuple[Board, Any, Node]:
    """A board with the module fixed at (115, 65), turned and on that face: the board,
    the thing, and its footprint as it is put there, to read its pads' places from."""
    board = _board(**parts)
    thing = board.hole("RF:M", (115, 65), rot=rot, back=back)
    return board, thing, put(LIBRARY["RF:M"], Placement("RF:M", "M", "M", 115, 65, rot, back))


@pytest.mark.parametrize("back", [False, True])
@pytest.mark.parametrize("rot", [0, 90, 180, 270, 30])
def test_a_part_on_something_fixed_is_at_a_point_of_it_turned_and_mirrored_as_it_is(rot, back):
    # The module's pad 3 is at (8, 2) in its own footprint and its pad 5 at (4, 3).
    # A test point put on the module at each is where that pad is, however the module
    # is turned and whichever face it is on, and over the module and nothing else.
    board, thing, there = _on_the_module(rot, back, T1="A", T2="B", T3="C")
    side = "back" if back else "front"
    board.place(board["T1"], on=thing, at=(8 * mm, 2 * mm), side=side)
    board.place(board["T2"], on=thing, at=("4 mm", "3mm"), side=side)
    board.place(board["T3"], on=thing, side=side)
    solution = board.solve()
    assert solution.ok, _told(solution)
    assert pad_xy(there, "3") != pytest.approx(pad_xy(there, "5"))
    assert _pads(board, solution, "T1")["1"] == pytest.approx(pad_xy(there, "3"), abs=2e-6)
    assert _pads(board, solution, "T2")["1"] == pytest.approx(pad_xy(there, "5"), abs=2e-6)
    assert _pads(board, solution, "T3")["1"] == pytest.approx((115, 65))
    assert solution.poses["T1"].back is back


@pytest.mark.parametrize("back", [False, True])
@pytest.mark.parametrize("rot", [0, 90, 180, 270])
@pytest.mark.parametrize("edge", list(_UP))
def test_a_pin_of_a_part_on_something_fixed_is_at_the_point_and_the_part_faces_as_said(
    edge, rot, back
):
    # The sensor's pad 2 on the module's pad 3: the sensor turns as it is said to, not
    # as the module is turned, and its pad 1 is 4 mm from pad 2 away from the edge.
    board, thing, there = _on_the_module(rot, back, K1="A B")
    board.place(board["K1"], on=thing, at=(8 * mm, 2 * mm), of=board["K1"].pin(2), facing=edge,
                side="back" if back else "front")  # fmt: skip
    solution = board.solve()
    x, y = pad_xy(there, "3")
    pads = _pads(board, solution, "K1")
    assert pads["2"] == pytest.approx((x, y))
    assert pads["1"] == pytest.approx((x - _UP[edge][0], y - _UP[edge][1]))
    assert all(p.text.startswith("K1 does not fit on the board") for p in solution.problems)


def test_a_part_on_something_fixed_may_overlap_that_thing_and_nothing_else():
    # The module is from 114 to 124 mm across and 61 to 68 down.
    board, thing, _ = _on_the_module(0, False, T1="A")
    board.place(board["T1"], on=thing, at=(8 * mm, 2 * mm))
    solution = board.solve()
    assert solution.ok and _pads(board, solution, "T1")["1"] == pytest.approx((123, 67))
    # At the same point of the board, and not said to be on the module, it is over it.
    board, thing, _ = _on_the_module(0, False, T1="A")
    board.place(board["T1"], at=(23 * mm, 17 * mm))
    assert [p.text for p in board.solve().problems] == ["T1 is over M at (115, 65)"]
    # A second fixed thing there is in the way, whichever of them is found first.
    for x in (114.5, 123.5):
        board, thing, _ = _on_the_module(0, False, T1="A")
        board.hole("Mech:Hole", (x, 67))
        board.place(board["T1"], on=thing, at=((x - 115) * mm, 2 * mm))
        assert [p.text for p in board.solve().problems] == [f"T1 is over Hole at ({x}, 67)"]
    # And so is another part: one on the thing as well, or one that is not.
    board, thing, _ = _on_the_module(0, False, T1="A", T2="B", T3="C")
    board.place(board["T1"], on=thing, at=(8 * mm, 2 * mm))
    board.place(board["T2"], on=thing, at=(8.5 * mm, 2 * mm))
    assert [p.text for p in board.solve().problems] == ["T1 and T2 overlap"]
    board.place(board["T3"], at=(23 * mm, 17.5 * mm))
    assert [p.text for p in board.solve().problems] == [
        "T1 and T2 overlap", "T1 and T3 overlap", "T2 and T3 overlap", "T3 is over M at (115, 65)"
    ]  # fmt: skip
    # On one thing is not on another of its kind.
    board, thing, _ = _on_the_module(0, False, T1="A")
    board.hole("RF:M", (115, 73))
    board.place(board["T1"], on=thing, at=(4 * mm, 6.5 * mm))
    assert [p.text for p in board.solve().problems] == ["T1 is over M at (115, 73)"]


def test_a_part_that_looks_for_a_place_keeps_off_a_part_on_something_fixed_and_off_the_thing():
    # A test point on the module's right side, half on it and half off: from 123.5 to
    # 124.5 mm across. The nearest place to it that is clear of it and of the module is
    # on its right, 1 mm from it; without it there, the place 0.5 mm from the module.
    board, thing, _ = _on_the_module(0, False, T1="A", T2="A")
    board.place(board["T1"], on=thing, at=(9 * mm, 0 * mm))
    board.place(board["T2"], near=board["T1"], within=3 * mm)
    solution = board.solve()
    assert solution.ok, _told(solution)
    assert _pads(board, solution, "T1")["1"] == pytest.approx((124, 65))
    assert _pads(board, solution, "T2")["1"] == pytest.approx((125, 65))
    # One placed after another along an edge keeps off it too.
    board = _board(T1="A", T2="B", T3="C")
    thing = board.hole("Device:R", (102, 60))
    board.place(board["T1"], against=Edge.LEFT, along=8.5 * mm)
    board.place(board["T2"], on=thing, at=(-1.5 * mm, 2 * mm))
    board.place(board["T3"], against=Edge.LEFT, after=board["T1"])
    solution = board.solve()
    assert solution.ok, _told(solution)
    # The first test point is from 58 to 59 mm down, the resistor fixed there from 59.1
    # to 60.9 and the part on it from 61.5 to 62.5, with no room for another between.
    assert _span(board, solution, "T3", Edge.LEFT) == pytest.approx((12.5, 13.5))


def _by_the_square(*, ruled: bool = False, **parts: str) -> Board:
    """A 3 mm square part at the middle of the board, from 113.5 to 116.5 mm across and
    63.5 to 66.5 down, its pads at (114, 65) and (116, 65), and the parts named."""
    board = (_ruled if ruled else _board)(Q1="A B", **parts)
    board.place(board["Q1"], centre=True, facing=Edge.TOP)
    return board


@pytest.mark.parametrize(("toward", "boxes", "pads"), [
    # Three resistors, each 3.6 by 1.8 mm, their outlines touching: 5.4 mm of them along
    # the side of the square, about its middle, and 3.6 mm out from it.
    (Edge.RIGHT, [(16.5, 12.3, 20.1, 14.1), (16.5, 14.1, 20.1, 15.9), (16.5, 15.9, 20.1, 17.7)],
     {"1": (117.3, 63.2), "2": (119.3, 63.2)}),
    (Edge.LEFT, [(9.9, 12.3, 13.5, 14.1), (9.9, 14.1, 13.5, 15.9), (9.9, 15.9, 13.5, 17.7)],
     {"1": (112.7, 63.2), "2": (110.7, 63.2)}),
    (Edge.TOP, [(12.3, 9.9, 14.1, 13.5), (14.1, 9.9, 15.9, 13.5), (15.9, 9.9, 17.7, 13.5)],
     {"1": (113.2, 62.7), "2": (113.2, 60.7)}),
    (Edge.BOTTOM, [(12.3, 16.5, 14.1, 20.1), (14.1, 16.5, 15.9, 20.1), (15.9, 16.5, 17.7, 20.1)],
     {"1": (113.2, 67.3), "2": (113.2, 69.3)}),
])  # fmt: skip
def test_a_row_beside_a_part_is_on_the_side_toward_the_edge_its_parts_across_it(
    toward, boxes, pads
):
    board = _by_the_square(R1="A X", R2="A Y", R3="A Z")
    said = board.row(board.parts("R1..R3"), beside=board["Q1"], toward=toward)
    solution = board.solve()
    assert solution.ok, _told(solution)
    assert solution.free == ()
    # From the top down a side of the part, from the left along its top or bottom.
    assert [_box_of(board, solution, ref) for ref in ("R1", "R2", "R3")] == [
        pytest.approx(box) for box in boxes
    ]
    # Each stands across the row, like a rung: its pads in a line away from the part,
    # pad 1, which is on the net of the square's far pad, the nearer of the two.
    assert _pads(board, solution, "R1") == {n: pytest.approx(at) for n, at in pads.items()}
    assert len({solution.poses[ref].rot for ref in ("R1", "R2", "R3")}) == 1
    assert f"{said}: touching Q1, level with it" in solution.chosen


def test_a_row_beside_a_part_is_in_the_order_its_parts_are_named_whatever_their_sizes():
    # A resistor, a 1 mm test point and a resistor: the pitch is the 1.4 mm that keeps
    # the test point off either, and the row is 4.6 mm from end to end.
    board = _by_the_square(R1="A X", T1="A", R2="A Y")
    board.add(row([board["R2"], board["T1"], board["R1"]], beside=board["Q1"], toward=Edge.RIGHT))
    solution = board.solve()
    assert solution.ok, _told(solution)
    assert [_box_of(board, solution, ref) for ref in ("R2", "T1", "R1")] == [
        pytest.approx(box)
        for box in [(16.5, 12.7, 20.1, 14.5), (16.5, 14.5, 17.5, 15.5), (16.5, 15.5, 20.1, 17.3)]
    ]


def test_the_parts_of_a_row_beside_a_part_are_turned_the_same_way_but_for_one_facing_an_edge():
    # R1 and R2 have a pad nearer the square's pad on A turned 0 degrees; R3 alone
    # would turn 180, to bring its pad 2 nearer.
    def board() -> tuple[Board, Any]:
        board = _by_the_square(R1="A X", R2="A Y", R3="Z A")
        return board, board.row(board.parts("R1..R3"), beside=board["Q1"], toward=Edge.RIGHT)

    made, said = board()
    solution = made.solve()
    assert solution.ok, _told(solution)
    assert [solution.poses[ref].rot for ref in ("R1", "R2", "R3")] == [0, 0, 0]
    assert solution.chosen == (
        f"{said}: turned 0 degrees, of 0, 180, for the shortest connections",
        f"{said}: touching Q1, level with it",
    )
    # With each resistor's nets the other way round, the row is turned the other way.
    turned = _by_the_square(R1="X A", R2="Y A", R3="A Z")
    turned.row(turned.parts("R1..R3"), beside=turned["Q1"], toward=Edge.RIGHT)
    solution = turned.solve()
    assert solution.ok, _told(solution)
    assert [solution.poses[ref].rot for ref in ("R1", "R2", "R3")] == [180, 180, 180]
    # A part of the row that faces an edge keeps to it, and the rest are turned together.
    faced, _ = board()
    faced.place(faced["R3"], facing=Edge.BOTTOM)
    solution = faced.solve()
    assert solution.ok, _told(solution)
    assert [solution.poses[ref].rot for ref in ("R1", "R2", "R3")] == [0, 0, 180]
    assert _box_of(faced, solution, "R3") == pytest.approx((16.5, 15.9, 20.1, 17.7))
    # Even one that faces along the row: it is 3.6 mm of the row then, and the one
    # pitch is the 2.7 mm that keeps it off its neighbour.
    along, _ = board()
    along.place(along["R3"], facing=Edge.LEFT)
    solution = along.solve()
    assert solution.ok, _told(solution)
    assert [_box_of(along, solution, ref) for ref in ("R1", "R2", "R3")] == [
        pytest.approx(box)
        for box in [(16.5, 10.95, 20.1, 12.75), (16.5, 13.65, 20.1, 15.45),
                    (16.5, 15.45, 18.3, 19.05)]
    ]  # fmt: skip


def test_a_row_beside_a_part_is_as_close_as_outlines_and_the_rules_for_pads_let_it_be():
    # A test point is a pad 1 mm square and nothing else. With no rules three of them
    # touch each other and the square.
    board = _by_the_square(T1="X", T2="Y", T3="Z")
    said = board.row(board.parts("T1..T3"), beside=board["Q1"], toward=Edge.RIGHT)
    solution = board.solve()
    assert solution.ok, _told(solution)
    assert [_box_of(board, solution, ref) for ref in ("T1", "T2", "T3")] == [
        pytest.approx(box)
        for box in [(16.5, 13.5, 17.5, 14.5), (16.5, 14.5, 17.5, 15.5), (16.5, 15.5, 17.5, 16.5)]
    ]
    assert f"{said}: touching Q1, level with it" in solution.chosen
    # With rules that keep copper 0.2 mm apart they are that far from each other, and
    # from the square, whose second pad reaches its outline beside the middle one.
    board = _by_the_square(ruled=True, T1="X", T2="Y", T3="Z")
    said = board.row(board.parts("T1..T3"), beside=board["Q1"], toward=Edge.RIGHT)
    solution = board.solve()
    assert solution.ok, _told(solution)
    assert [_box_of(board, solution, ref) for ref in ("T1", "T2", "T3")] == [
        pytest.approx(box)
        for box in [(16.7, 13.3, 17.7, 14.3), (16.7, 14.5, 17.7, 15.5), (16.7, 15.7, 17.7, 16.7)]
    ]
    assert f"{said}: 0.2 mm from Q1, level with it" in solution.chosen
    # That far and no further, where it is not a whole step of the 0.1 mm a place is
    # looked for at.
    board = _by_the_square(T1="X", T2="Y", T3="Z")
    board.rules(track=0.25 * mm, clearance=0.25 * mm)
    said = board.row(board.parts("T1..T3"), beside=board["Q1"], toward=Edge.RIGHT)
    solution = board.solve()
    assert solution.ok, _told(solution)
    assert [_box_of(board, solution, ref) for ref in ("T1", "T2", "T3")] == [
        pytest.approx(box)
        for box in [(16.75, 13.25, 17.75, 14.25), (16.75, 14.5, 17.75, 15.5),
                    (16.75, 15.75, 17.75, 16.75)]
    ]  # fmt: skip
    assert f"{said}: 0.25 mm from Q1, level with it" in solution.chosen
    # Pads on one net may touch: each other, and the square's.
    board = _by_the_square(ruled=True, T1="B", T2="B", T3="B")
    board.row(board.parts("T1..T3"), beside=board["Q1"], toward=Edge.RIGHT)
    solution = board.solve()
    assert solution.ok, _told(solution)
    assert [_box_of(board, solution, ref) for ref in ("T1", "T2", "T3")] == [
        pytest.approx(box)
        for box in [(16.5, 13.5, 17.5, 14.5), (16.5, 14.5, 17.5, 15.5), (16.5, 15.5, 17.5, 16.5)]
    ]
    # A resistor's pads are 0.3 mm inside its outline: the rules move none of them.
    board = _by_the_square(ruled=True, R1="A X", R2="A Y", R3="A Z")
    board.row(board.parts("R1..R3"), beside=board["Q1"], toward=Edge.RIGHT)
    solution = board.solve()
    assert solution.ok, _told(solution)
    assert [_box_of(board, solution, ref)[1] for ref in ("R1", "R2", "R3")] == pytest.approx(
        [12.3, 14.1, 15.9]
    )


def test_a_row_beside_a_part_with_a_pitch_has_the_middles_of_its_parts_that_far_apart():
    board = _by_the_square(R1="A X", R2="A Y", R3="A Z")
    said = board.row(board.parts("R1..R3"), beside=board["Q1"], toward=Edge.RIGHT, pitch=4 * mm)
    solution = board.solve()
    assert solution.ok, _told(solution)
    assert [(solution.poses[ref].x.mm, solution.poses[ref].y.mm) for ref in ("R1", "R2", "R3")] == [
        pytest.approx((118.3, y)) for y in (61.0, 65.0, 69.0)
    ]
    assert str(said) == "row(R1, R2, R3, beside=Q1, toward=Edge.RIGHT, pitch=4 mm)"
    assert f"{said}: touching Q1, level with it" in solution.chosen
    # The least pitch is one that does.
    board = _by_the_square(R1="A X", R2="A Y", R3="A Z")
    board.row(board.parts("R1..R3"), beside=board["Q1"], toward=Edge.RIGHT, pitch=1.8 * mm)
    assert board.solve().ok


def test_a_pitch_too_small_for_a_row_beside_a_part_is_said_and_none_of_it_is_placed():
    board = _by_the_square(R1="A X", R2="A Y", R3="A Z")
    board.row(board.parts("R1..R3"), beside=board["Q1"], toward=Edge.RIGHT, pitch=1.7 * mm)
    line = _line_no() - 1
    solution = board.solve()
    assert list(solution.poses) == ["Q1"] and solution.free == ()
    assert _told(solution) == [
        "row(R1, R2, R3, beside=Q1, toward=Edge.RIGHT, pitch=1.7 mm) does not fit: R1 and R2 "
        f"are clear of each other at a pitch of 1.8 mm or more ({HERE}:{line})"
    ]
    assert solution.problems[0].parts == ("R1", "R2", "R3")
    # With rules, the pitch that keeps the pads apart as well.
    board = _by_the_square(ruled=True, T1="X", T2="Y", T3="Z")
    board.row(board.parts("T1..T3"), beside=board["Q1"], toward=Edge.RIGHT, pitch=1.1 * mm)
    solution = board.solve()
    assert list(solution.poses) == ["Q1"]
    assert [p.text for p in solution.problems] == [
        "row(T1, T2, T3, beside=Q1, toward=Edge.RIGHT, pitch=1.1 mm) does not fit: T1 and T2 "
        "are clear of each other, their pads 0.2 mm apart, at a pitch of 1.2 mm or more"
    ]


def _a_hole(x: float, y: float):
    return lambda board: board.hole("Mech:Hole", (x, y))  # 2 mm square about that point


@pytest.mark.parametrize(("ruled", "square", "more", "box", "where"), [
    # Three resistors on the right of the square are from 116.5 to 120.1 mm across and
    # 62.3 to 67.7 down where nothing is in the way. A hole from 117 to 119 mm across
    # at their middle: 2.5 mm out is nearer than 3.7 mm up or down.
    (False, None, _a_hole(118, 65), (19.0, 12.3, 22.6, 17.7), "2.5 mm from Q1, level with it"),
    # A hole that reaches 1.6 mm into their top end: down past it.
    (False, None, _a_hole(118, 62.9), (16.5, 13.9, 20.1, 19.3),
     "touching Q1, 1.6 mm below level with it"),
    # A hole 2.5 mm into their top end: out as far, and level, before down.
    (False, None, _a_hole(118, 63.8), (19.0, 12.3, 22.6, 17.7), "2.5 mm from Q1, level with it"),
    # A part placed there, from 116.7 to 120.3 mm across and 64.1 to 65.9 down: 3.6 mm
    # up or down is nearer than 3.8 mm out, and up before down.
    (False, None, lambda board: board.place(board["R9"], at=(18.5 * mm, 15 * mm)),
     (16.5, 8.7, 20.1, 14.1), "touching Q1, 3.6 mm above level with it"),
    # The square 0.5 mm from the top edge: level with it the row is 0.7 mm off the
    # board, and with rules its pads, 0.3 mm inside it, are to be 0.5 mm from the edge.
    (False, (15, 2), None, (16.5, 0.0, 20.1, 5.4), "touching Q1, 0.7 mm below level with it"),
    (True, (15, 2), None, (16.5, 0.2, 20.1, 5.6), "touching Q1, 0.9 mm below level with it"),
    # An area the resistors are said to be inside, which starts 1 mm from the square.
    (False, None,
     lambda board: board.inside(board.area(box=((17.5 * mm, 0 * mm), (30 * mm, 30 * mm))),
                                board.parts("R1..R3")),
     (17.5, 12.3, 21.1, 17.7), "1 mm from Q1, level with it"),
    # And one that one of them alone is said to be inside, under the square's middle.
    (False, None,
     lambda board: board.inside(board.area(box=((0 * mm, 15 * mm), (30 * mm, 30 * mm))),
                                [board["R1"]]),
     (16.5, 15.0, 20.1, 20.4), "touching Q1, 2.7 mm below level with it"),
])  # fmt: skip
def test_a_row_beside_a_part_goes_out_and_along_to_the_nearest_place_that_is_clear(
    ruled, square, more, box, where
):
    board = (_ruled if ruled else _board)(Q1="A B", R1="A X", R2="A Y", R3="A Z", R9="J K")
    if square is None:
        board.place(board["Q1"], centre=True, facing=Edge.TOP)
    else:
        board.place(board["Q1"], at=(square[0] * mm, square[1] * mm), facing=Edge.TOP)
    if more is not None:
        more(board)
    said = board.row(board.parts("R1..R3"), beside=board["Q1"], toward=Edge.RIGHT)
    solution = board.solve()
    assert not solution.problems, _told(solution)
    boxes = [_box_of(board, solution, ref) for ref in ("R1", "R2", "R3")]
    # The box around the three of them.
    assert (boxes[0][0], boxes[0][1], boxes[2][2], boxes[2][3]) == pytest.approx(box)
    assert f"{said}: {where}" in solution.chosen


def test_a_row_beside_a_part_with_no_place_is_one_problem_and_none_of_it_is_placed():
    # The square against the right edge: nothing is to the right of it.
    board = _board(Q1="A B", R1="A X", R2="A Y", R3="A Z")
    board.place(board["Q1"], against=Edge.RIGHT, facing=Edge.TOP)
    board.row(board.parts("R1..R3"), beside=board["Q1"], toward=Edge.RIGHT)
    line = _line_no() - 1
    solution = board.solve()
    assert list(solution.poses) == ["Q1"] and solution.free == ()
    assert _told(solution) == [
        "row(R1, R2, R3, beside=Q1, toward=Edge.RIGHT) has no place within 30 mm of Q1 that "
        "is on the front of the board and clear of the other parts: it is 3.6 mm across the "
        f"board and 5.4 mm down it, with the board's edge in the way ({HERE}:{line})"
    ]
    assert solution.problems[0].parts == ("R1", "R2", "R3")
    # What is most in the way is named, the three that take the most places. The square
    # 4.5 mm from the right edge, a header down that edge 3.5 mm deep, and the resistors
    # said to be inside a band of the board 6 mm high.
    board = _board(Q1="A B", R1="A X", R2="A Y", R3="A Z", P1="C D E F")
    board.place(board["Q1"], at=(24 * mm, 15 * mm), facing=Edge.TOP)
    board.place(board["P1"], against=Edge.RIGHT)
    board.inside(board.area(box=((0 * mm, 12 * mm), (30 * mm, 18 * mm))), board.parts("R1..R3"))
    board.row(board.parts("R1..R3"), beside=board["Q1"], toward=Edge.RIGHT)
    solution = board.solve()
    assert sorted(solution.poses) == ["P1", "Q1"]
    assert [p.text for p in solution.problems] == [
        "row(R1, R2, R3, beside=Q1, toward=Edge.RIGHT) has no place within 30 mm of Q1, "
        "inside area(box=((0 mm, 12 mm), (30 mm, 18 mm))), that is on the front of the board "
        "and clear of the other parts: it is 3.6 mm across the board and 5.4 mm down it, "
        "with the board's edge, the edge of its area and P1 in the way"
    ]


def test_a_row_beside_a_part_is_on_the_face_its_parts_are_said_to_be_on():
    # On the back the row passes under a part on the front where it would have been,
    # and not through a hole.
    board = _by_the_square(R1="A X", R2="A Y", R3="A Z", R9="J K")
    board.place(board["R9"], at=(18.5 * mm, 15 * mm))
    for part in board.parts("R1..R3"):
        board.place(part, side="back")
    said = board.row(board.parts("R1..R3"), beside=board["Q1"], toward=Edge.RIGHT)
    solution = board.solve()
    assert solution.ok, _told(solution)
    assert all(solution.poses[ref].back for ref in ("R1", "R2", "R3"))
    assert [_box_of(board, solution, ref) for ref in ("R1", "R2", "R3")] == [
        pytest.approx(box)
        for box in [(16.5, 12.3, 20.1, 14.1), (16.5, 14.1, 20.1, 15.9), (16.5, 15.9, 20.1, 17.7)]
    ]
    # Each still with its pads in a line away from the square, and all one way round.
    for ref in ("R1", "R2", "R3"):
        (ax, ay), (bx, by) = _pads(board, solution, ref).values()
        assert ay == pytest.approx(by) and abs(ax - bx) == pytest.approx(2)
    assert len({solution.poses[ref].rot for ref in ("R1", "R2", "R3")}) == 1
    board.hole("Mech:Hole", (118, 63))
    solution = board.solve()
    assert solution.ok, _told(solution)
    assert f"{said}: touching Q1, 1.7 mm below level with it" in solution.chosen
    # A row is on one face.
    board = _by_the_square(R1="A X", R2="A Y", R3="A Z")
    board.place(board["R2"], side="back")
    back = _line_no() - 1
    board.row(board.parts("R1..R3"), beside=board["Q1"], toward=Edge.RIGHT)
    solution = board.solve()
    assert list(solution.poses) == ["Q1"] and solution.free == ()
    assert _told(solution) == [
        "row(R1, R2, R3, beside=Q1, toward=Edge.RIGHT) is on one face of the board, and its "
        f"parts are said to be on two: R1 and R3 on the front, R2 on the back ({HERE}:{back + 2}, "
        f"{HERE}:{back})"
    ]


def test_a_row_beside_a_part_is_a_statement_that_says_the_part_and_the_side_of_it():
    board = _board(Q1="A B", R1="A X", R2="A Y", R3="A Z")
    q1, r1, r2, r3 = board.parts("Q1", "R1", "R2", "R3")
    a = row([r1, r2, r3], beside=q1, toward=Edge.RIGHT)
    assert a == row((r1, r2, r3), beside=q1, toward=Edge.RIGHT) and a.source is not None
    assert a.source.line == _line_no() - 2
    # Another order is another row, and so is another part, side or pitch.
    assert a != row([r2, r1, r3], beside=q1, toward=Edge.RIGHT)
    assert a != row([r1, r2], beside=r3, toward=Edge.RIGHT)
    assert a != row([r1, r2, r3], beside=q1, toward=Edge.LEFT)
    b = row([r1, r2, r3], beside=q1, toward=Edge.RIGHT, pitch="4mm")
    assert a != b == row([r1, r2, r3], beside=q1, toward=Edge.RIGHT, pitch=4 * mm)
    assert str(a) == "row(R1, R2, R3, beside=Q1, toward=Edge.RIGHT)"
    assert str(b) == "row(R1, R2, R3, beside=Q1, toward=Edge.RIGHT, pitch=4 mm)"
    assert a.mentions() == (r1, r2, r3, q1)
    assert a.data() == {"row": ["R1", "R2", "R3"], "beside": "Q1", "toward": "right"}
    assert b.data() == {"row": ["R1", "R2", "R3"], "beside": "Q1", "toward": "right",
                        "pitch": 4_000_000}  # fmt: skip
    # A row along an edge is as it was.
    c = row([r1, r2], along=Edge.TOP)
    assert c == row([r1, r2], along=Edge.TOP, pitch="even")
    assert str(c) == 'row(R1, R2, along=Edge.TOP, pitch="even")'
    assert c.data() == {"row": ["R1", "R2"], "along": "top", "pitch": "even"}
    # The order they were added in is not the order they are in.
    assert canonical([b, c, a]) == canonical([a, b, c])
    # A board is told it, and it is about the part it is beside as well.
    assert board.row([r1, r2, r3], beside=q1, toward=Edge.RIGHT) == a
    assert board.statements(about="Q1") == (a,) == board.statements(about="R2")
    with pytest.raises(LookupError):
        _board(R1="A X", R2="A Y").add(a)


@pytest.mark.parametrize(("said", "error", "message"), [
    ({}, ValueError,
     r"row\(\) does not say where: give along= an edge, or beside= a part and toward= an edge"),
    ({"along": Edge.TOP, "beside": "Q1", "toward": Edge.RIGHT}, ValueError,
     r"row\(\): along= says the row is along an edge, and beside= that it is beside a part: "
     "give one"),
    ({"beside": "Q1"}, ValueError,
     r"row\(\): beside= Q1 does not say which side of it: give toward= an edge"),
    ({"toward": Edge.RIGHT}, ValueError,
     r"row\(\): toward= says which side of a part the row is on: give beside="),
    ({"along": Edge.TOP, "toward": Edge.RIGHT}, ValueError,
     r"row\(\): toward= says which side of a part the row is on: give beside="),
    ({"beside": "Q1", "toward": "right"}, TypeError,
     r"row\(\): toward= takes an edge, such as Edge.RIGHT, not 'right'"),
    ({"beside": "Q1!", "toward": Edge.RIGHT}, TypeError,
     r"row\(\): beside= takes a part, such as board\[\"SW1\"\], not 'Q1!'"),
    ({"beside": "R1", "toward": Edge.RIGHT}, ValueError,
     r"row\(\): beside= R1 is one of the row's parts"),
    ({"beside": "Q1", "toward": Edge.RIGHT, "inset": 1 * mm}, ValueError,
     r"row\(\): inset= is measured from an edge: give along="),
    ({"beside": "Q1", "toward": Edge.RIGHT, "pitch": "even"}, ValueError,
     r'row\(\): pitch="even" spreads a row along an edge: beside a part, give a length or '
     "leave it out"),
    ({"beside": "Q1", "toward": Edge.RIGHT, "pitch": 0 * mm}, ValueError,
     r"row\(\): pitch= 0 mm is not a step"),
    ({"beside": "Q1", "toward": Edge.RIGHT, "pitch": 4}, TypeError, "4 has no unit"),
])  # fmt: skip
def test_a_row_that_does_not_say_one_place_for_itself_is_refused(said, error, message):
    board = _board(Q1="A B", R1="A X", R2="A Y")
    if said.get("beside") in ("Q1", "R1"):
        said = {**said, "beside": board[said["beside"]]}
    for make in (row, board.row):
        with pytest.raises(error, match=message):
            make(board.parts("R1", "R2"), **said)
    assert board.statements() == ()
    with pytest.raises(ValueError, match=r"row\(\) takes two parts or more"):
        row([board["R1"]], beside=board["Q1"], toward=Edge.RIGHT)


def test_another_place_said_for_a_part_of_a_row_beside_a_part_is_a_problem():
    def board() -> Board:
        board = _by_the_square(R1="A X", R2="A Y", R3="A Z", R4="C D", R5="E F")
        board.row(board.parts("R1..R3"), beside=board["Q1"], toward=Edge.RIGHT)
        return board

    # Against an edge, or at a point: two places, and the rest of the row is where it was.
    for where, apart in (("edge", 16.5), ("point", 13.3)):
        made = board()
        if where == "edge":
            made.place(made["R1"], against=Edge.LEFT)
        else:
            made.place(made["R1"], at=(5 * mm, 5 * mm))
        solution = made.solve()
        assert [p.text for p in solution.problems] == [
            f"R1 is put in two places {apart} mm apart across the board"
        ]
        assert sorted(solution.poses) == ["Q1", "R2", "R3"]
        assert _box_of(made, solution, "R2") == pytest.approx((16.5, 14.1, 20.1, 15.9))
    made = board()
    made.place(made["R2"], near=made["Q1"], within=5 * mm)
    solution = made.solve()
    assert [p.text for p in solution.problems] == [
        "R2: near= is solved alone: one near=, and no row() beside it"
    ]
    assert sorted(solution.poses) == ["Q1", "R1", "R3"]
    # A row along an edge as well: the part is in neither, and each goes on without it.
    made = board()
    made.row(made.parts("R1", "R4", "R5"), along=Edge.BOTTOM)
    solution = made.solve()
    assert [p.text for p in solution.problems] == [
        "R1 is in two rows: row(R1, R2, R3, beside=Q1, toward=Edge.RIGHT) and "
        'row(R1, R4, R5, along=Edge.BOTTOM, pitch="even")'
    ]
    assert sorted(solution.poses) == ["Q1", "R2", "R3", "R4", "R5"]
    # A second row beside a part is said twice of the part, as a second along an edge is.
    made = board()
    made.row(made.parts("R1", "R4"), beside=made["Q1"], toward=Edge.LEFT)
    (problem,) = made.solve().problems
    assert problem.parts == ("R1",) and problem.text.startswith(
        "R1: row beside a part is row(R1, R2, R3, beside=Q1, toward=Edge.RIGHT) ("
    )
    assert "and row(R1, R4, beside=Q1, toward=Edge.LEFT) (" in problem.text


def test_a_row_beside_a_part_that_has_no_place_is_not_placed_and_says_so():
    # Nothing places the square.
    board = _board(Q1="A B", R1="A X", R2="A Y")
    board.row(board.parts("R1", "R2"), beside=board["Q1"], toward=Edge.RIGHT)
    solution = board.solve()
    assert solution.poses == {} and solution.free == ("Q1",)
    assert [p.text for p in solution.problems] == [
        "R1 is placed by Q1, which nothing places", "R2 is placed by Q1, which nothing places"
    ]  # fmt: skip
    # The square has no place of its own: one problem for the row, beside the square's.
    board = _board(Q1="A B", R1="A X", R2="A Y", T1="A")
    board.place(board["T1"], centre=True)
    board.place(board["Q1"], near=board["T1"], within=0.3 * mm)
    board.row(board.parts("R1", "R2"), beside=board["Q1"], toward=Edge.RIGHT)
    line = _line_no() - 1
    solution = board.solve()
    assert list(solution.poses) == ["T1"] and solution.free == ()
    assert [str(p) for p in solution.problems if p.parts != ("Q1",)] == [
        f"R1 and R2 are placed by Q1, which is not placed ({HERE}:{line})"
    ]
    assert len(solution.problems) == 2


def test_a_row_beside_a_part_does_not_depend_on_when_it_was_said_and_places_what_is_by_it():
    def said(board: Board) -> list:
        q1 = board["Q1"]
        return [place(q1, centre=True, facing=Edge.TOP),
                row(board.parts("R1..R3"), beside=q1, toward=Edge.RIGHT),
                place(board["D1"], near=board["R2"].pin(1), within=5 * mm)]  # fmt: skip

    first, second = (_board(Q1="A B", R1="A X", R2="A Y", R3="A Z", D1="Y") for _ in range(2))
    first.add(*said(first))
    second.add(*reversed(said(second)))
    solution = first.solve()
    assert solution.ok, _told(solution)
    assert solution == second.solve()
    assert _box_of(first, solution, "R2") == pytest.approx((16.5, 14.1, 20.1, 15.9))
    # The diode is placed by the middle resistor, and comes before the third by its
    # reference. It waits for the whole row all the same, and is not where the third
    # resistor goes, which is the nearest place to the second with the third not there.
    x, y = _pads(first, solution, "D1")["1"]
    assert not (116.5 < x < 120.1 and 62.3 < y < 67.7)


def test_a_row_beside_a_part_of_another_row_waits_for_that_row_whichever_is_written_first():
    def parts() -> Board:
        board = _board(Q1="A B", **{f"R{n}": f"A N{n}" for n in (1, 2, 5, 6, 7, 8, 9)})
        board.place(board["Q1"], centre=True, facing=Edge.TOP)
        return board

    # Three resistors down the right of the square, and two under the first of them:
    # under the other two as well, which are 3.6 mm of the way there. Written in
    # either order, since a statement is ordered by the line it is on.
    one = parts()
    one.row(one.parts("R5..R7"), beside=one["Q1"], toward=Edge.RIGHT)
    one.row(one.parts("R1", "R2"), beside=one["R5"], toward=Edge.BOTTOM)
    other = parts()
    other.row(other.parts("R1", "R2"), beside=other["R5"], toward=Edge.BOTTOM)
    other.row(other.parts("R5..R7"), beside=other["Q1"], toward=Edge.RIGHT)
    solution = one.solve()
    assert not solution.problems, _told(solution)
    assert other.solve().poses == solution.poses and not other.solve().problems
    assert [_box_of(one, solution, ref)[1] for ref in ("R5", "R6", "R7")] == pytest.approx(
        [12.3, 14.1, 15.9]
    )
    assert _box_of(one, solution, "R1")[1] == pytest.approx(17.7)
    assert "row(R1, R2, beside=R5, toward=Edge.BOTTOM): 3.6 mm from R5, level with it" in (
        solution.chosen
    )
    # And a third row beside a part of the second, which waits for both, written last
    # or first.
    one.row(one.parts("R8", "R9"), beside=one["R1"], toward=Edge.RIGHT)
    last = parts()
    last.row(last.parts("R8", "R9"), beside=last["R1"], toward=Edge.RIGHT)
    last.row(last.parts("R1", "R2"), beside=last["R5"], toward=Edge.BOTTOM)
    last.row(last.parts("R5..R7"), beside=last["Q1"], toward=Edge.RIGHT)
    chained = one.solve()
    assert chained.ok, _told(chained)
    assert last.solve().ok and last.solve().poses == chained.poses
    assert {ref: chained.poses[ref] for ref in solution.poses} == dict(solution.poses)
    # Past the second resistor of that row, which is on the right of the first.
    assert _box_of(one, chained, "R8")[0] == pytest.approx(_box_of(one, chained, "R2")[2])


def test_the_least_pitch_said_of_a_row_beside_a_part_is_one_that_does_whichever_way_it_turns():
    # Square parts may stand either way, and with their pads along the row's line they
    # are to be 3.5 mm apart for copper kept 0.5 mm apart, where across it 3 mm does.
    def solved(pitch: float | None) -> Solution:
        board = _by_the_square(Q2="A X", Q3="X B", Q4="X A")
        board.rules(track=0.25 * mm, clearance=0.5 * mm)
        board.row(board.parts("Q2..Q4"), beside=board["Q1"], toward=Edge.RIGHT,
                  pitch=None if pitch is None else pitch * mm)  # fmt: skip
        return board.solve()

    plain = solved(None)
    assert plain.ok, _told(plain)
    apart = round(plain.poses["Q3"].y.mm - plain.poses["Q2"].y.mm, 6)
    (problem,) = solved(2).problems
    assert problem.text.endswith(
        f"Q2 and Q3 are clear of each other, their pads 0.5 mm apart, at a pitch of {apart:g} mm "
        "or more"
    )
    # The pitch it names is the one the row has when none is given, and does.
    assert solved(apart).poses == plain.poses and solved(apart).ok
    assert [p.parts for p in solved(apart - 0.1).problems] == [("Q2", "Q3", "Q4")]


def test_a_row_beside_a_part_with_no_place_on_a_board_cut_in_from_its_box_is_sifted(monkeypatch):
    import pkidl.placement as placement

    # A test point in the left arm of the notched board, and six resistors to go on its
    # right: 10.8 mm of them, where the notch is, and the strip under it is 10 mm high.
    board = _notched(T1="A", **{f"R{n}": f"A N{n}" for n in range(1, 7)})
    board.place(board["T1"], against=Edge.LEFT, inset=8 * mm)
    board.row(board.parts("R1..R6"), beside=board["T1"], toward=Edge.RIGHT)
    tried = []
    clear = placement._Solver._clear
    monkeypatch.setattr(placement._Solver, "_clear",
                        lambda self, *a, **k: tried.append(1) or clear(self, *a, **k))  # fmt: skip
    solution = board.solve()
    assert list(solution.poses) == ["T1"]
    assert [p.text.partition(": it is")[2] for p in solution.problems] == [
        " 3.6 mm across the board and 10.8 mm down it, with the board's edge in the way"
    ]
    assert len(tried) < 500
    # With five of them the row fits in the strip, and is found there.
    board = _notched(T1="A", **{f"R{n}": f"A N{n}" for n in range(1, 6)})
    board.place(board["T1"], against=Edge.LEFT, inset=8 * mm)
    board.row(board.parts("R1..R5"), beside=board["T1"], toward=Edge.RIGHT)
    solution = board.solve()
    assert solution.ok, _told(solution)
    assert solution.poses["R1"].y.mm == pytest.approx(100.9)


def test_a_row_beside_a_part_looks_30_mm_from_where_it_first_looks_and_no_further():
    def solved(left: float) -> Solution:
        # A board 80 mm wide, the square from 3.5 to 6.5 mm across it, and the
        # resistors said to be inside an area that starts *left* mm across.
        board = _drawn(100, 50, 180, 80, Q1="A B", R1="A X", R2="A Y", R3="A Z")
        board.place(board["Q1"], at=(5 * mm, 15 * mm), facing=Edge.TOP)
        board.inside(board.area(box=((left * mm, 0 * mm), (80 * mm, 30 * mm))),
                     board.parts("R1..R3"))  # fmt: skip
        board.row(board.parts("R1..R3"), beside=board["Q1"], toward=Edge.RIGHT)
        return board.solve()

    solution = solved(36.5)
    assert solution.ok, _told(solution)
    assert solution.chosen[-1].endswith("toward=Edge.RIGHT): 30 mm from Q1, level with it")
    solution = solved(36.6)
    assert list(solution.poses) == ["Q1"]
    assert "has no place within 30 mm of Q1" in solution.problems[0].text


def test_the_pitch_of_a_row_beside_a_part_keeps_parts_that_are_not_neighbours_apart_too():
    # Two test points with a sliver 0.2 mm wide between them, and copper kept 0.5 mm
    # apart: either is clear of the sliver 0.6 mm from it, and they of each other 1.5 mm
    # apart, which is the sliver at a pitch of 0.75 mm.
    board = _by_the_square(T1="A", S1="", T2="B")
    board.rules(track=0.25 * mm, clearance=0.5 * mm)
    board.row(board.parts("T1", "S1", "T2"), beside=board["Q1"], toward=Edge.RIGHT)
    solution = board.solve()
    assert solution.ok, _told(solution)
    assert [solution.poses[ref].y.mm for ref in ("T1", "S1", "T2")] == pytest.approx(
        [64.25, 65.0, 65.75]
    )


def test_a_row_beside_a_part_is_placed_where_its_lowest_reference_comes_among_what_looks():
    def solved(ref: str, order: tuple[str, ...] = ("R1", "R2", "R3")) -> tuple[bool, bool]:
        """Whether the row has the place beside the square, and whether *ref*, placed
        near the square's second pad on that side, is where the row would be."""
        board = _board(Q1="A B", R1="A X", R2="A Y", R3="A Z", **{ref: "B"})
        board.place(board["Q1"], centre=True, facing=Edge.TOP)
        said = board.row(board.parts(*order), beside=board["Q1"], toward=Edge.RIGHT)
        board.place(board[ref], near=board["Q1"].pin(2), within=6 * mm, toward=Edge.RIGHT)
        solution = board.solve()
        assert solution.ok, _told(solution)
        x0, y0, x1, y1 = _box_of(board, solution, ref)
        there = x0 < 20.1 and y1 > 12.3 and y0 < 17.7
        return f"{said}: touching Q1, level with it" in solution.chosen, there

    # A diode comes before the resistors by its reference: it is placed first, where
    # the row would have been, and the row goes round it.
    assert solved("D1") == (False, True)
    # A test point comes after them, and goes round the row.
    assert solved("T1") == (True, False)
    # It is the lowest of the row's references that counts, not the first named.
    board = _by_the_square(R1="A X", R4="A Y", R9="A Z", R5="B Y")
    said = board.row(board.parts("R9", "R4", "R1"), beside=board["Q1"], toward=Edge.RIGHT)
    board.place(board["R5"], near=board["Q1"].pin(2), within=6 * mm, toward=Edge.RIGHT)
    solution = board.solve()
    assert solution.ok, _told(solution)
    assert f"{said}: touching Q1, level with it" in solution.chosen


def test_a_row_beside_a_part_keeps_out_of_an_area_kept_clear():
    # The square keeps clear 2 mm to the right of its outline, the height of it.
    board = _by_the_square(R1="A X", R2="A Y", R3="A Z")
    (area,) = board.annotate(board["Q1"], beside=((1.5 * mm, -1.5 * mm), (3.5 * mm, 1.5 * mm)))
    board.keepout(area, copper=True)
    said = board.row(board.parts("R1..R3"), beside=board["Q1"], toward=Edge.RIGHT)
    solution = board.solve()
    assert solution.ok, _told(solution)
    assert f"{said}: 2 mm from Q1, level with it" in solution.chosen


def test_what_is_fixed_on_the_back_is_in_the_way_of_a_row_beside_a_part_on_the_back_only():
    def solved(side: str, back: bool) -> str:
        board = _by_the_square(R1="A X", R2="A Y", R3="A Z")
        board.hole("Test:TP", (118, 65), back=back)  # a pad 1 mm square, where the row goes
        for part in board.parts("R1..R3"):
            board.place(part, side=side)
        said = board.row(board.parts("R1..R3"), beside=board["Q1"], toward=Edge.RIGHT)
        solution = board.solve()
        assert solution.ok, _told(solution)
        return solution.chosen[-1].removeprefix(f"{said}: ")

    assert solved("front", True) == "touching Q1, level with it"
    assert solved("back", True) == "2 mm from Q1, level with it"
    assert solved("front", False) == "2 mm from Q1, level with it"
    assert solved("back", False) == "touching Q1, level with it"


def test_a_row_beside_a_part_is_level_with_the_middle_of_its_outline_not_its_origin():
    # The sensor's outline is from 5 mm above its origin to 1 mm below: at the middle
    # of the board its origin is at 67 mm down, and the middle of its outline at 65.
    board = _board(K1="A B", R1="A X", R2="A Y", R3="A Z")
    board.place(board["K1"], centre=True, facing=Edge.TOP)
    board.row(board.parts("R1..R3"), beside=board["K1"], toward=Edge.RIGHT)
    solution = board.solve()
    assert solution.ok, _told(solution)
    assert solution.poses["K1"].y.mm == pytest.approx(67)
    assert _box_of(board, solution, "R2") == pytest.approx((19, 14.1, 22.6, 15.9))


HAND = {"assembly": "hand"}


def _assembled(how: dict[str, Any], clearance: float = 0.2, **parts: str) -> Board:
    """As ``_ruled``, and with what the rules say of how the board is assembled."""
    board = _board(**parts)
    board.rules(track=0.25 * mm, clearance=clearance * mm, **how)
    return board


def _pads_apart(board: Board, solution: Solution, a: str, b: str) -> float:
    """How far the copper of *a*'s pads is from that of *b*'s, the nearest two, by the
    footprints as they are placed and not by the solver's own reckoning."""

    def copper(ref: str) -> list[Any]:
        part, pose = board[ref], solution.poses[ref]
        placed = put(board.library[part.footprint],
                     Placement(part.footprint, ref, part.value, pose.x.mm, pose.y.mm, pose.rot,
                               pose.back))  # fmt: skip
        return [_pad_shape(placed, pad) for pad in pads(placed)]

    return round(min(p.distance(q) for p in copper(a) for q in copper(b)), 6)


def _bodies_apart(board: Board, solution: Solution, a: str, b: str | tuple) -> float:
    """How far *a*'s outline is from *b*'s, or from a box given as ``_box_of`` gives one."""
    one, two = _box_of(board, solution, a), b
    if isinstance(two, str):
        two = _box_of(board, solution, two)
    dx = max(one[0] - two[2], two[0] - one[2], 0)
    dy = max(one[1] - two[3], two[1] - one[3], 0)
    return round(math.hypot(dx, dy), 6)


@pytest.mark.parametrize("side", ["front", "back"])
@pytest.mark.parametrize("nets", ["A B", "A A"])
def test_a_part_that_looks_for_its_place_keeps_its_pads_from_another_parts_whatever_the_net(
    side, nets
):
    one, two = nets.split()

    def apart(how: dict[str, Any]) -> float:
        board = _assembled(how, T1=one, T2=two)
        board.place(board["T1"], centre=True, side=side)
        board.place(board["T2"], near=board["T1"], within=5 * mm, side=side)
        solution = board.solve()
        assert solution.problems == ()
        return _pads_apart(board, solution, "T1", "T2")

    # With nothing said of assembly, the copper clearance between two nets and no more.
    assert apart({}) == (0.2 if one != two else 0)
    # By hand, 1.27 mm between the pads of two parts: the first 0.1 mm step that keeps it.
    assert apart(HAND) == pytest.approx(1.3)
    assert apart({"pads_apart": 0.8 * mm}) == pytest.approx(0.8)
    assert apart({"assembly": "hand", "pads_apart": 0.8 * mm}) == pytest.approx(0.8)


def test_parts_that_share_no_face_are_not_kept_apart_and_a_part_with_holes_shares_both():
    # A pad on the back may sit under one on the front, however the board is assembled.
    board = _assembled(HAND, T1="A", T2="B")
    board.place(board["T1"], centre=True)
    board.place(board["T2"], near=board["T1"], within=3 * mm, side="back")
    solution = board.solve()
    assert solution.ok and _pads_apart(board, solution, "T1", "T2") == 0
    assert _bodies_apart(board, solution, "T1", "T2") == 0
    # A pin in a hole is on both faces: a pad on the back keeps off its copper, to
    # the first 0.1 mm step that does.
    for how, least in (({}, 0.2), (HAND, 1.27)):
        board = _assembled(how, O1="A", T1="X")
        board.place(board["O1"], centre=True)
        board.place(board["T1"], near=board["O1"], within=5 * mm, side="back")
        solution = board.solve()
        assert solution.problems == ()
        assert least <= _pads_apart(board, solution, "O1", "T1") < least + 0.1


def test_the_clearance_between_nets_still_holds_where_it_is_more_than_between_pads():
    def apart(nets: str) -> float:
        one, two = nets.split()
        board = _assembled({"pads_apart": 0.3 * mm}, clearance=0.5, T1=one, T2=two)
        board.place(board["T1"], centre=True)
        board.place(board["T2"], near=board["T1"], within=5 * mm)
        solution = board.solve()
        assert solution.problems == ()
        return _pads_apart(board, solution, "T1", "T2")

    assert apart("A B") == pytest.approx(0.5) and apart("A A") == pytest.approx(0.3)

    # And where places are given: each pair is told the distance it is held to.
    def told(inset: float, nets: str) -> list[str]:
        one, two = nets.split()
        board = _assembled({"pads_apart": 0.3 * mm}, clearance=0.5, T1=one, T2=two)
        board.place(board["T1"], against=Edge.LEFT, inset=1 * mm)
        board.place(board["T2"], against=Edge.LEFT, inset=inset * mm)
        return [p.text for p in board.solve().problems]

    assert told(2.4, "A B") == ["T1.1 is 0.4 mm from T2.1, and the rules keep copper 0.5 mm apart"]
    assert told(2.4, "A A") == [] and told(2.5, "A B") == []
    assert told(2.2, "A A") == [
        "T1.1 is 0.2 mm from T2.1, and the rules keep the pads of different parts 0.3 mm apart"
    ]
    # Where both are broken it is one problem: the larger distance, which mends both.
    assert told(2.2, "A B") == ["T1.1 is 0.2 mm from T2.1, and the rules keep copper 0.5 mm apart"]


def test_pads_whose_place_is_given_too_near_another_parts_are_one_problem_of_the_two_parts():
    def given(inset: float, how: dict[str, Any], nets: str = "A A") -> tuple[Problem, ...]:
        one, two = nets.split()
        board = _board(T1=one, T2=two)
        board.place(board["T1"], against=Edge.LEFT, inset=1 * mm)
        board.place(board["T2"], against=Edge.LEFT, inset=inset * mm)
        board.rules(track=0.25 * mm, clearance=0.2 * mm, **how)
        return board.solve().problems

    line = _line_no() - 5
    (problem,) = given(2.36, HAND)
    assert problem.text == ("T1.1 is 0.36 mm from T2.1, and the rules keep the pads of different "
                            "parts 1.27 mm apart")  # fmt: skip
    assert problem.parts == ("T1", "T2")
    # It is about both places and the rules, any of which could be what changes.
    assert [str(s) for s in problem.statements] == [
        "place(T1, against=Edge.LEFT, inset=1 mm)",
        "place(T2, against=Edge.LEFT, inset=2.36 mm)",
        'rules(track=0.25 mm, clearance=0.2 mm, edge=0.5 mm, assembly="hand")',
    ]
    assert str(problem).endswith(f"apart ({HERE}:{line}, {HERE}:{line + 1}, {HERE}:{line + 2})")
    # Nothing is moved to keep it: the parts are where they were said to be.
    assert given(2.36, {}) == ()
    # As far apart as the rules say is far enough, and a hair less is not.
    assert given(3.27, HAND) == ()
    assert [p.text for p in given(3.269999, HAND)] == [
        "T1.1 is 1.269999 mm from T2.1, and the rules keep the pads of different parts 1.27 mm "
        "apart"
    ]
    # Pads on two nets closer than the clearance as well are told the larger distance.
    assert [p.text for p in given(2.1, HAND, "A B")] == [
        "T1.1 is 0.1 mm from T2.1, and the rules keep the pads of different parts 1.27 mm apart"
    ]
    assert [p.text for p in given(2.5, {"pads_apart": 1 * mm})] == [
        "T1.1 is 0.5 mm from T2.1, and the rules keep the pads of different parts 1 mm apart"
    ]
    # Two resistors side by side, 0.13 mm between their outlines and 0.73 between each
    # pad of one and the pad of the other beside it: one problem, of the nearest pads.
    board = _assembled(HAND, R1="A B", R2="C D")
    board.place(board["R1"], at=(10 * mm, 15 * mm))
    board.place(board["R2"], at=(10 * mm, 16.93 * mm))
    assert [p.text for p in board.solve().problems] == [
        "R1.1 is 0.73 mm from R2.1, and the rules keep the pads of different parts 1.27 mm apart"
    ]


def test_outlines_whose_place_is_given_too_near_each_other_or_what_is_fixed_are_a_problem():
    def given(y: float, how: dict[str, Any]) -> tuple[Problem, ...]:
        board = _board(R1="A B", R2="C D")
        board.place(board["R1"], at=(10 * mm, 15 * mm))
        board.place(board["R2"], at=(10 * mm, y * mm))
        board.rules(track=0.25 * mm, clearance=0.2 * mm, **how)
        return board.solve().problems

    line = _line_no() - 5
    # Two resistors, each 1.8 mm across, 0.13 mm between their outlines.
    (problem,) = given(16.93, {"bodies_apart": 0.5 * mm})
    assert problem.text == "R1 is 0.13 mm from R2, and the rules keep parts 0.5 mm apart"
    assert problem.parts == ("R1", "R2")
    assert [str(s) for s in problem.statements] == [
        "place(R1, at=(10 mm, 15 mm))",
        "place(R2, at=(10 mm, 16.93 mm))",
        "rules(track=0.25 mm, clearance=0.2 mm, edge=0.5 mm, bodies_apart=0.5 mm)",
    ]
    assert str(problem).endswith(f"apart ({HERE}:{line}, {HERE}:{line + 1}, {HERE}:{line + 2})")
    assert given(16.93, {}) == () and given(17.3, {"bodies_apart": 0.5 * mm}) == ()
    # Touching is too near, and overlapping is what it was.
    assert [p.text for p in given(16.8, {"bodies_apart": 0.5 * mm})] == [
        "R1 is 0 mm from R2, and the rules keep parts 0.5 mm apart"
    ]
    assert [p.text for p in given(16.7, {"bodies_apart": 0.5 * mm})] == ["R1 and R2 overlap"]
    # By hand their pads, 0.3 mm inside each outline, are what is too near at 1.1 mm:
    # the pair is told once, of its pads.
    assert [p.text for p in given(17.3, HAND)] == [
        "R1.1 is 1.1 mm from R2.1, and the rules keep the pads of different parts 1.27 mm apart"
    ]
    assert given(17.47, HAND) == ()

    # A corner of one by a corner of the other is as far as it is, not as far as it is
    # across or down.
    def cornered(off: float) -> list[str]:
        board = _assembled({"bodies_apart": 0.5 * mm}, T1="A", T2="B")
        board.place(board["T1"], at=(10 * mm, 15 * mm))
        board.place(board["T2"], at=((11 + off) * mm, (16 + off) * mm))
        return [p.text for p in board.solve().problems]

    assert cornered(0.3) == ["T1 is 0.424264 mm from T2, and the rules keep parts 0.5 mm apart"]
    assert cornered(0.4) == []

    # A mounting hole, from 114 to 116 mm across: a test point 0.3 mm from it.
    def by_a_hole(x: float, how: dict[str, Any], **hole: Any) -> tuple[Problem, ...]:
        board = _board(T1="A")
        board.hole(hole.pop("kind", "Mech:Hole"), (115, 65), **hole)
        board.place(board["T1"], at=(x * mm, 15 * mm))
        board.rules(track=0.25 * mm, clearance=0.2 * mm, **how)
        return board.solve().problems

    (problem,) = by_a_hole(16.8, {"bodies_apart": 0.5 * mm})
    assert problem.text == ("T1 is 0.3 mm from Hole at (115, 65), and the rules keep parts "
                            "0.5 mm apart")  # fmt: skip
    assert problem.parts == ("T1",)
    assert [str(s) for s in problem.statements] == [
        "place(T1, at=(16.8 mm, 15 mm))",
        "rules(track=0.25 mm, clearance=0.2 mm, edge=0.5 mm, bodies_apart=0.5 mm)",
    ]
    assert by_a_hole(16.8, {}) == () and by_a_hole(17, {"bodies_apart": 0.5 * mm}) == ()
    # By hand it is the same: what is fixed is kept off by its outline, not by its pads.
    assert [p.text for p in by_a_hole(16.8, HAND)] == [problem.text]
    assert by_a_hole(17, HAND) == ()
    assert [p.text for p in by_a_hole(16.2, HAND)] == ["T1 is over Hole at (115, 65)"]
    # A pad fixed on the back, from 114.5 to 115.5 mm, is nothing to a part on the front.
    assert by_a_hole(16.3, HAND, kind="Test:TP", back=True) == ()
    assert len(by_a_hole(16.3, HAND, kind="Test:TP")) == 1


def test_a_part_that_looks_for_its_place_keeps_its_outline_from_parts_and_from_what_is_fixed():
    def solved(how: dict[str, Any], nets: str = "A A") -> tuple[Board, Solution]:
        one, two = nets.split()
        board = _assembled(how, T1=one, T2=two)
        board.hole("Mech:Hole", (115, 65))  # from 114 to 116 mm across and 64 to 66 down
        board.place(board["T1"], at=(12.5 * mm, 15 * mm))  # from 112 to 113, level with it
        board.place(board["T2"], near=board["T1"], within=5 * mm, toward=Edge.RIGHT)
        solution = board.solve()
        assert solution.problems == ()
        return board, solution

    hole = (14, 14, 16, 16)
    # With nothing said the test point touches the other, and the hole.
    board, solution = solved({})
    assert _bodies_apart(board, solution, "T2", "T1") == 0
    assert _bodies_apart(board, solution, "T2", hole) == 0
    # Kept 0.5 mm from both it goes round the hole, and is exactly that far from it.
    board, solution = solved({"bodies_apart": 0.5 * mm})
    assert _bodies_apart(board, solution, "T2", "T1") >= 0.5
    assert _bodies_apart(board, solution, "T2", hole) == pytest.approx(0.5)
    assert _box_of(board, solution, "T2") == pytest.approx((13, 12.5, 14, 13.5))
    # By hand the pads are 1.27 mm apart too, and the hole is still 0.5 mm off.
    board, solution = solved(HAND)
    assert _pads_apart(board, solution, "T2", "T1") >= 1.27
    assert _bodies_apart(board, solution, "T2", hole) >= 0.5
    # With nothing fixed in the way it is 0.5 mm from the part it is near.
    board = _assembled({"bodies_apart": 0.5 * mm}, T1="A", T2="B")
    board.place(board["T1"], centre=True)
    board.place(board["T2"], near=board["T1"], within=5 * mm)
    solution = board.solve()
    assert solution.ok and _bodies_apart(board, solution, "T1", "T2") == pytest.approx(0.5)


def test_the_parts_of_a_row_with_a_pitch_are_as_far_apart_as_it_says_but_for_their_pads():
    def beside(how: dict[str, Any], pitch: float) -> tuple[Board, Solution, str]:
        board = _assembled(how, Q1="A B", R1="A X", R2="A Y", R3="A Z")
        board.place(board["Q1"], centre=True, facing=Edge.TOP)
        said = board.row(board.parts("R1..R3"), beside=board["Q1"], toward=Edge.RIGHT,
                         pitch=pitch * mm)  # fmt: skip
        return board, board.solve(), str(said)

    # Three resistors 1.8 mm across at a pitch of 1.8 mm touch, as the pitch says: the
    # row is 0.5 mm from the part it is beside, which no pitch says anything of.
    board, solution, said = beside({"bodies_apart": 0.5 * mm}, 1.8)
    assert solution.ok, _told(solution)
    assert [_bodies_apart(board, solution, a, b) for a, b in (("R1", "R2"), ("R2", "R3"))] == [0, 0]
    assert [_box_of(board, solution, ref) for ref in ("R1", "R2", "R3")] == [
        pytest.approx(box)
        for box in [(17, 12.3, 20.6, 14.1), (17, 14.1, 20.6, 15.9), (17, 15.9, 20.6, 17.7)]
    ]
    assert f"{said}: 0.5 mm from Q1, level with it" in solution.chosen
    # Their pads are held to the rules whatever pitch is said: 1.2 mm of pad and 1.27 mm.
    board, solution, said = beside(HAND, 1.8)
    assert list(solution.poses) == ["Q1"]
    assert [p.text for p in solution.problems] == [
        f"{said} does not fit: R1 and R2 are clear of each other, their pads 1.27 mm apart, at "
        "a pitch of 2.47 mm or more"
    ]
    board, solution, said = beside(HAND, 2.47)
    assert solution.ok, _told(solution)
    assert _pads_apart(board, solution, "R1", "R2") == pytest.approx(1.27)
    assert _pads_apart(board, solution, "R2", "Q1") == pytest.approx(1.27)
    assert f"{said}: 0.97 mm from Q1, level with it" in solution.chosen

    # A row along an edge the same: outlines touching at its pitch are what it said.
    def along(how: dict[str, Any]) -> tuple[Board, Solution]:
        board = _assembled(how, R1="A B", R2="C D", R3="E F")
        board.row(board.parts("R1..R3"), along=Edge.BOTTOM, pitch=3.6 * mm)
        return board, board.solve()

    board, solution = along({"bodies_apart": 0.5 * mm})
    assert solution.ok and _bodies_apart(board, solution, "R1", "R2") == 0
    # By hand its pads, 0.6 mm apart from one part to the next, are told pair by pair.
    board, solution = along(HAND)
    assert [(p.parts, p.text.split(", and ")[1]) for p in solution.problems] == [
        (pair, "the rules keep the pads of different parts 1.27 mm apart")
        for pair in (("R1", "R2"), ("R2", "R3"))
    ]
    assert all(" is 0.6 mm from " in p.text for p in solution.problems)
    assert _pads_apart(board, solution, "R1", "R2") == pytest.approx(0.6)


def test_a_part_on_something_fixed_is_kept_from_all_but_that_thing():
    # The module is from 114 to 124 mm across and 61 to 68 down.
    def on_it(x: float, how: dict[str, Any], also=None, on: bool = True) -> list[str]:
        board, thing, _ = _on_the_module(0, False, T1="A", T2="B")
        board.rules(track=0.25 * mm, clearance=0.2 * mm, **how)
        if on:
            board.place(board["T1"], on=thing, at=(x * mm, 2 * mm))
        else:
            board.place(board["T1"], at=((15 + x) * mm, 17 * mm))
        if also is not None:
            also(board)
        return [p.text for p in board.solve().problems]

    apart = {"bodies_apart": 0.5 * mm}
    # On it, half on it, and 0.3 mm off its side: none is too near the thing it is on.
    assert on_it(8, apart) == on_it(9, apart) == on_it(9.8, apart) == []
    assert on_it(8, HAND) == on_it(9.8, HAND) == []
    # Not said to be on it, the same places are over it and too near it.
    assert on_it(9, apart, on=False) == ["T1 is over M at (115, 65)"]
    assert on_it(9.8, apart, on=False) == [
        "T1 is 0.3 mm from M at (115, 65), and the rules keep parts 0.5 mm apart"
    ]
    # Something else fixed, from 124.8 mm across, is kept off as it is from any part.
    assert on_it(9, apart, lambda board: board.hole("Mech:Hole", (125.8, 67))) == [
        "T1 is 0.3 mm from Hole at (125.8, 67), and the rules keep parts 0.5 mm apart"
    ]

    # And so is another part, by its outline and by its pads.
    def beside(board: Board) -> None:
        board.place(board["T2"], at=(25.3 * mm, 17 * mm))

    assert on_it(9, apart, beside) == [
        "T1 is 0.3 mm from T2, and the rules keep parts 0.5 mm apart"
    ]
    assert on_it(9, HAND, beside) == [
        "T1.1 is 0.3 mm from T2.1, and the rules keep the pads of different parts 1.27 mm apart"
    ]
    # A part that looks for its place keeps off the thing and off the part on it.
    board, thing, _ = _on_the_module(0, False, T1="A", T2="A")
    board.rules(track=0.25 * mm, clearance=0.2 * mm, bodies_apart=0.5 * mm)
    board.place(board["T1"], on=thing, at=(9 * mm, 0 * mm))  # from 123.5 to 124.5 mm across
    board.place(board["T2"], near=board["T1"], within=3 * mm)
    solution = board.solve()
    assert solution.ok, _told(solution)
    assert _pads(board, solution, "T2")["1"] == pytest.approx((125.5, 65))


def test_a_row_beside_a_part_with_no_pitch_said_is_as_close_as_the_way_it_is_assembled_lets_it():
    def beside(how: dict[str, Any], nets: str = "X Y Z") -> tuple[Board, Solution, str]:
        one, two, three = nets.split()
        board = _assembled(how, Q1="A B", T1=one, T2=two, T3=three)
        board.place(board["Q1"], centre=True, facing=Edge.TOP)
        said = board.row(board.parts("T1..T3"), beside=board["Q1"], toward=Edge.RIGHT)
        return board, board.solve(), str(said)

    # Three test points, each a pad 1 mm square, beside a square whose second pad
    # reaches its outline at 116.5 mm across. Outlines 0.5 mm apart:
    board, solution, said = beside({"bodies_apart": 0.5 * mm}, "B B B")
    assert solution.ok, _told(solution)
    assert [_box_of(board, solution, ref) for ref in ("T1", "T2", "T3")] == [
        pytest.approx(box) for box in [(17, 13, 18, 14), (17, 14.5, 18, 15.5), (17, 16, 18, 17)]
    ]
    assert f"{said}: 0.5 mm from Q1, level with it" in solution.chosen
    # By hand, their pads 1.27 mm from each other and from the square's, on one net or not.
    for nets in ("X Y Z", "B B B"):
        board, solution, said = beside(HAND, nets)
        assert solution.ok, _told(solution)
        assert [_box_of(board, solution, ref) for ref in ("T1", "T2", "T3")] == [
            pytest.approx(box)
            for box in [(17.77, 12.23, 18.77, 13.23), (17.77, 14.5, 18.77, 15.5),
                        (17.77, 16.77, 18.77, 17.77)]
        ]  # fmt: skip
        assert f"{said}: 1.27 mm from Q1, level with it" in solution.chosen
        pairs = (("T1", "T2"), ("T2", "T3"), ("T2", "Q1"))
        assert [_pads_apart(board, solution, a, b) for a, b in pairs] == [1.27, 1.27, 1.27]
    # The outlines' distance where that is what takes the most room: resistors' pads
    # are 0.3 mm inside their outlines, so outlines 1 mm apart have pads 1.6 mm apart.
    board = _assembled({"assembly": "hand", "bodies_apart": 1 * mm}, Q1="A B", R1="A X", R2="A Y")
    board.place(board["Q1"], centre=True, facing=Edge.TOP)
    said = board.row(board.parts("R1", "R2"), beside=board["Q1"], toward=Edge.RIGHT)
    solution = board.solve()
    assert solution.ok, _told(solution)
    assert _bodies_apart(board, solution, "R1", "R2") == pytest.approx(1)
    assert _bodies_apart(board, solution, "R1", "Q1") == pytest.approx(1)
    assert f"{said}: 1 mm from Q1, level with it" in solution.chosen


@pytest.mark.parametrize(("how", "nets", "after", "before"), [
    ({}, "A A", (9, 10), (7, 8)),
    ({}, "A B", (9.2, 10.2), (6.8, 7.8)),
    ({"bodies_apart": 0.5 * mm}, "A A", (9.5, 10.5), (6.5, 7.5)),
    # Hard against what is in the way, where that is not a whole 0.1 mm step.
    ({"bodies_apart": 0.25 * mm}, "A A", (9.25, 10.25), (6.75, 7.75)),
    # The pads' distance is come to a step at a time: 1.3 mm, the first that keeps 1.27.
    (HAND, "A A", (10.3, 11.3), (5.7, 6.7)),
    (HAND, "A B", (10.3, 11.3), (5.7, 6.7)),
])  # fmt: skip
def test_a_part_after_or_before_another_along_an_edge_is_as_far_from_it_as_parts_are_kept(
    how, nets, after, before
):
    one, two = nets.split()
    for word, span in (("after", after), ("before", before)):
        board = _assembled(how, T1=one, T2=two)
        board.place(board["T1"], against=Edge.LEFT, along=8.5 * mm)  # from 8 to 9 mm down
        beside: dict[str, Any] = {word: board["T1"]}
        board.place(board["T2"], against=Edge.LEFT, **beside)
        solution = board.solve()
        assert solution.problems == ()
        assert _span(board, solution, "T2", Edge.LEFT) == pytest.approx(span)


def test_a_row_spread_evenly_along_an_edge_that_cannot_keep_its_parts_apart_does_not_fit():
    def along(count: int, how: dict[str, Any]) -> tuple[Board, Solution, str]:
        parts = {f"R{n}": f"A{n} B{n}" for n in range(1, count + 1)}
        board = _board(**parts)
        board.rules(track=0.25 * mm, clearance=0.2 * mm, **how)
        said = board.row(board.parts(f"R1..R{count}"), along=Edge.BOTTOM)
        return board, board.solve(), str(said)

    # Eight resistors, 3.6 mm each, along a 30 mm edge leave nine gaps of 0.133 mm.
    apart = {"bodies_apart": 0.5 * mm}
    board, solution, said = along(8, {})
    assert len(solution.poses) == 8
    assert _bodies_apart(board, solution, "R1", "R2") == pytest.approx(0.133333)
    board, solution, said = along(8, apart)
    assert solution.poses == {} and solution.free == ()
    (problem,) = solution.problems
    assert problem.text == (f"{said} does not fit: its parts are 28.8 mm along the bottom edge, "
                            "which is 30 mm: that leaves 0.133333 mm between them, and the rules "
                            "keep parts 0.5 mm apart")  # fmt: skip
    assert problem.parts == tuple(f"R{n}" for n in range(1, 9))
    assert [str(s) for s in problem.statements] == [
        said, "rules(track=0.25 mm, clearance=0.2 mm, edge=0.5 mm, bodies_apart=0.5 mm)"
    ]  # fmt: skip
    # Seven leave eight gaps of 0.6 mm, which is room enough between outlines.
    board, solution, said = along(7, apart)
    assert solution.ok and _bodies_apart(board, solution, "R3", "R4") == pytest.approx(0.6)
    # By hand that is 1.2 mm between the pads of one and the next: each pair is told,
    # as pads too near are wherever a place is given. Six are far enough apart.
    board, solution, said = along(7, HAND)
    assert len(solution.poses) == 7
    assert [p.parts for p in solution.problems] == [(f"R{n}", f"R{n + 1}") for n in range(1, 7)]
    assert all(p.text.endswith("the rules keep the pads of different parts 1.27 mm apart")
               and " is 1.2 mm from " in p.text for p in solution.problems)  # fmt: skip
    assert along(6, HAND)[1].ok


def test_what_the_way_a_board_is_assembled_keeps_apart_is_said_once_with_where_it_came_from():
    def chosen(**how: Any) -> list[str]:
        board = _assembled(how, T1="A", T2="B", T3="C")
        board.place(board["T1"], centre=True)
        board.place(board["T2"], near=board["T1"], within=5 * mm)
        board.place(board["T3"], near=board["T2"], within=5 * mm)
        solution = board.solve()
        assert solution.ok
        return [note for note in solution.chosen if note.startswith("the rules keep")]

    assert chosen(assembly="hand") == [
        'the rules keep the pads of different parts 1.27 mm apart (assembly="hand") and parts '
        '0.5 mm apart (assembly="hand")'
    ]
    assert chosen(assembly="hand", pads_apart=1.5 * mm) == [
        "the rules keep the pads of different parts 1.5 mm apart (pads_apart=) and parts "
        '0.5 mm apart (assembly="hand")'
    ]
    assert chosen(pads_apart=1 * mm) == [
        "the rules keep the pads of different parts 1 mm apart (pads_apart=) and parts 0 mm "
        "apart (not said)"
    ]
    assert chosen(assembly="machine", bodies_apart="0.3mm") == [
        'the rules keep the pads of different parts 0 mm apart (assembly="machine") and parts '
        "0.3 mm apart (bodies_apart=)"
    ]
    # With neither more than nothing there is nothing to say.
    assert chosen() == chosen(assembly="machine") == []
    assert chosen(assembly="hand", pads_apart=0 * mm, bodies_apart=0 * mm) == []


def test_a_board_assembled_by_machine_is_placed_as_one_that_says_nothing_of_it():
    def told(solution: Solution) -> tuple:
        return solution.poses, solution.free, solution.chosen, [p.text for p in solution.problems]

    for seed in range(6):
        plain = _crowded(seed).solve()
        assert told(_crowded(seed, assembly="machine").solve()) == told(plain)
        zero = _crowded(seed, assembly="hand", pads_apart=0 * mm, bodies_apart=0 * mm).solve()
        assert told(zero) == told(plain)
        # By hand it is not: the parts are kept apart, or have no place.
        assert told(_crowded(seed, assembly="hand").solve()) != told(plain)


def test_the_places_sifted_all_at_once_are_the_ones_found_in_turn_when_parts_are_kept_apart(
    monkeypatch,
):
    import pkidl.placement as placement

    monkeypatch.setattr(placement, "_FURTHER", Length(0))
    for seed in range(4):
        monkeypatch.setattr(placement, "_SIFT", False)
        plain = _crowded(seed, assembly="hand").solve()
        monkeypatch.setattr(placement, "_SIFT", True)
        assert _crowded(seed, assembly="hand").solve() == plain, seed
    assert sum(len(_crowded(seed, assembly="hand").solve().poses) for seed in range(4)) > 12


def test_the_distance_said_to_be_the_nearest_is_one_that_would_do_for_parts_kept_apart():
    def near(within: float) -> tuple[Board, Solution]:
        board = _assembled(HAND, U1="A B C D E", R1="A X")
        board.place(board["U1"], centre=True, facing=Edge.TOP)
        board.place(board["R1"], near=board["U1"].pin(1), within=within * mm)
        return board, board.solve()

    (problem,) = near(1.0)[1].problems
    assert problem.text.startswith("R1 has no place within 1 mm of U1.1 that is on the front")
    off = float(problem.text.split("the nearest is ")[1].split(" mm from it")[0])
    # Further than with nothing said of assembly, when it is 1.8 mm.
    assert off > 1.8
    board, solution = near(off)
    assert solution.problems == ()
    assert _pads_apart(board, solution, "R1", "U1") >= 1.27
    assert _bodies_apart(board, solution, "R1", "U1") >= 0.5
    assert "has no place" in near(round(off - 0.1, 1))[1].problems[0].text


def test_what_a_sift_leaves_out_as_too_near_is_too_near_and_a_corner_is_as_far_as_it_is():
    """Places are sifted by boxes, many at once. One nearer a part than parts are kept
    is left out only where it surely is, and one off a corner of it is as far from it as
    it is from the corner, which is further than it is across or down."""
    import numpy as np

    from pkidl.placement import _by, _off, _overlap, _surely

    pick = random.Random(66)
    taken, room = (0, 0, 2_000_000, 1_000_000), 500_000
    boxes = []
    for _ in range(4000):
        x, y = pick.randrange(-2_000_000, 3_000_000), pick.randrange(-2_000_000, 2_000_000)
        boxes.append((x, y, x + 1_000_000, y + 700_000))
    near = [_overlap(box, taken) or _off(box, taken) < room for box in boxes]
    x0, y0, x1, y1 = (np.array(side, dtype=np.int64) for side in zip(*boxes, strict=True))
    assert _by(x0, y0, x1, y1, taken, room).tolist() == near
    assert _by(x0, y0, x1, y1, taken, 0).tolist() == [_overlap(box, taken) for box in boxes]
    sure = _by(x0, y0, x1, y1, _surely(taken, room), 0).tolist()
    assert all(is_near for left_out, is_near in zip(sure, near, strict=True) if left_out)
    # Some are off a corner, less than the distance across and down and as far in all.
    grown = (taken[0] - room, taken[1] - room, taken[2] + room, taken[3] + room)
    assert sum(_overlap(box, grown) and not is_near
               for box, is_near in zip(boxes, near, strict=True)) > 10  # fmt: skip
    assert sum(sure) > 1000 and sum(near) - sum(sure) > 10


PAD = (14.5, 14.5, 15.5, 15.5)


def _a_pad_fixed(back: bool = False, **parts: str) -> tuple[Board, Any]:
    """The board with a pad 1 mm square fixed at (115, 65) on that face, from 14.5 to
    15.5 mm across the board and down it (``PAD``), and the thing it is."""
    board = _board(**parts)
    return board, board.hole("Test:TP", (115, 65), back=back)


THING = {"footprint": "Test:TP", "x": 115_000_000, "y": 65_000_000, "rot": 0.0, "back": False}


def test_a_keepout_of_something_fixed_is_a_statement_about_the_thing_and_no_part():
    board, thing = _a_pad_fixed(T1="A")
    s, line = board.keepout(thing, copper=True), _line_no()
    assert isinstance(s, Keepout) and (s.area, s.copper, s.both_sides) == (thing, True, False)
    assert str(s) == "keepout(TP at (115, 65), copper=True)"
    assert str(s.source) == f"{HERE}:{line}"
    assert s.mentions() == () and s.claims() == {}
    assert s.data() == {"keepout": THING, "copper": True, "both_sides": False}
    both = keepout(thing, both_sides=True, copper=True)
    assert str(both) == "keepout(TP at (115, 65), copper=True, both_sides=True)"
    assert both != s and both.data() == {"keepout": THING, "copper": True, "both_sides": True}
    assert s == keepout(board.fixed("TP"), copper=True)
    # It speaks of no part, adds up with any other and is never a conflict.
    board.add(both)
    assert board.statements() == (s, both) and board.statements(about="T1") == ()
    assert board.conflicts() == () and canonical([both, s]) == canonical([s, both])
    # What is kept out is said, as it is of an area of a part.
    for said in ({}, {"copper": False}, {"both_sides": True}):
        with pytest.raises(ValueError) as e:
            board.keepout(thing, **said)
        assert str(e.value) == ("keepout(TP at (115, 65)) does not say what is kept out: give "
                                "copper=True")  # fmt: skip
    # A thing of another board is not this board's to keep clear.
    theirs = _board().hole("Test:TP", (120, 65))
    with pytest.raises(LookupError) as e:
        board.keepout(theirs, copper=True)
    assert e.value.args == ("keepout(TP at (120, 65), copper=True): TP at (120, 65) is not "
                            "fixed on this board, which has TP at (115, 65)",)  # fmt: skip
    assert board.statements() == (s, both)


@pytest.mark.parametrize("back", [False, True])
@pytest.mark.parametrize("both", [False, True])
@pytest.mark.parametrize(("rot", "box"), [(0, (114, 61, 124, 69)), (90, (111, 56, 119, 66))])
def test_copper_is_kept_from_the_box_round_something_fixed_on_its_face_or_on_both(
    back, both, rot, box
):
    # The module's outline is from 1 mm left of its origin to 9 mm right of it, and
    # 4 mm above and below.
    board, thing, _ = _on_the_module(rot, back, T1="A")
    said = board.keepout(thing, copper=True, both_sides=both)
    board.place(board["T1"], against=Edge.LEFT)
    solution = board.solve()
    assert solution.ok, _told(solution)
    assert _areas(solution) == [("M at (115, 65)", box, both or not back, both or back)]
    assert solution.keepouts[0].statement == said
    # With nothing said nothing is kept from under it.
    board, thing, _ = _on_the_module(rot, back, T1="A")
    board.place(board["T1"], against=Edge.LEFT)
    assert board.solve().keepouts == ()


def test_a_keepout_of_something_fixed_keeps_no_part_out_and_follows_those_of_parts():
    # A pad on the back under a pad fixed on the front shares no face with it.
    def under(**said: bool) -> Solution:
        board, thing = _a_pad_fixed(T1="A", U1="A B C D E")
        (corner,) = board.annotate(board["U1"], corner=((0 * mm, 0 * mm), (4 * mm, 3 * mm)))
        board.place(board["U1"], against=Edge.TOP, facing=Edge.TOP)
        board.place(board["T1"], at=(15 * mm, 15 * mm), side="back")
        if said:
            board.keepout(thing, **said)
        board.keepout(corner, copper=True)
        return board.solve()

    plain, kept = under(), under(copper=True)
    assert plain.ok and kept.ok and kept.poses == plain.poses
    assert [name for name, *_ in _areas(kept)] == ['U1.area("corner")', "TP at (115, 65)"]
    assert _areas(kept)[1][1:] == (PAD_ON_THE_BOARD, True, False)
    assert _areas(kept)[0] == _areas(plain)[0]


PAD_ON_THE_BOARD = (114.5, 64.5, 115.5, 65.5)


def test_a_pad_no_track_can_reach_under_a_thing_kept_clear_is_a_problem_when_it_is_solved():
    # The module is from 114 to 124 mm across. A pad on a net whose middle is inside
    # that is one no track can reach where every face it has copper on is kept clear.
    def on_it(ref: str, x: float, back: bool = False, side: str | None = None,
              **said: bool) -> tuple[Solution, list[str]]:  # fmt: skip
        nets = {"T1": "A", "T3": "", "P1": "A B C D"}[ref]
        board, thing, _ = _on_the_module(0, back, **{ref: nets})
        placed = str(board.place(board[ref], on=thing, at=(x * mm, 0 * mm), side=side))
        kept = str(board.keepout(thing, **said))
        return board.solve(), [placed, kept]

    def told(*args: Any, **said: Any) -> list[str]:
        return [p.text for p in on_it(*args, **said)[0].problems]

    def no_track(pads: str, where: str, thing: str = "M at (115, 65)") -> str:
        them = "them" if " and " in pads else "it"
        return (f"{pads} {'are' if them == 'them' else 'is'} inside the outline of {thing}, "
                f"which is kept clear of copper {where}: no track can reach {them}")  # fmt: skip

    # A pad on the surface, on the face that is kept: no track may come to it there,
    # and no via inside the box brings one from the other face.
    solution, said = on_it("T1", 4, copper=True)
    (problem,) = solution.problems
    assert problem.text == no_track("T1.1", "on the front")
    assert problem.parts == ("T1",) and [str(s) for s in problem.statements] == said
    # It is where it was put: nothing is moved for it.
    assert solution.poses["T1"].x.mm == pytest.approx(119)
    assert told("T1", 4, True, "back", copper=True) == [no_track("T1.1", "on the back")]
    # On the face that is not kept it is reached, until that face is kept too.
    assert told("T1", 4, side="back", copper=True) == []
    assert told("T1", 4, True, copper=True) == []
    assert told("T1", 4, side="back", copper=True, both_sides=True) == [
        no_track("T1.1", "on both sides")
    ]
    # A pin in a hole is on both faces: reached from the one that is not kept.
    assert told("P1", 1, copper=True) == []
    assert told("P1", 1, True, copper=True) == []
    assert told("P1", 1, copper=True, both_sides=True) == [
        no_track("P1.1, P1.2, P1.3 and P1.4", "on both sides")
    ]
    # It is the middle of the pad that is inside or not: a pad mostly over the side of
    # the box is inside, and one whose middle is on its side is not.
    both = {"copper": True, "both_sides": True}
    assert (
        told("T1", 8.51, **both) == told("T1", 8.9, **both) == [no_track("T1.1", "on both sides")]
    )
    assert told("T1", 9, **both) == [] and told("T1", 9.5, **both) == []
    # A pad on no net has nothing to be reached for.
    assert told("T3", 4, **both) == []

    # A pad on the back under a pad fixed on the front is reached on the back until
    # the back is kept clear too.
    def under(**said: bool) -> list[str]:
        board, thing = _a_pad_fixed(T1="A")
        board.place(board["T1"], at=(15 * mm, 15 * mm), side="back")
        board.keepout(thing, **said)
        return [p.text for p in board.solve().problems]

    assert under(copper=True) == []
    assert under(copper=True, both_sides=True) == [
        no_track("T1.1", "on both sides", "TP at (115, 65)")
    ]
    # Several pads of one part are one problem, and so are two statements of one thing.
    board = _board(R1="A B")
    thing = board.hole("RF:M", (115, 65))
    placed = board.place(board["R1"], on=thing, at=(4 * mm, 0 * mm), side="back")
    front = board.keepout(thing, copper=True)
    both_sides = board.keepout(thing, copper=True, both_sides=True)
    (problem,) = board.solve().problems
    assert problem.text == no_track("R1.1 and R1.2", "on both sides")
    assert problem.statements == (placed, front, both_sides)


def test_apart_is_a_statement_about_its_parts_a_thing_and_a_distance():
    board, thing = _a_pad_fixed(T1="A", T2="B", R1="A B")
    t1, t2 = board.parts("T1", "T2")
    s, line = keep_apart([t2, t1], thing, 5 * mm), _line_no()
    assert isinstance(s, Apart) and (s.parts, s.thing, s.distance) == ((t1, t2), thing, 5 * mm)
    assert s == keep_apart((t1, t2, t1), thing, "5 mm") and s != keep_apart([t1, t2], thing, 4 * mm)
    assert s != keep_apart([t1], thing, 5 * mm)
    assert str(s) == "apart(T1, T2, TP at (115, 65), 5 mm)"
    assert str(s.source) == f"{HERE}:{line}"
    assert s.mentions() == (t1, t2) and s.claims() == {}
    assert s.data() == {"apart": ["T1", "T2"], "from": THING, "distance": 5_000_000}
    # One part is said as it is, and the board gives the statement back.
    assert keep_apart(t1, thing, 1 * mm).parts == (t1,)
    said, line = board.apart(t1, thing, "2mm"), _line_no()
    assert said == keep_apart([t1], thing, 2 * mm) and str(said.source) == f"{HERE}:{line}"
    assert str(said) == "apart(T1, TP at (115, 65), 2 mm)"
    board.add(s)
    assert board.statements(about="T1") == (said, s) and board.statements(about="T2") == (s,)
    assert board.statements(about="R1") == ()
    # Two that keep a part from a thing are both least distances, and never a conflict.
    assert board.conflicts() == () and canonical([s, said]) == canonical([said, s])
    # It is had from pkidl as the other statements are.
    import pkidl

    assert pkidl.apart is keep_apart and "apart" in pkidl.__all__


def test_apart_takes_parts_something_fixed_on_the_board_and_a_distance_to_keep():
    board, thing = _a_pad_fixed(T1="A", T2="B")
    t1, t2 = board.parts("T1", "T2")
    with pytest.raises(TypeError) as e:
        board.apart(t1, t2, 5 * mm)  # type: ignore[arg-type]
    assert str(e.value) == ("apart() keeps parts from something fixed on the board, as "
                            "board.fixed(name) gives it, and from nothing else yet: not "
                            "Part(ref='T2')")  # fmt: skip
    for bad in ([thing], [], "T1"):
        with pytest.raises(TypeError, match=r"apart\(\) takes the parts kept apart, such as "):
            board.apart(bad, thing, 5 * mm)  # type: ignore[arg-type]
    for none in (0 * mm, "-1 mm"):
        with pytest.raises(ValueError, match=r"apart\(\): -?[01] mm is not a distance to keep"):
            board.apart(t1, thing, none)
    with pytest.raises(LookupError) as e:
        board.apart(board.parts("T1", "R9"), thing, 5 * mm)
    theirs = _board().hole("Test:TP", (120, 65))
    with pytest.raises(LookupError) as e:
        board.apart(t1, theirs, 5 * mm)
    assert e.value.args == ("apart(T1, TP at (120, 65), 5 mm): TP at (120, 65) is not fixed on "
                            "this board, which has TP at (115, 65)",)  # fmt: skip
    assert board.statements() == ()
    # Solved with a thing the board has not got, it is told and nothing is kept from it.
    board.place(t1, at=(15 * mm, 15 * mm), side="back")
    said = board.apart(t1, thing, 5 * mm)
    board.fixed.remove(thing)
    (problem,) = board.solve().problems
    assert problem.text == f"{said}: TP at (115, 65) is not fixed on the board"
    assert (problem.parts, problem.statements) == (("T1",), (said,))


@pytest.mark.parametrize("side", ["front", "back"])
@pytest.mark.parametrize("back", [False, True])
def test_a_part_that_looks_for_its_place_is_kept_apart_from_a_thing_whichever_face_each_is_on(
    side, back
):
    def solved(far: float | None) -> tuple[Board, Solution]:
        board, thing = _a_pad_fixed(back, T1="A", T2="A")
        board.place(board["T1"], at=(12.5 * mm, 15 * mm), side=side)  # from 12 to 13 mm
        board.place(board["T2"], near=board["T1"], within=5 * mm, toward=Edge.RIGHT, side=side)
        if far is not None:
            board.apart(board["T2"], thing, far * mm)
        solution = board.solve()
        assert solution.ok, _told(solution)
        return board, solution

    # With nothing said it touches the part it is near, half a millimetre from the pad.
    board, solution = solved(None)
    assert _box_of(board, solution, "T2") == pytest.approx((13, 14.5, 14, 15.5))
    assert _bodies_apart(board, solution, "T2", PAD) == pytest.approx(0.5)
    # Kept 2 mm from it, it is the first 0.1 mm step that is: up the board, where a
    # corner of it is 0.5 mm across and 2 mm up from the pad's.
    board, solution = solved(2)
    assert _box_of(board, solution, "T2") == pytest.approx((13, 11.5, 14, 12.5))
    assert 2 <= _bodies_apart(board, solution, "T2", PAD) < 2.1
    # And a distance already kept changes nothing.
    board, solution = solved(0.5)
    assert _box_of(board, solution, "T2") == pytest.approx((13, 14.5, 14, 15.5))


def test_a_place_that_is_given_too_near_a_thing_a_part_is_kept_apart_from_is_told_once():
    def given(x: float, far: float = 2, back: bool = True) -> tuple[Solution, list[str]]:
        board, thing = _a_pad_fixed(back, T1="A", T2="B")
        placed = board.place(board["T1"], at=(x * mm, 15 * mm))
        board.place(board["T2"], against=Edge.LEFT)
        said = board.apart(board.parts("T1", "T2"), thing, far * mm)
        return board.solve(), [str(placed), str(said)]

    line = _line_no() - 5
    # From 16.1 to 17.1 mm across, 0.6 mm from a pad on the other face.
    solution, said = given(16.6)
    (problem,) = solution.problems
    assert problem.text == ("T1 is 0.6 mm from TP at (115, 65), and apart(T1, T2, TP at "
                            "(115, 65), 2 mm) keeps it 2 mm from it")  # fmt: skip
    assert problem.parts == ("T1",)
    assert [str(s) for s in problem.statements] == said
    assert str(problem).endswith(f"from it ({HERE}:{line}, {HERE}:{line + 2})")
    # It is where it was put, and the part far from the thing is not spoken of.
    assert solution.poses["T1"].x.mm == pytest.approx(116.6) and "T2" in solution.poses
    # As far as was said is far enough, and a hair less is not.
    assert given(18)[0].ok
    assert [p.text.partition(", and ")[0] for p in given(17.999999)[0].problems] == [
        "T1 is 1.999999 mm from TP at (115, 65)"
    ]
    # Under it, on the other face, it is no distance from it.
    assert [p.text.partition(", and ")[0] for p in given(15)[0].problems] == [
        "T1 is 0 mm from TP at (115, 65)"
    ]
    # Over it on its own face it is over it, which is what is told.
    assert [p.text for p in given(15, back=False)[0].problems] == ["T1 is over TP at (115, 65)"]
    assert [p.text.partition(", and ")[0] for p in given(16.6, back=False)[0].problems] == [
        "T1 is 0.6 mm from TP at (115, 65)"
    ]


def test_of_what_the_rules_and_each_apart_keep_a_part_from_a_thing_the_most_holds():
    # A mounting hole from 14 to 16 mm across, and a test point 0.3 mm from it.
    def by_a_hole(*far: float, x: float = 16.8) -> tuple[Problem, ...]:
        board = _board(T1="A")
        thing = board.hole("Mech:Hole", (115, 65))
        board.place(board["T1"], at=(x * mm, 15 * mm))
        board.rules(track=0.25 * mm, clearance=0.2 * mm, bodies_apart=0.5 * mm)
        for each in far:
            board.apart(board["T1"], thing, each * mm)
        assert board.conflicts() == ()
        return board.solve().problems

    rules = "rules(track=0.25 mm, clearance=0.2 mm, edge=0.5 mm, bodies_apart=0.5 mm)"
    placed = "place(T1, at=(16.8 mm, 15 mm))"
    by_the_rules = "T1 is 0.3 mm from Hole at (115, 65), and the rules keep parts 0.5 mm apart"
    # The rules keep it further than the statement does: it is told as it was.
    (problem,) = by_a_hole(0.2)
    assert problem.text == by_the_rules
    assert [str(s) for s in problem.statements] == [placed, rules]
    assert [p.text for p in by_a_hole()] == [by_the_rules]
    assert [p.text for p in by_a_hole(0.5)] == [by_the_rules]  # and where they are equal
    # The statement keeps it further: one problem, the statement's, and not the rules'.
    (problem,) = by_a_hole(2)
    assert problem.text == ("T1 is 0.3 mm from Hole at (115, 65), and apart(T1, Hole at "
                            "(115, 65), 2 mm) keeps it 2 mm from it")  # fmt: skip
    assert [str(s) for s in problem.statements] == [
        placed, "apart(T1, Hole at (115, 65), 2 mm)"
    ]  # fmt: skip
    # Between the two distances only the statement is broken.
    assert [p.text.partition(", and ")[2] for p in by_a_hole(2, x=17.5)] == [
        "apart(T1, Hole at (115, 65), 2 mm) keeps it 2 mm from it"
    ]
    assert by_a_hole(0.2, x=17.5) == () and by_a_hole(2, x=18.5) == ()
    # Of two statements the larger holds, and is the one a problem cites.
    (problem,) = by_a_hole(1, 2, x=17.2)
    assert problem.text.endswith("apart(T1, Hole at (115, 65), 2 mm) keeps it 2 mm from it")
    assert [str(s) for s in problem.statements] == [
        "place(T1, at=(17.2 mm, 15 mm))", "apart(T1, Hole at (115, 65), 2 mm)"
    ]  # fmt: skip
    assert len(by_a_hole(2, 1, x=17.5)) == 1 and by_a_hole(1, 2, x=18.5) == ()

    # A part that looks for its place keeps the larger too.
    def looked_for(*far: float) -> float:
        board = _assembled({"bodies_apart": 0.5 * mm}, T1="A", T2="A")
        thing = board.hole("Mech:Hole", (115, 65))
        board.place(board["T1"], at=(12.5 * mm, 15 * mm))
        board.place(board["T2"], near=board["T1"], within=5 * mm, toward=Edge.RIGHT)
        for each in far:
            board.apart(board["T2"], thing, each * mm)
        solution = board.solve()
        assert solution.ok, _told(solution)
        return _bodies_apart(board, solution, "T2", (14, 14, 16, 16))

    assert looked_for() == looked_for(0.2) == pytest.approx(0.5)
    assert 1 <= looked_for(1) < 1.1 and 1 <= looked_for(0.3, 1) < 1.1


def test_a_part_on_a_thing_and_kept_apart_from_it_is_told_and_stays_where_it_was_put():
    board, thing, _ = _on_the_module(0, False, T1="A", T2="B")
    placed = board.place(board["T1"], on=thing, at=(8 * mm, 2 * mm))
    said = board.apart(board.parts("T1", "T2"), thing, 2 * mm)
    board.place(board["T2"], against=Edge.LEFT)
    line = _line_no() - 3
    solution = board.solve()
    (problem,) = solution.problems
    assert problem.text == ("T1 is placed on M at (115, 65), and apart(T1, T2, M at (115, 65), "
                            "2 mm) keeps it 2 mm from it")  # fmt: skip
    assert problem.parts == ("T1",) and problem.statements == (placed, said)
    assert str(problem).endswith(f"from it ({HERE}:{line}, {HERE}:{line + 1})")
    assert _pads(board, solution, "T1")["1"] == pytest.approx((123, 67))
    assert solution.free == () and "T2" in solution.poses
    # Kept from it by two statements it is still one problem: of the one that keeps it
    # further, with both.
    more = board.apart(board["T1"], thing, 3 * mm)
    (problem,) = board.solve().problems
    assert problem.text == ("T1 is placed on M at (115, 65), and apart(T1, M at (115, 65), "
                            "3 mm) keeps it 3 mm from it")  # fmt: skip
    assert problem.parts == ("T1",) and problem.statements == (placed, said, more)


@pytest.mark.parametrize(("word", "along", "pad", "plain", "kept"), [
    # After a part from 8 to 9 mm down, with a pad on the back from 10 to 11.
    ("after", 8.5, 60.5, (9, 10), (12.25, 13.25)),
    # Before one from 14 to 15 mm down, with the pad from 12 to 13.
    ("before", 14.5, 62.5, (13, 14), (9.75, 10.75)),
])  # fmt: skip
def test_a_part_after_or_before_another_along_an_edge_is_kept_apart_from_a_thing(
    word, along, pad, plain, kept
):
    def beside(far: float | None) -> tuple[float, float]:
        board = _board(T1="A", T2="A")
        thing = board.hole("Test:TP", (100.5, pad), back=True)
        board.place(board["T1"], against=Edge.LEFT, along=along * mm)
        how: dict[str, Any] = {word: board["T1"]}
        board.place(board["T2"], against=Edge.LEFT, **how)
        if far is not None:
            board.apart(board["T2"], thing, far * mm)
        solution = board.solve()
        assert solution.ok, _told(solution)
        return _span(board, solution, "T2", Edge.LEFT)

    # A pad on the back is nothing to a part on the front until it is kept from it:
    # then it is hard against the distance, past the pad, where that is no whole step.
    assert beside(None) == pytest.approx(plain)
    assert beside(1.25) == pytest.approx(kept)


def test_a_row_beside_a_part_is_kept_apart_from_a_thing():
    # Three resistors down the right of the square, from 16.5 to 20.1 mm across and
    # 12.3 to 17.7 down, and a pad on the back 0.4 mm right of the middle one.
    pad = (20.5, 14.5, 21.5, 15.5)

    def beside(*refs: str) -> tuple[Board, Solution, str]:
        board = _by_the_square(R1="A X", R2="A Y", R3="A Z")
        thing = board.hole("Test:TP", (121, 65), back=True)
        said = board.row(board.parts("R1..R3"), beside=board["Q1"], toward=Edge.RIGHT)
        if refs:
            board.apart(board.parts(*refs), thing, 1 * mm)
        solution = board.solve()
        assert solution.ok, _told(solution)
        return board, solution, str(said)

    board, solution, said = beside()
    assert f"{said}: touching Q1, level with it" in solution.chosen
    assert _bodies_apart(board, solution, "R2", pad) == pytest.approx(0.4)
    # Every part of it kept 1 mm from the pad, the row is the nearest place that
    # keeps them all: up the side of the square, 4.2 mm, where the last of them is
    # 0.4 mm across from the pad's corner and 0.92 mm up from it.
    board, solution, said = beside("R1", "R2", "R3")
    assert f"{said}: touching Q1, 4.2 mm above level with it" in solution.chosen
    assert [_bodies_apart(board, solution, ref, pad) >= 1 for ref in ("R1", "R2", "R3")] == [
        True, True, True
    ]  # fmt: skip
    assert _bodies_apart(board, solution, "R3", pad) < 1.1
    # Only the middle one kept from it, the row moves as far as that one needs.
    board, solution, said = beside("R2")
    assert f"{said}: touching Q1, 2.4 mm above level with it" in solution.chosen
    assert 1 <= _bodies_apart(board, solution, "R2", pad) < 1.1
    assert _bodies_apart(board, solution, "R3", pad) < 1


def test_a_part_with_no_place_apart_from_a_thing_is_told_how_far_off_one_is_and_of_the_thing():
    def near(within: float, far: float | None = 2) -> tuple[Board, Solution]:
        board, thing = _a_pad_fixed(True, T1="A", T2="A")
        board.place(board["T1"], at=(12.5 * mm, 15 * mm))
        board.place(board["T2"], near=board["T1"], within=within * mm, toward=Edge.RIGHT)
        if far is not None:
            board.apart(board["T2"], thing, far * mm)
        return board, board.solve()

    assert near(1.5, None)[1].ok
    board, solution = near(1.5)
    (problem,) = solution.problems
    assert problem.text == ("T2 has no place within 1.5 mm of T1, toward the right edge, that "
                            "is on the front of the board and clear of the other parts and its "
                            "holes: the nearest is 3.2 mm from it, with TP at (115, 65) in the "
                            "way")  # fmt: skip
    # Asked for at that distance it has its place, kept from the thing, and a step
    # nearer it has not.
    board, solution = near(3.2)
    assert solution.ok and _bodies_apart(board, solution, "T2", PAD) >= 2
    assert "has no place" in near(3.1)[1].problems[0].text


def test_a_thing_is_named_as_in_the_way_as_far_off_as_the_larger_of_the_rules_and_apart():
    # A part from 12 to 13 mm across, and a pad fixed on its face from 16 to 17. The
    # part that looks for its place, kept 0.5 mm from both by the rules, is 0.5 mm
    # right of the first and 1.5 mm from the pad, which is nothing in its way.
    def near(far: float | None) -> Solution:
        board = _assembled({"bodies_apart": 0.5 * mm}, T1="A", T2="A")
        thing = board.hole("Test:TP", (116.5, 65))
        board.place(board["T1"], at=(12.5 * mm, 15 * mm))
        board.place(board["T2"], near=board["T1"], within=1.6 * mm, toward=Edge.RIGHT)
        if far is not None:
            board.apart(board["T2"], thing, far * mm)
        return board.solve()

    assert near(None).ok and near(1.5).ok
    # Kept 3 mm from the pad it has no place there, and it is the pad that is in the
    # way of most of them: as far off as the statement keeps it, not as the rules do.
    (problem,) = near(3).problems
    assert problem.text.startswith("T2 has no place within 1.6 mm of T1, toward the right edge,")
    assert problem.text.endswith(", with TP at (116.5, 65) and T1 in the way")


def test_of_two_things_of_one_kind_it_is_the_one_named_that_copper_and_parts_are_kept_from():
    # Two pads of one footprint fixed on the back: the statements name the second.
    def fixed(**parts: str) -> tuple[Board, Any]:
        board = _board(**parts)
        board.hole("Test:TP", (100.5, 52.5), back=True)
        return board, board.hole("Test:TP", (100.5, 60.5), back=True)

    board, second = fixed(T1="A")
    board.place(board["T1"], centre=True)
    board.keepout(second, copper=True)
    assert _areas(board.solve()) == [("TP at (100.5, 60.5)", (100, 60, 101, 61), False, True)]
    # After a part from 8 to 9 mm down the left edge, kept 1.25 mm from the second,
    # which is from 10 to 11: hard against that distance from it, not from the first.
    board, second = fixed(T1="A", T2="A")
    board.place(board["T1"], against=Edge.LEFT, along=8.5 * mm)
    board.place(board["T2"], against=Edge.LEFT, after=board["T1"])
    board.apart(board["T2"], second, 1.25 * mm)
    solution = board.solve()
    assert solution.ok, _told(solution)
    assert _span(board, solution, "T2", Edge.LEFT) == pytest.approx((12.25, 13.25))


# As wide as a header in the middle of an edge, and no wider.
OVER = ((9.5 * mm, 0 * mm), (20.5 * mm, 30 * mm))
FOUR: dict[int | str, str] = {1: "+12V", 2: "GND", 3: "TACH", 4: "PWM"}


def _printed(
    board: Board, solution: Solution, *alone: str
) -> tuple[list[Printed], list[tuple[str, str]]]:
    """Each label where it is printed once the parts are placed, or only those named, and
    the reference and pin of each with no place."""
    fps = [put(board.library[board.circuit.part(ref).footprint],
               Placement("", ref, "", pose.x.mm, pose.y.mm, pose.rot, pose.back))
           for ref, pose in solution.poses.items() if not alone or ref in alone]  # fmt: skip
    texts: dict[str, dict[str, str]] = {}
    for s in board.statements():
        if isinstance(s, Label):
            texts.setdefault(s.part.ref, {}).update(s.texts())
    assert board.extent is not None
    return place_labels(fps, texts, board.edge() or board.extent)


def _outline(board: Board, solution: Solution, ref: str) -> tuple[float, ...]:
    pose = solution.poses[ref]
    box = _turned(_shape(board.library[board.circuit.part(ref).footprint]), pose.rot, pose.back).box
    x, y = pose.x.nm, pose.y.nm
    return tuple(v / 1e6 for v in (box[0] + x, box[1] + y, box[2] + x, box[3] + y))


def _headed(within: float, *labels: Any, **said: Any) -> Board:
    """A header along the bottom edge, and a resistor near each of two pins, over it."""
    board = _board(P1="A B C D", R1="B X", R2="C Y")
    board.place(board["P1"], against=Edge.BOTTOM, facing=Edge.TOP)
    said = {"toward": Edge.TOP, **said}
    for ref, pin in (("R1", 2), ("R2", 3)):
        board.place(board[ref], near=board["P1"].pin(pin), within=within * mm, **said)
    board.inside(board.area(box=OVER), board.parts("R1", "R2"))
    for what in labels:
        board.label(board["P1"], what)
    return board


def test_what_is_near_a_labelled_part_goes_beyond_its_labels():
    bare = _headed(12)
    labelled = _headed(12, FOUR)
    assert bare.solve().ok and labelled.solve().ok
    assert _printed(labelled, bare.solve())[1]  # with no room kept, some are not printed
    solution = labelled.solve()
    top = _outline(labelled, solution, "P1")[1]
    printed, missed = _printed(labelled, solution)
    assert missed == [] and all(top - 4.65 <= p.box[1] < p.box[3] < top for p in printed)
    # The longest is four letters of 1 mm and its line, with 0.25 mm on each side of it.
    assert max(_outline(labelled, solution, r)[3] for r in ("R1", "R2")) <= top - 4.65
    assert solution.poses["P1"] == bare.solve().poses["P1"]


def test_the_room_is_as_deep_as_the_longest_label():
    tops = {}
    for text in ("GND", "ENABLE"):
        board = _headed(15, {1: "A", 2: text, 3: "B", 4: "C"})
        solution = board.solve()
        assert _printed(board, solution)[1] == []
        tops[text] = _outline(board, solution, "P1")[1] - _outline(board, solution, "R1")[3]
    assert tops["ENABLE"] - tops["GND"] == pytest.approx(3, abs=0.11)  # a place is on a 0.1 grid


def test_a_label_never_costs_a_part_its_place():
    # Within 5 mm of its pin there is no place beyond the labels: they give way.
    bare, labelled = _headed(5).solve(), _headed(5, FOUR).solve()
    assert bare.ok and labelled.ok
    assert labelled.poses == bare.poses
    assert _printed(_headed(5, FOUR), labelled)[1]


def test_a_part_that_cannot_go_beyond_the_labels_leaves_the_rest_their_room():
    # R1 is over pin 2 whatever is said, and R2 goes beyond the others.
    board = _headed(20, FOUR)
    board._statements = {(replace(s, within=4 * mm) if str(s).startswith("place(R1") else s): None
                         for s in board.statements()}  # fmt: skip
    solution = board.solve()
    top = _outline(board, solution, "P1")[1]
    assert solution.ok and _outline(board, solution, "R1")[3] > top - 1
    assert _outline(board, solution, "R2")[3] <= top - 4


def test_a_label_never_costs_another_part_its_place():
    # R1 has a place beyond the labels, but T1, which is by it and by nothing else, has
    # none with it there: its area of the board ends short of that.
    def said(*labels: dict[int | str, str]) -> Board:
        board = _board(P1="A B C D", R1="B X", T1="X")
        board.place(board["P1"], against=Edge.BOTTOM, facing=Edge.TOP)
        board.place(board["R1"], near=board["P1"].pin(2), within=12 * mm, toward=Edge.TOP)
        board.place(board["T1"], near=board["R1"], within=2.5 * mm)
        board.inside(board.area(box=OVER), [board["R1"]])
        board.inside(board.area(Edge.BOTTOM, share=0.2), [board["T1"]])
        for what in labels:
            board.label(board["P1"], what)
        return board

    assert said().solve().ok
    assert _Solver(said().circuit, LIBRARY, (100, 50, 130, 80),
                   canonical(said(FOUR).statements())).solution().problems  # fmt: skip
    solution = said(FOUR).solve()
    assert solution.ok and solution.poses == said().solve().poses


def test_the_room_for_labels_is_on_the_parts_face_only():
    def said(*labels: dict[int | str, str]) -> Board:
        return _headed(12, *labels, side=Side.BACK)

    assert said(FOUR).solve().poses == said().solve().poses


def test_labels_away_from_an_edge_are_on_the_side_with_room():
    # Off the edge, with a part that is given its place on the side toward the middle.
    def said(wall: bool) -> Board:
        board = _board(P1="A B C D", U1="W W W W W", R1="B X")
        board.place(board["P1"], at=(10 * mm, 18 * mm), facing=Edge.TOP)
        board.place(
            board["U1"], at=(9 * mm, 12 * mm) if wall else (9 * mm, 26 * mm), facing=Edge.TOP
        )
        board.place(board["R1"], near=board["P1"].pin(2), within=15 * mm)
        board.label(board["P1"], FOUR)
        return board

    for wall in (True, False):
        solution = said(wall).solve()
        printed, missed = _printed(said(wall), solution)
        assert solution.ok and missed == []
        assert {p.at[1] > solution.poses["P1"].y.mm for p in printed} == {wall}


def test_a_row_beside_a_labelled_part_goes_beyond_its_labels():
    board = _board(P1="A B C D", R1="B X", R2="C Y")
    board.place(board["P1"], against=Edge.BOTTOM, facing=Edge.TOP)
    board.row([board["R1"], board["R2"]], beside=board["P1"], toward=Edge.TOP)
    board.label(board["P1"], FOUR)
    solution = board.solve()
    assert solution.ok and _printed(board, solution)[1] == []


def test_a_part_labelled_whole_keeps_room_for_it():
    def said(label: bool) -> Board:
        board = _board(Q1="A B", **{f"R{n}": "A X" for n in range(1, 6)})
        board.place(board["Q1"], centre=True, facing=Edge.TOP)
        for n in range(1, 6):
            board.place(board[f"R{n}"], near=board["Q1"], within=12 * mm)
        if label:
            board.label(board["Q1"], "POWER")
        return board

    # It is printed where it would be with nothing else there.
    solution, bare = said(True).solve(), said(False).solve()
    assert solution.ok and bare.ok
    assert _printed(said(True), solution) == _printed(said(True), solution, "Q1")
    assert _printed(said(True), bare) != _printed(said(True), bare, "Q1")


def test_a_labelled_part_that_looks_for_its_place_looks_first():
    # The resistors come before V1 by their names, and would be where its labels go.
    resistors = [f"R{n}" for n in range(1, 9)]
    board = _board(T1="A", V1="A F G H", **dict.fromkeys(resistors, "A X"))
    board.place(board["T1"], at=(15 * mm, 15 * mm))
    for ref in (*resistors, "V1"):
        board.place(board[ref], near=board["T1"], within=14 * mm)
    board.label(board["V1"], FOUR)
    solution = board.solve()
    assert solution.ok and _printed(board, solution)[1] == []
    assert _printed(board, solution) == _printed(board, solution, "V1", "T1")


def test_the_order_labels_are_said_in_does_not_matter_to_the_placement():
    one = _headed(12, {1: "+12V", 3: "TACH"}, {2: "GND"}).solve()
    two = _headed(12, {2: "GND"}, {3: "TACH", 1: "+12V"}).solve()
    assert one.poses == two.poses
