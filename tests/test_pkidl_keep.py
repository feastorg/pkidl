"""pkidl.keep and pkidl.layout: a build that starts from the layout it gave last time.

Each test says a board, takes its layout, says it again with something changed, and looks
at what moved. The boards are those of ``test_pkidl_placement.py``: 30 mm square.
"""

import json
import runpy
import sys
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from test_pkidl_build import board as built_board
from test_pkidl_build import inputs
from test_pkidl_placement import _board, _pads

from pkidl import Board, Edge, Side, mm
from pkidl.build import BuildError
from pkidl.intent import Label, Place, Statement
from pkidl.layout import Layout, Seat, read, settled, write
from pkidl.placement import Pose, Solution
from pkidl.units import Length

__all__ = ["built_board", "inputs"]  # fixtures

HERE = Path(__file__).name
CORPUS = Path(__file__).parent.parent / "corpus"


def _line_no() -> int:
    return sys._getframe(1).f_lineno


def _again(before: Board, after: Board, tmp_path: Path) -> tuple[Solution, Solution]:
    """The solution of *before*, and of *after* starting from its layout."""
    was = before.solve()
    assert was.ok, was.problems
    after.layout = write(
        tmp_path / "layout.json", settled(before.circuit, before.statements(), was)
    )
    return was, after.solve()


def _moved(was: Solution, now: Solution) -> list[str]:
    return [ref for ref, pose in now.poses.items() if was.poses.get(ref) != pose]


def _told(solution: Solution) -> list[str]:
    return [str(change) for change in solution.changes]


def _at(x: float, y: float) -> tuple[Length, Length]:
    return x * mm, y * mm


def _by_a_module() -> Board:
    """A module at the middle of the board and two resistors by its pads."""
    board = _board(U1="A B C D GND", R1="A X", R2="B Y")
    u1 = board["U1"]
    board.place(u1, centre=True, facing=Edge.TOP)
    board.place(board["R1"], near=u1.pin(1), within=6 * mm)
    board.place(board["R2"], near=u1.pin(2), within=6 * mm)
    return board


def test_with_nothing_changed_nothing_moves_and_the_layout_is_the_same_bytes(tmp_path):
    was, now = _again(_by_a_module(), board := _by_a_module(), tmp_path)
    assert now.ok and now.poses == was.poses and now.changes == ()
    one = (tmp_path / "layout.json").read_bytes()
    two = write(tmp_path / "two.json", settled(board.circuit, board.statements(), now))
    assert two.read_bytes() == one


def test_a_part_stays_where_what_was_said_holds_though_a_nearer_place_is_free(tmp_path):
    # R2 has the place nearest pin 1, and R1 one further off. Without R2 there, R1 stays.
    def said(crowded: bool) -> Board:
        board = _board(U1="A B C D GND", R1="A X", R2="A Y")
        u1 = board["U1"]
        board.place(u1, centre=True, facing=Edge.TOP)
        board.place(board["R1"], near=u1.pin(1), within=8 * mm)
        if crowded:
            board.place(board["R2"], at=_at(8.2, 15))
        else:
            board.place(board["R2"], at=_at(25, 25))
        return board

    was, now = _again(said(True), said(False), tmp_path)
    afresh = said(False).solve()
    assert afresh.poses["R1"] != was.poses["R1"]  # it is the file that keeps it
    assert now.ok and _moved(was, now) == ["R2"]


def _free(**said: Any) -> Board:
    """A resistor near a test point that is 8 mm in from the corner, and one by itself."""
    board = _board(T1="A", R1="A X", R2="B Y")
    board.place(board["T1"], at=said.pop("point", _at(8, 8)))
    board.place(board["R1"], near=board["T1"], **{"within": 10 * mm, **said})
    board.place(board["R2"], at=_at(25, 25))
    return board


