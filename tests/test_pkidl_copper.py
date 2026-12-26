"""pkidl.copper: a board that is built from the layout of its last build keeps its copper.

The board is 30 mm square with its corner at (100, 50), and has test points 1 mm square.
The router is one that joins what is apart by straight tracks, and keeps what it was asked.
"""

import json
import runpy
import shutil
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from shapely.geometry import LineString
from test_pkidl_placement import _board
from test_pkidl_reach import Scripted
from test_pkidl_reach import _board as a_chip

from pkidl import A, Board, Edge, mm
from pkidl.build import Built
from pkidl.copper import RUNS, Few, _Around, _pads, _parted, _Spent
from pkidl.dsn import Via, Wire, via_padstack
from pkidl.fill import _ref
from pkidl.intent import Place
from pkidl.layout import Copper, Layout, read, write
from pkidl.project import NetClass
from pkidl.route import Freerouting
from pkidl.routing import Job, Run
from pkidl.sexpr import find, find_all, parse

VIA = via_padstack(0.8, 0.4)


@dataclass
class Straight:
    """Joins the groups each net's pads are in by straight tracks on the front, from the
    pad named first, but for the nets *fails* names of a job, one for each it leaves."""

    fails: Callable[[Job], Sequence[str]] = lambda job: ()
    bend: float = 0  # how far off the straight line the middle of each is, in mm
    asked: list[Job] = field(default_factory=list)

    def route(self, job: Job, outdir: Path, name: str, stage: str = "") -> Run:
        self.asked.append(job)
        wide = {net: c.track_width for c in job.netclasses for net in job.members.get(c.name, ())}
        there = job.wires  # and it takes up all it may
        new = []
        for net, groups in _parted(_pads(job.footprints), there, job.vias, job.planes).items():
            if net in self.fails(job) or (job.only is not None and net not in job.only):
                continue
            for group in groups[1:]:
                (x0, y0), (x1, y1) = (min(g, key=lambda p: p.name).at for g in (groups[0], group))
                ends = [(x0, y0), ((x0 + x1) / 2, (y0 + y1) / 2 + self.bend), (x1, y1)]
                ends = ends if self.bend else [ends[0], ends[2]]
                new.append(Wire(net, "F.Cu", wide.get(net, job.netclasses[0].track_width), ends))
        here = [w for w in there if job.only is None or w.net in job.only]
        return Run((*here, *new), tuple(job.vias), len(self.fails(job)))


def _points(tmp_path: Path, nets: dict[str, str], at: dict[str, tuple[float, float]],
            **rules: Any) -> Board:  # fmt: skip
    """Test points on those nets where they are said to be, on a board with a layout."""
    board = _board(**nets)
    for ref, (x, y) in at.items():
        board.place(board[ref], at=(x * mm, y * mm))
    board.rules(**{"track": 0.2 * mm, "clearance": 0.2 * mm, **rules})
    board.route()
    board.layout = tmp_path / "layout.json"
    return board


NETS = {"T1": "A", "T2": "A", "T3": "B", "T4": "B"}
AT = {"T1": (5, 5), "T2": (25, 5), "T3": (5, 15), "T4": (25, 15)}


def _two(tmp_path: Path, *, nets: dict[str, str] | None = None, rules: dict[str, Any] | None = None,
         **at: Any) -> Board:  # fmt: skip
    """Two nets of two points each, a track straight across the board for each."""
    return _points(tmp_path, {**NETS, **(nets or {})}, {**AT, **at}, **(rules or {}))


def _tracks(built: Built) -> list[tuple[str, tuple[float, float], tuple[float, float]]]:
    def xy(item, key):
        at = find(item, key)
        assert at is not None
        return (round(float(at[1]) - 100, 3), round(float(at[2]) - 50, 3))

    return sorted((str(find(s, "net")[-1]), xy(s, "start"), xy(s, "end"))  # type: ignore[index]
                  for s in find_all(parse(built.board.read_text()), "segment"))  # fmt: skip


def _build(board: Board, tmp_path: Path, router: Straight | None = None) -> tuple[Built, Straight]:
    router = router or Straight()
    return board.build(tmp_path / "out", "b", router=router), router


