"""pkidl's stitching vias: a grid, kept off other copper, holes and the edge."""

import math

import pytest
from shapely.geometry import LineString, box
from shapely.geometry import Point as Dot

from pkidl import Board
from pkidl.fill import cut_off
from pkidl.sexpr import Node, parse
from pkidl.stitch import Stitched, stitch_points, stitches

OUTLINE = [(0.0, 0.0), (20.0, 0.0), (20.0, 20.0), (0.0, 20.0)]
TRACK = '(segment (start 0 10) (end 20 10) (width 1) (layer "F.Cu") (net "{net}"))'


def _points(items, keep_from=None):
    return stitch_points(items, "GND", OUTLINE, pitch=2.0, diameter=0.8, clearance=0.5,
                         edge=0.5, keep_from=keep_from)  # fmt: skip


def test_grid_keeps_off_other_nets_and_the_edge():
    pts = _points([parse(TRACK.format(net="SIG"))])
    assert pts
    # A via (r 0.4) keeps 0.5 from the 1 mm track's edge: centres at least 1.4 from y=10.
    assert all(abs(y - 10) >= 1.4 for _, y in pts)
    assert all(0.9 <= c <= 19.1 for p in pts for c in p)
    assert any(abs(y - 10) < 1.4 for _, y in _points([parse(TRACK.format(net="GND"))]))


def test_keep_from_holds_a_net_further_away():
    pts = _points([parse(TRACK.format(net="HV"))], keep_from={"HV": 5.6})
    assert pts and all(abs(y - 10) - 0.5 - 0.4 >= 5.6 for _, y in pts)


def test_pads_of_any_net_are_avoided():
    pad = parse('(footprint "P" (at 9 9) (property "Reference" "P1") (pad "1" thru_hole '
                'circle (at 0 0) (size 2 2) (layers "*.Cu") (net "GND")))')  # fmt: skip
    pts = _points([pad])
    assert all(math.dist(p, (9, 9)) >= 0.4 + 1 + 0.5 for p in pts)
    assert (9.0, 9.0) not in pts


def test_no_via_in_a_pocket_the_fill_would_drop():
    """A square of another net's tracks encloses a pocket; the pour there is an island the
    fill drops, so a via in it would connect on one layer only. None goes there, on
    either layer's account."""
    box = [((6, 6), (14, 6)), ((14, 6), (14, 14)), ((14, 14), (6, 14)), ((6, 14), (6, 6))]
    items = [parse(f'(segment (start {a[0]} {a[1]}) (end {b[0]} {b[1]}) (width 0.5) '
                   f'(layer "B.Cu") (net "SIG"))') for a, b in box]  # fmt: skip
    pts = _points(items)
    assert pts
    assert not [p for p in pts if 6 < p[0] < 14 and 6 < p[1] < 14]


def test_no_via_in_an_avoided_area():
    keepout = [(4.0, 4.0), (16.0, 4.0), (16.0, 16.0), (4.0, 16.0)]
    pts = stitch_points([], "GND", OUTLINE, pitch=2.0, diameter=0.8, clearance=0.5, edge=0.5,
                        avoid=[keepout])  # fmt: skip
    assert pts and not [p for p in pts if 3.1 < p[0] < 16.9 and 3.1 < p[1] < 16.9]


# A pad whose copper is 3 mm to the right of its hole, on a part turned a quarter: on the
# board the copper is 3 mm above the hole, at (10, 7), and 3 mm wide by 2 high.
OFFSET = """(footprint "P" (at 10 10 90) (property "Reference" "P1") (pad "1" thru_hole
    rect (at 0 0 90) (size 2 3) (drill 1 (offset 3 0)) (layers "*.Cu") (net "{net}")))"""


@pytest.mark.parametrize("net", ["GND", "SIG"])
def test_a_pad_is_kept_clear_of_where_its_copper_is_and_so_is_its_hole(net):
    pad, copper, hole = parse(OFFSET.format(net=net)), box(8.5, 6, 11.5, 8), Dot(10, 10)
    grid = stitch_points([pad], "GND", OUTLINE, pitch=0.5, diameter=0.8, clearance=0.5,
                         edge=0.5, fill_gap=0.5)  # fmt: skip
    board = _board()
    board.footprint(pad)
    for pts in (grid, _stitches(board, every=1.0)):
        assert min(copper.distance(Dot(p)) for p in pts) >= 0.4 + 0.2
        assert min(hole.distance(Dot(p)) for p in pts) >= 0.4 + 0.5 + 0.2
    # And no further: under the hole, where copper taken to be at it would be.
    assert (10.25, 11.75) in grid
    assert all(copper.distance(Dot(p)) >= 0.4 + 0.5 for p in grid)


def _board(pad: tuple[float, float] | None = (2, 18), **zone: float) -> Board:
    """A board 20 mm square with GND poured on both faces and one through pad on it."""
    board = Board()
    board.outline_rounded_rect(0, 0, 20, 20, 0)
    for layer in ("F.Cu", "B.Cu"):
        board.zone("GND", layer, OUTLINE, clearance=0.2, thermal_gap=0.2, **zone)  # type: ignore[arg-type]
    if pad is not None:
        board.footprint(_pad("J1", *pad))
    return board


