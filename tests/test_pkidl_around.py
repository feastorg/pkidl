"""Pours round some parts: ``board.pour(net, layer=, around=[parts and pins])``."""

import json
from pathlib import Path

import pytest
from shapely.geometry import LineString, Polygon, box
from shapely.ops import unary_union

from pkidl import A, Board, Edge, mm
from pkidl.around import held, outlines
from pkidl.build import BuildError
from pkidl.circuit import Circuit
from pkidl.fill import fills
from pkidl.paths import needed
from pkidl.routing import Job, Run
from pkidl.sexpr import Node, find, find_all, parse
from pkidl.units import degC

# A part with a power pad 2 mm square on net 1, and one on net 2 6 mm to the right of it.
PART = """(footprint "T:Two" (layer "F.Cu") (at 0 0)
  (property "Reference" "REF**" (at 0 0) (layer "F.SilkS"))
  (fp_rect (start -1.2 -1.2) (end 7.2 1.2) (stroke (width 0.05) (type solid)) (fill no)
    (layer "F.CrtYd"))
  (pad "1" smd rect (at 0 0) (size 2 2) (layers "F.Cu"))
  (pad "2" {kind} rect (at 6 0) (size 2 2) {drill} (layers {layers})))"""
SMD = parse(PART.format(kind="smd", drill="", layers='"F.Cu"'))
HOLED = parse(PART.format(kind="thru_hole", drill="(drill 1)", layers='"*.Cu"'))
NETS = {"Q1": ("IN", "SW"), "Q2": ("IN", "SW"), "L1": ("SW", "OUT"), "J1": ("GND", "IN")}
AT = {"Q1": (10, 10), "Q2": (10, 20), "L1": (24, 15), "J1": (2, 5)}


def _board(at=AT, nets=NETS) -> Board:
    parts = [{"ref": ref, "value": "", "footprint": "T:Holed" if ref == "J1" else "T:Two",
              "pads": dict(zip("12", two, strict=True))} for ref, two in nets.items()]  # fmt: skip
    names = sorted({net for pads in nets.values() for net in pads})
    board = Board(circuit=Circuit({"parts": parts, "nets": names}), name="t")
    board.library.update({"T:Two": SMD, "T:Holed": HOLED})
    board.outline_rounded_rect(0, 0, 40, 30, 0)
    for ref, (x, y) in at.items():
        if ref in nets:
            board.place(board[ref], at=(x * mm, y * mm), facing=Edge.TOP)
    board.rules(track=0.2 * mm, clearance=0.2 * mm, rise=20 * degC)
    return board


class Laid:
    """A router that lays nothing, says it left nothing, and keeps what it was asked."""

    def __init__(self):
        self.asked: list[Job] = []

    def route(self, job: Job, outdir: Path, name: str, stage: str = "") -> Run:
        self.asked.append(job)
        return Run((), (), 0)


def _zones(written: Path) -> list[tuple[str, int, Polygon, Node]]:
    found = []
    for zone in find_all(parse(written.read_text()), "zone"):
        pts = find(find(zone, "polygon") or [], "pts")
        rank = find(zone, "priority")
        assert pts is not None
        net = str((find(zone, "net") or [""])[-1])
        shape = Polygon([(float(p[1]), float(p[2])) for p in find_all(pts, "xy")])
        found.append((net, int(str(rank[1])) if rank else 0, shape, zone))
    return found