def _with(tmp_path: Path, wires: Sequence[Wire], vias: Sequence[Via] = (), **more: Any) -> None:
    """The layout there, with this copper for its own."""
    path = tmp_path / "layout.json"
    write(path, Layout(read(path).parts, Copper(tuple(wires), tuple(vias), **more)))


def _wire(net: str, *points: tuple[float, float], layer: str = "F.Cu", width: float = 0.2) -> Wire:
    return Wire(net, layer, width, [(100.0 + x, 50.0 + y) for x, y in points])


def test_with_nothing_changed_no_router_is_run_and_the_files_are_the_same_bytes(tmp_path):
    one, router = _build(_two(tmp_path), tmp_path)
    assert router.asked and one.kept is None
    board, layout = one.board.read_bytes(), (tmp_path / "layout.json").read_bytes()
    two, router = _build(_two(tmp_path), tmp_path)
    assert router.asked == []
    assert two.board.read_bytes() == board and (tmp_path / "layout.json").read_bytes() == layout
    assert two.kept is not None and two.kept.share == 1 and two.kept.again == ()
    assert str(two.kept) == "40.0 of 40.0 mm of track and 0 of 0 vias stay as they were"


def test_only_the_net_of_a_part_that_moved_is_laid_again(tmp_path):
    _build(_two(tmp_path), tmp_path)
    built, router = _build(_two(tmp_path, T4=(25, 25)), tmp_path)
    (job,) = router.asked
    assert [w.net for w in job.wires] == ["A"]
    assert _tracks(built) == [("A", (5, 5), (25, 5)), ("B", (5, 15), (25, 25))]
    assert built.kept is not None and built.kept.nets == {"A": (20, 20), "B": (0, 20)}
    assert built.kept.again == ("B: T4, which it joins, moved",)


@pytest.mark.parametrize(
    ("change", "why"),
    [
        ({"nets": {"T5": "C"}, "T5": (15, 5.5)}, "T5.1 is in its way"),
        ({"nets": {"T5": "C"}, "T5": (15, 5.79)}, "T5.1 is in its way"),
        ({"rules": {"track": 0.3 * mm}}, "its tracks are to be 0.3 mm wide"),
    ],
)
def test_a_track_something_is_too_near_now_is_laid_again_and_says_what(change, why, tmp_path):
    _build(_two(tmp_path), tmp_path)
    built, router = _build(_two(tmp_path, **change), tmp_path, Straight(bend=2))
    assert "A" not in [w.net for w in router.asked[0].wires]
    assert built.kept is not None and f"A: {why}" in built.kept.again


def test_a_track_nearer_the_edge_than_the_rules_now_say_is_laid_again(tmp_path):
    _build(_two(tmp_path), tmp_path)
    _with(tmp_path, [_wire("A", (5, 5), (5, 1), (25, 1), (25, 5)), _wire("B", (5, 15), (25, 15))])
    built, router = _build(_two(tmp_path, rules={"edge": 0.9 * mm}), tmp_path)
    assert router.asked == [] and built.kept is not None and built.kept.share == 1
    built, router = _build(_two(tmp_path, rules={"edge": 1 * mm}), tmp_path)
    assert [w.net for w in router.asked[0].wires] == ["B"]
    assert built.kept is not None
    assert built.kept.again == ("A: it is nearer the board's edge than the rules let it be",)


def test_a_track_that_is_as_far_as_the_rules_say_stays(tmp_path):
    _build(_two(tmp_path), tmp_path)
    # The point is 1 mm square and the track 0.2 mm wide: 0.2 mm apart at 0.8 from it.
    built, _ = _build(_two(tmp_path, nets={"T5": "C"}, T5=(15, 5.8)), tmp_path)
    assert built.kept is not None and built.kept.share == 1


