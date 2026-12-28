"""pkidl's DSN writer: which nets the router sees, fixed routes and class clearances."""

import math

import pytest
from shapely.geometry import Point, Polygon, box

from pkidl.dsn import Via, Wire, read_ses, write_dsn
from pkidl.project import NetClass
from pkidl.sexpr import find, find_all, parse

FOOTPRINT = """(footprint "R" (at {x} 10) (property "Reference" "{ref}")
  (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") (net "A"))
  (pad "2" smd rect (at 2 0) (size 1 1) (layers "F.Cu") (net "HV")))"""
FOOTPRINTS = [parse(FOOTPRINT.format(x=x, ref=ref)) for x, ref in ((10, "R1"), (20, "R2"))]
OUTLINE = [(0.0, 0.0), (40.0, 0.0), (40.0, 30.0), (0.0, 30.0)]
CLASSES = [NetClass("Default", 0.2, 0.5), NetClass("HV", 1.25, 3.0)]
MEMBERS = {"HV": ["HV"]}


def test_only_leaves_other_nets_out_of_the_network(tmp_path):
    text = write_dsn(
        tmp_path / "b.dsn", FOOTPRINTS, OUTLINE, CLASSES, MEMBERS, only={"HV"}
    ).read_text()
    assert '(net "HV" (pins R1-2 R2-2))' in text
    assert '(net "A"' not in text
    assert '(class "Default"' not in text
    assert text.count("(pin Pad") == 4  # every pin is still an obstacle


def test_fixed_routes_are_protected_wiring(tmp_path):
    fixed = ([Wire("HV", "F.Cu", 3.0, [(12.0, 10.0), (22.0, 10.5)])],
             [Via("HV", "Via[0-1]_1000:500_um", (15.0, 12.0))])  # fmt: skip
    text = write_dsn(
        tmp_path / "b.dsn", FOOTPRINTS, OUTLINE, CLASSES, MEMBERS, fixed=fixed
    ).read_text()
    assert '(wire (path F.Cu 3000 12000 -10000 22000 -10500) (net "HV") (type protect))' in text
    assert '(via "Via[0-1]_1000:500_um" 15000 -12000 (net "HV") (type protect))' in text


def test_class_clearance_needs_both_classes(tmp_path):
    pair = {("HV", "Default"): 3.0}
    both = write_dsn(tmp_path / "a.dsn", FOOTPRINTS, OUTLINE, CLASSES, MEMBERS,
                     class_clearances=pair).read_text()  # fmt: skip
    assert '(class_class (classes "HV" "Default") (rule (clearance 3000)))' in both
    one = write_dsn(tmp_path / "b.dsn", FOOTPRINTS, OUTLINE, CLASSES, MEMBERS, only={"HV"},
                    class_clearances=pair).read_text()  # fmt: skip
    assert "class_class" not in one


# KiCad's NetTie-2_SMD_Pad2.0mm: two 2 mm pads joined by a 4 x 2 mm polygon.
NET_TIE = """(footprint "NT" (at 10 10 {rot}) (property "Reference" "NT1")
  (pad "1" smd circle (at -2 0 {rot}) (size 2 2) (layers "B.Cu") (net "A"))
  (pad "2" smd circle (at 2 0 {rot}) (size 2 2) (layers "B.Cu") (net "B"))
  (fp_poly (pts (xy -2 1) (xy 2 1) (xy 2 -1) (xy -2 -1)) (fill yes) (layer "B.Cu")))"""


def test_net_tie_bridge_is_a_keepout_its_pads_stay_reachable(tmp_path):
    """The copper between a net tie's pads is kept out; the pads themselves are not."""
    for rot, rect in ((0, "-1000 -1000 1000 1000"), (90, "-1000 -1000 1000 1000")):
        text = write_dsn(tmp_path / f"{rot}.dsn", [parse(NET_TIE.format(rot=rot))], OUTLINE,
                         CLASSES, MEMBERS).read_text()  # fmt: skip
        assert f'(keepout "" (rect B.Cu {rect}))' in text, rot


