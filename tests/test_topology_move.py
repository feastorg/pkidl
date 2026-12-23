"""Part B of the topology experiment, on small boards written here: it needs no KiCad."""

import importlib
import json
import sys
from collections import Counter
from dataclasses import replace
from pathlib import Path

import pytest
from shapely.geometry import Point

sys.path.insert(0, str(Path(__file__).parents[1] / "experiments" / "topology"))
sys.path.insert(0, str(Path(__file__).parent))
check, compact, copper, lay, move, paper, room, topology = (
    importlib.import_module(n)
    for n in ("check", "compact", "copper", "lay", "move", "paper", "room", "topology")
)
made = importlib.import_module("test_topology_read")

BOTH = (
    '(property "Reference" "{ref}") '
    "(fp_rect (start -0.8 -1.8) (end 0.8 1.8) (stroke (width 0.05) (type solid)) "
    '(fill none) (layer "F.CrtYd")) '
)
SOURCE = """
from pkidl import Board, Edge, mm
board = Board.from_inputs(__file__, layout="layout.json")
j, r, p = board.parts("J1", "R1", "P1")
board.place(j, against=Edge.LEFT, inset=2 * mm, along=0.5, facing=Edge.TOP)
board.place(r, near=j.pin(1), within=9 * mm, facing=Edge.TOP)
board.place(p, against=Edge.RIGHT, inset=2 * mm, along=0.5, facing=Edge.TOP)
board.rules(track=0.2 * mm, clearance=0.2 * mm, pads_apart=0.5 * mm, bodies_apart=0.2 * mm)
"""
PARTS = {"J1": (2, 6, "A", "B"), "R1": (6, 6, "A", "C"), "P1": (28, 6, "C", "B")}
WAYS = [("A", (2, 5), (6, 5)), ("C", (6, 7), (8, 5), (28, 5)),
        ("B", (2, 7), (4, 9), (26, 9), (28, 7))]  # fmt: skip


def pads(a: str, b: str) -> str:
    return " ".join(
        f'(pad "{n}" smd rect (at 0 {y}) (size 1 1) (layers "F.Cu") (net "{net}"))'
        for n, y, net in (("1", -1, a), ("2", 1, b))
    )


@pytest.fixture
def small(tmp_path, monkeypatch):
    """A connector at each end and a part between, with the board that they are laid out on. The
    move is of J1 and the left edge, to the right."""
    inputs = tmp_path / "start" / "inputs"
    (inputs / "footprints" / "T.pretty").mkdir(parents=True)
    (inputs / "footprints" / "T.pretty" / "TWO.kicad_mod").write_text(
        f'(footprint "TWO" (layer "F.Cu") {BOTH.format(ref="REF")} {pads("", "")})')  # fmt: skip
    (inputs / "board.py").write_text(SOURCE)
    parts = [{"ref": r, "footprint": "T:TWO", "value": "", "pads": {"1": a, "2": b}}
             for r, (_, _, a, b) in PARTS.items()]  # fmt: skip
    (inputs / "circuit.json").write_text(json.dumps({"nets": ["A", "B", "C"], "parts": parts}))
    ring = [(0, 0), (30, 0), (30, 12), (0, 12), (0, 0)]
    lines = [{"type": "gr_line", "start": a, "end": b}
             for a, b in zip(ring, ring[1:], strict=False)]  # fmt: skip
    (inputs / "mechanical.json").write_text(
        json.dumps({"fixed": {}, "holes": [], "outline": lines}))  # fmt: skip
    seats = {r: {"at": [x * 10**6, y * 10**6], "back": False, "footprint": "T:TWO", "rot": 0}
             for r, (x, y, *_) in PARTS.items()}  # fmt: skip
    (inputs / "layout.json").write_text(
        json.dumps({"parts": seats, "tracks": [], "vias": [], "version": 2, "whole": []})
    )
    drawn = [f'(footprint "T:TWO" (layer "F.Cu") (at {x} {y}) {BOTH.format(ref=r)} {pads(a, b)})'
             for r, (x, y, a, b) in PARTS.items()]  # fmt: skip
    edge = [
        f"(gr_line (start {a[0]} {a[1]}) (end {b[0]} {b[1]}) (stroke (width 0.05) "
        f'(type solid)) (layer "Edge.Cuts"))'
        for a, b in zip(ring, ring[1:], strict=False)
    ]
    (tmp_path / "start" / "before.kicad_pcb").write_text(
        '(kicad_pcb (layers (0 "F.Cu" signal) (2 "B.Cu" signal))'
        + "\n".join([*edge, *drawn, *(made.track(*w) for w in WAYS)]) + ")")  # fmt: skip
    (tmp_path / "start" / "before.kicad_pro").write_text("{}")
    monkeypatch.setitem(paper.MOVES, "small", {
        "start": str(tmp_path / "start"), "about": ["J1"], "toward": [1, 0], "by": 3.0,
        "edge": [0, 0, 1, 100]})  # fmt: skip
    monkeypatch.setattr(importlib.import_module("plan"), "OUT", tmp_path / "out")
    return tmp_path


