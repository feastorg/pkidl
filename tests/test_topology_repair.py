"""Part D of the topology experiment, on small boards written here: it needs no KiCad."""

import importlib
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from shapely.geometry import LineString, Point, Polygon, box

from pkidl.placement import Pose
from pkidl.units import Length

sys.path.insert(0, str(Path(__file__).parents[1] / "experiments" / "topology"))
sys.path.insert(0, str(Path(__file__).parent))
copper, eighths, judge, lay, paper, plan, redraw, repair, topology = (
    importlib.import_module(n)
    for n in ("copper", "eighths", "judge", "lay", "paper", "plan", "redraw", "repair", "topology")
)
small = importlib.import_module("test_topology_read")
maker = importlib.import_module("test_topology_make")

# A goes under X1 and over B, which goes over X2. Both have room, and B more than A.
THINGS = {
    "K1": small.part("K1", 5, 10.5, ("1", 0, "A")),
    "K2": small.part("K2", 35, 10.5, ("1", 0, "A")),
    "L1": small.part("L1", 8, 15, ("1", 0, "B")),
    "L2": small.part("L2", 32, 15, ("1", 0, "B")),
    "X1": small.part("X1", 20, 8, ("1", 0, "X")),
    "X2": small.part("X2", 20, 12.5, ("1", 0, "Y")),
    "M1": small.part("M1", 5, 3, ("1", 0, "C")),
    "M2": small.part("M2", 35, 3, ("1", 0, "C")),
    "a": small.track("A", (5, 10.5), (35, 10.5)),
    "b": small.track("B", (8, 15), (8, 14), (11, 11), (29, 11), (32, 14), (32, 15)),
    "c": small.track("C", (5, 3), (35, 3)),
}


@pytest.fixture
def repaired(tmp_path, monkeypatch):
    """Repair a board of some things after a part has gone so far, in millimetres."""
    monkeypatch.setattr(plan, "OUT", tmp_path)

    def run(things: dict[str, str], ref: str = "X1", by: tuple[float, float] = (0, 0)
            ) -> tuple[int, Path, Path]:  # fmt: skip
        old = maker.drawn(tmp_path, "before", things)
        dx, dy = (round(v * copper.NM) for v in by)
        move = paper.Move("small", tmp_path, (dx, dy), (ref,), (-1, -1, -1, -1), None)
        was = copper.load(old)
        poses = {r: Pose(Length(x + dx * (r == ref)), Length(y + dy * (r == ref)), int(turn), False)
                 for r, (x, y, turn, _) in was.poses.items()}  # fmt: skip
        laid = lay.lay(paper.Paper.of(was), move, poses)
        said = {"move": {"name": "small", "by_mm": [*by], "about": [ref], "edge": [-1, -1, -1, -1]},
                "parts": {ref: {"at_nm": [poses[ref].x.nm, poses[ref].y.nm], "rot": poses[ref].rot}}
                }  # fmt: skip
        folder = plan.write("small", said, laid, poses, move)
        new = tmp_path / "new" / "new.kicad_pcb"
        return repair.main([str(old), str(folder), "-o", str(new)]), old, new

    return run


def tracks(path: Path) -> dict[str, list[LineString]]:
    out: dict[str, list[LineString]] = {}
    for s in judge.find_all(judge.read(path), "segment"):
        out.setdefault(str(judge.find(s, "net")[1]), []).append(judge.bench._line(s))
    return out


def test_a_move_of_nothing_gives_the_old_board_back(repaired):
    code, old, new = repaired(THINGS)
    assert code == 0
    assert new.read_bytes() == old.read_bytes()


def test_only_the_end_of_a_track_is_drawn_again(repaired, capsys):
    code, old, new = repaired(THINGS, "K2", (0, -2))
    assert code == 0
    was, now = tracks(old), tracks(new)
    assert now["B"] == was["B"] and now["C"] == was["C"]
    a = max(now["A"], key=lambda line: line.length)
    assert a.length > 25 and was["A"][0].buffer(1e-6).covers(a)
    assert all(eighths.at_eighths(np.array(line.coords)) for line in now["A"])
    assert max(p[0] for line in now["A"] for p in line.coords) == 35
    assert "K2.1 moved" in capsys.readouterr().out
    assert topology.differences(copper.load(old), copper.load(new))[0] == []


def test_the_same_twice(repaired, tmp_path):
    """In processes of their own, whose sets are in other orders."""
    _, old, _ = repaired(THINGS, "X1", (0, 1.9))
    made = []
    for seed in "12":
        new = tmp_path / seed / "new.kicad_pcb"
        plan_ = tmp_path / "plans" / "small"
        subprocess.run([sys.executable, str(repair.__file__), old, plan_, "-o", new],
                       env={**os.environ, "PYTHONHASHSEED": seed}, check=True)  # fmt: skip
        made.append(new.read_bytes())
    assert made[0] == made[1]


