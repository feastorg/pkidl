"""pkidl.fill: pour fills before routing, given to the router as planes."""

from shapely.geometry import Point as SPoint
from shapely.geometry import Polygon
from shapely.ops import unary_union

from pkidl.fill import (
    Cut,
    cut_off,
    fills,
    grounded,
    landings,
    otherwise,
    prefill,
    solidly,
    standing,
    starved,
    surplus,
    unjoin,
    unnet,
    unreached,
)
from pkidl.sexpr import dumps, find_all, parse

OUTLINE = [(0.0, 0.0), (30.0, 0.0), (30.0, 30.0), (0.0, 30.0)]
TOL = 0.001  # mm: coordinates are rounded to 0.1 um, the DSN resolution


def _fp(ref: str, x: float, y: float, pads: list[tuple[str, float, float, float, str]]) -> str:
    body = "".join(
        f'(pad "{n}" smd rect (at {px} {py}) (size {s} {s}) (layers "F.Cu") (net "{net}"))'
        for n, px, py, s, net in pads
    )
    return f'(footprint "t" (layer "F.Cu") (at {x} {y} 0) (property "Reference" "{ref}") {body})'


def _zone(
    net: str, pts: list[tuple[float, float]], priority: int = 0, keepout: bool = False
) -> str:
    rules = (
        "(keepout (tracks allowed) (vias allowed) (pads allowed) (copperpour not_allowed)"
        " (footprints allowed))"
    )
    xy = " ".join(f"(xy {x} {y})" for x, y in pts)
    return (
        f'(zone (net "{net}") (layer "F.Cu") (priority {priority})'
        f" (connect_pads (clearance 0.5)) (min_thickness 0.25)"
        f" {rules if keepout else ''} (polygon (pts {xy})))"
    )


def _items(*nodes: str):
    return [parse(n) for n in nodes]


def _covered(planes, net: str):
    return unary_union([Polygon(p) for n, layer, p in planes if n == net and layer == "F.Cu"])


SQUARE = [(2.0, 2.0), (28.0, 2.0), (28.0, 28.0), (2.0, 28.0)]


def test_other_nets_copper_keeps_its_clearance():
    items = _items(
        _fp("R1", 15, 15, [("1", -5, 0, 1, "GND"), ("2", 5, 0, 1, "SIG")]), _zone("GND", SQUARE)
    )
    fill = _covered(prefill(items, OUTLINE, 0.5), "GND")
    sig = SPoint(20, 15).buffer(0.5, cap_style="square")  # the SIG pad
    assert fill.distance(sig) >= 0.5 - TOL  # the zone's clearance
    assert fill.contains(SPoint(5, 25))  # and it fills elsewhere


def test_a_pour_is_not_filled_across_a_cut_out_of_the_board():
    cut = [(12.0, 10.0), (18.0, 10.0), (18.0, 20.0), (12.0, 20.0)]
    items = _items(_fp("R1", 5, 5, [("1", 0, 0, 1, "GND")]), _zone("GND", SQUARE))
    fill = _covered(prefill(items, Polygon(OUTLINE, [cut]), 0.5), "GND")
    assert abs(fill.distance(Polygon(cut)) - 0.5) < TOL  # as far from it as from the edge
    assert fill.contains(SPoint(25, 15)) and fill.contains(SPoint(15, 25))
    # With the outline alone the pour goes across it.
    assert _covered(prefill(items, OUTLINE, 0.5), "GND").contains(SPoint(15, 15))


def test_a_piece_touching_none_of_its_nets_copper_is_dropped():
    items = _items(_fp("R1", 15, 15, [("1", 0, 0, 1, "SIG")]), _zone("GND", SQUARE))
    assert prefill(items, OUTLINE, 0.5) == []


def test_a_higher_priority_pour_of_another_net_is_kept_clear_of():
    hi = [(10.0, 10.0), (20.0, 10.0), (20.0, 20.0), (10.0, 20.0)]
    items = _items(
        _fp("R1", 15, 15, [("1", 0, 0, 1, "VCC")]),
        _fp("R2", 5, 5, [("1", 0, 0, 1, "GND")]),
        _zone("GND", SQUARE, priority=0),
        _zone("VCC", hi, priority=1),
    )
    planes = prefill(items, OUTLINE, 0.5)
    vcc, gnd = _covered(planes, "VCC"), _covered(planes, "GND")
    assert vcc.contains(SPoint(12, 12))
    assert gnd.distance(vcc) >= 0.5 - TOL


def test_a_no_pour_corridor_is_cut_and_the_far_side_dropped():
    """A corridor across the whole pour leaves two pieces; only the one with a GND pad stays."""
    corridor = [(0.0, 14.0), (30.0, 14.0), (30.0, 16.0), (0.0, 16.0)]
    items = _items(
        _fp("R1", 5, 5, [("1", 0, 0, 1, "GND")]),
        _zone("GND", SQUARE),
        _zone("", corridor, keepout=True),
    )
    fill = _covered(prefill(items, OUTLINE, 0.5), "GND")
    assert fill.contains(SPoint(10, 8))
    assert not fill.intersects(SPoint(10, 15))  # the corridor
    assert not fill.contains(SPoint(10, 22))  # the far side: an island


def _shoelace(ring):
    edges = zip(ring, ring[1:] + ring[:1], strict=True)
    return abs(sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in edges)) / 2


def _pad_hole(x, y):
    """The hole a 2 mm square SIG pad leaves: the pad grown by the 0.5 mm clearance."""
    return Polygon([(x - 1, y - 1), (x + 1, y - 1), (x + 1, y + 1), (x - 1, y + 1)]).buffer(0.5)


def test_a_fill_with_a_hole_is_one_plane_reaching_the_hole_by_a_slit():
    """A pad in the middle leaves a hole; a DSN plane can't have one, and the router must
    connect a net's planes to each other, so the fill is one outline with a slit."""
    items = _items(
        _fp("R1", 15, 15, [("1", 0, 0, 2, "SIG")]),
        _fp("R2", 5, 5, [("1", 0, 0, 1, "GND")]),
        _zone("GND", SQUARE),
    )
    planes = [p for n, _, p in prefill(items, OUTLINE, 0.5) if n == "GND"]
    assert len(planes) == 1
    hole = _pad_hole(15, 15)
    whole = Polygon(SQUARE).difference(hole)
    assert abs(_shoelace(planes[0]) - whole.area) < 0.05