def test_copper_that_hangs_is_dropped_back_to_where_it_joins(tmp_path):
    nets = {"T1": "A", "T2": "A", "T3": "A"}
    at: dict[str, tuple[float, float]] = {"T1": (5, 5), "T2": (25, 5), "T3": (15, 25)}
    _build(_points(tmp_path, nets, at), tmp_path)
    trunk = _wire("A", (5, 5), (25, 5))
    # A branch off the middle of the trunk, down through a via, and a stub on it.
    _with(tmp_path, [trunk, _wire("A", (15, 5), (15, 10)), _wire("A", (15, 10), (18, 10)),
                     _wire("A", (15, 10), (15, 25), layer="B.Cu")],
          [Via("A", VIA, (115.0, 60.0))])  # fmt: skip
    _, router = _build(_points(tmp_path, nets, {**at, "T3": (20, 25)}), tmp_path)
    assert list(router.asked[0].wires) == [trunk] and list(router.asked[0].vias) == []
    # And the trunk itself, where an end of it is gone, back to the branch.
    _with(tmp_path, [trunk, _wire("A", (15, 5), (15, 25))])
    path = tmp_path / "layout.json"
    was = read(path)
    write(path, Layout({**was.parts, "T3": _seat(was, 15, 25)}, was.copper))
    _, router = _build(_points(tmp_path, nets, {**at, "T2": (25, 9)}), tmp_path)
    assert list(router.asked[0].wires) == [_wire("A", (5, 5), (15, 5)),
                                           _wire("A", (15, 5), (15, 25))]  # fmt: skip


def _seat(was: Layout, x: float, y: float):
    from dataclasses import replace

    from pkidl.placement import Pose

    return replace(was.parts["T3"], pose=Pose((100 + x) * mm, (50 + y) * mm, 0, False))


def test_a_pad_that_moved_under_the_end_of_a_track_does_not_hold_it(tmp_path):
    _build(_two(tmp_path), tmp_path)
    built, router = _build(_two(tmp_path, T2=(25.3, 5)), tmp_path)
    assert [w.net for w in router.asked[0].wires] == ["B"]
    assert ("A", (5, 5), (25.3, 5)) in _tracks(built)


def test_a_net_whose_path_is_wider_keeps_none_of_its_thin_track(tmp_path):
    _build(_two(tmp_path), tmp_path)
    board = _two(tmp_path)
    board.path(board["T1"], board["T2"], current=2 * A)
    built, router = _build(board, tmp_path, Straight(bend=2))
    assert built.kept is not None and built.kept.nets == {"A": (0, 20), "B": (20, 20)}
    assert router.asked and "A: its tracks are to be " in built.kept.again[0]


def test_a_layer_that_is_to_be_whole_now_keeps_no_track(tmp_path):
    def said(whole: bool) -> Board:
        board = _two(tmp_path)
        board.outline_rounded_rect(100, 50, 130, 80, 0)
        board.pour("B", "B.Cu", whole=whole)
        return board

    _build(said(False), tmp_path)
    a = [_wire("A", (5, 5), (10, 5)), _wire("A", (10, 5), (20, 5), layer="B.Cu"),
         _wire("A", (20, 5), (25, 5)), _wire("B", (5, 15), (25, 15))]  # fmt: skip
    vias = [Via("A", VIA, (110.0, 55.0)), Via("A", VIA, (120.0, 55.0))]
    _with(tmp_path, a, vias)
    built, router = _build(said(False), tmp_path)
    assert router.asked == [] and built.kept is not None and built.kept.share == 1
    _with(tmp_path, a, vias)
    built, router = _build(said(True), tmp_path)
    assert built.kept is not None
    assert built.kept.again == ("A: B.Cu is kept whole for its pour now",)
    assert read(tmp_path / "layout.json").copper.whole == ("B.Cu",)
    # And once it is, what the router laid there all the same stays.
    _with(tmp_path, a, vias, whole=("B.Cu",))
    built, router = _build(said(True), tmp_path)
    assert router.asked == [] and built.kept is not None and built.kept.share == 1