def test_a_pour_round_parts_is_a_statement_drawn_when_they_are_placed(tmp_path):
    board = _board()
    q1, q2, j1 = board.parts("Q1", "Q2", "J1")
    said = board.pour("IN", layer="F.Cu", around=[q2, q1, j1.pin(2)])
    assert said is not None and said in board.statements() and said.source is not None
    assert str(said) == 'pour(IN, layer="F.Cu", around=[J1.2, Q1, Q2])'
    assert json.loads(json.dumps(said.data())) == {
        "pour": "IN", "layer": "F.Cu", "around": [{"pin": ["J1", "2"]}, "Q1", "Q2"],
    }  # fmt: skip
    # The same said in another order, or twice, is the same pour; nothing is drawn yet.
    board.pour("IN", layer="F.Cu", around=[j1.pin(2), q1, q2, q1])
    assert sum(s == said for s in board.statements()) == 1
    assert find_all(["b", *board.items], "zone") == []
    built = board.build(tmp_path / "one")
    ((net, _, shape, zone),) = _zones(built.board)
    # From J1's second pad to the two transistors' first, 0.2 mm clear of each, and
    # joined to them with no relief.
    assert net == "IN" and shape.bounds == pytest.approx((6.8, 3.8, 11.2, 21.2), abs=0.011)
    assert str((find(zone, "connect_pads") or [])[1]) == "yes"
    # It is where they are: moved, it moves, and built again it is the same.
    moved = _board({**AT, "Q2": (12, 24)})
    moved.pour("IN", layer="F.Cu", around=[*moved.parts("Q1", "Q2"), moved["J1"].pin(2)])
    ((_, _, other, _),) = _zones(moved.build(tmp_path / "two").board)
    assert other.bounds == pytest.approx((6.8, 3.8, 13.2, 25.2), abs=0.011)
    assert board.build(tmp_path / "again").board.read_text() == built.board.read_text()


def test_what_a_pour_is_said_round_has_a_pad_of_its_net_on_its_layer(tmp_path):
    board = _board()
    q1, l1 = board.parts("Q1", "L1")
    with pytest.raises(LookupError, match="L1 has no pad on IN"):
        board.pour("IN", layer="F.Cu", around=[q1, l1])
    with pytest.raises(LookupError, match=r"Q1\.2 is not on IN"):
        board.pour("IN", layer="F.Cu", around=[q1.pin(2)])
    with pytest.raises(TypeError, match="not both"):
        board.pour("IN", layer="F.Cu", around=[q1, SMD])  # type: ignore[list-item]
    with pytest.raises(ValueError, match="whole= keeps a layer"):
        board.pour("IN", layer="F.Cu", around=[q1], whole=True)
    # On the back Q1 has no copper; J1's pin goes through.
    board.pour("IN", layer="B.Cu", around=[q1, board["J1"]])
    with pytest.raises(BuildError) as failed:
        board.build(tmp_path)
    assert "Q1 has no pad of IN on B.Cu" in failed.value.problems[0]


def test_it_fills_where_a_pour_over_the_whole_layer_would(tmp_path):
    board = _board()
    board.pour("GND", layer="F.Cu", priority=3)
    board.pour("SW", layer="F.Cu", around=board.parts("Q1", "Q2", "L1"))
    built = board.build(tmp_path)
    assert [(net, rank) for net, rank, *_ in _zones(built.board)] == [("GND", 3), ("SW", 4)]
    items = [i for i in parse(built.board.read_text())[1:] if isinstance(i, list)]
    (switch,) = [p for net, _, p in fills(items, box(0, 0, 40, 30), 0.5) if net == "SW"]
    assert switch.covers(box(16, 13, 20, 17))