def test_what_stands_in_the_way_is_let_go_and_nothing_else(repaired, capsys):
    code, old, new = repaired(THINGS, "X1", (0, 1.9))
    said = capsys.readouterr().out
    assert code == 0, said
    assert "Let go:\n  B, L1.1 to L2.1 on F.Cu: A, K1.1 to K2.1 on F.Cu needs 0.40 mm" in said
    was, now = tracks(old), tracks(new)
    assert now["C"] == was["C"]
    assert topology.differences(copper.load(old), copper.load(new))[0] == []
    x1, x2 = box(19.5, 9.4, 20.5, 10.4), box(19.5, 12, 20.5, 13)
    for a in now["A"]:
        assert a.distance(x1) > 0.2999
        assert all(a.distance(b) > 0.3999 for b in now["B"])
    assert all(b.distance(x2) > 0.2999 for b in now["B"])
    # B is still where it was at both its ends.
    old_b = [line for line in was["B"] if line in now["B"]]
    assert any(line.distance(Point(8, 15)) == 0 for line in old_b)


def test_a_gap_that_is_too_full_is_named_when_all_is_let_go(repaired, capsys, monkeypatch):
    # The planner would send a strand another way.
    monkeypatch.setattr(lay.Layer, "_room", lambda self: None)
    code, _, new = repaired(THINGS, "X1", (0, 2.6))  # 0.9 mm from X2, and 1.0 is needed
    said = capsys.readouterr().out
    assert code == 1

    assert "WRONG" in said and ("X1.1" in said or "X2.1" in said)
    assert tracks(new)["C"]


def test_a_way_has_the_side_that_the_topology_has_and_not_the_shorter(tmp_path):
    ways_ = importlib.import_module("ways")
    t = topology.topology(copper.load(maker.drawn(tmp_path, "old", THINGS)))
    corners = copper.load(tmp_path / "old.kicad_pcb").corners
    at = {n: np.array(c.at) / copper.NM for n, c in corners.items()}
    at |= {n: np.array(p) / copper.NM for n, p in copper.frame([c.at for c in corners.values()]
                                                              ).items()}  # fmt: skip
    layer = t.layers[0]
    ways, ends = ways_.Ways(layer, at), ("K1.1", "K2.1")
    free = box(0, 0, 40, 20).difference(box(19.5, 7.5, 20.5, 11))
    a, b = np.array((5, 10.5)), np.array((35, 10.5))
    below = ways.of(np.array([a, (20, 11.2), b]), ends)
    above = ways.of(np.array([a, (20, 7), b]), ends)
    assert below != above
    for word, y in ((below, 11), (above, 7.5)):
        way = ways.find(free, a, b, ends, word)
        assert way is not None and np.allclose(way[1:-1, 1], y)
    assert ways.find(free.intersection(box(0, 0, 40, 11)), a, b, ends, below) is None


def test_what_a_line_adds_to_what_is_there():
    a, b = np.array((0.0, 0.0)), np.array((10.0, 0.0))
    some = [
        LineString([(2, 0), (4, 0)]),
        LineString([(3, -1), (3, 1)]),
        LineString([(8, 0), (12, 0)]),
    ]
    left = [(p.tolist(), q.tolist()) for p, q in repair._less(a, b, some)]
    assert left == [([0, 0], [2, 0]), ([4, 0], [8, 0])]
    assert repair._less(a, b, [LineString([(10, 0), (0, 0)])]) == []


def test_a_pour_is_drawn_again_only_if_a_pad_of_it_moved(tmp_path):
    def zone(net: str, ring: list) -> str:
        pts = " ".join(f"(xy {x} {y})" for x, y in ring)
        return (f'(zone (net "{net}") (layer "F.Cu") (connect_pads yes (clearance 0.2)) '
                f"(fill yes) (polygon (pts {pts})))")  # fmt: skip

    mine = [(4, 4), (13, 4), (13, 7), (9, 8), (4, 6)]
    pins = {
        "G1": small.part("G1", 5, 5, ("1", 0, "GND")),
        "G2": small.part("G2", 12, 5, ("1", 0, "GND")),
        "V1": small.part("V1", 25, 5, ("1", 0, "VIN")),
        "V2": small.part("V2", 32, 5, ("1", 0, "VIN")),
        "g": zone("GND", mine), "v": zone("VIN", [(24, 4), (33, 4), (33, 6), (24, 6)]),
    }  # fmt: skip
    old = judge.read(maker.drawn(tmp_path, "old", pins))
    new = judge.read(maker.drawn(tmp_path, "new", pins | {
        "V2": small.part("V2", 32, 8, ("1", 0, "VIN"))}))  # fmt: skip
    scene = SimpleNamespace(topology=SimpleNamespace(rest={}), inside=box(0, 0, 40, 20),
                            clearance=lambda _: 0.2)  # fmt: skip
    move = paper.Move("small", tmp_path, (0, 0), (), (-1, -1, -1, -1), None)
    zones, said = redraw.poured(old, new, scene, move)
    assert said == ["VIN on F.Cu"]
    (_, ground), (_, supply) = zones
    assert ground.equals(Polygon(mine))  # whoever drew it
    assert supply.covers(box(24.5, 4.5, 25.5, 5.5)) and supply.covers(box(31.5, 7.5, 32.5, 8.5))
