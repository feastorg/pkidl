"""The reader of the topology experiment, on small boards written here: it needs no KiCad."""

import importlib
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "experiments" / "topology"))
plane = importlib.import_module("plane")
topology = importlib.import_module("topology")

Points = list[tuple[float, float]]


def part(ref: str, x: float, y: float, *pads: tuple[str, float, str], turn: float = 0) -> str:
    drawn = " ".join(
        f'(pad "{n}" smd rect (at {dx} 0 {turn}) (size 1 1) (layers "F.Cu") (net "{net}"))'
        for n, dx, net in pads
    )
    return (f'(footprint "a:b" (layer "F.Cu") (at {x} {y} {turn}) '
            f'(property "Reference" "{ref}") {drawn})')  # fmt: skip


def track(net: str, *way: tuple[float, float], layer: str = "F.Cu") -> str:
    return "\n".join(
        f'(segment (start {a[0]} {a[1]}) (end {b[0]} {b[1]}) (width 0.2) (layer "{layer}") '
        f'(net "{net}"))'
        for a, b in zip(way, way[1:], strict=False)
    )


def via(net: str, x: float, y: float) -> str:
    return (f'(via (at {x} {y}) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") '
            f'(net "{net}"))')  # fmt: skip


def box(x0: float, y0: float, x1: float, y1: float) -> Points:
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def pour(net: str, layer: str, *fills: Points, joined: str = "yes") -> str:
    def pts(ring: Points) -> str:
        return "(pts " + " ".join(f"(xy {x} {y})" for x, y in ring) + ")"

    filled = " ".join(f'(filled_polygon (layer "{layer}") {pts(f)})' for f in fills)
    return (f'(zone (net "{net}") (layer "{layer}") (connect_pads {joined} (clearance 0.2)) '
            f"(fill yes (thermal_gap 0.2) (thermal_bridge_width 0.5)) "
            f"(polygon {pts(box(0, 0, 40, 20))}) {filled})")  # fmt: skip


BASE = {
    "J1": part("J1", 5, 5, ("1", 0, "A")),
    "J2": part("J2", 5, 8, ("1", 0, "B")),
    "R1": part("R1", 20, 6.5, ("1", 0, "C"), ("2", 2, "D")),
    "P1": part("P1", 35, 5, ("1", 0, "A")),
    "P2": part("P2", 35, 8, ("1", 0, "B")),
    "V1": part("V1", 5, 15, ("1", 0, "VIN")),
    "V2": part("V2", 35, 15, ("1", 0, "VIN")),
    "G1": part("G1", 10, 12, ("1", 0, "GND")),
    "G2": part("G2", 30, 12, ("1", 0, "GND")),
    "a": track("A", (5, 5), (35, 5)),
    "b": track("B", (5, 8), (35, 8)),
    "vin": pour("VIN", "F.Cu", box(4, 14, 36, 16)),
    "g1": track("GND", (10, 12), (12, 12)),
    "g2": track("GND", (30, 12), (28, 12)),
    "v1": via("GND", 12, 12),
    "v2": via("GND", 28, 12),
    "gnd": pour("GND", "B.Cu", box(0.5, 0.5, 39.5, 19.5), joined=""),
}


def board(tmp_path: Path, name: str = "board", **changes: str) -> Path:
    path = tmp_path / f"{name}.kicad_pcb"
    edge = '(gr_rect (start 0 0) (end 40 20) (layer "Edge.Cuts"))'
    layers = '(layers (0 "F.Cu" signal) (2 "B.Cu" signal))'
    path.write_text(f"(kicad_pcb {layers} {edge}\n" + "\n".join((BASE | changes).values()) + ")")
    return path


def compared(tmp_path: Path, **changes: str) -> list[str]:
    old, new = board(tmp_path, "old"), board(tmp_path, "new", **changes)
    return topology.differences(*topology.both(old, new))[0]


def test_a_board_reads_back_the_same_and_has_no_coordinates(tmp_path):
    out = tmp_path / "board.topo"
    assert topology.main(["read", str(board(tmp_path)), "-o", str(out)]) == 0
    assert topology.main(["check", str(out)]) == 0
    text = out.read_text()
    assert topology.dump(topology.parse(text)) == text
    # The only figures with a point are the widths of tracks and of spokes.
    words = [w for line in text.splitlines() for w in line.split()]
    assert {w for w in words if w.replace(".", "", 1).isdigit() and "." in w} == {"0.2"}