@pytest.mark.parametrize(
    ("before", "after", "why"),
    [
        ({"at_least": 6 * mm}, {"within": 5 * mm},
         "where it was, R1 is 6 mm from T1, and is to be within 5 mm of it"),
        ({}, {"at_least": 6 * mm}, ", and is to be at least 6 mm from it"),
        ({"toward": Edge.TOP}, {"toward": Edge.BOTTOM},
         "where it was, R1 is not past T1 toward the bottom edge and within 10 mm of it"),
        ({}, {"side": Side.BACK}, "it is to be on the back"),
        ({"facing": Edge.TOP}, {"facing": Edge.LEFT},
         "it is to be turned 90 degrees, and was turned 0"),
        ({}, {"point": _at(22, 8)}, " from T1, and is to be within 10 mm of it"),
    ],
)  # fmt: skip
def test_what_does_not_hold_any_more_moves_and_says_why(before, after, why, tmp_path):
    was, now = _again(_free(**before), _free(**after), tmp_path)
    assert now.ok
    assert _moved(was, now) == (["R1", "T1"] if "point" in after else ["R1"])
    (line,) = [t for t in _told(now) if t.startswith("R1 ")]
    assert why in line and f"({HERE}:" in line


def test_a_change_says_how_far_which_way_round_and_the_line(tmp_path):
    before, after = _board(R1="A X"), _board(R1="A X")
    before.place(before["R1"], at=_at(8, 8), facing=Edge.TOP)
    after.place(after["R1"], at=_at(11, 12), facing=Edge.LEFT)
    line = _line_no() - 1
    _, now = _again(before, after, tmp_path)
    assert _told(now) == ["R1 moved 5 mm and turned 90 degrees: it is to be turned 90 degrees, and "
                          f"was turned 0 ({HERE}:{line})"]  # fmt: skip


def test_a_chain_is_asked_again_link_by_link(tmp_path):
    def said(x: float) -> Board:
        board = _board(T1="A", R1="A X", R2="X Y", R3="Y Z")
        board.place(board["T1"], at=_at(x, 8))
        board.place(board["R1"], near=board["T1"], within=3 * mm)
        board.place(board["R2"], near=board["R1"], within=3 * mm)
        board.place(board["R3"], near=board["R2"], within=25 * mm)
        return board

    was, now = _again(said(6), said(24), tmp_path)
    # R3 is still within its distance of where R2 went, and stays.
    assert now.ok and _moved(was, now) == ["R1", "R2", "T1"]


def test_the_part_that_looks_for_its_place_makes_way_for_the_one_that_is_put(tmp_path):
    def said(x: float, y: float) -> Board:
        board = _board(T1="A", R1="A X", U1="C D E F G")
        board.place(board["T1"], at=_at(3, 3))
        board.place(board["R1"], near=board["T1"], within=25 * mm)
        board.place(board["U1"], at=_at(x, y), facing=Edge.TOP)
        return board

    was, now = _again(said(15, 24), said(8, 6), tmp_path)
    assert now.ok and _moved(was, now) == ["R1", "U1"]
    assert "R1 moved" in _told(now)[0] and "where it was, R1 and U1 overlap" in _told(now)[0]


def test_of_two_that_come_too_near_the_smaller_gives_way_and_a_little(tmp_path):
    def said(clearance: float) -> Board:
        board = _board(T1="A", R1="A X", T2="B", U1="C D E F G")
        board.place(board["T1"], at=_at(3, 3))
        board.place(board["U1"], near=board["T1"], within=20 * mm, at_least=6 * mm,
                    facing=Edge.TOP)  # fmt: skip
        board.place(board["T2"], at=_at(27, 27))
        board.place(board["R1"], near=board["U1"], within=10 * mm)
        board.rules(track=0.2 * mm, clearance=0.2 * mm, bodies_apart=clearance * mm)
        return board

    was, now = _again(said(0.1), said(0.5), tmp_path)
    assert now.ok and _moved(was, now) == ["R1"]
    a, b = was.poses["R1"], now.poses["R1"]
    assert abs(a.x.mm - b.x.mm) + abs(a.y.mm - b.y.mm) == pytest.approx(0.4, abs=0.11)
    (line,) = _told(now)
    assert "the rules keep parts 0.5 mm apart" in line