def test_planes_are_written_closed_in_the_structure(tmp_path):
    """A plane is a pour the router connects through: net, layer, closed polygon in um."""
    square = [(1.0, 1.0), (5.0, 1.0), (5.0, 4.0), (1.0, 4.0)]
    text = write_dsn(
        tmp_path / "b.dsn", FOOTPRINTS, OUTLINE, CLASSES, MEMBERS, planes=[("A", "B.Cu", square)]
    ).read_text()
    plane = (
        '(plane "A" (polygon B.Cu 0  1000 -1000  5000 -1000  5000 -4000  1000 -4000  1000 -1000))'
    )
    assert plane in text
    assert text.index(plane) < text.index("  (placement")  # in the structure


def test_a_pours_curves_are_written_with_the_corners_they_need(tmp_path):
    """Freerouting 2.5.0 took 306 s over the fan controller with its pour's 9 291 corners,
    and 30 s with one in ten of them."""
    from pkidl.fill import _slit

    fine = Point(5, 5).buffer(4, quad_segs=64).difference(Point(5, 5).buffer(1, quad_segs=64))
    assert isinstance(fine, Polygon)
    ring = _slit(fine)
    text = write_dsn(tmp_path / "b.dsn", FOOTPRINTS, OUTLINE, CLASSES, MEMBERS,
                     planes=[("A", "B.Cu", ring)], areas=[("F.Cu", ring)]).read_text()  # fmt: skip
    for polygon in (find(parse(line), "polygon") for line in text.splitlines()
                    if line.startswith(("    (plane", "    (keepout"))):  # fmt: skip
        assert polygon is not None
        at = [float(str(v)) / 1000 for v in polygon[3:]]
        points = list(zip(at[::2], (-y for y in at[1::2]), strict=True))
        assert len(points) < len(ring) / 5
        written = Polygon(points).buffer(0)
        assert isinstance(written, Polygon) and len(written.interiors) == 1
        assert fine.buffer(0.011).covers(written) and written.buffer(0.011).covers(fine)


HOLED = """(footprint "SW" (at 10 10) (property "Reference" "SW1")
  (pad "1" thru_hole circle (at 0 5) (size 2 2) (drill 1) (layers "*.Cu") (net "A"))
  (pad "" np_thru_hole circle (at 3 0) (size {size} {size}) (drill {drill})
    (layers "*.Cu" "*.Mask")))"""


def _hole(tmp_path, size, drill, **said):
    """The keepout written for an unplated hole 3 mm right of its part's origin."""
    footprints = [parse(HOLED.format(size=size, drill=drill))]
    text = write_dsn(tmp_path / "b.dsn", footprints, OUTLINE, CLASSES, MEMBERS, **said).read_text()
    (line,) = [line.strip() for line in text.splitlines() if "(circle signal" in line]
    return line


def test_an_unplated_hole_is_kept_out_of_as_far_as_kicad_asks_of_a_hole(tmp_path):
    # The least clearance of the classes is 0.2 mm, which the router keeps from a
    # keepout, and KiCad asks 0.25 mm from a hole: the circle is 0.05 mm wider each side.
    assert _hole(tmp_path, 1.27, 1.27) == '(keepout "" (circle signal 1370 3000 0))'
    # Where the router's clearance is already as much, the hole is its own width.
    assert _hole(tmp_path, 1.27, 1.27, hole_clearance=0.2) == (
        '(keepout "" (circle signal 1270 3000 0))'
    )
    assert _hole(tmp_path, 1.27, 1.27, hole_clearance=0.1) == (
        '(keepout "" (circle signal 1270 3000 0))'
    )


def test_an_unplated_hole_with_a_ring_round_it_is_kept_out_of_as_wide_as_its_pad(tmp_path):
    # A 2.1 mm hole in a 3.1 mm pad: the ring is copper on no net.
    assert _hole(tmp_path, 3.1, 2.1) == '(keepout "" (circle signal 3200 3000 0))'
    # A slot is taken by its longer side.
    assert _hole(tmp_path, 1, "oval 1 2.5") == '(keepout "" (circle signal 2600 3000 0))'


