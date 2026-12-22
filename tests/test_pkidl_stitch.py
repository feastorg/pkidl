"""pkidl's stitching vias: a grid, kept off other copper, holes and the edge."""

import math

import pytest
from shapely.geometry import Point as Dot
from shapely.geometry import box

from pkidl.sexpr import parse
from pkidl.stitch import stitch_points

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
    assert min(hole.distance(Dot(p)) for p in grid) >= 0.4 + 0.5 + 0.5
    # And no further: under the hole, where copper taken to be at it would be.
    assert (10.25, 11.75) in grid
    assert all(copper.distance(Dot(p)) >= 0.4 + 0.5 for p in grid)