def _crowded(new: bool) -> Board:
    """Two resistors by a test point, one each side of it, and a third that is by it too
    where it is *new*, so near that it only fits where one of them is."""
    board = _board(T1="A", R1="A X", R2="A Y", R3="A Z")
    board.place(board["T1"], at=_at(15, 15))
    board.place(board["R1"], near=board["T1"], within=10 * mm)
    if new:
        board.place(board["R2"], near=board["T1"], within=1.6 * mm)
    else:
        board.place(board["R2"], at=_at(3, 3))
    board.place(board["R3"], near=board["T1"], within=12 * mm)
    return board


def test_where_there_is_no_place_the_fewest_make_way_and_a_little(tmp_path):
    was, now = _again(_crowded(False), _crowded(True), tmp_path)
    assert now.ok and _moved(was, now) == ["R1", "R2"]
    # R1 is a resistor's width along, and R2 where it was.
    assert (now.poses["R1"].x, now.poses["R1"].rot) == (was.poses["R1"].x, 180)
    assert abs((now.poses["R1"].y - was.poses["R1"].y).mm) == pytest.approx(1.8)
    assert (
        "R1 moved 1.8 mm: it makes way for R2, which had no place with it where it was"
        in (_told(now)[0])
    )


def test_a_part_with_no_place_goes_before_one_that_is_placed_again_too(tmp_path):
    # R1 and R2 both have to follow the point, and R2 only fits where R1 looks first.
    def said(x: float) -> Board:
        board = _board(T1="A", R1="A X", R2="A Y")
        board.place(board["T1"], at=_at(x, 28))
        board.place(board["R1"], near=board["T1"], within=8 * mm, toward=Edge.LEFT)
        board.place(board["R2"], near=board["T1"], within=1.6 * mm, toward=Edge.LEFT)
        return board

    before = said(8)
    before._statements = {(replace(s, within=20 * mm) if s.within == 1.6 * mm else s): None
                          for s in before.statements() if isinstance(s, Place)}  # fmt: skip
    was, now = _again(before, said(22), tmp_path)
    assert now.ok and _moved(was, now) == ["R1", "R2", "T1"]
    assert not any("from nothing" in t for t in _told(now))


def test_a_new_part_may_go_after_another_new_one_that_has_no_place(tmp_path):
    def said(*new: str) -> Board:
        board = _board(T1="A", **dict.fromkeys(new, "A X"))
        board.place(board["T1"], at=_at(15, 15))
        for ref, within in zip(new, (8 * mm, 1.6 * mm), strict=False):
            board.place(board[ref], near=board["T1"], within=within, toward=Edge.LEFT)
        return board

    was, now = _again(said(), said("R1", "R2"), tmp_path)
    assert now.ok and _moved(was, now) == ["R1", "R2"]
    assert not said("R1", "R2").solve().ok  # in the order of their names R2 has none


def _row(**said: Any) -> Board:
    """A header with a row of three resistors on its left."""
    parts = {"R1": "A X", "R2": "B X", "R3": "C X", **said.pop("more", {})}
    board = _board(P1="A B C D", **parts)
    board.place(board["P1"], at=said.pop("point", _at(22, 12)), facing=Edge.LEFT)
    board.row([board[r] for r in parts], beside=board["P1"],
              toward=said.pop("toward", Edge.LEFT), pitch=said.pop("pitch", None))  # fmt: skip
    return board


@pytest.mark.parametrize(
    ("after", "moves"),
    [
        ({}, []),
        ({"point": _at(25, 12)}, ["P1", "R1", "R2", "R3"]),  # it follows what it is beside
        ({"pitch": 3 * mm}, ["R1", "R3"]),  # about the middle one
        ({"more": {"R4": "D X"}}, ["R1", "R2", "R3", "R4"]),
    ],
)
def test_a_row_stays_or_moves_as_one(after, moves, tmp_path):
    was, now = _again(_row(), _row(**after), tmp_path)
    assert now.ok and _moved(was, now) == moves
    at = [now.poses[r] for r in ("R1", "R2", "R3")]
    assert len({p.rot for p in at}) == len({p.x for p in at}) == 1
    assert at[1].y.nm - at[0].y.nm == at[2].y.nm - at[1].y.nm


