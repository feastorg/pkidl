"""pkidl.Board.pour: a net's pour by intent, the whole board or around its pads."""

import pytest

from pkidl.board import Board
from pkidl.intent import Side
from pkidl.sexpr import find, find_all, parse

PART = """(footprint "R" (at {x} {y}) (property "Reference" "{ref}")
  (pad "1" smd rect (at 0 0) (size 1 2) (layers "F.Cu") (net "VS"))
  (pad "2" smd rect (at 3 0) (size 1 1) (layers "F.Cu") (net "GND")))"""


def _outline(board: Board) -> list[tuple[float, float]]:
    zone = board.items[-1]
    pts = find(find(zone, "polygon"), "pts")  # type: ignore[arg-type]
    return [(float(p[1]), float(p[2])) for p in find_all(pts, "xy")]  # type: ignore[arg-type]


def test_a_pour_with_nothing_around_covers_the_board():
    board = Board()
    board.outline_rounded_rect(0, 0, 40, 30, 2)
    board.pour("GND", "B.Cu", solid=True)
    assert _outline(board) == [(0, 0), (40, 0), (40, 30), (0, 30)]
    assert find(board.items[-1], "layer") == ["layer", "B.Cu"]


def test_a_whole_board_pour_needs_the_outline_first():
    with pytest.raises(ValueError, match="outline"):
        Board().pour("GND", "B.Cu")


def test_a_pour_around_parts_hulls_its_nets_pads_grown_by_the_margin():
    parts = [parse(PART.format(x=10, y=10, ref="R1")), parse(PART.format(x=20, y=14, ref="R2"))]
    board = Board()
    board.pour("VS", "F.Cu", around=parts, margin=0.5)
    # Each VS pad, 1 x 2, is a 2 x 2 square grown to 3 x 3: about (10, 10) and (20, 14).
    assert sorted(_outline(board)) == sorted(
        [(8.5, 8.5), (11.5, 8.5), (21.5, 12.5), (21.5, 15.5), (18.5, 15.5), (8.5, 11.5)]
    )


def test_a_pour_around_parts_without_the_net_says_so():
    with pytest.raises(ValueError, match="no pad on net 'OUT1'"):
        Board().pour("OUT1", "F.Cu", around=[parse(PART.format(x=0, y=0, ref="R1"))])


@pytest.mark.parametrize(
    ("tented", "front", "back"),
    [
        (True, "yes", "yes"),
        (False, "no", "no"),
        ("front", "yes", "no"),
        (Side.BACK, "no", "yes"),
    ],
)
def test_a_via_says_each_face_its_mask_covers(tented, front, back):
    # Face by face: KiCad 10 passes over a via's `(tenting none)`.
    board = Board()
    board.via((5, 5), 2.0, 1.0, "", tented=tented)
    said = [[str(v) for v in face] for face in find(board.items[-1], "tenting")[1:]]  # type: ignore[index]
    assert said == [["front", front], ["back", back]]


def test_a_via_that_does_not_say_is_left_to_the_boards_default():
    board = Board()
    board.via((5, 5), 2.0, 1.0, "")
    assert find(board.items[-1], "tenting") is None


@pytest.mark.parametrize("tented", ["top", 1, 0])
def test_a_via_tented_as_nothing_there_is_says_so(tented):
    with pytest.raises(ValueError, match=f"tented= {tented!r} is not"):
        Board().via((5, 5), 2.0, 1.0, "", tented=tented)


def test_an_outline_with_no_radius_has_square_corners_and_no_arcs():
    board = Board()
    board.outline_rounded_rect(0, 0, 70, 30, 0)
    assert [str(item[0]) for item in board.items] == ["gr_line"] * 4
    edge = board.edge()
    assert edge is not None and edge.area == 70 * 30