def test_where_a_connection_is_unmade_what_is_near_it_is_let_go_first(tmp_path):
    nets = {**NETS, "T5": "C", "T6": "C"}
    at: dict[str, Any] = {"T5": (5, 28), "T6": (25, 28)}
    _build(_two(tmp_path, nets=nets, **at), tmp_path)
    # B cannot be made with C's track there, 1.5 mm from where it is to go.
    router = Straight(lambda job: "B" if any(w.net == "C" for w in job.wires)
                      else "", bend=0.4)  # fmt: skip
    built, _ = _build(_two(tmp_path, nets=nets, **{**at, "T3": (5, 26.5), "T4": (25, 26.5)}),
                      tmp_path, router)  # fmt: skip
    assert [sorted(w.net for w in job.wires) for job in router.asked] == [
        ["A", "C"],
        ["A"],
        ["A", "B"],
    ]
    # And then B is laid before the rest, C there for the router to take up.
    assert [job.only for job in router.asked] == [None, {"B"}, None]
    assert [w.net for w in router.asked[2].loose[0]] == ["C"]
    assert built.routed is not None and not built.routed.unmade and built.unsaved == ""
    assert built.kept is not None and built.kept.nets["A"] == (20, 20)
    assert "C: it was in the way of B" in built.kept.again


@pytest.mark.parametrize(("round_it", "anew", "kept"), [(2, 1, False), (2, 2, True), (1, 2, True)])
def test_a_board_is_routed_from_nothing_only_where_that_leaves_fewer(
    round_it, anew, kept, tmp_path
):
    _build(_two(tmp_path), tmp_path)
    layout = (tmp_path / "layout.json").read_bytes()
    router = Straight(lambda job: "B" * (round_it if job.wires else anew), bend=2)
    built, _ = _build(_two(tmp_path, T4=(25, 25)), tmp_path, router)
    assert built.routed is not None and built.routed.unmade == min(round_it, anew)
    assert built.kept is not None and (built.kept.share > 0) == kept
    # Nothing is written of a board that is not whole, and that is said.
    assert (tmp_path / "layout.json").read_bytes() == layout
    n = min(round_it, anew)
    assert built.unsaved == f"layout.json is not written: {n} connections are unmade"


def test_loose_copper_in_the_way_of_what_is_laid_first_is_not_given_to_the_router(tmp_path):
    # A router can leave what it may take up under a track that crosses it.
    first, clear, crossed = (_wire("B", (5, 5), (25, 5)), _wire("A", (5, 9), (25, 9)),
                             _wire("C", (15, 2), (15, 8)))  # fmt: skip
    board = _two(tmp_path)
    built, _ = _build(board, tmp_path)
    placed = find_all(parse(built.board.read_text()), "footprint")
    vias = (Via("A", VIA, (107.0, 59.0)), Via("A", VIA, (107.0, 55.5)))
    job = Job(placed, [], [NetClass("Default", 0.2, 0.2)], {}, wires=[first])
    router = Straight()
    _Around(router, Copper(), Copper((clear, crossed), vias)).route(job, tmp_path, "b")
    (asked,) = router.asked
    assert [w.net for w in asked.wires] == ["B"] and [w.net for w in asked.loose[0]] == ["A"]
    assert [v.at for v in asked.loose[1]] == [(107.0, 59.0)]


def test_a_routing_that_brings_two_nets_too_near_is_not_taken(tmp_path):
    _build(_two(tmp_path), tmp_path)

    @dataclass
    class Across(Straight):
        """Lays B over A where A is kept, and says that all is well."""

        def route(self, job: Job, outdir: Path, name: str, stage: str = "") -> Run:
            run = super().route(job, outdir, name, stage)
            over = [_wire("B", (15, 2), (15, 25))] if job.wires else []
            return Run((*run.wires, *over), run.vias, 0)

    built, router = _build(_two(tmp_path, T4=(25, 25)), tmp_path, Across(bend=2))
    assert built.routed is not None and all(w.points[0][0] != 115 for w in built.routed.wires)
    assert built.kept is not None and built.kept.share == 0
    assert all(
        "it could not be made whole with the tracks there were kept" in why
        for why in built.kept.again
    )
    assert list(router.asked[-1].wires) == []