def test_two_that_overlap_share_the_room_by_whose_pads_are_nearer(tmp_path):
    """IN's is a band down the first pads, and SW's one from Q1's second pad to L1's first
    and Q3's, which crosses it."""
    nets = {**NETS, "Q3": ("SW", "OUT")}
    board = _board({**AT, "Q3": (4, 15)}, nets)
    q1, q2, l1, q3 = board.parts("Q1", "Q2", "L1", "Q3")
    into = board.pour("IN", layer="F.Cu", around=[q1, q2])
    switch = board.pour("SW", layer="F.Cu", around=[q1, l1, q3])
    built = board.build(tmp_path / "a")
    shapes: dict[str, list[Polygon]] = {}
    for net, _, shape, _ in _zones(built.board):
        shapes.setdefault(net, []).append(shape)
    # What was IN's between its own pads is IN's to where SW's pads are as near.
    assert min(a.distance(b) for a in shapes["IN"] for b in shapes["SW"]) >= 0.2 - 1e-6
    pads = {"IN": [(10, 10), (10, 20)], "SW": [(16, 10), (24, 15), (4, 15)]}
    for net, at in pads.items():
        for x, y in at:
            assert any(s.covers(box(x - 1, y - 1, x + 1, y + 1)) for s in shapes[net]), (net, x, y)
    # What each gave up is said, with its line, and that one is in pieces for it.
    assert into is not None and switch is not None
    assert any(line.startswith(f"{into} ({into.source}) gives up ") and " to that of SW" in line
               for line in built.shared)  # fmt: skip
    # In the other order it is the same.
    again = _board({**AT, "Q3": (4, 15)}, nets)
    q1, q2, l1, q3 = again.parts("Q1", "Q2", "L1", "Q3")
    again.pour("SW", layer="F.Cu", around=[q3, l1, q1])
    again.pour("IN", layer="F.Cu", around=[q2, q1])
    other = {net: s for net, _, s, _ in _zones(again.build(tmp_path / "b").board)}
    for net, shape in other.items():
        assert any(shape.symmetric_difference(s).area < 0.5 for s in shapes[net])


def test_a_pour_that_other_nets_pads_part_is_said_to_be_in_pieces():
    # GND's pads in a wall between the two of IN: what fills is on each side of it.
    pad = ('(footprint "t" (at {x} {y}) (property "Reference" "{ref}") '
           '(pad "1" smd rect (at 0 0) (size {w} {h}) (layers "F.Cu") (net "{net}")))')  # fmt: skip
    wall = [parse(pad.format(x=x, y=5, ref=ref, w=w, h=2, net=net))
            for x, ref, w, net in ((0, "R1", 1, "IN"), (10, "R2", 1, "IN"))]  # fmt: skip
    wall.append(parse(pad.format(x=5, y=5, ref="W1", w=1, h=8, net="GND")))
    parts = [{"ref": r, "value": "", "footprint": "t", "pads": {"1": n}}
             for r, n in (("R1", "IN"), ("R2", "IN"), ("W1", "GND"))]  # fmt: skip
    board = Board(circuit=Circuit({"parts": parts, "nets": ["GND", "IN"]}))
    pour = board.pour("IN", layer="F.Cu", around=board.parts("R1", "R2"))
    assert pour is not None
    ((drawn,), problems) = outlines([pour], wall, 0.2)
    assert problems == [] and drawn.pads == (frozenset({"R1.1"}), frozenset({"R2.1"}))
    assert drawn.said == (f"{pour} ({pour.source}) is in 2 pieces, with other nets' pads and "
                          "pours between: R1.1 apart from R2.1",)  # fmt: skip
    ((drawn,), _) = outlines([pour], wall[:2], 0.2)
    assert drawn.pads == (frozenset({"R1.1", "R2.1"}),) and drawn.said == ()


def test_a_path_a_pour_carries_asks_no_wide_track_and_its_neck_is_held_to_the_current(tmp_path):
    def built(poured: bool, amps: float, at: str):
        board = _board()
        q1, q2, l1 = board.parts("Q1", "Q2", "L1")
        board.path([q1, q2], l1, current=amps * A)
        if poured:
            board.pour("SW", layer="F.Cu", around=[q1, q2, l1])
        board.route()
        router = Laid()
        return board.build(tmp_path / at, router=router), router

    # With no pour the net is laid as wide as 8 A needs.
    needs = needed(8 * A, 20 * degC, 0.035 * mm)
    plain, router = built(False, 8, "plain")
    assert [c.track_width for c in router.asked[0].netclasses] == [0.2, needs.mm]
    # Carried by the pour it is in the class of any track, and the router is told of the
    # pour as of a plane.
    carried, router = built(True, 8, "poured")
    assert [c.track_width for c in router.asked[0].netclasses] == [0.2]
    assert [(net, layer) for net, layer, _ in router.asked[0].planes] == [("SW", "F.Cu")]
    assert carried.routed is not None and carried.routed.cut == ()
    # L1's pad is 2 mm across, which is less than 8 A needs: both figures are said.
    ((reading,),) = (m.stretches for m in carried.routed.paths)
    assert reading.carried and reading.neck is not None and reading.neck < needs
    assert f"a neck of {reading.neck} where 8 A needs {needs}" in str(reading)
    # At a current its neck is enough for, nothing is said of it.
    enough, _ = built(True, 2, "enough")
    assert enough.routed is not None
    ((reading,),) = (m.stretches for m in enough.routed.paths)
    assert reading.neck is not None and reading.neck > needed(2 * A, 20 * degC, 0.035 * mm)
    assert " needs " not in str(reading)