# The least distances


def test_what_can_stay_stays_and_the_rest_goes_no_further_than_it_has_to():
    D = compact.Demand
    far = compact.least([D("", "J", 3), D("J", "R", 2), D("R", "C", -4), D("C", "", -9),
                         D("", "X", -2)])  # fmt: skip
    assert far == {"": 0, "J": 3, "R": 5, "C": 1, "X": 0}


def test_demands_that_cannot_all_hold_are_named_as_the_loop_they_make():
    D = compact.Demand
    some = [
        D("", "J", 3_000_000, "the edge"),
        D("J", "R", 0, "J beside R"),
        D("R", "", -2_000_000, "R at the far edge"),
        D("", "X", 1, "nothing to do with it"),
    ]
    with pytest.raises(compact.Loop) as stuck:
        compact.least(some)
    assert {d.why for d in stuck.value.demands} == {"the edge", "J beside R", "R at the far edge"}


# The room, from the topology alone


def alike(path: Path, monkeypatch) -> list:
    """Each cut's need as ``room.py`` has it from the tracks, which has to be what ``check.py``
    has from the topology. What the second finds too full."""
    drawn: Counter = Counter()
    needs = room._needs

    def heard(c, a, b, strands):
        out = needs(c, a, b, strands)
        names = [t.name.split(" of ")[0].replace("via ", "") for t in (a, b)]
        drawn[*names, round(out), tuple(s.net for s in strands)] += 1
        return out

    monkeypatch.setattr(room, "_needs", heard)
    room.full(topology.load(path))
    told = check.room(path)
    assert Counter((c.a.split(":via:")[-1], c.b.split(":via:")[-1], round(c.needs), c.nets)
                   for c in told) == drawn  # fmt: skip
    return [c for c in told if c.has + 1000 < c.needs]


def test_the_room_by_the_topology_is_the_room_by_the_tracks(tmp_path, monkeypatch):
    assert alike(made.board(tmp_path), monkeypatch) == []
    ways = {"e": made.track("E", (28.8, 1.5), (28.8, 11)), "a": "", "b": "",
            "f": made.track("F", (29.5, 1.5), (29.1, 4), (29.1, 9), (29.5, 11)),
            "x": made.part("X1", 28, 6.5, ("1", 0, "G"), ("2", 1.9, "H")),
            "top": made.part("T1", 28, 1.5, ("1", 0.3, "E"), ("2", 1.9, "F")),
            "low": made.part("L1", 28, 11, ("1", 0.3, "E"), ("2", 1.9, "F"))}  # fmt: skip
    full = alike(made.board(tmp_path, **ways), monkeypatch)
    assert [({c.a, c.b}, {*c.nets}) for c in full] == [({"X1.1", "X1.2"}, {"E", "F"})]


