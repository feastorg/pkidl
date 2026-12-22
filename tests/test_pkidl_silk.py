"""pkidl places silkscreen text clear of pads, other silk and the board edge."""

import copy

from shapely.geometry import Polygon

from pkidl.board import Board
from pkidl.footprint import board_xy
from pkidl.sexpr import Node, find, find_all, parse
from pkidl.silk import Printed, nearest_clear_spot, place_labels, place_references, text_box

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


def _header(at: str, pins: int = 4, ref: str = "J1", rows: int = 1, pitch: float = 2.54,
            face: str = "F") -> Node:  # fmt: skip
    """A pin header with its pins along x, numbered as a two-row header's are."""
    pads = "".join(
        f'(pad "{i * rows + j + 1}" thru_hole circle (at {i * pitch} {j * pitch}) '
        f'(size {pitch * 0.6} {pitch * 0.6}) (drill {pitch * 0.4}) (layers "*.Cu" "*.Mask"))'
        for i in range(pins) for j in range(rows))  # fmt: skip
    far = f"{pitch * (pins - 0.5)} {pitch * (rows - 0.5)}"
    return parse(f'(footprint "H" (layer "{face}.Cu") (at {at}) (property "Reference" "{ref}" '
                 f'(at 0 0) (layer "{face}.SilkS")) (fp_rect (start -{pitch / 2} -{pitch / 2}) '
                 f'(end {far}) (layer "{face}.SilkS")) {pads})')  # fmt: skip


def _labels(items, wanted, outline=OUTLINE) -> dict[str, Printed]:
    """The labels as placed, by their text: every one of them has a place."""
    placed, missed = place_labels(items, wanted, outline)
    assert missed == []
    return {p.text: p for p in placed}


FOUR = {"1": "5V", "2": "GND", "3": "SDA", "4": "SCL"}


def test_the_labels_of_a_header_line_up_each_by_its_own_pin():
    found = _labels([_header("10 5")], {"J1": FOUR})
    assert [found[t].at[0] for t in FOUR.values()] == [10, 12.54, 15.08, 17.62]
    assert len({(p.at[1], p.angle, p.size, p.justify) for p in found.values()}) == 1
    assert found["5V"].at[1] > 5 + 1.27  # below, toward the middle of the board
    assert found["5V"].size == 1.0  # turned: GND at 1 mm is wider than the pitch
    # Down the board they are level, beside their pins.
    found = _labels([_header("10 5 -90")], {"J1": FOUR})
    assert [found[t].at[1] for t in FOUR.values()] == [5, 7.54, 10.08, 12.62]
    assert {(p.angle, p.justify, p.at[0] > 11.27) for p in found.values()} == {(0, "left", True)}


def test_short_labels_are_level_over_their_pins():
    found = _labels([_header("10 5")], {"J1": {"1": "5V", "2": "RX"}})
    assert {p.angle for p in found.values()} == {0}


def test_labels_go_on_the_side_with_room_and_all_on_that_side():
    wall = _neighbour("14 10", '(fp_rect (start -1 -3) (end 1 3) (layer "F.Fab"))')
    found = _labels([_header("10 5"), wall], {"J1": FOUR})
    assert all(p.at[1] < 5 - 1.27 for p in found.values())


def test_the_labels_of_two_rows_are_outside_each_its_own():
    texts = {"1": "A1", "2": "B1", "3": "A2", "4": "B2"}
    found = _labels([_header("10 15", 2, rows=2)], {"J1": texts})
    assert found["A1"].at[1] == found["A2"].at[1] < 15 < found["B1"].at[1] == found["B2"].at[1]
    # At the edge of the board both rows are inside, the far row's beyond the near one's.
    found = _labels([_header("10 2", 2, rows=2)], {"J1": texts})
    assert 2 + 2.54 < found["B1"].at[1] < found["A1"].at[1] == found["A2"].at[1]
    # With no label of its own the near row's pin is not passed: it would read as its own.
    placed, missed = place_labels([_header("10 2", 2, rows=2)], {"J1": {"1": "A1"}}, OUTLINE)
    assert (placed, missed) == ([], [("J1", "1")])