def test_a_part_centred_along_an_edge_stays_where_it_is_when_the_edge_is_shorter(tmp_path):
    def said(right: float) -> Board:
        board = _board(P1="A B C D")
        board.extent = (100.0, 50.0, right, 80.0)
        board.place(board["P1"], against=Edge.TOP)
        return board

    was, now = _again(said(130), said(126), tmp_path)
    assert now.ok and now.poses == was.poses
    assert said(126).solve().poses != was.poses


def test_a_part_off_a_shorter_board_moves_in_as_little_as_it_can(tmp_path):
    def said(right: float) -> Board:
        board = _board(T1="A", R1="A X")
        board.extent = (100.0, 50.0, right, 80.0)
        board.place(board["T1"], at=_at(20, 15))
        board.place(board["R1"], near=board["T1"], toward=Edge.RIGHT, within=10 * mm)
        return board

    was = said(130).solve()
    edge = max(x for x, _ in _pads(said(130), was, "R1").values()) + 0.8 - 0.5
    was, now = _again(said(130), said(round(edge, 1)), tmp_path)
    assert now.ok and _moved(was, now) == ["R1"]
    assert abs(was.poses["R1"].x.mm - now.poses["R1"].x.mm) < 1


def test_a_part_with_another_footprint_is_placed_again_and_the_rest_is_not(tmp_path):
    before, after = _by_a_module(), _by_a_module()
    was = before.solve()
    layout = settled(before.circuit, before.statements(), was)
    seat = layout.parts["R1"]
    moved = Pose(seat.pose.x + 20 * mm, seat.pose.y, seat.pose.rot, seat.pose.back)
    after.layout = write(tmp_path / "layout.json", Layout(
        {**layout.parts, "R1": Seat(moved, "Device:Old")}))  # fmt: skip
    now = after.solve()
    assert now.ok and _moved(was, now) == []
    (line,) = _told(now)
    assert line.startswith("R1 moved ")
    assert line.endswith(": its footprint is Device:R, and was Device:Old")


def test_a_new_part_and_one_that_is_gone_are_said(tmp_path):
    before, after = _free(), _board(T1="A", R1="A X", R3="B Y")
    after.place(after["T1"], at=_at(8, 8))
    after.place(after["R1"], near=after["T1"], within=10 * mm)
    after.place(after["R3"], near=after["T1"], within=15 * mm)
    line = _line_no() - 1
    was, now = _again(before, after, tmp_path)
    assert now.ok and _moved(was, now) == ["R3"]
    assert _told(now) == ["R2 is in the layout and not in the circuit: it is left out",
                          f"R3 is new ({HERE}:{line})"]  # fmt: skip


def test_where_keeping_does_not_do_all_is_laid_out_from_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr("pkidl.keep._Keeper._makes_way", lambda self, lost: iter(()))
    was, now = _again(_crowded(False), _crowded(True), tmp_path)
    afresh = _crowded(True).solve()
    assert now.ok and now.poses == afresh.poses
    assert all("all is laid out from nothing" in t for t in _told(now))


def test_what_is_a_problem_from_nothing_is_one_with_a_layout(tmp_path):
    after = _by_a_module()
    after.place(after["R1"], facing=Edge.TOP)
    after.place(after["R1"], side=Side.BACK, facing=Edge.TOP)
    after.place(after["R2"], near=after["U1"].pin(3), within=9 * mm)  # near= twice
    _, now = _again(_by_a_module(), after, tmp_path)
    assert any("R2: near= is solved alone" in str(p) for p in now.problems)


def test_the_order_of_statements_does_not_matter_to_what_is_kept(tmp_path):
    before, after = _crowded(False), _crowded(True)
    _, one = _again(before, after, tmp_path)
    said: list[Statement] = list(after.statements())
    after._statements = dict.fromkeys(reversed(said))
    assert after.solve() == one


# The file.


