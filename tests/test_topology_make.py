"""Part C of the topology experiment, on small boards written here: it needs no KiCad."""

import importlib
import json
import sys
from pathlib import Path

import numpy as np
import pytest
import shapely
from shapely.geometry import LineString, Point, box

sys.path.insert(0, str(Path(__file__).parents[1] / "experiments" / "topology"))
sys.path.insert(0, str(Path(__file__).parent))
copper, eighths, given, grow, hold, judge, make, pull, taut, topology = (
    importlib.import_module(n)
    for n in ("copper", "eighths", "given", "grow", "hold", "judge", "make", "pull", "taut",
              "topology")
)  # fmt: skip
small = importlib.import_module("test_topology_read")

# Two strands by a part, one of them round it, and one that goes to the back and up again.
PARTS = {
    "J1": small.part("J1", 5, 5, ("1", 0, "A")),
    "J2": small.part("J2", 5, 8, ("1", 0, "B")),
    "J3": small.part("J3", 5, 11, ("1", 0, "E")),
    "R1": small.part("R1", 20, 6.5, ("1", 0, "C"), ("2", 2, "D")),
    "P1": small.part("P1", 35, 5, ("1", 0, "A")),
    "P2": small.part("P2", 35, 8, ("1", 0, "B")),
    "P3": small.part("P3", 35, 2, ("1", 0, "E")),
}
WAYS = {
    "a": small.track("A", (5, 5), (18, 5), (18, 9), (24, 9), (24, 5), (35, 5)),
    "b": small.track("B", (5, 8), (17, 8), (17, 10), (25, 10), (35, 8)),
    "e1": small.track("E", (5, 11), (28, 11)),
    "ev1": small.via("E", 28, 11),
    "eb": small.track("E", (28, 11), (30, 3.5), layer="B.Cu"),
    "ev2": small.via("E", 30, 3.5),
    "e2": small.track("E", (30, 3.5), (35, 2)),
}


def drawn(tmp_path: Path, name: str, things: dict[str, str], clearance: float = 0.2) -> Path:
    """A board of *things* alone, with its rules beside it."""
    path = small.board(tmp_path, name, **(dict.fromkeys(small.BASE, "") | things))
    said = {
        "board": {"design_settings": {"rules": {"min_copper_edge_clearance": 0.5}}},
        "net_settings": {"classes": [{"name": "Default", "clearance": clearance, "track_width": 0.2,
                                      "via_diameter": 0.8, "via_drill": 0.4}]},
    }  # fmt: skip
    path.with_suffix(".kicad_pro").write_text(json.dumps(said))
    return path


def remade(old: Path, *how: str) -> tuple[int, Path]:
    to = old.parent / "given"
    assert make.main(["strip", str(old), str(to)]) == 0
    new = old.parent / "new" / "new.kicad_pcb"
    code = make.main(["make", str(to / "bare.kicad_pcb"), str(to / "bare.topology"),
                      "-o", str(new), *how])  # fmt: skip
    return code, new


def test_what_is_given_has_nothing_of_the_old_copper(tmp_path):
    make.main(["strip", str(drawn(tmp_path, "old", PARTS | WAYS)), str(tmp_path / "given")])
    bare = judge.read(tmp_path / "given" / "bare.kicad_pcb")
    assert {str(n[0]) for n in bare if isinstance(n, list)} == {"layers", "gr_rect", "footprint"}
    text = (tmp_path / "given" / "bare.topology").read_text()
    words = {w for w in text.split() if w.replace(".", "", 1).isdigit() and "." in w}
    assert words == {"0.2"}  # the width of the tracks
    assert "E:via:" in text


@pytest.mark.parametrize("how", [[], ["--any"]])
def test_the_copper_is_made_again_with_the_same_topology(tmp_path, how):
    old = drawn(tmp_path, "old", PARTS | WAYS)
    code, new = remade(old, *how)
    assert code == 0
    a, b = copper.load(old), copper.load(new)
    assert topology.differences(a, b)[0] == []
    assert topology.differences(b, a)[0] == []
    # Shorter, and nowhere too near.
    long = [sum(LineString(s.way).length for s in c.strands) for c in (a, b)]
    assert long[1] < long[0]
    assert b.touching == []
    for s in b.strands:
        line = LineString(s.way).buffer(s.width / 2 - 1)
        for c in (c for c in b.corners.values() if c.part and c.net != s.net):
            if s.layer in c.shapes:
                assert line.distance(c.shapes[s.layer]) > 0.1995e6, (s.net, c.name)
        for t in (t for t in b.strands if (t.layer == s.layer) and t.net != s.net):
            assert line.distance(LineString(t.way)) > 0.2995e6
    if not how:
        ends = [[(float(p[1]), float(p[2])) for p in s[1:3]] for s in judge.read(new)
                if isinstance(s, list) and str(s[0]) == "segment"]  # fmt: skip
        assert all(eighths.at_eighths(np.array(way)) for way in ends)


def test_a_strand_keeps_the_side_that_the_file_has_and_not_the_shorter_one(tmp_path):
    _, new = remade(drawn(tmp_path, "old", PARTS | WAYS))
    pad = copper.load(new).corners["R1.1"].at
    ways = {s.net: s.way for s in copper.load(new).strands if s.net in "AB"}
    # Straight from J1 to P1 would go above it.
    for net in "AB":
        over = [y for (x, y) in shapely.get_coordinates(
            shapely.segmentize(LineString(ways[net]), 1e5)) if abs(x - pad[0]) < 1e5]  # fmt: skip
        assert min(over) > pad[1], net