def test_labels_shrink_to_a_fine_pitch_and_no_smaller_than_can_be_printed():
    assert {p.size for p in _labels([_header("10 5", pitch=1.27)], {"J1": FOUR}).values()} == {1.0}
    assert {p.size for p in _labels([_header("10 5", pitch=1)], {"J1": FOUR}).values()} == {0.8}
    # Closer than that they are no smaller, and every other one is on the other side.
    found = _labels([_header("10 5", pitch=0.5)], {"J1": FOUR})
    assert {p.size for p in found.values()} == {0.8}
    assert found["5V"].at[1] == found["SDA"].at[1] != found["GND"].at[1] == found["SCL"].at[1]


def test_a_label_with_no_clear_place_is_said_and_the_rest_still_line_up():
    # A part 0.5 mm off on each side of pin 2.
    walls = [_neighbour(f"12.54 {y}", '(fp_rect (start -1 -1) (end 1 1) (layer "F.Fab"))')
             for y in (2.6, 7.4)]  # fmt: skip
    placed, missed = place_labels([_header("10 5"), *walls], {"J1": FOUR}, OUTLINE)
    assert missed == [("J1", "2")]
    assert [p.text for p in placed] == ["5V", "SDA", "SCL"] and len({p.at[1] for p in placed}) == 1


def test_a_label_is_off_a_vias_hole():
    board = Board()
    board.via((10, 7.5), 0.6, 0.3, "")
    (label,) = _labels([_header("10 5"), *board.items], {"J1": {"1": "5V"}}).values()
    x0, y0, x1, y1 = label.box
    assert x1 < 9.85 or x0 > 10.15 or y1 < 7.35 or y0 > 7.65


def test_a_parts_label_is_by_it_and_nearer_to_it_than_to_another():
    led = parse(PART.format(x=20, y=15, ref="D1"))
    label = _labels([led], {"D1": {"": "PWR"}})["PWR"]
    assert label.at[0] == 20 and 15 - 3 < label.at[1] < 15 - 1
    other = _neighbour("20 12", '(fp_rect (start -3 -1) (end 3 1) (layer "F.Fab"))')
    label = _labels([led, other], {"D1": {"": "PWR"}})["PWR"]
    assert label.at[1] > 15 + 1
    # With vias along that side too, the clear place left is above, and by the other.
    board = Board()
    for x in range(14, 27):
        for y in (13.7, 16.5, 17.5, 18.5, 19.5, 20.5):
            board.via((x, y), 0.3, 0.1, "", tented=False)
    for y in range(13, 17):
        for x in (13, 14, 15, 16, 17, 23, 24, 25, 26, 27):
            board.via((x, y), 0.3, 0.1, "", tented=False)
    far, near = (_neighbour(f"20 {y}", '(fp_rect (start -9 -1) (end 9 1) (layer "F.Fab"))')
                 for y in (10, 10.75))  # fmt: skip
    assert _labels([led, far, *board.items], {"D1": {"": "PWR"}})["PWR"].at[1] < 13
    placed, missed = place_labels([led, near, *board.items], {"D1": {"": "PWR"}}, OUTLINE)
    assert (placed, missed) == ([], [("D1", "")])


def test_labels_on_the_back_are_on_the_back_and_clear_of_what_is_there():
    pad = '(pad "1" smd rect (at 0 0) (size 9 2) (layers "B.Cu"))'
    items = [_header("10 5", face="B"), _neighbour("14 8", pad, "B")]
    found = _labels(items, {"J1": FOUR})
    assert {p.layer for p in found.values()} == {"B.SilkS"}
    assert all(p.box[3] < 5 - 1.27 for p in found.values())
    # Down the board, a label right of its pins as the front shows them ends at them as
    # the back is read.
    found = _labels([_header("10 5 -90", face="B")], {"J1": FOUR})
    assert {p.justify for p in found.values()} == {"right"}
    assert all(11.27 < p.at[0] < 12 and p.box[0] > 11.27 for p in found.values())


def test_references_keep_off_labels():
    """A label is on the board as a text that starts at its pin, and is kept off as one."""
    items = [_header("10 5 -90")]
    board = Board()
    labels = _labels(items, {"J1": FOUR}).values()
    for p in labels:
        board.text(p.text, p.at, layer=p.layer, size=p.size, angle=p.angle, justify=p.justify)
    spot = nearest_clear_spot(board.items, "R1", (13, 12.62), OUTLINE)
    assert spot is not None
    x0, y0, x1, y1 = text_box("R1", spot, 1.0, 0.15, 0)
    assert all(x1 < b[0] or x0 > b[2] or y1 < b[1] or y0 > b[3] for b in (p.box for p in labels))