def test_a_layout_with_no_copper_is_routed_as_a_board_with_none(tmp_path):
    _build(_two(tmp_path), tmp_path)
    path = tmp_path / "layout.json"
    data = json.loads(path.read_text())
    path.write_text(json.dumps({"parts": data["parts"], "version": 1}))
    built, router = _build(_two(tmp_path), tmp_path)
    assert router.asked and built.kept is None
    assert json.loads(path.read_text()) == data


def test_a_pad_off_its_pour_stays_off_it(tmp_path, monkeypatch):
    def said(**at: Any) -> Board:
        board = _two(tmp_path, **at)
        board.outline_rounded_rect(100, 50, 130, 80, 0)
        board.pour("B", "F.Cu")
        return board

    _build(said(), tmp_path)
    _with(tmp_path, [_wire("A", (5, 5), (25, 5)), _wire("B", (5, 15), (25, 15))], off=("T3.1",))
    # The pours are checked with it off, as they were when it was taken off.
    checked = []
    monkeypatch.setattr("pkidl.build.cut_off", lambda items, *how: checked.append(
        [_ref(i) for i in items if i[0] == "footprint"
         and any(find(pad, "zone_connect") for pad in find_all(i, "pad"))]) or [])  # fmt: skip
    built, router = _build(said(), tmp_path)
    monkeypatch.undo()
    assert checked and all("T3" in off for off in checked)
    assert router.asked == [] and built.routed is not None
    assert built.routed.taken_off[0] == "T3.1"
    off = read(tmp_path / "layout.json").copper.off
    assert "T3.1" in off and built.board.read_text().count("(zone_connect 0)") == len(off)
    # One that moved is on the pour again.
    built, _ = _build(said(T3=(6, 16)), tmp_path)
    assert built.routed is not None and "T3.1" not in built.routed.taken_off


def test_a_pad_joined_solidly_stays_so(tmp_path):
    def said(**at: Any) -> Board:
        board = _two(tmp_path, **at)
        board.outline_rounded_rect(100, 50, 130, 80, 0)
        board.pour("B", "F.Cu")
        return board

    _build(said(), tmp_path)
    copper = [_wire("A", (5, 5), (25, 5)), _wire("B", (5, 15), (25, 15))]
    _with(tmp_path, copper, solid=("T3.1",))
    built, router = _build(said(), tmp_path)
    assert router.asked == [] and built.routed is not None
    assert built.routed.solid[0] == "T3.1 stays joined solidly to its pour"
    solid = read(tmp_path / "layout.json").copper.solid
    assert "T3.1" in solid and built.board.read_text().count("(zone_connect 2)") == len(solid)
    # One that moved has its relief again.
    _with(tmp_path, copper, solid=("T3.1",))
    built, _ = _build(said(T3=(6, 16)), tmp_path)
    assert built.routed is not None
    assert not any("T3.1 stays" in line for line in built.routed.solid)


def test_a_way_in_to_a_pin_with_no_room_stays_as_narrow_with_its_group_and_rule(tmp_path):
    def said(x: float) -> Board:
        board = a_chip(1.5)
        for s in [s for s in board.statements() if isinstance(s, Place) and s.part.ref == "J1"]:
            del board._statements[s]
        board.place(board["J1"], at=(x * mm, 11.3 * mm), facing=Edge.TOP)
        board.layout = tmp_path / "layout.json"
        return board

    narrow = Wire("A", "F.Cu", 0.3, [(10, 11.3), (12, 11.3)])
    wide = Wire("A", "F.Cu", 0.562, [(12, 11.3), (20, 11.3)])
    files = [tmp_path / "out" / f"b.{kind}" for kind in ("kicad_pcb", "kicad_dru", "kicad_pro")]
    one = said(20).build(tmp_path / "out", "b", router=Scripted(Run((narrow, wide), (), 0)))
    assert one.tight[0].narrow is not None and "in to U1.3" in files[1].read_text()
    was = [file.read_bytes() for file in (*files, tmp_path / "layout.json")]
    again = Scripted()
    two = said(20).build(tmp_path / "out", "b", router=again)
    # The pins on the other nets are still to be joined; this net is not narrowed again.
    assert again.asked and not any(job.neck_down for job in again.asked)
    assert all({w.net for w in job.wires} == {"A"} for job in again.asked)
    assert two.tight == one.tight and two.kept is not None and two.kept.share == 1
    assert [file.read_bytes() for file in (*files, tmp_path / "layout.json")] == was
    # A net that has to be laid again is narrowed into its pins again.
    again = Scripted(Run((narrow, wide), (), 0))
    three = said(21).build(tmp_path / "out", "b", router=again)
    assert [job.neck_down for job in again.asked][0] and not again.asked[0].wires
    assert three.tight == one.tight


