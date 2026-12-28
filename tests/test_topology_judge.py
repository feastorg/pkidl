"""The judge of the topology experiment, on a small board whose fills are written here: it
needs no KiCad, and each measure moves when the thing it measures is broken."""

import copy
import importlib
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from pkidl.sexpr import Node, find, find_all, num, parse

sys.path.insert(0, str(Path(__file__).parents[1] / "experiments" / "topology"))
judge = importlib.import_module("judge")

LIMITS = {"currents": "usb-parallel", "ground": "GND", "about": ["P1"], "parts": 0,
          "track": 0.0, "bare_track": 1.0, "pours": {"+5V F.Cu": 0.0, "GND B.Cu": 0.0}}  # fmt: skip
CLEAN = {"violations": [], "unconnected_items": []}
Ring = list[tuple[float, float]]


def box(x0: float, y0: float, x1: float, y1: float) -> Ring:
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def pts(ring: Ring) -> str:
    return "(pts " + " ".join(f"(xy {x} {y})" for x, y in ring) + ")"


def zone(net: str, layer: str, *fills: Ring) -> str:
    filled = " ".join(f'(filled_polygon (layer "{layer}") {pts(f)})' for f in fills)
    return (f'(zone (net "{net}") (layer "{layer}") (connect_pads yes (clearance 0.2)) '
            f"(min_thickness 0.25) (fill yes (thermal_gap 0.2) (thermal_bridge_width 0.5)) "
            f"(polygon {pts(box(0, 0, 40, 20))}) {filled})")  # fmt: skip


def part(ref: str, x: float, y: float, *pads: tuple[str, float, str]) -> str:
    drawn = " ".join(
        f'(pad "{n}" smd rect (at {dx} 0) (size 1 1) (layers "F.Cu") (net "{net}"))'
        for n, dx, net in pads
    )
    return f'(footprint "a:b" (layer "F.Cu") (at {x} {y}) (property "Reference" "{ref}") {drawn})'


# The back is ground, with a hole in it that its outline reaches by a slit, as KiCad writes one.
HOLED: Ring = [(0, 0), (40, 0), (40, 20), (0, 20), (0, 10), (18, 10), (18, 11), (20, 11), (20, 9),
               (18, 9), (18, 10), (0, 10)]  # fmt: skip


@pytest.fixture
def board() -> Node:
    return parse("\n".join([
        "(kicad_pcb",
        part("P1", 5, 5, ("1", 0, "Net-(C2-Pad1)"), ("4", 2, "GND")),
        part("FB1", 10, 5, ("1", 0, "Net-(C2-Pad1)"), ("2", 2, "+5V")),
        part("P2", 30, 5, ("10", 0, "+5V"), ("9", 2, "GND")),
        part("R1", 5, 15, ("1", 0, "SIG")),
        '(segment (start 5 5) (end 10 5) (width 0.2) (layer "F.Cu") (net "Net-(C2-Pad1)"))',
        '(segment (start 5 15) (end 35 15) (width 0.2) (layer "F.Cu") (net "SIG"))',
        '(via (at 35 15) (size 0.8) (drill 0.4) (layers "F.Cu" "B.Cu") (net "SIG"))',
        zone("+5V", "F.Cu", box(11.5, 3, 30.5, 7)),
        zone("GND", "B.Cu", HOLED),
        ")",
    ]))  # fmt: skip


def figures(old: Node, new: Node, report: dict = CLEAN) -> dict[str, tuple]:
    rows = judge.conditions(old, new, report, CLEAN, LIMITS)
    return {r.what.split(" before")[0]: (r.figure, r.ok) for r in rows}


def one(found: dict[str, tuple], what: str) -> tuple:
    return next(v for k, v in found.items() if what in k)


def test_a_board_against_itself_is_all_nothing(board):
    rows = judge.conditions(board, copy.deepcopy(board), CLEAN, CLEAN, LIMITS)
    assert not [r for r in rows if r.condition != 2 and r.figure]
    assert not [r for r in rows if r.condition != 2 and r.ok is False]
    assert one(figures(board, board), "neck of +5V")[1]


