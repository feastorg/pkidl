"""pkidl places silkscreen text clear of pads, other silk and the board edge."""

import copy

from shapely.geometry import Polygon

from pkidl.board import Board
from pkidl.footprint import board_xy
from pkidl.sexpr import Node, find, find_all, parse
from pkidl.silk import nearest_clear_spot, place_references, text_box

PART = """(footprint "R" (at {x} {y}) (layer "F.Cu")
  (property "Reference" "{ref}" (at 0 0) (layer "F.SilkS")
    (effects (font (size 1 1) (thickness 0.15))))
  (fp_line (start -1.5 -1) (end 1.5 -1) (layer "F.CrtYd"))
  (fp_line (start -1.5 1) (end 1.5 1) (layer "F.CrtYd"))
  (pad "1" smd rect (at -0.9 0) (size 1 1.2) (layers "F.Cu"))
  (pad "2" smd rect (at 0.9 0) (size 1 1.2) (layers "F.Cu")))"""
OUTLINE = (0.0, 0.0, 40.0, 30.0)


def _ref_box(fp):
    prop = next(p for p in find_all(fp, "property") if p[1] == "Reference")
    at = find(prop, "at")
    assert at is not None
    return text_box(str(prop[2]), board_xy(fp, float(at[1]), float(at[2])), 1.0, 0.15, 0.0)


def test_reference_leaves_its_pads():
    fp = parse(PART.format(x=20, y=15, ref="R1"))
    assert place_references([fp], OUTLINE) == {}
    x0, y0, x1, y1 = _ref_box(fp)
    assert y1 <= 15 - 0.6 or y0 >= 15 + 0.6  # above or below the 1.2 mm pads


def test_reference_with_no_room_goes_to_fab():
    fp = parse(PART.format(x=20, y=15, ref="R1"))
    # Pads of a neighbour fill every spot around it.
    wall = parse('(footprint "W" (at 20 15) (layer "F.Cu") (property "Reference" "W1" '
                 '(at 0 0) (layer "F.Fab")) (pad "1" smd rect (at 0 0) (size 14 12) '
                 '(layers "F.Cu")))')  # fmt: skip
    assert place_references([fp, wall], OUTLINE) == {"R1": "F.Fab"}


def test_rotated_text_box_is_rotated():
    x0, y0, x1, y1 = text_box("ABCD", (0, 0), 1.0, 0.0, 90)
    assert round(x1 - x0, 6) == 1.0 and round(y1 - y0, 6) == 4.0
    x0, y0, x1, y1 = text_box("ABCD", (0, 0), 1.0, 0.0, 45)
    assert round(x1 - x0, 3) == round(y1 - y0, 3) == round(5 / 2**0.5, 3)


def test_nearest_clear_spot_steps_off_a_part():
    fp = parse(PART.format(x=20, y=15, ref="R1"))
    spot = nearest_clear_spot([fp], "LABEL", (20, 15), OUTLINE)
    assert spot is not None and spot != (20, 15)
    bx0, by0, bx1, by1 = text_box("LABEL", spot, 1.0, 0.15, 0)
    assert bx1 <= 20 - 1.4 or bx0 >= 20 + 1.4 or by1 <= 15 - 0.6 or by0 >= 15 + 0.6


def test_reference_skips_a_spot_on_a_neighbours_pad():
    """The first spot tried, above the part, is on a neighbour's pad: the next is used."""
    fp = parse(PART.format(x=20, y=15, ref="R1"))
    above = parse('(footprint "P" (at 20 13.3) (layer "F.Cu") (property "Reference" "P1" '
                  '(at 0 0) (layer "F.Fab")) (pad "1" smd rect (at 0 0) (size 3 1) '
                  '(layers "F.Cu")))')  # fmt: skip
    assert place_references([fp, above], OUTLINE) == {}
    x0, y0, x1, y1 = _ref_box(fp)
    assert y0 >= 15 + 0.6  # below the part, not on the pad above it


def test_text_keeps_off_a_via_whose_mask_is_open_on_its_face():
    def spot(tented, layer="F.SilkS"):
        board = Board()
        board.via((20, 15), 2.0, 1.0, "", tented=tented)
        return nearest_clear_spot(board.items, "AB", (20, 15), OUTLINE, layer=layer)

    assert spot(None) == spot(True) == spot("front") == (20, 15)
    for at in (spot(False), spot("back"), spot("front", "B.SilkS")):
        assert at is not None
        x0, y0, x1, y1 = text_box("AB", at, 1.0, 0.15, 0)
        assert x1 <= 19 or x0 >= 21 or y1 <= 14 or y0 >= 16