def test_what_keeps_tracks_out_of_a_pour_lets_by_those_that_are_there(tmp_path):
    def said(*more: str) -> Board:
        nets = {"T1": "A", "T2": "A", "T3": "B", "T4": "B", **dict.fromkeys(more, "C")}
        at = {"T1": (15.0, 5.0), "T2": (15.0, 25.0), "T3": (5.0, 15.0), "T4": (25.0, 15.0),
              "T5": (5.0, 28.0), "T6": (25.0, 28.0)}  # fmt: skip
        board = _points(tmp_path, nets, {ref: at[ref] for ref in nets})
        board.outline_rounded_rect(100, 50, 130, 80, 0)
        board.pour("B", "F.Cu", around=board.parts("T3", "T4"))
        return board

    _build(said(), tmp_path)
    crossing = _wire("A", (15, 5), (15, 25))
    _with(tmp_path, [crossing, _wire("B", (5, 13), (25, 13))])
    _, router = _build(said("T5", "T6"), tmp_path)
    strokes = [w for w in router.asked[0].wires if w.net == "B"]
    assert crossing in router.asked[0].wires and len(strokes) > 2
    kept = LineString(crossing.points)
    assert all(kept.distance(LineString(w.points)) >= 0.4 for w in strokes)
    # Nor are they copper of the board.
    laid = [w for w in read(tmp_path / "layout.json").copper.wires if w.net == "B"]
    assert not {tuple(w.points) for w in laid} & {tuple(w.points) for w in strokes}


def test_a_board_little_of_which_could_stay_is_routed_from_nothing_at_once(tmp_path):
    nets = {**NETS, "T5": "C", "T6": "C"}
    at: dict[str, tuple[float, float]] = {**AT, "T5": (13, 25), "T6": (17, 25)}
    _build(_points(tmp_path, nets, at), tmp_path)
    moved = {**at, "T2": (25, 7), "T4": (25, 13)}
    built, router = _build(_points(tmp_path, nets, moved), tmp_path)
    (job,) = router.asked
    assert list(job.wires) == [] and built.kept is not None
    assert built.kept.again[0] == ("A: 4.0 of 44.0 mm of the board's track could have stayed, too "
                                   "little to route round; T2, which it joins, moved")  # fmt: skip


def test_a_router_is_run_so_many_times_round_kept_copper_and_no_more(tmp_path):
    router = Straight()
    few = Few(router, 2)
    job = Job([], [], [NetClass("Default", 0.2, 0.2)], {})
    few.route(job, tmp_path, "b")
    few.route(job, tmp_path, "b")
    with pytest.raises(_Spent):
        few.route(job, tmp_path, "b")
    assert len(router.asked) == 2
    # And then the board is routed from nothing.
    _build(_two(tmp_path), tmp_path)
    never = Straight(lambda job: "B" if job.wires else "", bend=2)
    built, _ = _build(_two(tmp_path, T4=(25, 25)), tmp_path, never)
    assert len(never.asked) <= RUNS + 2 and built.routed is not None and not built.routed.unmade