@pytest.mark.parametrize(
    ("was", "now", "why"),
    [
        ("side ", "side X|", "sides"),
        ("s1.1", "s1.9", "sides"),
        ("carries : ", "stitches : nothing ", "not of it"),
        ("topology 1", "topology 2", "line 1"),
    ],
)
def test_a_file_that_is_wrong_is_refused(tmp_path, was, now, why):
    out = tmp_path / "board.topo"
    text = topology.dump(topology.topology(topology.load(board(tmp_path))))
    assert was in text
    out.write_text(text.replace(was, now, 1))
    assert topology.check(out), why
    assert topology.main(["check", str(out)]) == 1


def test_strands_that_cross_and_nets_in_two_are_told(tmp_path):
    crossed = topology.load(board(tmp_path, a=track("A", (5, 5), (15, 5), (25, 9), (35, 5))))
    said = topology.verify(topology.topology(crossed))
    assert "A and B touch on F.Cu" in said
    cut = topology.load(board(tmp_path, a=track("A", (5, 5), (15, 5))))
    assert "A is in 2 parts: J1.1 / P1.1" in topology.verify(topology.topology(cut))


def test_the_order_on_the_sides_shows_a_crossing_by_itself(tmp_path):
    text = topology.dump(topology.topology(topology.load(board(tmp_path))))
    t = topology.parse(text)
    layer = t.layers[0]
    names = {s.net: s.name for s in layer.strands.values()}
    shared = [p for p in layer.sides.values() if {names["A"], names["B"]} <= {n for n, _ in p}]
    if not shared:  # the two are apart on this board: lay A along B
        moved = track("A", (5, 5), (7, 7.4), (33, 7.4), (35, 5))
        t = topology.topology(topology.load(board(tmp_path, a=moved)))
        layer = t.layers[0]
        names = {s.net: s.name for s in layer.strands.values()}
        shared = [p for p in layer.sides.values() if {names["A"], names["B"]} <= {n for n, _ in p}]
    assert not topology.verify(t)
    shared[0].reverse()
    assert any("crosses" in line for line in topology.verify(t))


def test_the_same_board_is_the_same(tmp_path):
    assert compared(tmp_path) == []


def test_small_changes_are_no_difference(tmp_path):
    nudged = part("R1", 20.05, 6.45, ("1", 0, "C"), ("2", 2, "D"))
    assert compared(tmp_path, R1=nudged) == []
    # A track that wanders but passes the same things, and a pour that is only thinner.
    assert compared(tmp_path, a=track("A", (5, 5), (12, 3), (20, 5), (35, 5))) == []
    assert compared(tmp_path, vin=pour("VIN", "F.Cu", box(4, 14.9, 36, 15.1))) == []
    # A via that only stitches, and a part that turns where nothing is tied to it.
    assert compared(tmp_path, more=via("GND", 25, 18)) == []
    turned = part("R1", 21, 7, ("1", 0, "C"), ("2", 2, "D"), turn=30)
    assert compared(tmp_path, R1=turned) == []


def test_a_track_round_the_other_side_is_named(tmp_path):
    said = compared(tmp_path, a=track("A", (5, 5), (17, 5), (17, 7.3), (24, 7.3), (24, 5), (35, 5)))
    assert said == ["A, F.Cu: J1.1 to P1.1 passed R1.1 on its right, now on its left; "
                    "R1.2 on its right, now on its left"]  # fmt: skip


def test_two_tracks_that_change_places_are_named(tmp_path):
    a = track("A", (5, 5), (15, 5), (15, 8), (25, 8), (25, 5), (35, 5))
    b = track("B", (5, 8), (14, 8), (14, 5), (26, 5), (26, 8), (35, 8))
    said = "\n".join(compared(tmp_path, a=a, b=b))
    assert "A and B touch on F.Cu" in said
    assert "A, F.Cu: J1.1 to P1.1 passed R1.1 on its right" in said
    assert "B, F.Cu: J2.1 to P2.1 passed R1.1 on its left" in said