def test_a_strand_that_winds_back_over_a_cut_is_counted_as_often(tmp_path, monkeypatch):
    # B goes round C's via, and back out over the same cuts.
    alike(made.board(
        tmp_path, a="", b=made.track("B", (5, 8), (15, 8), (15, 10), (26, 10), (26, 6.5), (24, 6.5),
                               (24, 9), (18, 9), (18, 3), (33, 3), (33, 8), (35, 8)),
        extra=made.via("C", 25, 8)), monkeypatch)  # fmt: skip


# The strands


def moved(at: Path, by: tuple[float, float], ref: str = "R1", things: dict | None = None):
    """The strands of the small board of the reader's tests with one part moved."""
    c = topology.load(made.board(at, vin="", gnd="", v1="", v2="", g1="", g2="", **(things or {})))
    was = paper.Paper.of(c)
    poses = {r: paper.Pose(paper.Length(x), paper.Length(y), int(a), False)
             for r, (x, y, a, _) in c.poses.items()}  # fmt: skip
    p = poses[ref]
    poses[ref] = replace(p, x=paper.Length(p.x.nm + round(by[0] * 1e6)),
                         y=paper.Length(p.y.nm + round(by[1] * 1e6)))  # fmt: skip
    still = paper.Move("none", at, (0, 0), (), (0, 0, 0, 0), None)
    return lay.lay(was, still, poses)


def sides(laid, net: str, *names: str) -> list[str]:
    """The hand on which *net*'s strand, set out from the left, passes each of *names*."""
    sheet = laid.paper.sheets["F.Cu"]
    (x,) = [x for x in sheet.lines if x.net == net]
    way = x.way if x.way[0][0] < x.way[-1][0] else x.way[::-1]
    out = []
    for n in names:
        px, py = sheet.spots[n].at
        k = next(k for k in range(len(way) - 1) if way[k][0] <= px <= way[k + 1][0])
        (ax, ay), (bx, by) = way[k : k + 2]
        out.append("left" if py < ay + (by - ay) * (px - ax) / (bx - ax) else "right")
    return out


def test_a_part_that_is_shifted_takes_the_strands_beside_it_along(tmp_path):
    before = moved(tmp_path, (0, 0))
    assert sides(before, "A", "R1.1") == ["right"]
    laid = moved(tmp_path, (0.3, -0.9))
    assert laid.ok and not laid.hops and not laid.sent
    assert sides(laid, "A", "R1.1", "R1.2") == ["right", "right"]
    # Gone past where the strand was drawn, it has the strand before it yet.
    sheet = before.paper.sheets["F.Cu"]
    to = {n: replace(sheet.spots[n], at=(x, y - 4_000_000))
          for n in ("R1.1", "R1.2") for x, y in [sheet.spots[n].at]}  # fmt: skip
    laid.paper.sheets["F.Cu"] = sheet.carried(to, sheet.inside)
    assert sides(laid, "A", "R1.1", "R1.2") == ["right", "right"]
    assert sides(laid, "B", "R1.1", "R1.2") == ["left", "left"]


def test_strands_that_are_pushed_together_keep_their_order(tmp_path):
    laid = moved(
        tmp_path, (0, 0), things={"b": made.track("B", (5, 8), (12, 5.6), (28, 5.6), (35, 8))}
    )
    sheet = laid.paper.sheets["F.Cu"]
    to = {n: replace(sheet.spots[n], at=(x, y - 4_000_000))
          for n in ("R1.1", "R1.2") for x, y in [sheet.spots[n].at]}  # fmt: skip
    now = sheet.carried(to, sheet.inside)
    both = {c: some for c, some in now.sides.items() if len(some) == 2}
    assert both
    for c, some in both.items():
        high = sorted(some, key=lambda m: now.point(c, now.along[m])[1])
        assert [now.lines[n].net for n, _ in high] == ["A", "B"]


def test_a_part_that_is_put_back_elsewhere_leaves_the_strands_where_they_are(tmp_path):
    laid = moved(tmp_path, (0, 6))
    assert laid.ok and "R1" in laid.hops
    assert sides(laid, "A", "R1.1") == ["right"]
    assert sides(laid, "B", "R1.1") == ["right"]