def test_a_strand_with_no_room_is_named_and_the_others_are_made(tmp_path, capsys):
    pins = {
        "U1": small.part("U1", 20, 10, ("1", 0, "X"), ("2", 1.7, "Y")),  # 0.7 mm between them
        "K1": small.part("K1", 20.85, 5, ("1", 0, "A")),
        "K2": small.part("K2", 20.85, 15, ("1", 0, "A")),
        "L1": small.part("L1", 5, 5, ("1", 0, "B")),
        "L2": small.part("L2", 5, 15, ("1", 0, "B")),
        "a": small.track("A", (20.85, 5), (20.85, 15)),
        "b": small.track("B", (5, 5), (5, 15)),
    }
    code, new = remade(drawn(tmp_path, "old", pins, clearance=0.3))
    assert code == 1
    said = capsys.readouterr().out
    assert "A from K1.1 to K2.1 on F.Cu" in said
    assert "too near U1.1" in said
    assert "B from" not in said
    assert "B" in {s.net for s in copper.load(new).strands}


def test_a_board_that_is_not_the_one_of_the_file_is_refused(tmp_path):
    drawn(tmp_path, "old", PARTS | WAYS)
    remade(tmp_path / "old.kicad_pcb")
    moved = PARTS | {"R1": small.part("R1", 30, 1.5, ("1", 0, "C"), ("2", 2, "D"))}
    make.main(["strip", str(drawn(tmp_path, "moved", moved)), str(tmp_path / "moved")])
    with pytest.raises(ValueError, match="not of this board"):
        make.main(
            [
                "make",
                str(tmp_path / "moved" / "bare.kicad_pcb"),
                str(tmp_path / "given" / "bare.topology"),
                "-o",
                str(tmp_path / "x"),
            ]
        )


# The pours


def poured(tmp_path: Path, *fills: list, **more: str) -> tuple[int, Path]:
    things = {
        "G1": small.part("G1", 12, 18, ("1", 0, "GND")),
        "G2": small.part("G2", 28, 18, ("1", 0, "GND")),
        "gnd": small.pour("GND", "F.Cu", *fills, joined=""),
    }
    return remade(drawn(tmp_path, "old", things | more))


def test_two_pads_in_one_piece_of_pour_are_kept_in_one(tmp_path, capsys):
    """A strand pulled taut would lie on the part between them, and part them."""
    code, new = poured(
        tmp_path, [(6, 19.5), (6, 16), (18, 14.5), (22, 14.5), (34, 16), (34, 19.5)],
        X1=small.part("X1", 20, 18.8, ("1", 0, "X")),
        J1=small.part("J1", 1.2, 18, ("1", 0, "A")),
        P1=small.part("P1", 38.8, 18, ("1", 0, "A")),
        a=small.track("A", (1.2, 18), (5, 14), (35, 14), (38.8, 18)),
    )  # fmt: skip
    assert code == 0, capsys.readouterr().out
    ways = [LineString([(float(s[1][1]), float(s[1][2])), (float(s[2][1]), float(s[2][2]))])
            for s in judge.read(new) if isinstance(s, list) and str(s[0]) == "segment"]  # fmt: skip
    # 0.2 to each side of the pour's least width, and half of the track.
    gap = shapely.union_all(ways).distance(box(19.5, 18.3, 20.5, 19.3))
    assert 0.74 < gap < 1.5


def test_two_pads_in_two_pieces_of_pour_are_kept_apart(tmp_path):
    """The new board fills through between the two walls, and the old one did not."""
    left, right = small.box(0.5, 0.5, 19, 19.5), small.box(21, 0.5, 39.5, 19.5)
    walls = {n: small.part(n, 20, y, ("1", 0, n)).replace("(size 1 1)", "(size 1 9)")
             for n, y in (("W1", 4.8), ("W2", 15.2))}  # fmt: skip
    code, new = poured(tmp_path, left, right, **walls)
    assert code == 0
    zones = [z for z in judge.read(new) if isinstance(z, list) and str(z[0]) == "zone"]
    bars = [z for z in zones if any(isinstance(k, list) and str(k[0]) == "keepout" for k in z)]
    assert len(bars) == 1


# Its parts


def test_the_shortest_path_keeps_its_side_of_things():
    free = taut.Free(box(0, 0, 10, 10).difference(box(3, 3, 7, 7)))
    over = free.tightened(np.array([(1, 5), (1, 9), (9, 9), (9, 5)], float))
    assert over.tolist() == [[1, 5], [3, 7], [7, 7], [9, 5]]
    under = free.tightened(np.array([(1, 5), (1, 1), (9, 1), (9, 5)], float))
    assert under.tolist() == [[1, 5], [3, 3], [7, 3], [9, 5]]
    round_ = free.tightened(np.array([(1, 5), (1, 9), (9, 9), (9, 1), (1, 1), (1, 4)], float))
    assert len(round_) == 6  # all the way round, and not straight there


@pytest.mark.parametrize("by", [0.3, 1.0])
def test_an_octagon_has_a_side_facing_each_way_a_track_may_go(by):
    about = given.grown(Point(0, 0), by, 2)
    for k in range(8):
        far = np.array([np.cos(k * np.pi / 4), np.sin(k * np.pi / 4)])
        assert (shapely.get_coordinates(about) @ far).max() == pytest.approx(by)
    assert given.grown(LineString([(0, 0), (4, 0)]), by, 2).bounds == pytest.approx(
        (-by, -by, 4 + by, by)
    )