def _pad(ref: str, x: float, y: float, kind: str = "thru_hole", layers: str = "*.Cu") -> Node:
    drill = "(drill 1)" if kind == "thru_hole" else ""
    return parse(f'(footprint "P" (at {x} {y}) (property "Reference" "{ref}") (pad "1" {kind} '
                 f'circle (at 0 0) (size 1.6 1.6) {drill} (layers "{layers}") '
                 '(net "GND")))')  # fmt: skip


def _stitches(board: Board, every: float = 5.0) -> list[tuple[float, float]]:
    edge = board.edge()
    assert edge is not None
    return stitches(board.items, "GND", edge, 0.5, {"": 0.25}, every=every, diameter=0.8,
                    clearance=0.2)  # fmt: skip


def _ring(board: Board, x0: float, y0: float, x1: float, y1: float, layer: str) -> None:
    for a, b in (((x0, y0), (x1, y0)), ((x1, y0), (x1, y1)), ((x1, y1), (x0, y1)),
                 ((x0, y1), (x0, y0))):  # fmt: skip
        board.track(a, b, 0.25, "SIG", layer)


def test_two_bare_pours_are_stitched_on_a_grid():
    at = (2.5, 7.5, 12.5, 17.5)
    assert _stitches(_board(pad=(1, 19))) == [(x, y) for x in at for y in at]


def test_where_the_grid_is_taken_a_via_goes_in_beside_it():
    board = _board()
    board.track((7.5, 0), (7.5, 20), 0.25, "SIG", "B.Cu")  # over a whole line of the grid
    pts = _stitches(board)
    track = LineString([(7.5, 0), (7.5, 20)]).buffer(0.125)
    assert min(track.distance(Dot(p)) for p in pts) >= 0.4 + 0.2
    # Wherever there is room, there is a via as near as the grid would have one.
    for x, y in ((i / 4, j / 4) for i in range(5, 76) for j in range(5, 76)):
        if track.distance(Dot(x, y)) >= 0.75 and math.dist((x, y), (2, 18)) >= 1.5:
            assert min(math.dist((x, y), p) for p in pts) <= 0.8 * 5 + 0.01, (x, y)


def test_a_piece_of_pour_no_pad_is_on_is_kept_by_a_via():
    board = _board()
    _ring(board, 8, 8, 10.4, 10.4, "F.Cu")  # off the grid, and room for a via or two
    inside = [p for p in _stitches(board) if 8 < p[0] < 10.4 and 8 < p[1] < 10.4]
    assert len(inside) == 1


def test_a_pad_on_a_piece_of_pour_apart_is_joined_through_the_other_face():
    board = _board()
    board.footprint(_pad("J2", 18, 2))
    board.footprint(_pad("C1", 9, 9, "smd", "F.Cu"))
    _ring(board, 7, 7, 12.4, 11, "F.Cu")
    edge = board.edge()
    assert edge is not None
    assert [c.pads for c in cut_off(board.items, edge, 0.5)] == [("C1.1",)]
    for p in _stitches(board):
        board.via(p, 0.8, 0.4, "GND")
    assert cut_off(board.items, edge, 0.5) == []


def test_pieces_no_pad_is_joined_to_are_not_joined_to_each_other():
    board = _board()
    _ring(board, 8, 8, 14, 14, "F.Cu")
    _ring(board, 8, 8, 14, 14, "B.Cu")
    pts = _stitches(board)
    assert pts and not [p for p in pts if 8 < p[0] < 14 and 8 < p[1] < 14]
    assert _stitches(_board(pad=None)) == []


def test_no_via_where_an_area_keeps_vias_out_or_another_pour_is():
    board = _board()
    board.rule_area("quiet", "B.Cu", [(0, 0), (8, 0), (8, 8), (0, 8)], pours=True)
    board.zone("VCC", "F.Cu", [(12, 0), (20, 0), (20, 8), (12, 8)], clearance=0.2, priority=1)
    board.footprint(parse('(footprint "V" (at 16 4) (property "Reference" "V1") (pad "1" smd '
                          'rect (at 0 0) (size 1 1) (layers "F.Cu") (net "VCC")))'))  # fmt: skip
    pts = _stitches(board, every=2.0)
    for area in (box(0, 0, 8, 8), box(12, 0.5, 19.5, 8)):
        assert min(area.distance(Dot(p)) for p in pts) >= 0.4 - 1e-9


def test_a_via_there_already_is_kept_off_and_counts():
    board = _board()
    board.via((7.9, 7.6), 0.8, 0.4, "GND")
    pts = _stitches(board)
    assert pts == [p for p in _stitches(_board()) if p != (7.5, 7.5)]
    assert min(math.dist(p, (7.9, 7.6)) for p in pts) >= 1.0


def test_how_many_vias_stitch_a_net_is_said():
    assert str(Stitched("GND", ((1, 1), (2, 2)))) == "2 vias stitch the pours of GND"
    assert str(Stitched("GND", ((1, 1),))) == "1 via stitches the pours of GND"
    assert str(Stitched("GND", ())) == ("no via stitches the pours of GND: "
                                        "nowhere is there room for one")  # fmt: skip