def test_paths_that_were_laid_first_are_known_again(tmp_path):
    def said(**at: Any) -> Board:
        board = _two(tmp_path, nets={"T5": "A"}, T5=at.pop("T5", (15, 10)), **at)
        board.path(board["T1"], board["T2"], current=2 * A)
        return board

    first, _ = _build(said(), tmp_path)
    assert first.routed is not None
    wide = max(w.width for w in first.routed.wires)
    copper = [_wire("A", (5, 5), (25, 5), width=wide), _wire("A", (15, 5), (15, 10)),
              _wire("B", (5, 15), (25, 15))]  # fmt: skip
    _with(tmp_path, copper, paths=(("A", wide),))
    built, router = _build(said(), tmp_path)
    assert router.asked == [] and built.routed is not None
    assert built.routed.first == (("A", wide),) and "mm path" in built.board.read_text()
    # A branch laid again is as thin as it was, round the path.
    _, router = _build(said(T5=(17, 9)), tmp_path)
    (job,) = router.asked
    assert job.members == {} and copper[0] in job.wires
    # Where an end of the path moved, the net is laid as wide as its path.
    _with(tmp_path, copper, paths=(("A", wide),))
    built, router = _build(said(T2=(25, 7)), tmp_path)
    assert built.kept is not None and router.asked[0].members
    assert built.kept.nets == {"A": (0, 25), "B": (20, 20)}


@pytest.mark.parametrize(
    ("text", "why"),
    [
        ('"tracks": {}', "its tracks is not a list"),
        ('"tracks": [{"net": "A"}]', "a track of it is to have"),
        ('"tracks": [{"layer": "F.Cu", "net": "A", "points": [[1, 2]], "width": 3}]', "points"),
        ('"tracks": [{"layer": "In1", "net": "A", "points": [[1, 2], [3, 4]], "width": 3}]',
         "a track's layer is not"),
        ('"tracks": [{"layer": "F.Cu", "net": "A", "points": [[1, 2], [3, 4]], "width": 0.2}]',
         "a track's width"),
        ('"vias": [{"at": [1, 2], "drill": 4, "net": "A", "size": 4}]', "a via's drill and size"),
        ('"paths": {"A": 0.5}', "a width in its paths"),
        ('"off": [1]', "its off, solid or whole"),
        ('"sewn": []', 'version 2 has "parts" and "version"'),
    ],
)  # fmt: skip
def test_copper_that_is_not_as_a_layout_has_it_is_refused(text, why, tmp_path):
    path = tmp_path / "layout.json"
    path.write_text(f'{{"parts": {{}}, "version": 2, {text}}}')
    with pytest.raises(ValueError, match="layout.json is not a layout pkidl can start") as e:
        read(path)
    assert why in str(e.value)


def test_the_vias_of_a_grid_stay_where_an_edge_moves():
    from pkidl.stitch import stitches

    def sewn(x0: float) -> list[tuple[float, float]]:
        board = Board()
        board.outline_rounded_rect(x0, 0, 40, 30, 0)
        for layer in ("F.Cu", "B.Cu"):
            board.pour("GND", layer)
        board.items.append(parse(
            '(footprint "P" (at 37 15) (property "Reference" "P1") (pad "1" thru_hole circle '
            '(at 0 0) (size 1 1) (drill 0.5) (layers "*.Cu") (net "GND")))'))  # fmt: skip
        edge = board.edge()
        assert edge is not None
        return stitches(board.items, "GND", edge, 0.5, every=5, diameter=0.8, clearance=0.2)

    was, now = sewn(0), sewn(4)
    far = [p for p in was if p[0] > 10]
    assert len(far) > 20 and set(far) <= set(now)


@pytest.mark.slow
@pytest.mark.skipif(shutil.which("freerouting") is None, reason="needs Freerouting")
def test_a_corpus_board_built_again_is_the_same_bytes_with_no_router(tmp_path, monkeypatch):
    path = next((Path(__file__).parent.parent / "corpus").glob("t0/esp12*/board.py"))

    def said() -> Board:
        board = runpy.run_path(str(path))["board"]
        board.layout = tmp_path / "layout.json"
        return board

    one = said().build(tmp_path / "one", "b").board.read_bytes()
    layout = (tmp_path / "layout.json").read_bytes()
    monkeypatch.setattr(Freerouting, "route", lambda *_, **__: pytest.fail("it was run"))
    assert said().build(tmp_path / "two", "b").board.read_bytes() == one
    assert (tmp_path / "layout.json").read_bytes() == layout