def test_the_file_is_a_part_to_a_line_in_order_with_nothing_of_the_machine(tmp_path):
    seats = {ref: Seat(Pose(Length(1500000), Length(2), 90, back), "Device:R", beside)
             for ref, back, beside in (("R10", False, None), ("R2", True, "P1"))}  # fmt: skip
    path = write(tmp_path / "layout.json", Layout(seats))
    assert path.read_text() == (
        '{\n"parts": {\n'
        '"R2": {"at": [1500000, 2], "back": true, "beside": "P1", "footprint": "Device:R", '
        '"rot": 90},\n'
        '"R10": {"at": [1500000, 2], "back": false, "footprint": "Device:R", "rot": 90}\n'
        '},\n"version": 1\n}\n')  # fmt: skip
    assert read(path) == Layout(seats)


SEAT = '{"at": [1, 2], "back": false, "footprint": "Device:R", "rot": 0}'


@pytest.mark.parametrize(
    ("text", "why"),
    [
        ("<<<<<<< HEAD\n", "it is not JSON"),
        ("[]", "it has no version"),
        ('{"parts": {}}', "it has no version"),
        ('{"parts": {}, "version": true}', "it has no version"),
        ('{"parts": {}, "tracks": {}, "version": 2}', "it is version 2, and this pkidl knows"),
        ('{"nets": [], "version": 1}', 'version 1 has "parts" and "version"'),
        ('{"parts": [], "version": 1}', 'version 1 has "parts" and "version"'),
        (f'{{"parts": {{"R1": {SEAT}, "R1": {SEAT}}}, "version": 1}}', "it has 'R1' twice"),
        ('{"parts": {"R1": 3}, "version": 1}', "R1 is not a part's place"),
        (f'{{"parts": {{"R1": {SEAT.replace("rot", "turn")}}}, "version": 1}}', "R1 is to have"),
        (f'{{"parts": {{"R1": {SEAT.replace("[1, 2]", "[1.5, 2]")}}}, "version": 1}}', "R1's at"),
        (f'{{"parts": {{"R1": {SEAT.replace("0}", "NaN}")}}}, "version": 1}}', "R1's rot"),
        (f'{{"parts": {{"R1": {SEAT.replace("false", "0")}}}, "version": 1}}', "R1's back"),
    ],
)
def test_a_file_that_is_not_a_layout_is_refused(text, why, tmp_path):
    board = _by_a_module()
    board.layout = path = tmp_path / "layout.json"
    path.write_text(text)
    with pytest.raises(ValueError, match="layout.json is not a layout pkidl can start") as e:
        board.solve()
    assert why in str(e.value)
    assert path.read_text() == text


# The build.


def test_a_build_writes_the_layout_and_the_next_gives_the_same_bytes(
    built_board: Board, inputs: Path, tmp_path: Path
):
    board = Board.from_inputs(inputs / "board.py", layout="layout.json")
    board.annotate(board["U1"], antenna=((6 * mm, -4 * mm), (9 * mm, -1 * mm)))
    board.add(*built_board.statements())
    layout = inputs / "layout.json"
    plain = built_board.build(tmp_path / "plain").board.read_bytes()
    assert not layout.exists()  # a board that does not ask for one gets none
    first = board.build(tmp_path / "one").board.read_bytes()
    one = layout.read_bytes()
    built = board.build(tmp_path / "two")
    assert first == built.board.read_bytes() == plain
    assert layout.read_bytes() == one and built.solution.changes == ()
    assert json.loads(one)["parts"].keys() == {"P1", "R1", "U1"}


def test_a_build_that_fails_and_a_solve_leave_the_layout_alone(inputs: Path, tmp_path: Path):
    board = Board.from_inputs(inputs, layout="layout.json")
    board.solve()
    with pytest.raises(BuildError):
        board.build(tmp_path / "out")
    assert not (inputs / "layout.json").exists()


@pytest.mark.parametrize("layout", ["", ".", "nowhere/layout.json"])
def test_a_layout_is_a_file_in_a_directory_that_is_there(layout, inputs: Path):
    with pytest.raises(ValueError, match="layout="):
        Board.from_inputs(inputs, layout=layout)


def _corpus(name: str) -> Callable[[], Board]:
    (path,) = CORPUS.glob(f"*/{name}*/board.py")
    return lambda: runpy.run_path(str(path))["board"]


