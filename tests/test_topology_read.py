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
    return between(tmp_path, {}, changes)


def between(tmp_path: Path, old: dict[str, str], new: dict[str, str]) -> list[str]:
    """What differs from *old* to *new*, once it is seen that the way back answers alike."""
    a = topology.load(board(tmp_path, "old", **old))
    b = topology.load(board(tmp_path, "new", **new))
    said, back = topology.differences(a, b)[0], topology.differences(b, a)[0]
    assert len(said) == len(back), (said, back)
    return said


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
    assert topology.check(out.read_text()), why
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


def alone(tmp_path: Path, **things: str) -> list[str]:
    """What is wrong with the file of a board that has these *things* and no others."""
    path = board(tmp_path, **(dict.fromkeys(BASE, "") | things))
    return topology.check(topology.dump(topology.topology(topology.load(path))))


@pytest.mark.parametrize("hand", [-1, 1])
@pytest.mark.parametrize("names", ["LR", "RL"])
def test_a_strand_beside_a_side_is_in_the_triangle_it_was_drawn_in(tmp_path, hand, names):
    """A goes from pad to pad round B's via, over no side. The straight line between those pads
    is a side, and B goes over it to its via: they cross only if A is put on its other bank."""
    assert (
        alone(
            tmp_path,
            a=part("A1", 20, 5, ("1", 0, "A")) + part("A2", 20, 15, ("1", 0, "A")),
            b=part(names[0], 20 - 7 * hand, 10, ("1", 0, "B")),
            c=part(names[1], 20 + 7 * hand, 10, ("1", 0, "C")),
            way=track("A", (20, 5), (20 + 3 * hand, 9), (20 + 3 * hand, 11), (20, 15)),
            to=track("B", (20 - 7 * hand, 10), (20 + 2 * hand, 10)) + via("B", 20 + 2 * hand, 10),
        )
        == []
    )


def test_a_strand_in_pads_that_touch_does_not_cut_across_the_notch(tmp_path):
    pads = " ".join(
        f'(pad "1" smd rect (at {x} {y}) (size {w} {h}) (layers "F.Cu") (net "A"))'
        for x, y, w, h in ((0, 0, 3, 9), (6, 3, 9, 3))
    )
    assert (
        alone(
            tmp_path,
            u=f'(footprint "a:b" (layer "F.Cu") (at 15 13) (property "Reference" "U1") {pads})',
            a=part("A1", 25, 3, ("1", 0, "A")) + track("A", (25, 3), (25, 14.5)),
            b=part("B1", 19, 3, ("1", 0, "B"))
            + track("B", (19, 3), (19, 13.9))
            + part("B2", 19, 13.9, ("1", 0, "B")),
            c=part("C1", 30, 12, ("1", 0, "C")) + part("C2", 5, 12, ("1", 0, "D")),
        )
        == []
    )


def test_strands_that_share_their_last_stretch_are_in_the_order_they_part():
    names = ["n", "e", "s", "w"]
    flat = plane.Plane.over(names, np.array([(0, -150), (100, 1), (0, 155), (-100, 0)], np.int64))
    ways = {hand: [(50 * hand, -10), (0, -10), (0, 10)] for hand in (-1, 1)}
    side = next(s for s in flat.sides() if s == (1, 3))  # from e, on the right, to w
    for turned in (False, True):
        for order in ((-1, 1), (1, -1)):
            some = [ways[hand][::-1] if turned else ways[hand] for hand in order]
            words = [flat.word(way) for way in some]
            ends = [(None, None)] * 2
            faces = [flat.faces(way, e, w) for way, e, w in zip(some, ends, words, strict=True)]
            found = plane.tidied(words, ends, faces)[1][side]
            assert [order[n] for n, _ in found] == [1, -1]


def test_all_the_answers_at_once_are_those_of_the_commands(tmp_path, capsys):
    old, new = board(tmp_path, "old"), board(tmp_path, "new", a=track("A", (5, 5), (15, 5)))
    said = topology.answers(old, new)
    out = tmp_path / "board.topo"
    for n, path in enumerate((old, new)):
        topology.main(["read", str(path), "-o", str(out)])
        assert out.read_text() == said.files[n]
        assert topology.main(["check", str(out)]) == bool(said.checks[n])
        assert topology.main(["room", str(path)]) == bool(said.rooms[n])
    capsys.readouterr()
    assert topology.main(["same", str(old), str(new)]) == 1
    assert capsys.readouterr().out.splitlines()[-len(said.same) :] == said.same
    assert said.back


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
    assert "A and B cross or touch on F.Cu on the new board" in said
    assert "A, F.Cu: J1.1 to P1.1 passed R1.1 on its right" in said
    assert "B, F.Cu: J2.1 to P2.1 passed R1.1 on its left" in said


def test_a_pour_in_two_is_named_whatever_else_joins_it(tmp_path):
    cut = pour("VIN", "F.Cu", box(4, 14, 19, 16), box(20, 14, 36, 16))
    apart = "VIN: no longer in one piece of the pour on F.Cu: V1.1 and V2.1"
    assert compared(tmp_path, vin=cut) == ["VIN: no longer joined: V1.1 / V2.1", apart]
    # By a track, or by vias and the other layer: the pour is still in two.
    track_ = track("VIN", (5, 15), (5, 17), (35, 17), (35, 15))
    assert between(tmp_path, {"more": track_}, {"more": track_, "vin": cut}) == [apart]
    under = {"more": via("VIN", 12, 15) + via("VIN", 28, 15)
             + pour("VIN", "B.Cu", box(10, 14, 30, 16)), "gnd": ""}  # fmt: skip
    assert between(tmp_path, under, {**under, "vin": cut}) == [apart]
    # A piece that holds no pad is nothing.
    more = pour("VIN", "F.Cu", box(4, 14, 36, 16), box(18, 17, 22, 18))
    assert compared(tmp_path, vin=more) == []