def test_the_router_holds_the_first_classs_clearance_from_a_hole_whatever_the_others_are(
    tmp_path,
):
    # Freerouting keeps a net's clearance from a keepout and never less than the first
    # class's, so that is what the hole's own clearance is measured against: 0.6 mm is
    # already more than KiCad's 0.25 mm, though another class has 0.1 mm.
    classes = [NetClass("Default", 0.6, 0.5), NetClass("Fine", 0.1, 0.2)]
    text = write_dsn(tmp_path / "b.dsn", [parse(HOLED.format(size=1.27, drill=1.27))],
                     OUTLINE, classes, {"Fine": ["A"]}).read_text()  # fmt: skip
    assert '(keepout "" (circle signal 1270 3000 0))' in text


def test_an_unplated_hole_in_a_pad_with_corners_is_kept_out_of_to_its_corners(tmp_path):
    squared = HOLED.replace("np_thru_hole circle", "np_thru_hole rect")
    text = write_dsn(tmp_path / "b.dsn", [parse(squared.format(size=4, drill=2))],
                     OUTLINE, CLASSES, MEMBERS).read_text()  # fmt: skip
    # 4 mm square is 5.6569 mm corner to corner, and 0.05 mm more each side.
    assert '(keepout "" (circle signal 5756.9 3000 0))' in text


def _told(tmp_path, outline, **said):
    """What the router is given of the board's edge: the areas it may route in, and
    those it is kept out of, in millimetres, y down."""
    text = write_dsn(tmp_path / "b.dsn", [], outline, CLASSES, {}, **said).read_text()
    structure = find(parse(text.replace('(string_quote ")', "")), "structure")
    assert structure is not None

    def areas(head, drawn):
        for node in find_all(structure, head):
            numbers = [float(v) / 1000 for v in find(node, drawn)[3:]]  # type: ignore[index]
            yield Polygon([(x, -y) for x, y in zip(numbers[::2], numbers[1::2], strict=True)])

    return list(areas("boundary", "path")), list(areas("keepout", "polygon"))


NOTCHED = [(0.0, 0.0), (40.0, 0.0), (40.0, 30.0), (24.0, 30.0), (24.0, 8.0), (16.0, 8.0),
           (16.0, 30.0), (0.0, 30.0)]  # fmt: skip


def test_a_notch_is_kept_out_of_as_a_cut_out_is(tmp_path):
    (inside,), (out,) = _told(tmp_path, NOTCHED)
    # The boundary is the hull's. From a pad over a boundary the router goes outside it.
    assert inside.equals(box(0.5, 0.5, 39.5, 29.5))
    assert out.equals(box(15.7, 7.7, 24.3, 30.3))


@pytest.mark.parametrize("ring", [OUTLINE, OUTLINE[::-1]], ids=["one way", "the other"])
def test_a_convex_outline_is_moved_in_as_it_was_wound(tmp_path, ring):
    text = write_dsn(tmp_path / "b.dsn", [], ring, CLASSES, {}).read_text()
    corners = [(0.5, 0.5), (39.5, 0.5), (39.5, 29.5), (0.5, 29.5)]
    corners = corners if ring is OUTLINE else corners[::-1]
    told = "  ".join(f"{x * 1000:g} {-y * 1000:g}" for x, y in [*corners, corners[0]])
    assert f"(boundary (path pcb 0  {told}))" in text and "keepout" not in text


def test_the_router_is_kept_out_of_a_cut_out_by_the_edges_clearance(tmp_path):
    # It keeps the first class's 0.2 mm from a keepout itself, so 0.3 mm more is 0.5 mm.
    slot = [(10.0, 10.0), (20.0, 10.0), (20.0, 14.0), (10.0, 14.0)]
    _, (out,) = _told(tmp_path, OUTLINE, cutouts=[slot])
    assert out.equals(Polygon([(9.7, 9.7), (20.3, 9.7), (20.3, 14.3), (9.7, 14.3)]))
    # Where its own clearance is already as much, the cut-out is as it is.
    _, (out,) = _told(tmp_path, OUTLINE, cutouts=[slot], edge_clearance=0.1)
    assert out.equals(Polygon(slot))