@pytest.mark.parametrize("name", ["esp12", "BB-PWR", "DualLM317", "SparkFun", "fan_controller"])
def test_a_corpus_board_stays_where_it_was_laid_out(name, tmp_path):
    # Three of them go round two placements from nothing, and do not from a layout.
    said = _corpus(name)
    was, now = _again(said(), said(), tmp_path)
    assert now.ok and now.poses == was.poses and now.changes == ()
    assert not any("go round" in chosen for chosen in now.chosen)


def _labelled(within: float, *labels: dict[int | str, str]) -> Board:
    """A header along the bottom edge with a resistor by each of two pins and a third by
    the first, and two in the far corner; and a label for each of the header's pins."""
    board = _board(P1="A B C D", R1="B X", R2="C Y", R3="X Z", R4="V W", R5="W T")
    board.place(board["P1"], against=Edge.BOTTOM, facing=Edge.TOP)
    board.place(board["R1"], near=board["P1"].pin(2), within=within * mm, toward=Edge.TOP)
    board.place(board["R2"], near=board["P1"].pin(3), within=20 * mm, toward=Edge.TOP)
    board.place(board["R3"], near=board["R1"], within=12 * mm)
    board.place(board["R4"], at=_at(3, 3))
    board.place(board["R5"], near=board["R4"], within=9 * mm)
    for what in labels:
        board.label(board["P1"], what)
    return board


FOUR: dict[int | str, str] = {1: "+12V", 2: "GND", 3: "TACH", 4: "PWM"}


def test_a_label_moves_what_stands_where_it_goes_and_nothing_else(tmp_path):
    after = _labelled(12, FOUR)
    was, now = _again(_labelled(12), after, tmp_path)
    # R1, R2 and the end of R3 are over the header's pins; R4 and R5 are in the corner.
    assert now.ok and _moved(was, now) == ["R1", "R2", "R3"]
    line = next(s.source for s in after.statements() if isinstance(s, Label))
    assert (
        _told(now)[0] == f"R1 moved 4.3 mm: where it was, it is in the way of P1's labels ({line})"
    )
    assert all("in the way of P1's labels" in t for t in _told(now))
    # Built again it is the same.
    write(tmp_path / "layout.json", settled(after.circuit, after.statements(), now))
    then = after.solve()
    assert then.poses == now.poses and then.changes == ()


def test_a_label_where_nothing_stands_moves_nothing(tmp_path):
    def said(*labels: str) -> Board:
        board = _labelled(20)
        board.place(board["R4"], facing=Edge.TOP)
        for text in labels:
            board.label(board["R4"], text)
        return board

    was, now = _again(said(), said("LOAD"), tmp_path)
    assert now.poses == was.poses and now.changes == ()


def test_a_label_does_not_move_a_part_that_has_nowhere_else(tmp_path):
    # Within 4 mm of its pin R1 is over the header's pins or it is not there.
    was, now = _again(_labelled(4), _labelled(4, FOUR), tmp_path)
    assert now.ok and now.poses["R1"] == was.poses["R1"]
    assert not any(t.startswith("R1") for t in _told(now))


def test_a_label_moves_nothing_that_something_else_would_have_to_follow(tmp_path):
    # R1 stands where the label goes, and T1 by it, just beyond.
    def said(*labels: dict[int | str, str]) -> Board:
        board = _board(P1="A B C D", R1="B X", T1="X")
        board.place(board["P1"], against=Edge.BOTTOM, facing=Edge.TOP)
        board.place(board["R1"], near=board["P1"].pin(1), within=15 * mm, toward=Edge.TOP)
        board.place(board["T1"], near=board["R1"].pin(2), within=1.5 * mm)
        board.inside(board.area(box=(_at(8, 0), _at(22, 30))), [board["R1"]])
        for what in labels:
            board.label(board["P1"], what)
        return board

    was, now = _again(said(), said({1: "GND"}), tmp_path)
    assert now.ok and now.poses == was.poses and now.changes == ()


@pytest.mark.parametrize("within", [3.5, 6, 9, 12])
def test_a_board_laid_out_round_its_labels_stays(within, tmp_path):
    was, now = _again(_labelled(within, FOUR), _labelled(within, FOUR), tmp_path)
    assert now.poses == was.poses and now.changes == ()