def test_a_ground_track_in_its_own_pour_is_part_of_it(tmp_path):
    ground = {"gnd": pour("GND", "F.Cu", box(8, 10, 32, 13.5)),
              "R3": part("R3", 20, 12, ("1", 0, "E")),
              "v1": "", "v2": "", "g1": "", "g2": ""}  # fmt: skip
    one = {**ground, "t": track("GND", (10, 12), (15, 11), (25, 11), (30, 12))}
    two = {**ground, "t": track("GND", (10, 12), (15, 13), (25, 13), (30, 12))}
    assert between(tmp_path, one, two) == []
    assert between(tmp_path, one, ground) == []


def test_a_via_that_is_needed_and_gone_is_named(tmp_path):
    assert "GND: no longer joined: G1.1 / G2.1" in compared(tmp_path, v2="")


# A signal that goes by the back between x = 12 and x = 28, and one that goes by its first via.
SIGNAL = {
    "S1": part("S1", 5, 2, ("1", 0, "S")),
    "S2": part("S2", 35, 2, ("1", 0, "S")),
    "f1": track("S", (5, 2), (12, 2)),
    "x": via("S", 12, 2),
    "b1": track("S", (12, 2), (28, 2), layer="B.Cu"),
    "y": via("S", 28, 2),
    "f2": track("S", (28, 2), (35, 2)),
}


def test_a_track_round_another_nets_signal_via_is_named(tmp_path):
    over = {**SIGNAL, "S1": part("S1", 12, 8, ("1", 0, "S")), "f1": track("S", (12, 8), (12, 2)),
            "a": track("A", (5, 5), (10, 5), (10, 1), (14, 1), (14, 5), (35, 5)),
            "J2": "", "P2": "", "b": ""}  # fmt: skip
    # A goes over the via's far side. Round the near side it would cross the net's own track, so
    # the other board has that going the other way.
    under = {**over, "S1": part("S1", 12, 8, ("1", 0, "S")), "a": track("A", (5, 5), (35, 5)),
             "f1": track("S", (12, 2), (3, 2), (3, 8), (12, 8))}  # fmt: skip
    said = between(tmp_path, over, under)
    assert any(line.startswith("A, F.Cu: J1.1 to P1.1 passed the via of S at 12.00, 2.00")
               for line in said)  # fmt: skip


def test_a_track_round_a_via_that_only_stitches_is_the_same(tmp_path):
    more = {"more": via("GND", 25, 4.5)}
    round_ = track("A", (5, 5), (24, 5), (24, 3.8), (26, 3.8), (26, 5), (35, 5))
    assert between(tmp_path, more, {**more, "a": round_}) == []


def test_a_signal_via_may_slide_along_its_track(tmp_path):
    slid = {**SIGNAL, "f1": track("S", (5, 2), (16, 2)), "x": via("S", 16, 2),
            "b1": track("S", (16, 2), (28, 2), layer="B.Cu")}  # fmt: skip
    assert between(tmp_path, SIGNAL, slid) == []
    # Round a bend, with a pad inside the bend that a straight line would go over.
    bend = {**SIGNAL, "R4": part("R4", 15, 2.6, ("1", 0, "E")),
            "b1": track("S", (12, 2), (12, 4), (20, 4), (20, 2), (28, 2), layer="B.Cu"),
            }  # fmt: skip
    far = {**bend, "f1": track("S", (5, 2), (12, 2), (12, 4), (20, 4), (20, 2), (22, 2)),
           "x": via("S", 22, 2), "b1": track("S", (22, 2), (28, 2), layer="B.Cu")}  # fmt: skip
    assert between(tmp_path, bend, far) == []


def test_a_crossing_is_named_on_either_board(tmp_path):
    crossed = {"a": track("A", (5, 5), (15, 5), (25, 9), (35, 5))}
    assert "A and B cross or touch on F.Cu on the old board" in between(tmp_path, crossed, {})
    assert between(tmp_path, crossed, crossed)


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


def test_check_says_whether_a_file_is_unread_or_unfinished(tmp_path):
    out = tmp_path / "board.topo"
    text = topology.dump(topology.topology(topology.load(board(tmp_path, a=""))))
    out.write_text(text)
    said = topology.check(out.read_text())
    assert said[0].startswith("it reads back the same, but")
    assert said[1:] == ["A is in 2 parts: J1.1 / P1.1"]
    out.write_text(text + "\n")
    assert topology.check(out.read_text())[0].startswith("it does not read back")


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
            return np.round(out).astype(np.int64)

        flat = plane.Plane.over(names, start.astype(np.int64))
        way = plane.Way((4, 3), [])  # straight from p to w
        carried = plane.Carried(flat, [way], at)
        carried.run()
        assert not carried._over(at(plane.STEPS))
        return way.word

    right, left = words(1), words(-1)
    assert right
    assert left
    assert right != left