def test_a_curved_edge_has_few_corners_and_to_the_side_that_keeps_copper_on_the_board(tmp_path):
    def round_(cx, cy, r, n=720):
        return [(cx + r * math.cos(i * math.tau / n), cy + r * math.sin(i * math.tau / n))
                for i in range(n)]  # fmt: skip

    disc, hole, bite = round_(20, 15, 14), round_(20, 12, 4), round_(20, 30, 9)
    bitten = Polygon(OUTLINE).difference(Polygon(bite))
    (inside,), (out,) = _told(tmp_path, disc, cutouts=[hole])
    assert isinstance(bitten, Polygon)
    _, (bay,) = _told(tmp_path, list(bitten.exterior.coords)[:-1])
    tenth = 1e-4  # mm: the tenth of a micrometre a DSN is written to
    # The boundary is outside the curve, so that a pad 0.5 mm from the edge is within it.
    assert inside.buffer(tenth).covers(Polygon(disc).buffer(-0.5))
    assert Polygon(disc).buffer(-0.5 + 0.01 + tenth).covers(inside)
    for kept, off in ((out, Polygon(hole)), (bay, Polygon(OUTLINE).intersection(Polygon(bite)))):
        assert kept.buffer(tenth).covers(off.buffer(0.3, join_style="mitre"))
        assert off.buffer(0.321, join_style="mitre").covers(kept)
    assert max(len(area.exterior.coords) for area in (inside, out, bay)) < 150


def test_board_closed_in_by_what_is_cut_out_round_it_is_not_kept_out_of(tmp_path):
    # A slot in the shape of a C, its mouth 0.5 mm: 0.3 mm wider each side, it closes.
    slot = Polygon([(10, 8), (30, 8), (30, 14.75), (29, 14.75), (29, 9), (11, 9), (11, 21),
                    (29, 21), (29, 15.25), (30, 15.25), (30, 22), (10, 22)])  # fmt: skip
    _, (out,) = _told(tmp_path, OUTLINE, cutouts=[list(slot.exterior.coords)[:-1]])
    assert not out.buffer(0).intersects(box(11.4, 9.4, 28.6, 20.6))
    assert out.buffer(1e-4).covers(slot.buffer(0.29))


def test_a_board_all_within_the_edges_clearance_is_said_to_be(tmp_path):
    with pytest.raises(ValueError, match="no part of the board is 0.5 mm in from its edge"):
        _told(tmp_path, [(0.0, 0.0), (40.0, 0.0), (40.0, 0.9), (0.0, 0.9)])


def test_loose_routes_are_wiring_the_router_may_move(tmp_path):
    loose = ([Wire("HV", "F.Cu", 3.0, [(12.0, 10.0), (22.0, 10.5)])],
             [Via("HV", "Via[0-1]_1000:500_um", (15.0, 12.0))])  # fmt: skip
    text = write_dsn(
        tmp_path / "b.dsn", FOOTPRINTS, OUTLINE, CLASSES, MEMBERS, loose=loose
    ).read_text()
    assert '(wire (path F.Cu 3000 12000 -10000 22000 -10500) (net "HV") (type normal))' in text
    assert '(via "Via[0-1]_1000:500_um" 15000 -12000 (net "HV") (type normal))' in text
    assert '(padstack "Via[0-1]_1000:500_um"' in text and "(type protect)" not in text


def test_a_plane_of_a_wired_net_is_an_area_of_wiring(tmp_path):
    square = [(1.0, 1.0), (5.0, 1.0), (5.0, 4.0), (1.0, 4.0)]
    planes = [("A", "F.Cu", square), ("HV", "B.Cu", square)]
    text = write_dsn(tmp_path / "b.dsn", FOOTPRINTS, OUTLINE, CLASSES, MEMBERS,
                     planes=planes, wired={"A"}).read_text()  # fmt: skip
    corners = "1000 -1000  5000 -1000  5000 -4000  1000 -4000  1000 -1000"
    area = f'(wire (polygon F.Cu 0  {corners}) (net "A") (type protect))'
    assert text.index(area) > text.index("  (wiring") and '(plane "A"' not in text
    assert f'(plane "HV" (polygon B.Cu 0  {corners}))' in text


def test_an_area_in_a_session_is_no_track(tmp_path):
    (tmp_path / "b.ses").write_text("""(session b (routes (resolution um 10) (network_out
      (net A (wire (polygon F.Cu 0 0 0 10000 0 10000 -10000 0 0))
             (wire (path F.Cu 5000 50000 -100000 60000 -100000))))))""")
    wires, vias = read_ses(tmp_path / "b.ses")
    assert [w.points for w in wires] == [[(5.0, 10.0), (6.0, 10.0)]] and vias == []