def test_slits_never_cross_another_hole():
    """Two holes one above the other: the lower one's slit runs up into the upper one,
    already joined, not across it."""
    items = _items(
        _fp("R1", 15, 10, [("1", 0, 0, 2, "SIG")]),
        _fp("R3", 15, 20, [("1", 0, 0, 2, "SIG")]),
        _fp("R2", 5, 5, [("1", 0, 0, 1, "GND")]),
        _zone("GND", SQUARE),
    )
    planes = [p for n, _, p in prefill(items, OUTLINE, 0.5) if n == "GND"]
    assert len(planes) == 1
    ring = planes[0]
    holes = [_pad_hole(15, y).buffer(-0.02) for y in (10, 20)]
    for a, b in zip(ring, ring[1:] + ring[:1], strict=True):
        mid = SPoint((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
        assert not any(h.contains(mid) for h in holes)
    whole = Polygon(SQUARE).difference(unary_union([_pad_hole(15, y) for y in (10, 20)]))
    assert abs(_shoelace(ring) - whole.area) < 0.1


def test_a_nets_class_clearance_wins_when_larger():
    """A pour keeps the larger of its own clearance and the other net's class clearance."""
    items = _items(
        _fp("R1", 15, 15, [("1", -5, 0, 1, "GND"), ("2", 5, 0, 1, "HV")]), _zone("GND", SQUARE)
    )
    fill = _covered(prefill(items, OUTLINE, 0.5, {"HV": 1.25}), "GND")
    hv = SPoint(20, 15).buffer(0.5, cap_style="square")
    assert fill.distance(hv) >= 1.25 - TOL


def _track(net: str, a: tuple[float, float], b: tuple[float, float], width: float = 0.5) -> str:
    return (f"(segment (start {a[0]} {a[1]}) (end {b[0]} {b[1]}) (width {width}) "
            f'(layer "F.Cu") (net "{net}"))')  # fmt: skip


# Two parts with a ground pad each, 20 mm apart across the middle of the pour.
TWO = [_fp("C1", 5, 15, [("1", 0, 0, 1, "GND")]), _fp("C2", 25, 15, [("1", 0, 0, 1, "GND")])]
WALL = _track("SIG", (15, 1), (15, 29))  # a track across the whole pour between them


def test_a_poured_net_whose_pads_the_pour_joins_is_one_piece():
    assert cut_off(_items(*TWO, _zone("GND", SQUARE)), OUTLINE, 0.5) == []
    # A track part of the way across leaves the pour one piece round its end.
    part_way = _track("SIG", (15, 1), (15, 20))
    assert cut_off(_items(*TWO, _zone("GND", SQUARE), part_way), OUTLINE, 0.5) == []


def test_pads_on_a_piece_of_pour_that_a_track_cuts_from_the_rest_are_said_with_the_track():
    more = _fp("C3", 8, 20, [("1", 0, 0, 1, "GND")])  # two pads one side, one the other
    cuts = cut_off(_items(*TWO, more, _zone("GND", SQUARE), WALL), OUTLINE, 0.5)
    assert cuts == [Cut("GND", ("C2.1",), "F.Cu", ("SIG",))]
    assert str(cuts[0]) == (
        "C2.1 is cut off from the rest of GND: on a piece of its pour on F.Cu that is "
        "apart from the rest, fenced in by tracks of SIG"
    )
    # The two pieces are there in the fill: it is the pads that say which is the net.
    assert len(fills(_items(*TWO, more, _zone("GND", SQUARE), WALL), OUTLINE, 0.5)) == 2


def test_a_track_of_the_net_across_the_cut_makes_it_one_piece_again():
    # Ground carried over the wall on the other layer and back is one net: a via each
    # side, each in its piece of the pour, and a track between them on the back.
    over = (
        '(via (at 13 15) (size 0.8) (net "GND"))',
        '(via (at 17 15) (size 0.8) (net "GND"))',
        '(segment (start 13 15) (end 17 15) (width 0.5) (layer "B.Cu") (net "GND"))',
    )
    cut = _items(*TWO, _zone("GND", SQUARE), WALL)
    assert [c.pads for c in cut_off(cut, OUTLINE, 0.5)] == [("C2.1",)]
    assert cut_off(_items(*TWO, _zone("GND", SQUARE), WALL, *over), OUTLINE, 0.5) == []
    # A via each side with no track between them joins nothing.
    assert [c.pads for c in cut_off([*cut, *_items(*over[:2])], OUTLINE, 0.5)] == [("C2.1",)]


def test_a_pad_no_pour_reaches_and_no_track_joins_is_said_so():
    # The pour is the left half of the board; C2's pad is outside it.
    left = [(2.0, 2.0), (14.0, 2.0), (14.0, 28.0), (2.0, 28.0)]
    more = _fp("C3", 8, 20, [("1", 0, 0, 1, "GND")])
    cuts = cut_off(_items(*TWO, more, _zone("GND", left)), OUTLINE, 0.5)
    assert cuts == [Cut("GND", ("C2.1",))]
    assert str(cuts[0]) == "C2.1 is cut off from the rest of GND: no pour reaches there"
    # Joined by a track it is on the net, though the pour is not under it.
    assert cut_off(_items(*TWO, more, _zone("GND", left), _track("GND", (5, 15), (25, 15))),
                   OUTLINE, 0.5) == []  # fmt: skip


def test_a_net_with_no_pour_is_not_asked_about():
    assert cut_off(_items(*TWO), OUTLINE, 0.5) == []
    assert cut_off(_items(*TWO, _zone("SIG", SQUARE), _fp("R1", 15, 5, [("1", 0, 0, 1, "SIG")])),
                   OUTLINE, 0.5) == []  # fmt: skip


def test_the_planes_are_the_fills_pieces_each_as_one_outline():
    items = _items(*TWO, _zone("GND", SQUARE), WALL)
    planes, pieces = prefill(items, OUTLINE, 0.5), fills(items, OUTLINE, 0.5)
    assert [(n, layer) for n, layer, _ in planes] == [(n, layer) for n, layer, _ in pieces]
    for (_, _, outline), (_, _, piece) in zip(planes, pieces, strict=True):
        assert abs(Polygon(outline).area - piece.area) < 0.01


def test_two_pads_of_one_number_are_each_where_they_are():
    # A shield's two pads share a number. One is across the wall from the other: it is
    # cut off, and the piece of pour it is on is there, not lost with it.
    shield = _fp("J1", 0, 15, [("SH", 5, 0, 1, "GND"), ("SH", 25, 0, 1, "GND")])
    more = _fp("C3", 8, 20, [("1", 0, 0, 1, "GND")])
    items = _items(shield, more, _zone("GND", SQUARE), WALL)
    assert len(fills(items, OUTLINE, 0.5)) == 2
    assert [c.pads for c in cut_off(items, OUTLINE, 0.5)] == [("J1.SH",)]
    # And a pour keeps clear of the second of two pads of another net.
    pair = _fp("J2", 0, 15, [("1", 10, 0, 1, "SIG"), ("1", 20, 0, 1, "SIG")])
    ((_, _, piece),) = fills(_items(TWO[0], pair, _zone("GND", SQUARE)), OUTLINE, 0.5)
    assert not piece.contains(SPoint(10, 15)) and not piece.contains(SPoint(20, 15))


def _relieved(net: str, gap: float = 0.5, connect: str = "") -> str:
    """A pour over the square that joins its pads by thermal reliefs: a *gap* round each
    pad and spokes 0.5 mm wide, or as *connect* says."""
    xy = " ".join(f"(xy {x} {y})" for x, y in SQUARE)
    return (f'(zone (net "{net}") (layer "F.Cu") (connect_pads {connect} (clearance 0.2)) '
            f"(min_thickness 0.25) (fill yes (thermal_gap {gap}) (thermal_bridge_width 0.5)) "
            f"(polygon (pts {xy})))")  # fmt: skip


def _boxed_in(off: float) -> list[str]:
    """C1's pad, 1 mm square at (5, 15), with a pad of another net *off* mm from each of
    its four sides: copper where its spokes would go."""
    around = [("1", -(1 + off), 0, 1, "SIG"), ("2", 1 + off, 0, 1, "SIG"),
              ("3", 0, -(1 + off), 1, "SIG"), ("4", 0, 1 + off, 1, "SIG")]  # fmt: skip
    return [*TWO, _fp("C3", 20, 20, [("1", 0, 0, 1, "GND")]), _fp("X1", 5, 15, around)]


def test_a_pad_is_joined_to_a_pour_by_its_spokes_and_not_by_lying_in_it():
    # With room on every side its four spokes reach the pour.
    assert cut_off(_items(*_boxed_in(3.0), _relieved("GND")), OUTLINE, 0.5) == []
    # With other copper 0.6 mm off each side, no spoke has the 0.5 mm gap and 0.25 mm of
    # pour beyond it clear of that copper's 0.2 mm: the pad lies in the pour's outline
    # and is joined to nothing.
    cuts = cut_off(_items(*_boxed_in(0.6), _relieved("GND")), OUTLINE, 0.5)
    assert [c.pads for c in cuts] == [("C1.1",)]


def test_a_pad_needs_two_spokes_as_kicad_asks():
    # Copper off three sides leaves one spoke: connected, by KiCad's fill, and starved.
    three = [("1", -1.6, 0, 1, "SIG"), ("2", 1.6, 0, 1, "SIG"), ("3", 0, -1.6, 1, "SIG")]
    items = [*TWO, _fp("C3", 20, 20, [("1", 0, 0, 1, "GND")]), _fp("X1", 5, 15, three)]
    assert [c.pads for c in cut_off(_items(*items, _relieved("GND")), OUTLINE, 0.5)] == [("C1.1",)]
    two = three[:2]
    items = [*TWO, _fp("C3", 20, 20, [("1", 0, 0, 1, "GND")]), _fp("X1", 5, 15, two)]
    assert cut_off(_items(*items, _relieved("GND")), OUTLINE, 0.5) == []


def test_a_solid_connection_joins_a_pad_wherever_the_pour_touches_it():
    boxed = _boxed_in(0.6)
    assert cut_off(_items(*boxed, _relieved("GND", connect="yes")), OUTLINE, 0.5) == []
    # And a zone that connects no pads joins none: each of the three is alone, the
    # first of them taken for the net and the other two said.
    alone = cut_off(_items(*boxed, _relieved("GND", connect="no")), OUTLINE, 0.5)
    assert sorted(p for c in alone for p in c.pads) == ["C2.1", "C3.1"]


def test_a_round_pads_spokes_are_on_its_diagonals():
    def round_pad(blockers):
        pad = ('(footprint "t" (layer "F.Cu") (at 5 15 0) (property "Reference" "C1") '
               '(pad "1" smd circle (at 0 0) (size 1 1) (layers "F.Cu") (net "GND")))')  # fmt: skip
        rest = [TWO[1], _fp("C3", 20, 20, [("1", 0, 0, 1, "GND")]), _fp("X1", 5, 15, blockers)]
        return [c.pads for c in cut_off(_items(pad, *rest, _relieved("GND")), OUTLINE, 0.5)]

    # Copper off its four sides leaves the diagonals, where a round pad's spokes are.
    sides = [("1", -1.9, 0, 1, "SIG"), ("2", 1.9, 0, 1, "SIG"),
             ("3", 0, -1.9, 1, "SIG"), ("4", 0, 1.9, 1, "SIG")]  # fmt: skip
    assert round_pad(sides) == []
    # Copper on its four diagonals takes them.
    corners = [("1", -1.2, -1.2, 1, "SIG"), ("2", 1.2, -1.2, 1, "SIG"),
               ("3", -1.2, 1.2, 1, "SIG"), ("4", 1.2, 1.2, 1, "SIG")]  # fmt: skip
    assert round_pad(corners) == [("C1.1",)]


def test_a_pour_keeps_its_hole_clearance_from_what_is_on_no_net():
    hole = (
        '(footprint "t" (layer "F.Cu") (at 15 15 0) (property "Reference" "H1") '
        '(pad "" np_thru_hole circle (at 0 0) (size 3 3) (drill 3) (layers "*.Cu")))'
    )
    items = _items(*TWO, hole, _relieved("GND"))

    def gap(clearances):
        ((_, _, piece),) = fills(items, OUTLINE, 0.5, clearances)
        return piece.distance(SPoint(15, 15)) - 1.5

    # The pour's own 0.2 mm, or what is asked of a hole where that is more.
    assert abs(gap(None) - 0.2) < 0.005 and abs(gap({"": 0.25}) - 0.25) < 0.005


def test_a_pour_fills_inside_the_outline_it_is_given_as_a_shape():
    # The board with its top right corner cut off, and with a slot through its middle.
    cornered = Polygon([(0, 0), (20, 0), (30, 10), (30, 30), (0, 30)])
    ((_, _, piece),) = fills(_items(*TWO, _zone("GND", SQUARE)), cornered, 0.5)
    assert not piece.contains(SPoint(27, 3)) and piece.contains(SPoint(3, 27))
    slotted = Polygon(OUTLINE, [[(14, 1), (16, 1), (16, 29), (14, 29)]])
    items = _items(*TWO, _fp("C3", 8, 20, [("1", 0, 0, 1, "GND")]), _zone("GND", SQUARE))
    assert [c.pads for c in cut_off(items, slotted, 0.5)] == [("C2.1",)]
    assert cut_off(items, OUTLINE, 0.5) == []


def _one(ref, x, y, net="GND", *, kind="smd rect", size="1 1", angle=0, more="", of_fp=""):
    """A footprint of one pad at (x, y), with whatever else is said of the pad or of
    the footprint."""
    layers = '"*.Cu"' if "thru_hole" in kind else '"F.Cu"'
    return (f'(footprint "t" (layer "F.Cu") (at {x} {y} {angle}) (property "Reference" "{ref}") '
            f'{of_fp} (pad "1" {kind} (at 0 0 {angle}) (size {size}) {more} (layers {layers}) '
            f'(net "{net}")))')  # fmt: skip


REST = [_one("C2", 25, 15), _one("C3", 20, 20)]  # the most of the net, with room round them


def _round(spots, x=5.0, y=15.0):
    """Pads of another net, 1 mm square, at those offsets from (x, y)."""
    return [_one(f"X{n}", x + dx, y + dy, "SIG") for n, (dx, dy) in enumerate(spots)]


SIDES = [(-1, 0), (1, 0), (0, -1), (0, 1)]


def _cut(*nodes, zone=None):
    cuts = cut_off(_items(*nodes, *REST, zone or _relieved("GND")), OUTLINE, 0.5)
    return sorted(p for c in cuts for p in c.pads)


def test_a_spoke_has_no_copper_in_the_gap_cut_round_another_pad_of_its_net():
    # KiCad 10.0.6 leaves this pad unconnected: pads of its own net 0.6 mm either side,
    # each 0.6 mm off its line, and tracks of other nets above and below. Its spokes to
    # the sides end in the gaps cut round those two pads.
    beside = [_one("B1", 3.4, 15.6), _one("B2", 6.6, 14.4)]
    tracks = [
        _track("SIG", (2, 14.05), (8, 14.05), 0.25),
        _track("SIG", (2, 15.95), (8, 15.95), 0.25),
    ]
    assert "A.1" in _cut(_one("A", 5, 15), *beside, *tracks)
    # With those two pads on other nets it is cut off the same, and with nothing beside
    # it it is joined by its two spokes to the sides.
    assert _cut(_one("A", 5, 15), *tracks) == []


def test_what_a_footprint_or_a_pad_says_of_its_connection_is_what_joins_it():
    boxed = _round([(1.6 * dx, 1.6 * dy) for dx, dy in SIDES])
    # A pad with every spoke taken is cut off, and joined where it or its footprint
    # says solid.
    assert _cut(_one("A", 5, 15), *boxed) == ["A.1"]
    assert _cut(_one("A", 5, 15, more="(zone_connect 2)"), *boxed) == []
    assert _cut(_one("A", 5, 15, of_fp="(zone_connect 2)"), *boxed) == []
    # One with room for every spoke is joined, and not where it or its footprint says
    # it joins no pour.
    assert _cut(_one("A", 5, 15)) == []
    assert _cut(_one("A", 5, 15, more="(zone_connect 0)")) == ["A.1"]
    assert _cut(_one("A", 5, 15, of_fp="(zone_connect 0)")) == ["A.1"]
    # A zone with reliefs for pads with holes only joins the others solidly.
    holes_only = _relieved("GND", connect="thru_hole_only")
    holed = "thru_hole rect"
    assert _cut(_one("A", 5, 15), *boxed, zone=holes_only) == []
    assert _cut(_one("A", 5, 15, kind=holed, more="(drill 0.4)"), *boxed, zone=holes_only) == [
        "A.1"
    ]


def test_a_pads_own_spoke_angle_gap_and_width_are_the_ones_its_spokes_have():
    corners = _round([(-1.2, -1.2), (1.2, -1.2), (-1.2, 1.2), (1.2, 1.2)])
    assert _cut(_one("A", 5, 15), *corners) == []
    assert _cut(_one("A", 5, 15, more="(thermal_bridge_angle 45)"), *corners) == ["A.1"]
    # Copper 1.4 mm off each side leaves the zone's 0.5 mm gap room, and not a pad's 1.5.
    off = _round([(2.4 * dx, 2.4 * dy) for dx, dy in SIDES])
    assert _cut(_one("A", 5, 15), *off) == []
    assert _cut(_one("A", 5, 15, more="(thermal_gap 1.5)"), *off) == ["A.1"]
    # Copper beside each spoke's line that reaches 0.05 mm into a spoke 0.5 mm wide is
    # clear of one 0.1 mm wide, with room for the fill's rounding where it meets the gap.
    beside = _round([(1.6, 0.9), (-1.6, -0.9), (-0.9, 1.6), (0.9, -1.6)])
    assert _cut(_one("A", 5, 15), *beside) == ["A.1"]
    assert _cut(_one("A", 5, 15, more="(thermal_bridge_width 0.1)"), *beside) == []


def test_a_spoke_needs_the_fills_least_width_of_copper_beyond_the_gap():
    # A pad 1 mm square with a 0.5 mm gap needs copper to 1.25 mm from its middle. A pad
    # of another net 0.9 mm off its side leaves it to 1.2 mm, and one 1 mm off to 1.3.
    assert _cut(_one("A", 5, 15), *_round([(1.9 * dx, 1.9 * dy) for dx, dy in SIDES])) == ["A.1"]
    assert _cut(_one("A", 5, 15), *_round([(2.0 * dx, 2.0 * dy) for dx, dy in SIDES])) == []


def test_a_pads_spokes_turn_with_it_and_reach_as_far_as_it_does_each_way():
    # 2 by 1 mm, turned on end: 1 mm of pad up and down and 0.5 mm to each side. Copper
    # that takes the long spokes of the pad on end leaves them free where it lies flat.
    spots = [(0, -2.3), (0, 2.3), (-1.9, 0), (1.9, 0)]
    assert _cut(_one("A", 5, 15, size="2 1", angle=90), *_round(spots)) == ["A.1"]
    assert _cut(_one("A", 5, 15, size="2 1"), *_round(spots)) == []


def test_a_pad_whose_copper_is_off_its_hole_is_where_its_copper_is():
    off = "thru_hole oval"
    pad = _one("A", 5, 15, kind=off, size="1 1", more="(drill 0.4 (offset 3 0))")
    # The copper is at (8, 15): boxed in there it is cut off, and round the hole not.
    assert _cut(pad, *_round([(1.6 * dx, 1.6 * dy) for dx, dy in SIDES], x=8.0)) == ["A.1"]
    assert _cut(pad, *_round([(1.6 * dx, 1.6 * dy) for dx, dy in SIDES], x=5.0)) == []


def test_a_pad_is_joined_as_the_zone_it_lies_in_says_not_the_first_of_its_net():
    # A small solid pour listed first, and the pour the boxed pad is in, with reliefs.
    small = [(2.0, 2.0), (4.0, 2.0), (4.0, 4.0), (2.0, 4.0)]
    xy = " ".join(f"(xy {x} {y})" for x, y in small)
    solid = (f'(zone (net "GND") (layer "F.Cu") (connect_pads yes (clearance 0.2)) '
             f"(min_thickness 0.25) (fill yes (thermal_gap 0.5) (thermal_bridge_width 0.5)) "
             f"(polygon (pts {xy})))")  # fmt: skip
    boxed = _round([(1.6 * dx, 1.6 * dy) for dx, dy in SIDES], x=15.0)
    items = _items(solid, _relieved("GND"), _one("A", 15, 15), *boxed, *REST)
    assert "A.1" in [p for c in cut_off(items, OUTLINE, 0.5) for p in c.pads]


def test_a_spoke_stops_at_the_gap_round_a_pad_of_its_net_whose_copper_is_further_off():
    # Pads of the net 1 mm off each side: their copper is beyond where a spoke has to
    # reach, 0.75 mm, and the 0.5 mm gap cut round each is not. Above and below, copper
    # of another net.
    blocked = _round([(0, -1.6), (0, 1.6)])
    assert "A.1" in _cut(_one("A", 5, 15), _one("B1", 3, 15), _one("B2", 7, 15), *blocked)
    # Where those two say a gap of their own of 0.1 mm, the spokes have their copper.
    narrow = [_one("B1", 3, 15, more="(thermal_gap 0.1)"),
              _one("B2", 7, 15, more="(thermal_gap 0.1)")]  # fmt: skip
    assert _cut(_one("A", 5, 15), *narrow, *blocked) == []


WALL_WITH_A_GAP = [_track("SIG", (15, 1), (15, 14)), _track("SIG", (15, 16), (15, 29))]
LEFT = [_one("A", 5, 15), _one("B", 8, 20)]


def test_a_pad_of_the_net_that_joins_no_pour_is_kept_clear_of_like_any_other_copper():
    # KiCad 10.0.6 leaves pads so placed unconnected. A wall of another net across the
    # pour with one gap in it, and in the gap a pad of the pour's own net that says it
    # joins no pour: the fill is cut back round it and the gap is shut.
    plug = _one("K", 15, 15, more="(zone_connect 0)", size="1.4 1.4")
    cut = _cut(*LEFT, *WALL_WITH_A_GAP, plug, _track("GND", (15, 15), (25, 15), 0.25))
    assert "A.1" in cut and "B.1" in cut
    # With the gap open the pour is one piece through it.
    assert _cut(*LEFT, *WALL_WITH_A_GAP) == []


def test_other_copper_is_kept_the_clearance_its_pad_or_footprint_asks_of_a_pour():
    # A wall with a gap 3 mm wide, and in the gap a small pad of another net. At the
    # pour's own 0.2 mm the gap is open either side of it; at the 1 mm it asks, shut.
    wall = [_track("SIG", (15, 1), (15, 13.5)), _track("SIG", (15, 16.5), (15, 29))]
    right = _one("C4", 22, 10)  # so that the pads right of the wall are the most
    assert _cut(*LEFT, right, *wall, _one("X", 15, 15, "SIG", size="0.3 0.3")) == []
    asks = _one("X", 15, 15, "SIG", size="0.3 0.3", more="(clearance 1.0)")
    assert _cut(*LEFT, right, *wall, asks) == ["A.1", "B.1"]
    by_fp = _one("X", 15, 15, "SIG", size="0.3 0.3", of_fp="(clearance 1.0)")
    assert _cut(*LEFT, right, *wall, by_fp) == ["A.1", "B.1"]


def test_a_turned_pads_copper_is_off_its_hole_the_way_the_pad_is_turned():
    pad = _one("A", 5, 15, kind="thru_hole oval", angle=90, more="(drill 0.4 (offset 3 0))")
    boxed = [(1.6 * dx, 1.6 * dy) for dx, dy in SIDES]
    # Turned a quarter, counter-clockwise with y down: its copper is 3 mm up the board.
    assert _cut(pad, *_round(boxed, x=5.0, y=12.0)) == ["A.1"]
    assert _cut(pad, *_round(boxed, x=8.0, y=15.0)) == []


WIDE_GAP = [_track("SIG", (15, 1), (15, 13.5)), _track("SIG", (15, 16.5), (15, 29))]
MOST = _one("C4", 22, 10)  # so that the pads right of the wall are the most


def _through(*in_the_gap):
    """What is cut off with that in a gap 2.1 mm wide in a wall across the pour."""
    return _cut(*LEFT, MOST, *WIDE_GAP, *in_the_gap)


def test_a_pad_of_the_net_with_a_relief_in_the_only_way_through_parts_the_pour():
    # KiCad 10.0.6 leaves the pads beyond unconnected: the gap cut round the pad for its
    # relief is wider than the way past it, and copper on its diagonals takes its
    # spokes. A track carries the pad itself to the far side.
    def plug(more=""):
        return ('(footprint "t" (layer "F.Cu") (at 15 15 0) (property "Reference" "K") '
                f'(pad "1" smd circle (at 0 0) (size 1.4 1.4) {more} (layers "F.Cu") '
                '(net "GND")))')  # fmt: skip

    taken = _round([(-1.2, -1.2), (1.2, -1.2), (-1.2, 1.2), (1.2, 1.2)], x=15.0)
    out = _track("GND", (15, 15), (25, 15), 0.25)
    assert _through(plug(), *taken, out) == ["A.1", "B.1"]
    # Joined solidly it has no gap round it, and the pour is whole through it.
    assert _through(plug("(zone_connect 2)"), *taken, out) == []


def test_a_pad_whose_two_spokes_reach_two_pieces_of_the_pour_joins_them():
    # The same pad with nothing on its diagonals: the gap round it still parts the
    # pour, and a spoke each way joins the two sides through the pad.
    plug = ('(footprint "t" (layer "F.Cu") (at 15 15 0) (property "Reference" "K") '
            '(pad "1" smd rect (at 0 0) (size 1.4 1.4) (layers "F.Cu") (net "GND")))')  # fmt: skip
    assert _through(plug) == []


def test_how_far_a_pour_keeps_from_a_pad_is_the_most_that_is_asked_and_the_pads_first():
    def pad(net, size, more="", of_fp=""):
        return _one("X", 15, 15, net, size=f"{size} {size}", more=more, of_fp=of_fp)

    # A pad of the net that joins no pour is itself joined to nothing, and is said.
    # 1.4 mm wide in the 2.1 mm way through, the 0.35 mm left each side is open, and
    # with the pour's 0.2 mm kept from it, shut.
    assert _through(pad("GND", 1.4, "(zone_connect 0)")) == ["A.1", "B.1", "X.1"]
    # One 0.6 mm wide leaves room, and not where it asks 0.6 mm round itself.
    assert _through(pad("GND", 0.6, "(zone_connect 0)")) == ["X.1"]
    assert _through(pad("GND", 0.6, "(zone_connect 0) (clearance 0.6)")) == ["A.1", "B.1", "X.1"]
    # What a pad asks comes before what its footprint does.
    assert _through(pad("SIG", 0.3, "(clearance 0.3)", "(clearance 1.0)")) == []
    # And less than the pour's own clearance is not less than the pour keeps.
    assert _through(pad("SIG", 1.4, "(clearance 0.05)")) == ["A.1", "B.1"]


def test_a_piece_of_pour_that_touches_only_a_pad_that_joins_no_pour_is_not_kept():
    xy = " ".join(f"(xy {x} {y})" for x, y in SQUARE)
    touching = (f'(zone (net "GND") (layer "F.Cu") (connect_pads (clearance 0)) '
                f"(min_thickness 0.25) (fill yes (thermal_gap 0.5) (thermal_bridge_width 0.5)) "
                f"(polygon (pts {xy})))")  # fmt: skip
    alone = _one("K", 15, 15, more="(zone_connect 0)")
    assert fills(_items(alone, touching), OUTLINE, 0.5) == []
    assert len(fills(_items(_one("K", 15, 15), touching), OUTLINE, 0.5)) == 1


def test_a_spoke_needs_copper_across_its_own_gap_as_well_as_beyond_it():
    # A speck of another net's copper in the gap round the pad, on each spoke's line and
    # short of the gap's far side: the fill beyond the gap is whole, and no spoke
    # reaches it.
    specks = [_one(f"X{n}", 5 + 0.7 * dx, 15 + 0.7 * dy, "SIG", size="0.05 0.05")
              for n, (dx, dy) in enumerate(SIDES)]  # fmt: skip
    assert _cut(_one("A", 5, 15), *specks) == ["A.1"]
    assert _cut(_one("A", 5, 15, more="(zone_connect 2)"), *specks) == []


def test_what_the_gap_round_a_pad_leaves_thinner_than_the_fills_least_width_is_gone():
    # A pad 0.7 mm square in the 2.1 mm way through, its spokes taken: the gap round it
    # leaves 0.2 mm of pour each side, under the fill's 0.25 mm, so no way through.
    plug = _one("K", 15, 15, size="0.7 0.7")
    taken = [
        _one("X1", 13.7, 15, "SIG", size="0.3 0.3"),
        _one("X2", 16.3, 15, "SIG", size="0.3 0.3"),
    ]
    assert _through(plug, *taken) == ["A.1", "B.1", "K.1"]
    # A fill that may be 0.1 mm thin has its way past, and the pad's spokes their copper.
    thin = _relieved("GND").replace("(min_thickness 0.25)", "(min_thickness 0.1)")
    assert cut_off(_items(*LEFT, MOST, *WIDE_GAP, plug, *taken, *REST, thin), OUTLINE, 0.5) == []


def _back(net: str, a: tuple[float, float], b: tuple[float, float]) -> str:
    return (f"(segment (start {a[0]} {a[1]}) (end {b[0]} {b[1]}) (width 0.5) "
            f'(layer "B.Cu") (net "{net}"))')  # fmt: skip


def _fence(x0: float, y0: float, x1: float, y1: float) -> list[str]:
    """Tracks of another net all the way round a box of the front."""
    corners = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    return [_track("SIG", a, b, 0.25) for a, b in zip(corners, corners[1:] + corners[:1],
                                                      strict=True)]  # fmt: skip


def _holed(ref: str, x: float, y: float, more: str = "", of_fp: str = "") -> str:
    """A footprint of one pad through the board."""
    return _one(ref, x, y, kind="thru_hole rect", more=f"(drill 0.4) {more}", of_fp=of_fp)


ALONE = _holed("A", 5, 15)  # a pad through the board, fenced in below
ISLAND = _fence(3, 13, 7, 17)
# Ground carried by track with no pour: from A along the back and up a via at C2, and
# on the front from there to C3.
CARRIED = [_back("GND", (5, 15), (25, 15)), '(via (at 25 15) (size 0.8) (net "GND"))',
           _track("GND", (25, 15), (20, 20))]  # fmt: skip
THREE_SIDES = [(-1.6, 0), (1.6, 0), (0, -1.6)]


def _board(*nodes, zone=None):
    return _items(*nodes, *REST, zone or _relieved("GND"))


def _starved(items):
    return [(c.net, c.pads, c.layer, c.starved) for c in starved(items, OUTLINE, 0.5)]


def _by_others(items) -> set[str]:
    return otherwise(items, OUTLINE, 0.5, cuts=starved(items, OUTLINE, 0.5))


def test_a_pad_on_an_island_of_pour_that_a_track_joins_is_joined_solidly():
    items = _board(ALONE, *ISLAND, *CARRIED)
    # The fence leaves a piece of the pour round the pad, and all four spokes of its
    # relief reach it and nothing else of ground does. The track carries the pad, so
    # nothing is cut off.
    assert len(fills(items, OUTLINE, 0.5)) == 2
    assert cut_off(items, OUTLINE, 0.5) == []
    assert _starved(items) == [("GND", ("A.1",), "F.Cu", True)]
    (found,) = starved(items, OUTLINE, 0.5)
    assert str(found) == (
        "A.1 is starved of the pour of GND on F.Cu: fewer than 2 spokes of its relief "
        "reach a piece of the pour that another pad or a via of GND is on"
    )
    assert _by_others(items) == {"A.1"}
    solid = solidly(items, ["A.1"])
    assert starved(solid, OUTLINE, 0.5) == [] and cut_off(solid, OUTLINE, 0.5) == []
    # Only the pad is changed: every track, via and zone is the node it was.
    assert [new is old for new, old in zip(solid, items, strict=True)] == [
        str(old[0]) != "footprint" or "A" not in str(old) for old in items
    ]


def test_a_starved_pad_that_nothing_else_joins_is_not_one_to_join_solidly():
    items = _board(ALONE, *ISLAND)
    assert _starved(items) == [("GND", ("A.1",), "F.Cu", True)]
    assert [c.pads for c in cut_off(items, OUTLINE, 0.5)] == [("A.1",)]
    assert _by_others(items) == set()
    # Nor is one the relief that starves it is all that joins: one spoke of it.
    one = _board(ALONE, *_round(THREE_SIDES))
    assert _starved(one) == [("GND", ("A.1",), "F.Cu", True)] and _by_others(one) == set()


def test_a_pad_starved_on_one_face_is_joined_by_the_pour_on_the_other():
    back = _relieved("GND").replace("F.Cu", "B.Cu")
    items = _board(ALONE, _holed("C5", 25, 5), *ISLAND, back)
    assert _starved(items) == [("GND", ("A.1",), "F.Cu", True)]
    assert _by_others(items) == {"A.1"}
    # With no word of the layer, neither face's relief is taken to join it.
    unknown = Cut("GND", ("A.1",), starved=True)
    assert otherwise(items, OUTLINE, 0.5, cuts=[unknown]) == set()


def test_a_track_on_a_face_a_pad_has_no_copper_on_does_not_join_it():
    # Ground's track runs along the back from under A. A pad through the board is on
    # it; a pad on the front alone is not.
    assert _by_others(_board(ALONE, *ISLAND, *CARRIED)) == {"A.1"}
    assert _by_others(_board(_one("A", 5, 15), *ISLAND, *CARRIED)) == set()


def test_a_pad_with_one_spoke_into_the_body_of_the_pour_is_starved():
    one = _board(ALONE, *_round(THREE_SIDES), *CARRIED)
    assert len(fills(one, OUTLINE, 0.5)) == 1  # no island: the one spoke is to the pour
    assert _starved(one) == [("GND", ("A.1",), "F.Cu", True)] and _by_others(one) == {"A.1"}
    assert starved(solidly(one, ["A.1"]), OUTLINE, 0.5) == []
    # Two spokes are what KiCad asks, and a pad no spoke of which has its copper is
    # not joined to the pour at all: neither is starved.
    assert _starved(_board(ALONE, *_round(THREE_SIDES[:2]), *CARRIED)) == []
    boxed = _round([(1.6 * dx, 1.6 * dy) for dx, dy in SIDES])
    assert _starved(_board(ALONE, *boxed, *CARRIED)) == []


def test_an_island_that_a_via_or_another_pad_of_the_net_is_on_starves_no_pad():
    wide = _fence(1.5, 11, 12, 19)
    assert _starved(_board(ALONE, *wide, *CARRIED)) == [("GND", ("A.1",), "F.Cu", True)]
    via = '(via (at 9.5 15) (size 0.8) (net "GND"))'
    assert _starved(_board(ALONE, *wide, *CARRIED, via)) == []
    assert _starved(_board(ALONE, *wide, *CARRIED, _one("B", 9.5, 15))) == []
    # A pad joined solidly holds the island as well as one on a relief.
    solid = _one("B", 9.5, 15, more="(zone_connect 2)")
    assert _starved(_board(ALONE, *wide, *CARRIED, solid)) == []
    # One that joins no pour does not.
    apart = _one("B", 9.5, 15, more="(zone_connect 0)")
    assert _starved(_board(ALONE, *wide, *CARRIED, apart)) == [("GND", ("A.1",), "F.Cu", True)]


def test_taking_one_pad_off_an_island_can_starve_the_other_pad_on_it():
    # Two pads fenced in together. A has one spoke free and B all four: A is starved,
    # and B is not while A's spoke is on the island with it.
    b = _holed("B", 9.5, 15)
    carried = [*CARRIED, _back("GND", (9.5, 15), (9.5, 22)), _back("GND", (9.5, 22), (25, 22)),
               _back("GND", (25, 22), (25, 15))]  # fmt: skip
    items = _board(ALONE, b, *_fence(1.5, 11, 12, 19),
                   *_round([(-1.6, 0), (0, 1.6), (0, -1.6)]), *carried)  # fmt: skip
    assert _starved(items) == [("GND", ("A.1",), "F.Cu", True)]
    assert _by_others(items) == {"A.1"}
    # Joined solidly, A holds the island for both.
    assert _starved(solidly(items, ["A.1"])) == []
    # With A off the pour the island is B's alone.
    assert _starved(unjoin(items, ["A.1"])) == [("GND", ("B.1",), "F.Cu", True)]
    both = unjoin(items, ["A.1", "B.1"])
    assert _starved(both) == [] and len(fills(both, OUTLINE, 0.5)) == 1
    assert cut_off(both, OUTLINE, 0.5) == cut_off(items, OUTLINE, 0.5) == []


def test_a_pad_that_says_it_joins_no_pour_or_joins_solidly_is_not_starved_or_changed():
    for says in ("(zone_connect 0)", "(zone_connect 2)"):
        own, by_fp = _holed("A", 5, 15, says), _holed("A", 5, 15, of_fp=says)
        for pad in (own, by_fp):
            items = _board(pad, *ISLAND, *CARRIED)
            assert _starved(items) == []
            named = Cut("GND", ("A.1",), "F.Cu", starved=True)
            assert otherwise(items, OUTLINE, 0.5, cuts=[named]) == set()
    # One that says a relief is as one that says nothing.
    relief = _holed("A", 5, 15, "(zone_connect 1)")
    items = _board(relief, *ISLAND, *CARRIED)
    assert _starved(items) == [("GND", ("A.1",), "F.Cu", True)] and _by_others(items) == {"A.1"}


def test_a_net_with_no_pour_starves_no_pad():
    assert _by_others(_items(ALONE, *REST, *CARRIED)) == set()
    assert starved(_items(ALONE, *REST, *CARRIED), OUTLINE, 0.5) == []


def test_a_pad_is_taken_off_every_pour_by_what_is_written_on_it():
    def pads(items):
        return [dumps(pad) for item in items if item[0] == "footprint"
                for pad in find_all(item, "pad")]  # fmt: skip

    plain = '(pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") (net "GND"))'
    with_uuid = plain[:-1] + ' (uuid "u"))'
    said = plain[:-1] + " (zone_connect 1) (thermal_gap 0.3))"

    def fp(ref, *made):
        return f'(footprint "t" (at 5 5) (property "Reference" "{ref}") {" ".join(made)})'

    two = plain.replace('"1"', '"2"')
    items = _items(fp("A", plain, two), fp("B", with_uuid), fp("C", said), fp("A1", plain))
    before = [dumps(item) for item in items]
    off = unjoin(items, ["A.1", "B.1", "C.1"])
    assert (
        pads(off)
        == [
            dumps(parse(plain[:-1] + " (zone_connect 0))")),
            dumps(parse(two)),  # another pad of the part
            dumps(parse(plain[:-1] + ' (zone_connect 0) (uuid "u"))')),  # before its uuid
            dumps(parse(said.replace("zone_connect 1", "zone_connect 0"))),  # said once
            dumps(parse(plain)),  # A1 is not A
        ]
    )
    # The board it was taken off is as it was, and with no pad named nothing is copied.
    assert [dumps(item) for item in items] == before
    assert all(new is old for new, old in zip(unjoin(items, []), items, strict=True))
    assert unjoin(items, ["A.1"])[3] is items[3]
    # Joined solidly it is written the same way.
    assert dumps(parse(plain[:-1] + " (zone_connect 2))")) in pads(solidly(items, ["A.1"]))


def test_a_pad_no_pour_reaches_though_one_is_drawn_over_it_is_one_a_router_counts_joined():
    # C1's pad lies in the pour's outline with copper off each side: no spoke reaches.
    boxed = _items(*_boxed_in(0.6), _relieved("GND"))
    assert [(c.pads, c.layer) for c in cut_off(boxed, OUTLINE, 0.5)] == [(("C1.1",), None)]
    assert unreached(boxed, OUTLINE, 0.5) == {"C1.1": "GND"}
    # With room for its spokes nothing is cut off, and no pad is named.
    assert unreached(_items(*_boxed_in(3.0), _relieved("GND")), OUTLINE, 0.5) == {}
    # Once it is off the pour it is still cut off, and is no more a pad to take off.
    off = unjoin(boxed, ["C1.1"])
    assert [c.pads for c in cut_off(off, OUTLINE, 0.5)] == [("C1.1",)]
    assert unreached(off, OUTLINE, 0.5) == {}


def test_a_pad_cut_off_where_no_pour_is_drawn_over_it_is_not_one_to_take_off():
    # The pour is the left half of the board; C2's pad is outside it.
    left = [(2.0, 2.0), (14.0, 2.0), (14.0, 28.0), (2.0, 28.0)]
    outside = _items(*TWO, _fp("C3", 8, 20, [("1", 0, 0, 1, "GND")]), _zone("GND", left))
    assert [c.pads for c in cut_off(outside, OUTLINE, 0.5)] == [("C2.1",)]
    assert unreached(outside, OUTLINE, 0.5) == {}
    # Nor a pad on the back, under a pour on the front.
    under = ('(footprint "t" (layer "B.Cu") (at 10 10 0) (property "Reference" "B1") '
             '(pad "1" smd rect (at 0 0) (size 1 1) (layers "B.Cu") (net "GND")))')  # fmt: skip
    back = _items(*TWO, _fp("C3", 20, 20, [("1", 0, 0, 1, "GND")]), under, _relieved("GND"))
    assert [c.pads for c in cut_off(back, OUTLINE, 0.5)] == [("B1.1",)]
    assert unreached(back, OUTLINE, 0.5) == {}


# Ground on both sides of a wall across its pour: three pads left of it, the most, and
# two right of it, on a piece apart that joins them to each other.
BEYOND = [_one("C1", 5, 15), _one("C3", 8, 20), _one("C5", 8, 8),
          _one("C2", 25, 15), _one("C4", 22, 20)]  # fmt: skip


def test_pads_a_piece_of_pour_apart_joins_to_each_other_stay_on_it_and_one_alone_does_not():
    items = _items(*BEYOND, _relieved("GND"), WALL)
    assert [(c.pads, c.layer) for c in cut_off(items, OUTLINE, 0.5)] == [(("C2.1", "C4.1"), "F.Cu")]
    assert unreached(items, OUTLINE, 0.5) == {}
    # A pad alone on its piece is one the pour joins to nothing, and a relief into a
    # piece that only the pad holds is starved once a track joins the pad.
    alone = _board(ALONE, *ISLAND)
    assert [(c.pads, c.layer) for c in cut_off(alone, OUTLINE, 0.5)] == [(("A.1",), "F.Cu")]
    assert unreached(alone, OUTLINE, 0.5) == {"A.1": "GND"}
    joined = [*unjoin(alone, ["A.1"]), *_items(*CARRIED[:2])]
    assert cut_off(joined, OUTLINE, 0.5) == [] and starved(joined, OUTLINE, 0.5) == []


def test_a_piece_of_pour_apart_is_no_plane_once_its_pads_are_said_to_be_cut_off():
    items = _items(*BEYOND, _relieved("GND"), WALL)
    assert len(fills(items, OUTLINE, 0.5)) == 2
    assert len(landings(items, OUTLINE, 0.5, wide=0.5)) == 2
    (rest,) = landings(items, OUTLINE, 0.5, wide=0.5, but={"C2.1", "C4.1"})
    plane = Polygon(rest[2]).buffer(0)
    assert plane.contains(SPoint(5, 15)) and not plane.intersects(SPoint(25, 15))
    # With one of them not said, the piece is a plane for that pad.
    assert len(landings(items, OUTLINE, 0.5, wide=0.5, but={"C2.1"})) == 2


def test_of_pads_cut_off_together_a_router_is_told_of_the_first_and_of_any_a_track_is_on():
    items = _items(*BEYOND, _relieved("GND"), WALL)
    cuts = cut_off(items, OUTLINE, 0.5)
    # Only the piece of pour joins the two: a track to the first joins both.
    assert surplus(items, cuts) == {"C4.1"}
    # A track between them is copper the router is told of: they are one thing to join.
    tracked = [*items, *_items(_track("GND", (25, 15), (22, 20)))]
    assert surplus(tracked, cut_off(tracked, OUTLINE, 0.5)) == set()
    # A pad with a track of its own that ends nowhere stays, with its track.
    stub = _items(*BEYOND, _one("C6", 25, 25), _relieved("GND"), WALL,
                  _track("GND", (25, 25), (27, 25)))  # fmt: skip
    (cut,) = cut_off(stub, OUTLINE, 0.5)
    assert cut.pads == ("C2.1", "C4.1", "C6.1") and surplus(stub, [cut]) == {"C4.1"}
    # One pad cut off alone, or only starved, leaves nothing out.
    assert surplus(items, [Cut("GND", ("C2.1",), "F.Cu")]) == set()
    assert surplus(items, [Cut("GND", ("C2.1", "C4.1"), "F.Cu", starved=True)]) == set()


def test_a_pad_is_put_on_no_net_in_a_copy_of_its_footprint():
    items = _items(*BEYOND, _relieved("GND"), WALL)
    hidden = unnet(items, {"C4.1"})
    nets = [str(net[1]) for item in hidden[:5] for net in find_all(find_all(item, "pad")[0], "net")]
    assert nets == ["GND", "GND", "GND", "GND", ""]
    assert [new is old for new, old in zip(hidden, items, strict=True)] == [
        True, True, True, True, False, True, True,
    ]  # fmt: skip
    assert unnet(items, ()) == items and '(net "GND")' in dumps(items[4])
    # The pad is copper still, and no longer one of its net's.
    assert [c.pads for c in cut_off(hidden, OUTLINE, 0.5)] == [("C2.1",)]


def test_a_pad_cut_off_that_says_how_it_joins_a_pour_is_not_one_to_take_off():
    around = [("1", -1.6, 0, 1, "SIG"), ("2", 1.6, 0, 1, "SIG"),
              ("3", 0, -1.6, 1, "SIG"), ("4", 0, 1.6, 1, "SIG")]  # fmt: skip
    rest = [TWO[1], _fp("C3", 20, 20, [("1", 0, 0, 1, "GND")]), _fp("X1", 5, 15, around)]

    def named(more="", of_fp=""):
        items = _items(_one("C1", 5, 15, more=more, of_fp=of_fp), *rest, _relieved("GND"))
        return [c.pads for c in cut_off(items, OUTLINE, 0.5)], unreached(items, OUTLINE, 0.5)

    assert named() == ([("C1.1",)], {"C1.1": "GND"})
    assert named("(zone_connect 0)") == ([("C1.1",)], {})
    assert named(of_fp="(zone_connect 0)") == ([("C1.1",)], {})
    assert named("(zone_connect 2)") == ([], {})
    # One that says a relief says what the zone does.
    assert named("(zone_connect 1)") == ([("C1.1",)], {"C1.1": "GND"})


def test_a_track_can_end_anywhere_in_the_planes_a_join_is_told_of():
    off = unjoin(_items(*_boxed_in(0.6), _relieved("GND")), ["C1.1"])
    ((_, _, whole),) = fills(off, OUTLINE, 0.5)
    for wide in (0.5, 1.2):
        (land,) = landings(off, OUTLINE, 0.5, wide=wide)
        assert land[:2] == ("GND", "F.Cu")
        inner = Polygon(land[2]).buffer(0)
        # A track that wide with its middle anywhere in it has its copper in the pour,
        # and the plane is all of the pour that is so.
        assert whole.buffer(TOL).covers(inner.buffer(wide / 2))
        assert abs(inner.area - whole.buffer(-wide / 2).area) < 0.01
        # The pad taken off is not on it, and the others are.
        assert not inner.intersects(SPoint(5, 15)) and inner.contains(SPoint(25, 15))


def test_a_neck_narrower_than_the_track_parts_the_plane_and_a_part_with_no_pad_is_left_out():
    # The pour gets through the wall by a neck 1.1 mm wide.
    both = _items(*LEFT, *REST, *WALL_WITH_A_GAP, _relieved("GND"))
    assert len(fills(both, OUTLINE, 0.5)) == 1 and cut_off(both, OUTLINE, 0.5) == []
    assert [len(landings(both, OUTLINE, 0.5, wide=wide)) for wide in (0.5, 1.0, 1.2)] == [1, 1, 2]
    # A part that only pads said to be cut off lie on is left out, joined fill though
    # it is: those pads are then on no plane, and are the router's to bring to the rest.
    assert len(landings(both, OUTLINE, 0.5, wide=1.2, but={"A.1", "B.1"})) == 1
    # With no pad left of the wall, what is parted there is nothing a router has to join.
    right = _items(*REST, *WALL_WITH_A_GAP, _relieved("GND"))
    assert [len(landings(right, OUTLINE, 0.5, wide=wide)) for wide in (0.5, 1.2)] == [1, 1]
    wide, narrow = (
        Polygon(landings(right, OUTLINE, 0.5, wide=w)[0][2]).buffer(0).area for w in (0.5, 1.2)
    )
    assert narrow < wide / 2


def test_a_piece_apart_is_no_plane_though_a_pad_of_the_rest_lies_on_it_unjoined():
    # C6 is right of the wall with C2 and C4, with copper off three sides of it: one
    # spoke of its relief reaches their piece of the pour, which does not join it. A
    # track on the back carries it to C1, left of the wall, so it is one of the rest.
    around = [("1", -1.6, 0, 1, "SIG"), ("3", 0, -1.6, 1, "SIG"), ("4", 0, 1.6, 1, "SIG")]
    carried = ['(via (at 5 15) (size 0.6) (net "GND"))', '(via (at 25 25) (size 0.6) (net "GND"))',
               _back("GND", (5, 15), (25, 25))]  # fmt: skip
    items = _items(*BEYOND, _one("C6", 25, 25), _fp("X1", 25, 25, around), _relieved("GND"),
                   WALL, *carried)  # fmt: skip
    (cut,) = cut_off(items, OUTLINE, 0.5)
    assert cut.pads == ("C2.1", "C4.1") and _starved(items) == [("GND", ("C6.1",), "F.Cu", True)]
    # The piece right of the wall joins only the pads cut off: a track that ended in it
    # would end on nothing of the rest.
    (rest,) = landings(items, OUTLINE, 0.5, wide=0.5, but=cut.pads)
    plane = Polygon(rest[2]).buffer(0)
    assert plane.contains(SPoint(8, 20)) and not plane.intersects(SPoint(25, 15).buffer(3))
    # With C6 joined to that piece, by room for its spokes, the piece is of the rest.
    roomy = _items(*BEYOND, _one("C6", 25, 25), _relieved("GND"), WALL, *carried)
    assert cut_off(roomy, OUTLINE, 0.5) == []
    assert len(landings(roomy, OUTLINE, 0.5, wide=0.5)) == 2


def test_a_pad_is_put_on_no_net_and_the_other_pads_of_its_footprint_are_left():
    two = _fp("U1", 20, 10, [("1", 0, 0, 1, "GND"), ("2", 2, 0, 1, "GND"), ("3", 4, 0, 1, "SIG")])
    (hidden,) = unnet(_items(two), {"U1.2"})
    assert [str(net[1]) for pad in find_all(hidden, "pad") for net in find_all(pad, "net")] == [
        "GND", "", "SIG",
    ]  # fmt: skip


def test_what_is_cut_off_is_asked_with_the_pads_the_pour_joins_to_nothing_off_it():
    # K is in the only way through the wall, 2.1 mm wide: the gap of its relief, 0.8 mm
    # round it, parts the pour, and with copper beside it one spoke has room. So K is
    # cut off, no pour reaching it, and A and B are, on the piece left of the wall.
    plug = ('(footprint "t" (layer "F.Cu") (at 15 15 0) (property "Reference" "K") '
            '(pad "1" smd rect (at 0 0) (size 0.6 0.6) (layers "F.Cu") (net "GND")))')  # fmt: skip
    items = _items(*LEFT, *REST, MOST, *WIDE_GAP, plug, _one("X", 13.5, 15, "SIG"),
                   _relieved("GND", gap=0.8))  # fmt: skip
    assert [(c.pads, c.layer) for c in cut_off(items, OUTLINE, 0.5)] == [
        (("A.1", "B.1"), "F.Cu"),
        (("K.1",), None),
    ]
    # Off the pour, K is kept clear of by 0.2 mm and the pour fills past it: A and B
    # are joined to the rest, and K alone is left to join. That is how it stands.
    apart, planes, told = standing(items, OUTLINE, 0.5, wide=0.25)
    assert apart == {"K.1": "GND"}
    assert [c.pads for c in cut_off(told, OUTLINE, 0.5)] == [("K.1",)]
    (plane,) = planes
    whole = Polygon(plane[2]).buffer(0)
    assert whole.contains(SPoint(5, 15)) and whole.contains(SPoint(25, 15))
    assert not whole.intersects(SPoint(15, 15).buffer(0.3))
    # Neither A nor B is put on no net, and K is off the pour in what the router is told.
    a, b, k = told[0], told[1], told[7]
    assert ['(net "GND")' in dumps(fp) for fp in (a, b, k)] == [True, True, True]
    assert "(zone_connect 0)" in dumps(k) and "zone_connect" not in dumps(a)


def test_how_the_pours_stand_is_the_pads_to_take_off_the_planes_and_one_pad_of_each_piece():
    items = _items(*BEYOND, _relieved("GND"), WALL)
    apart, planes, told = standing(items, OUTLINE, 0.5, wide=0.5)
    assert apart == {} and len(planes) == 1
    assert not Polygon(planes[0][2]).buffer(0).intersects(SPoint(25, 15))
    assert [str(net[1]) for fp in told[:5] for net in find_all(find_all(fp, "pad")[0], "net")] == [
        "GND", "GND", "GND", "GND", "",
    ]  # fmt: skip
    # A pad alone on its piece is taken off it, and the planes are of the board so.
    alone = _board(ALONE, *ISLAND)
    apart, planes, told = standing(alone, OUTLINE, 0.5, wide=0.5)
    assert apart == {"A.1": "GND"} and len(planes) == 1
    assert "(zone_connect 0)" in dumps(told[0])


def test_a_router_is_told_of_a_nets_pour_on_one_face():
    def pour(net: str, layer: str, w: float) -> tuple[str, str, list[tuple[float, float]]]:
        return net, layer, [(0.0, 0.0), (w, 0.0), (w, 10.0), (0.0, 10.0)]

    front, back, more = pour("GND", "F.Cu", 5), pour("GND", "B.Cu", 4), pour("GND", "B.Cu", 3)
    other = pour("VS", "F.Cu", 1)
    # The face with the most copper, in all its pieces; a net with one face keeps it.
    assert grounded([front, back, other], {}) == [front, other]
    assert grounded([front, back, more, other], {}) == [back, more, other]
    assert grounded([pour("GND", "F.Cu", 4), back], {}) == [back]
    # Or the one that is kept whole.
    assert grounded([front, back, more], {"GND": "F.Cu"}) == [front]


def test_a_track_out_of_a_pad_is_a_spoke_beside_one_into_the_pour():
    # KiCad 10 named one pad of the motor board with one spoke into its pour on a face, and
    # not the others, out of each of which a track of the net ran on that face.
    one = [ALONE, *_round(THREE_SIDES), *CARRIED]
    assert _starved(_board(*one)) == [("GND", ("A.1",), "F.Cu", True)]
    out = _track("GND", (5, 15), (5, 17))
    assert _starved(_board(*one, out)) == []
    # Not one on the other face, nor one that stays in the pad.
    assert _starved(_board(*one, _back("GND", (5, 15), (5, 17)))) != []
    assert _starved(_board(*one, _track("GND", (5, 15), (5, 15.2)))) != []
    # Nor on an island nothing else is on, which it is starved of whatever leads out.
    assert _starved(_board(ALONE, *ISLAND, *CARRIED, out)) != []