def test_a_pour_in_two_and_a_via_that_is_needed_are_named(tmp_path):
    cut = pour("VIN", "F.Cu", box(4, 14, 19, 16), box(20, 14, 36, 16))
    assert compared(tmp_path, vin=cut) == ["VIN: no longer joined: V1.1 / V2.1"]
    # A track that still joins them does not carry what the pour did.
    mended = track("VIN", (5, 15), (5, 17), (35, 17), (35, 15))
    assert "VIN: no longer joined by pours and vias: V1.1 / V2.1" in compared(
        tmp_path, vin=cut, more=mended
    )
    assert "GND: no longer joined: G1.1 / G2.1" in compared(tmp_path, v2="")


def test_tracks_on_two_layers_that_end_in_one_place_need_a_via_there(tmp_path):
    way = {"a": track("A", (5, 5), (12, 5)) + track("A", (12, 5), (28, 5), layer="B.Cu")
           + track("A", (28, 5), (35, 5)), "x": via("A", 12, 5), "y": via("A", 28, 5)}  # fmt: skip
    old, new = board(tmp_path, "old", **way), board(tmp_path, "new", **{**way, "y": ""})
    said, _ = topology.differences(*topology.both(old, new))
    assert "A: no longer joined: J1.1 / P1.1" in said


def test_a_part_that_moves_past_a_track_carries_it_or_does_not(tmp_path):
    # R1 goes 4 mm up, over A. If A stays, R1 is now on its other hand; if A goes up with it,
    # it is not.
    moved = part("R1", 20, 2.5, ("1", 0, "C"), ("2", 2, "D"))
    assert any("R1.1 on its right, now on its left" in s for s in compared(tmp_path, R1=moved))
    with_it = track("A", (5, 5), (18, 5), (18, 1), (24, 1), (24, 5), (35, 5))
    assert compared(tmp_path, R1=moved, a=with_it) == []


def test_a_gap_that_is_too_full_says_what_it_has_and_needs(tmp_path):
    assert topology.main(["room", str(board(tmp_path))]) == 0
    # Three tracks need 0.6 of track and 0.8 of clearance: the pads leave 1.0.
    walls = part("W1", 20, 2, ("1", 0, "C")) + part("W2", 20, 4, ("1", 0, "D"))
    ways = "\n".join(track(n, (15, y), (25, y)) for n, y in (("X", 2.7), ("Y", 3.0), ("Z", 3.3)))
    path = board(tmp_path, W=walls, ways=ways, a="")
    said, tested = topology.full(topology.load(path))
    assert tested > 0
    assert "F.Cu: W1.1 to W2.1 has 1.000 mm and needs 1.400, for X, Y, Z" in said
    assert topology.main(["room", str(path)]) == 1


def test_an_error_is_told_apart_from_a_no(tmp_path):
    path = tmp_path / "none.kicad_pcb"
    path.write_text("(kicad_pcb (layers (0 F.Cu signal)))")
    with pytest.raises(ValueError, match="no closed outline"):
        topology.load(path)


def test_a_half_turn_goes_to_the_right_and_a_way_is_carried_with_it():
    """Two pads that change places between four corners: turned one way or the other they end
    alike, and a strand from one of them is another way round."""
    names = ["n", "e", "s", "w", "p", "q"]
    start = np.array([(0, -100), (100, 3), (0, 100), (-100, 5), (-20, 1), (20, -1)]) * 1000

    def words(sign: int) -> list:
        def at(t: int):
            out = start.astype(float)
            r = sign * np.pi * t / plane.STEPS
            c, s = np.cos(r), np.sin(r)
            out[4:] = out[4:] @ np.array([[c, s], [-s, c]])
            return np.round(out).astype(np.int64), np.zeros((0, 2), np.int64)

        flat = plane.Plane.over(names, start.astype(np.int64))
        way = plane.Way((4, 3), (None, None), [])  # straight from p to w
        carried = plane.Carried(flat, [way], at)
        carried.run()
        assert not carried._over(at(plane.STEPS)[0])
        return way.word

    right, left = words(1), words(-1)
    assert right
    assert left
    assert right != left
