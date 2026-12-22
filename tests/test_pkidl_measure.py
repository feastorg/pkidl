"""pkidl.measure: a net's filled pieces joined across layers by its vias and pads."""

import pytest
from shapely.geometry import Polygon

from pkidl.measure import Kept, regions, shares
from pkidl.sexpr import parse

ZONE = """(zone (net "{net}") (layer "{layer}")
  (filled_polygon (layer "{layer}") (pts {pts})))"""


def _square(x0: float, y0: float, x1: float, y1: float) -> str:
    return " ".join(f"(xy {x} {y})" for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1)))


def _board(*items: str) -> list:
    return parse("(kicad_pcb " + " ".join(items) + ")")


FRONT = ZONE.format(net="GND", layer="F.Cu", pts=_square(0, 0, 10, 10))
BACK = ZONE.format(net="GND", layer="B.Cu", pts=_square(5, 5, 20, 20))


def test_a_via_in_both_pieces_joins_them():
    joined = _board(FRONT, BACK, '(via (at 7 7) (size 0.8) (net "GND"))')
    assert regions(joined)["GND"].count == 1
    assert regions(joined)["GND"].pieces == {"F.Cu": 1, "B.Cu": 1}


def test_pieces_without_a_shared_joint_stay_apart():
    outside = _board(FRONT, BACK, '(via (at 15 15) (size 0.8) (net "GND"))')
    other_net = _board(FRONT, BACK, '(via (at 7 7) (size 0.8) (net "VS"))')
    assert regions(outside)["GND"].count == 2
    assert regions(other_net)["GND"].count == 2


def test_a_through_hole_pad_of_the_net_joins_them():
    pad = """(footprint "J" (at 7 7) (property "Reference" "J1")
      (pad "1" thru_hole circle (at 0 0) (size 2 2) (layers "*.Cu") (net "GND")))"""
    assert regions(_board(FRONT, BACK, pad))["GND"].count == 1


def test_a_teardrop_is_not_a_pour():
    # KiCad saves a teardrop as a zone: 1,312 of GateMateA1-EVB's 1,330 zones are.
    drop = ZONE.format(net="VS", layer="F.Cu", pts=_square(30, 30, 31, 31)).replace(
        '(layer "F.Cu")', '(layer "F.Cu") (attr (teardrop (type padvia)))', 1
    )
    got = regions(_board(FRONT, drop))
    assert set(got) == {"GND"} and got["GND"].count == 1


def test_keepouts_and_other_nets_are_not_counted():
    keepout = '(zone (net "") (layer "F.Cu") (keepout (tracks not_allowed)))'
    vs = ZONE.format(net="VS", layer="F.Cu", pts=_square(30, 30, 40, 40))
    got = regions(_board(FRONT, keepout, vs), {"GND"})
    assert set(got) == {"GND"} and got["GND"].count == 1


def _zone(net: str, layer: str, outline: str, *fills: str) -> str:
    said = " ".join(f'(filled_polygon (layer "{layer}") (pts {pts}))' for pts in fills)
    return f'(zone (net "{net}") (layer "{layer}") (polygon (pts {outline})) {said})'


def test_the_share_of_a_pour_is_its_copper_over_its_outline_on_the_board():
    outline = _square(0, 0, 10, 10)
    # A fill with a hole is one outline that goes in to it by a slit and back.
    holed = ("(xy 0 0) (xy 10 0) (xy 10 5) (xy 6 5) (xy 6 4) (xy 4 4) (xy 4 6) (xy 6 6) "
             "(xy 6 5) (xy 10 5) (xy 10 10) (xy 0 10)")  # fmt: skip
    board = _board(
        _zone("GND", "B.Cu", outline, holed),
        _zone("GND", "F.Cu", outline, _square(0, 0, 5, 5), _square(5, 5, 10, 10)),
        _zone("VS", "F.Cu", _square(-10, 0, 10, 10), _square(0, 0, 5, 10)),
        _zone("X", "F.Cu", outline),
        '(zone (net "") (layer "F.Cu") (keepout (tracks not_allowed)))',
    )
    got = shares(board, Polygon([(0, 0), (10, 0), (10, 10), (0, 10)]))
    assert got == pytest.approx({
        ("GND", "B.Cu"): 0.96, ("GND", "F.Cu"): 0.5, ("VS", "F.Cu"): 0.5, ("X", "F.Cu"): 0,
    })  # fmt: skip
    assert shares(board)["VS", "F.Cu"] == pytest.approx(0.25)  # the outline off it as well


def test_what_is_left_of_a_pour_is_said_with_the_tracks_that_cut_it():
    assert str(Kept("GND", "B.Cu", 0.8312, (("TXD", 5.3), ("RXD", 4.0)))) == (
        "GND is copper over 83.1% of its pour on B.Cu, kept whole but for 9.3 mm of track: "
        "TXD 5.3 mm, RXD 4 mm"
    )
    assert str(Kept("GND", "B.Cu", 0.9, ())) == (
        "GND is copper over 90.0% of its pour on B.Cu, kept whole: no other net has a track there"
    )