def rows(below: int) -> dict[str, str]:
    """Two lines of pads from the upper edge, with one slit that A goes through, and *below* so
    many pads in the lower: 11 reach the other edge."""
    some = [
        made.part(ref, 20, y, *((str(n), 1.35 * n, f"{ref}{n}") for n in range(many)), turn=turn)
        for ref, y, many, turn in (("U", 4, 3, 90), ("L", 6, below, 270))
    ]
    return {"R1": "", "b": "", "rows": "".join(some)}


FULL = "F.Cu: U.0 to L.0 has 0.50 mm and needs 0.60, for A"


def test_a_strand_with_no_room_goes_round_another_way_and_says_why(tmp_path):
    laid = moved(tmp_path, (0, -0.5), ref="L", things=rows(6))
    assert laid.ok
    assert laid.sent == {("A", "F.Cu"): FULL}
    assert sides(laid, "A", "L.0", "L.5") == ["left", "left"]


def test_a_gap_that_nothing_mends_is_named(tmp_path):
    assert moved(tmp_path, (0, 0), ref="L", things=rows(11)).ok
    laid = moved(tmp_path, (0, -0.5), ref="L", things=rows(11))
    assert not laid.ok
    assert [str(g) for g in laid.gaps] == [FULL]


# The whole


def test_a_move_is_solved_and_its_plan_holds_and_is_the_same_again(small, capsys):
    assert move.main(["small"]) == 0
    where = small / "out" / "plans" / "small"
    said = json.loads((where / "plan.json").read_text())
    assert [*said["parts"]] == ["R1"] and said["least"] == ["R1"]
    assert said["given_up"] == [] and said["parts"]["R1"]["why"] == "it is not clear of J1"
    assert check.main([str(where)]) == 0
    files = [(where / f).read_text() for f in ("plan.json", "plan.topology", "paper.kicad_pcb")]
    assert move.main(["small"]) == 0
    assert files == [
        (where / f).read_text() for f in ("plan.json", "plan.topology", "paper.kicad_pcb")
    ]
    capsys.readouterr()


@pytest.mark.parametrize(
    ("was", "now", "says"),
    [
        ('"limit": 2', '"limit": 0', "1 parts move, and 0 may"),
        ('"rot": 0', '"rot": 90', "R1 is not where the plan has it"),
    ],
)
def test_a_plan_that_does_not_agree_with_its_board_is_refused(small, capsys, was, now, says):
    assert move.main(["small"]) == 0
    where = small / "out" / "plans" / "small"
    text = (where / "plan.json").read_text()
    assert was in text
    (where / "plan.json").write_text(text.replace(was, now, 1))
    capsys.readouterr()
    assert check.main([str(where)]) == 1
    assert says in capsys.readouterr().out


def test_parts_of_a_plan_that_are_too_near_are_named(small, capsys):
    assert move.main(["small"]) == 0
    where = small / "out" / "plans" / "small"
    said, new = check.planned(where)
    old = topology.load(small / "start" / "before.kicad_pcb")
    assert check.apart(said, small / "start", old, new) == []
    x, y, *rest = new.poses["J1"]
    new.poses["R1"] = (x + 1_700_000, y, *rest)
    assert any("between their bodies" in s for s in check.apart(said, small / "start", old, new))
    pad = new.corners["R1.1"]
    new.corners["R1.1"] = replace(pad, shapes={"F.Cu": Point(x, y - 1_000_000).buffer(400_000)})
    assert any("R1.1" in s and "need" in s
               for s in check.apart(said, small / "start", old, new))  # fmt: skip
    capsys.readouterr()


def test_a_move_that_cannot_be_made_is_refused_in_words(small, capsys):
    assert move.main(["small", "--by", "23"]) == 1
    said = capsys.readouterr().out
    assert "NO ANSWER" in said and "there is no room left on the board for" in said
    assert move.main(["small", "--parts", "0"]) == 1
    assert "needs 1 other parts to move, and 0 may" in capsys.readouterr().out