def test_a_net_with_a_stretch_its_pour_does_not_reach_is_laid_as_wide_as_before(tmp_path):
    board = _board()
    q1, q2, l1 = board.parts("Q1", "Q2", "L1")
    board.path([q1, q2], l1, current=8 * A)
    board.pour("SW", layer="F.Cu", around=[q1, l1])  # and not Q2, which is beside it
    board.route()
    router = Laid()
    built = board.build(tmp_path, router=router)
    assert len(router.asked[0].netclasses) == 2
    assert built.routed is not None and not built.routed.paths[0].stretches[0].carried


def test_a_net_with_a_layer_kept_whole_for_its_pour_is_carried_by_it(tmp_path):
    for whole in (False, True):
        board = _board({**AT, "J2": (30, 25)}, {**NETS, "J2": ("OUT", "GND")})
        board.path(board["J1"], "GND", board["J2"], current=8 * A)
        board.pour("GND", layer="B.Cu", whole=whole)
        board.route()
        router = Laid()
        built = board.build(tmp_path / str(whole), router=router)
        assert len(router.asked[0].netclasses) == (1 if whole else 2)
        assert built.routed is not None and built.routed.paths[0].stretches[0].carried is whole


def test_strokes_hold_a_pour_against_other_nets_and_leave_room_for_a_via_by_their_pads():
    square = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]
    pad = parse('(footprint "t" (at 5 5) (property "Reference" "C1") '
                '(pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") (net "GND")))')  # fmt: skip
    planes = [("IN", "F.Cu", square), ("GND", "B.Cu", square)]
    strokes = held(planes, {"IN"}, [pad], 0.2, 0.2, 0.8)
    assert {(w.net, w.layer, w.width) for w in strokes} == {("IN", "F.Cu", 0.2)}
    drawn = unary_union([LineString(w.points).buffer(0.1) for w in strokes])
    assert Polygon(square).covers(drawn)
    # No track fits between two of them with its clearance.
    levels = sorted({w.points[0][1] for w in strokes})
    assert max(b - a for a, b in zip(levels, levels[1:], strict=False)) - 0.2 < 0.2 + 2 * 0.2
    # A via 0.8 mm across fits against the pad, 0.2 mm clear.
    assert drawn.distance(box(4.5, 4.5, 5.5, 5.5)) > 0.8 + 0.2


def test_a_pour_is_held_until_a_connection_is_left_and_the_strokes_are_no_copper(tmp_path):
    class Pushed(Laid):
        """Leaves one connection unmade where a pour is held."""

        def route(self, job: Job, outdir: Path, name: str, stage: str = "") -> Run:
            self.asked.append(job)
            return Run(tuple(job.wires), (), 1 if job.wires else 0)

    for router, runs in ((Laid(), 1), (Pushed(), 2)):
        board = _board()
        board.pour("SW", layer="F.Cu", around=board.parts("Q1", "Q2", "L1"))
        board.route()
        built = board.build(tmp_path / str(runs), router=router)
        assert len(router.asked) == runs
        first = router.asked[0]
        assert first.wires and {w.net for w in first.wires} == {"SW"} and first.wired == {"SW"}
        if runs == 2:  # asked for again with the pour open to every track
            assert list(router.asked[1].wires) == [] and router.asked[1].loose == ([], [])
        assert built.routed is not None and built.routed.unmade == 0
        assert built.routed.wires == ()