def _neighbour(at: str, inside: str, face: str = "F") -> Node:
    return parse(f'(footprint "N" (layer "{face}.Cu") (at {at}) (property "Reference" "N1" '
                 f'(at 0 0) (layer "{face}.Fab")) {inside})')  # fmt: skip


def test_reference_keeps_off_another_parts_body():
    """A text under a part is hidden once the part is on the board."""
    fp = parse(PART.format(x=20, y=15, ref="R1"))
    body = '(fp_rect (start -6 -4) (end 6 4) (layer "{}.Fab"))'
    assert (
        place_references([fp, _neighbour("20 9.5", body.format("F"))], OUTLINE, legible=True) == {}
    )
    assert _ref_box(fp)[1] >= 15 + 0.6  # below: above is the neighbour
    # On the other face it hides nothing.
    fp = parse(PART.format(x=20, y=15, ref="R1"))
    place_references([fp, _neighbour("20 9.5", body.format("B"), "B")], OUTLINE, legible=True)
    assert _ref_box(fp)[3] <= 15 - 0.6


def test_reference_is_not_nearer_to_another_part_than_to_its_own():
    """All round the part are others, and the first clear places are by those."""
    fp = parse(PART.format(x=20, y=15, ref="R1"))
    walls = [_neighbour(at, f'(pad "1" smd rect (at 0 0) (size {size}) (layers "F.Cu"))')
             for at, size in (("20 12.5", "7 2"), ("20 17.5", "7 2"), ("22.5 15", "1.5 2.4"),
                              ("17.5 15", "1.5 2.4"))]  # fmt: skip
    assert place_references([copy.deepcopy(fp), *walls], OUTLINE) == {}
    assert place_references([fp, *walls], OUTLINE, legible=True) == {"R1": "F.Fab"}


def test_a_legible_reference_is_beside_a_body_with_no_courtyard():
    """The library has the reference on the first pin, at one end of the part."""
    pads = "".join(f'(pad "{n}" smd rect (at {2 * n} 0) (size 1 1) (layers "F.Cu"))'
                   for n in range(8))  # fmt: skip
    fp = parse('(footprint "H" (at 10 15) (layer "F.Cu") (property "Reference" "J1" (at 0 0) '
               f'(layer "F.SilkS")) {pads})')  # fmt: skip
    place_references([fp], OUTLINE, legible=True)
    x0, _, x1, _ = _ref_box(fp)
    assert (x0 + x1) / 2 == 17  # over the middle of it


def test_a_legible_reference_is_off_a_vias_hole():
    board = Board()
    board.via((20, 13.2), 0.6, 0.3, "")
    fp = parse(PART.format(x=20, y=15, ref="R1"))
    place_references([fp, *board.items], OUTLINE, legible=True)
    assert _ref_box(fp)[1] >= 15 + 0.6  # below: above is the via


def test_text_keeps_off_a_pads_copper_where_the_drill_is_offset_from_it():
    """#70: the copper of this pad is 3 mm below its hole, and turned, 3 mm to its right."""
    pad = '(pad "1" thru_hole rect (at 0 0{}) (size 2 2) (drill 1 (offset 0 3)) (layers "*.Cu"))'

    def clear(turned: str, at: tuple[float, float]) -> bool:
        return nearest_clear_spot([_neighbour("20 15", pad.format(turned))], "A", at, OUTLINE) == at

    assert not clear("", (20, 18)) and clear("", (23, 15)) and clear("", (20, 12))
    assert not clear(" 90", (23, 15)) and clear(" 90", (20, 18)) and clear(" 90", (17, 15))
    assert not clear("", (20, 15))  # the hole itself


def test_text_keeps_off_a_hole_with_no_copper():
    pad = '(pad "" np_thru_hole circle (at 0 0) (size 3 3) (drill 3) (layers "*.Mask"))'
    hole = _neighbour("20 15", pad)
    for layer in ("F.SilkS", "B.SilkS"):
        assert nearest_clear_spot([hole], "A", (20, 15), OUTLINE, layer=layer) != (20, 15)


def test_reference_keeps_inside_an_outline_that_is_not_a_box():
    """Above the part is a notch in the board, which the board's box takes in."""
    notched = Polygon(
        [(0, 0), (15, 0), (15, 13.5), (25, 13.5), (25, 0), (40, 0), (40, 30), (0, 30)]
    )
    fp = parse(PART.format(x=20, y=15.5, ref="R1"))
    assert place_references([fp], notched) == {}
    assert _ref_box(fp)[1] >= 15.5 + 0.6