def test_the_area_of_a_fill_is_less_its_holes(board):
    areas = {key: shape.area for key, shape in judge.pours(board).items()}
    assert areas == {("+5V", "F.Cu"): pytest.approx(76), ("GND", "B.Cu"): pytest.approx(796)}


def test_a_board_that_was_never_filled_is_refused(board):
    for z in find_all(board, "zone"):
        z[:] = [n for n in z if not (isinstance(n, list) and n[0] == "filled_polygon")]
    with pytest.raises(ValueError, match="no pour of the board is filled"):
        judge.pours(board)


def fill(board: Node, net: str, *rings: Ring) -> None:
    zones = find_all(board, "zone")
    k = next(k for k, z in enumerate(zones) if (n := find(z, "net")) and n[1] == net)
    layer = find(zones[k], "layer")
    assert layer is not None
    board[board.index(zones[k])] = parse(zone(net, str(layer[1]), *rings))


def move_track(board: Node) -> None:
    track = find_all(board, "segment")[1]
    for end in ("start", "end"):
        at = find(track, end)
        assert at is not None
        at[2] = num(16)


def move_part(board: Node) -> None:
    at = find(find_all(board, "footprint")[3], "at")
    assert at is not None
    at[1] = num(5.5)


def delete_pour(board: Node) -> None:
    board.remove(find_all(board, "zone")[0])


def slit_pour(board: Node) -> None:
    fill(board, "+5V", [(11.5, 3), (20, 3), (20, 6), (20.5, 6), (20.5, 3), (30.5, 3),
                        (30.5, 7), (11.5, 7)])  # fmt: skip


def cut_ground(board: Node) -> None:
    fill(board, "GND", box(0, 0, 10, 20), box(16, 0, 40, 20))


@pytest.mark.parametrize(("breaks", "what", "figure"), [
    (move_track, "share of the track", 60 / 70),
    (move_part, "other parts moved ['R1']", 1),
    (delete_pour, "pour +5V F.Cu", 1),
    (slit_pour, "pour +5V F.Cu", 1.5 / 76),
    (cut_ground, "SIG, mm without ground", 6),
])  # fmt: skip
def test_each_measure_moves_with_what_it_measures(
    board: Node, breaks: Callable[[Node], None], what: str, figure: float
):
    new = copy.deepcopy(board)
    breaks(new)
    assert one(figures(board, new), what) == (pytest.approx(figure, abs=1e-3), False)


def test_a_slit_pour_has_a_narrower_neck(board):
    new = copy.deepcopy(board)
    slit_pour(new)
    was, now = (one(figures(board, b), "neck of +5V")[0] for b in (board, new))
    assert now == pytest.approx(1, abs=1e-3) and was > 1.5


def test_a_shift_of_the_whole_board_is_not_forgiven(board):
    new = copy.deepcopy(board)
    for item in (*find_all(new, "footprint"), *find_all(new, "via")):
        at = find(item, "at")
        assert at is not None
        at[1] = num(float(at[1]) + 4)
    found = figures(board, new)
    assert one(found, "other parts moved") == (3, False)


def test_track_by_a_pad_or_a_via_is_not_counted(board):
    # Ground is cut round the via at x = 35, as its clearance has it, and no further.
    fill(board, "GND", box(0, 0, 34.4, 20), box(35.6, 0, 40, 20))
    assert judge.bare_track(board, "GND")["SIG"] == pytest.approx(0, abs=1e-6)
    fill(board, "GND", box(0, 0, 33.4, 20), box(35.6, 0, 40, 20))
    assert judge.bare_track(board, "GND")["SIG"] == pytest.approx(35 - 33.4 - 0.61, abs=0.01)


def test_errors_the_footprints_have_are_let_be_and_no_more():
    error = {"type": "clearance", "severity": "error"}
    one_, two = ({**CLEAN, "violations": [error] * n} for n in (1, 2))
    rows = judge.kicad(two, one_)
    assert [(r.figure, r.ok) for r in rows] == [(2, False), (1, False), (0, True)]
    assert all(r.ok for r in judge.kicad(one_, one_))
    open_ = {**CLEAN, "unconnected_items": [{}]}
    assert [r.ok for r in judge.kicad(open_, CLEAN)] == [True, False]
