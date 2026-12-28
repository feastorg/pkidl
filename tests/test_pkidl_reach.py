"""pkidl.reach: how a path's track comes to each pin the path goes to."""

import math
from dataclasses import dataclass, field, replace
from pathlib import Path

import pytest

from pkidl import A, Board, Edge, mm
from pkidl.build import Built
from pkidl.circuit import Circuit
from pkidl.dsn import Wire
from pkidl.footprint import Placement, place
from pkidl.intent import rules
from pkidl.project import NetClass
from pkidl.reach import Narrowing, tight
from pkidl.route import Freerouting, router_command
from pkidl.routing import Job, Run
from pkidl.sexpr import Node, find, find_all, parse
from pkidl.units import Length

RULES = rules(track=0.2 * mm, clearance=0.2 * mm)


def _footprint(name: str, *pads: str) -> Node:
    return parse(f'(footprint "{name}" (layer "F.Cu")\n'
                 '  (property "Reference" "REF**" (at 0 0) (layer "F.SilkS"))\n'
                 f'  (property "Value" "{name}" (at 0 0) (layer "F.Fab"))\n  '
                 + "\n  ".join(pads) + ")")  # fmt: skip


def _smd(number: int, x: float, y: float, w: float, h: float) -> str:
    return (f'(pad "{number}" smd rect (at {x} {y}) (size {w} {h}) '
            '(layers "F.Cu" "F.Mask" "F.Paste"))')  # fmt: skip


# A side of a chip: five pads 0.4 mm wide and 1.1 mm long, 0.65 mm apart. Between the
# middle of one and the pads beside it there is 0.45 mm: 0.25 mm past a clearance of 0.2.
CHIP = _footprint("Chip", *(_smd(n + 1, 0, 0.65 * n, 1.1, 0.4) for n in range(5)))
PAD = _footprint("Pad", _smd(1, 0, 0, 2, 2))


def _put(lib: Node, ref: str, x: float, y: float, rot: float = 0, **nets: str) -> Node:
    return place(lib, Placement("", ref, "", x, y, rot, nets={k[1:]: v for k, v in nets.items()}))


def _found(items: list[Node], wide: float, pin: str = "U1.3", clearance: float = 0.2) -> list[str]:
    said = rules(track=0.2 * mm, clearance=clearance * mm)
    return [f"{t.pin} {t.most}" for t in
            tight(items, {"A": Length(round(wide * 1e6))}, {"A": {pin}}, said, 0.25)
            if not t.branch]  # fmt: skip


@pytest.mark.parametrize("rot", [0, 90, 180])
def test_a_pin_between_two_others_has_room_for_what_the_clearance_leaves(rot):
    chip = _put(CHIP, "U1", 10, 10, rot, _1="X", _2="B", _3="A", _4="B", _5="A")
    # Twice 0.25 mm, less the hair each side a router keeps to over the clearance.
    assert _found([chip], 0.562) == ["U1.3 0.496 mm"]
    assert _found([chip], 0.496) == []
    assert _found([chip], 0.497) == ["U1.3 0.496 mm"]
    assert _found([chip], 0.562, clearance=0.15) == []
    # Only a pin the path goes to is looked at.
    assert _found([chip], 0.562, "U1.9") == []


def test_a_part_turned_by_any_angle_has_the_same_room():
    chip = _put(CHIP, "U1", 10, 10, 30, _2="B", _3="A", _4="B")
    (found,) = tight([chip], {"A": Length(562_000)}, {"A": {"U1.3"}}, RULES, 0.25)
    assert found.most.mm == pytest.approx(0.496, abs=0.002)


def test_what_is_on_the_pins_own_net_is_not_in_its_way():
    beside = _put(CHIP, "U1", 10, 10, _1="X", _2="A", _3="A", _4="A", _5="A")
    assert _found([beside], 0.562) == []
    # One pad of its net and one that is not: a track ends at the middle of the pad.
    assert _found([beside], 0.562, "U1.2") == ["U1.2 0.496 mm"]


def test_a_pin_on_the_net_that_no_path_goes_to_is_a_branch_of_one_that_is_tight():
    chip = _put(CHIP, "U1", 10, 10, _1="B", _2="A", _3="B", _4="A", _5="B")

    def found(*ends: str) -> list[tuple[str, bool]]:
        wide = {"A": Length(562_000)}
        return [(t.pin, t.branch) for t in tight([chip], wide, {"A": set(ends)}, RULES, 0.25)]

    assert found("U1.2") == [("U1.2", False), ("U1.4", True)]
    assert found("J1.1") == []  # the path's own pins all have room


def test_a_pad_with_no_room_for_a_track_says_so():
    chip = _put(CHIP, "U1", 10, 10, _2="B", _3="A", _4="B")
    (found,) = tight([chip], {"A": Length(562_000)}, {"A": {"U1.3"}},
                     rules(track=0.2 * mm, clearance=0.45 * mm), 0.25)  # fmt: skip
    assert str(found).startswith("U1.3 has no room for a track, and the path on A needs 0.562 mm")


def test_a_pin_is_as_wide_as_the_side_with_the_most_room():
    # A part 0.1 mm off one end of the pad: its way out is by the other.
    items = [_put(CHIP, "U1", 10, 10, _3="A"), _put(PAD, "R1", 11.65, 11.3, _1="B")]
    assert _found(items, 0.562) == ["U1.3 0.496 mm"]


def _board(current: float) -> Board:
    """The chip and a pad, with a path from the chip's middle pin to it."""
    parts = [{"ref": "U1", "value": "", "footprint": "X:Chip",
              "pads": {"1": "C", "2": "B", "3": "A", "4": "B", "5": "C"}},
             {"ref": "J1", "value": "", "footprint": "X:Pad", "pads": {"1": "A"}}]  # fmt: skip
    board = Board(circuit=Circuit({"parts": parts, "nets": ["A", "B", "C"]}),
                  library={"X:Chip": CHIP, "X:Pad": PAD}, extent=(0, 0, 30, 20))  # fmt: skip
    board.outline([{"type": "gr_rect", "start": (0, 0), "end": (30, 20)}])
    board.place(board["U1"], at=(10 * mm, 10 * mm), facing=Edge.TOP)
    board.place(board["J1"], at=(20 * mm, 11.3 * mm), facing=Edge.TOP)
    board.rules(track=0.2 * mm, clearance=0.2 * mm)
    board.path(board["U1"].pin(3), board["J1"], current=current * A)
    board.route()
    return board


@dataclass
class Scripted:
    """A router that lays what it is told to, or keeps what is there, and what it was
    asked."""

    run: Run = Run((), ())
    asked: list[Job] = field(default_factory=list)

    def route(self, job: Job, outdir: Path, name: str, stage: str = "") -> Run:
        self.asked.append(job)
        there = Run((*job.wires, *job.loose[0]), (*job.vias, *job.loose[1]), 0)
        return there if job.wires else self.run


def test_a_build_says_each_pin_its_path_is_too_wide_for_and_nothing_where_all_fit(tmp_path):
    (said,) = _board(1.5).build(tmp_path / "a", "b", router=Scripted()).tight
    assert (said.pin, said.net, said.wide.mm, said.most.mm) == ("U1.3", "A", 0.562, 0.496)
    assert _board(1).build(tmp_path / "b", "b", router=Scripted()).tight == ()


def _build(tmp_path: Path, router: Scripted, current: float = 1.5) -> tuple[Built, list[Node]]:
    built = _board(current).build(tmp_path, "b", router=router)
    return built, parse(built.board.read_text())


def _laid(board: Node) -> list[tuple[float, float, float]]:
    """Each track of net A on a board: from where to where it runs across, and its width."""
    out = []
    for s in find_all(board, "segment"):
        a, b, w, net = (find(s, k) for k in ("start", "end", "width", "net"))
        assert a and b and w and net
        if net[-1] != "A":
            continue
        out.append((*sorted((float(a[1]), float(b[1]))), float(w[1])))
    return sorted(out)


# The middle pad reaches 0.55 mm from its middle. A track 0.562 mm wide keeps its 0.2 mm
# and a hair from the pads beside it from 0.18 mm past the end of them.
OUT = 10.55 + math.sqrt(0.483**2 - 0.45**2)


def test_a_track_laid_narrow_further_than_it_has_to_be_is_as_wide_as_there_is_room_for(tmp_path):
    narrow = Wire("A", "F.Cu", 0.3, [(10, 11.3), (12, 11.3)])
    wide = Wire("A", "F.Cu", 0.562, [(12, 11.3), (20, 11.3)])
    router = Scripted(Run((narrow, wide), (), 0))
    built, board = _build(tmp_path, router)
    # The net is laid first and alone, by a run that may narrow.
    assert [(j.only, j.neck_down) for j in router.asked] == [
        (frozenset("A"), True),
        (frozenset("A"), False),
        (None, False),
    ]
    first, *rest = _laid(board)
    assert first == (10, pytest.approx(OUT, abs=0.002), 0.496)
    assert {w for *_, w in rest} == {0.562}
    (said,) = built.tight
    past = Length(round((OUT - 10.55) * 1000) * 1000)
    assert said.narrow == Length(496_000) and abs((said.past - past).nm) <= 2000
    assert str(said) == (
        "U1.3 has room for a track 0.496 mm wide at the most, and the path on A needs 0.562 mm: "
        f"the track is 0.496 mm wide for the last {said.length} in to U1.3, {said.past} of it "
        "past the pad, and 0.562 mm from there on")  # fmt: skip
    assert built.routed is not None
    assert said.way_in() in str(built.routed.paths[0])


def _narrowed(tmp_path: Path, router: Scripted) -> tuple[Narrowing, Job]:
    """What a build has stand before its router, once it has routed the chip's board."""
    items = [_put(CHIP, "U1", 10, 10, _2="B", _3="A", _4="B"), _put(PAD, "J1", 20, 11.3, _1="A")]
    job = Job(items, [(0, 0), (30, 0), (30, 20), (0, 20)],
              [NetClass("Default", 0.2, 0.2), NetClass("wide", 0.2, 0.562)], {"wide": ["A"]},
              neck_down=False, fan_out=False)  # fmt: skip
    found = tight(items, {"A": Length(562_000)}, {"A": {"U1.3", "J1.1"}}, RULES, 0.25)
    narrowing = Narrowing(router, items, found)
    narrowing.route(job, tmp_path, "b")
    return narrowing, job


NARROW = Wire("A", "F.Cu", 0.3, [(10, 11.3), (12, 11.3)])
WIDE = Wire("A", "F.Cu", 0.562, [(12, 11.3), (16, 11.3), (20, 11.3)])


def test_the_way_in_to_a_pin_is_fixed_and_the_rest_of_the_track_may_be_moved(tmp_path):
    router = Scripted(Run((NARROW, WIDE), (), 0))
    _narrowed(tmp_path, router)
    first, then = router.asked
    assert (first.only, first.neck_down, first.wires, first.loose) == (
        frozenset("A"), True, (), ((), ()))  # fmt: skip
    assert (then.only, then.neck_down) == (None, False)
    # It is fixed as far as where there is room to spare, which is just out of the pads.
    fixed = [x for w in then.wires for x, _ in w.points]
    assert min(fixed) == 10 and OUT - 0.01 < max(fixed) < 11
    loose = sorted(x for w in then.loose[0] for x, _ in w.points)
    assert loose[0] == max(fixed) and loose[-1] == 20


def test_a_net_is_narrowed_once_and_its_way_in_is_fixed_and_not_loose_in_a_later_run(tmp_path):
    router = Scripted(Run((NARROW, WIDE), (), 0))
    narrowing, job = _narrowed(tmp_path, router)
    laid = router.asked[-1]
    # All of the run before is loose, as what is left unmade is asked for, with a track that
    # has come to be one with the way in.
    end = max(x for w in laid.wires for x, _ in w.points)
    moved = Wire("A", "F.Cu", 0.562, [(end, 11.3), (15, 14), (20, 11.3)])
    other = Wire("B", "F.Cu", 0.2, [(10, 10.65), (5, 10.65)])
    narrowing.route(replace(job, loose=((*laid.wires, moved, other), ())), tmp_path, "b", "open")
    assert [j.neck_down for j in router.asked] == [True, False, False]
    again = router.asked[-1]
    assert again.wires == laid.wires
    assert list(again.loose[0]) == [moved, other]


def test_a_track_may_be_routed_when_there_is_room_to_spare_nowhere(tmp_path):
    router = Scripted(Run((NARROW, WIDE), (), 0))
    narrowing, job = _narrowed(tmp_path, router)
    narrowing.held.clear()
    job = replace(job, loose=((WIDE,), ()))
    small = replace(job, outline=[(9.5, 11), (20.5, 11), (20.5, 11.6), (9.5, 11.6)],
                    edge_clearance=0.0)  # fmt: skip
    narrowing.route(small, tmp_path, "b")
    assert {x for w in router.asked[-1].wires for x, _ in w.points} >= {10, 20}
    assert not router.asked[-1].loose[0]
    # Nor is the run that lays the way in given what a run before it laid.
    assert router.asked[-2].neck_down and not router.asked[-2].loose[0]


def test_kicad_is_told_to_let_that_stretch_be_narrow_and_nothing_else(tmp_path):
    narrow = Wire("A", "F.Cu", 0.3, [(10, 11.3), (12, 11.3)])
    wide = Wire("A", "F.Cu", 0.562, [(12, 11.3), (20, 11.3)])
    _, board = _build(tmp_path, Scripted(Run((narrow, wide), (), 0)))
    (group,) = find_all(board, "group")
    members = find(group, "members")
    assert group[1] == "in to U1.3" and members is not None
    ids = {str(find(s, "uuid")[1]): float(find(s, "width")[1])  # type: ignore[index]
           for s in find_all(board, "segment")}  # fmt: skip
    assert [ids[str(m)] for m in members[1:]] == [0.496]
    said = (tmp_path / "b.kicad_dru").read_text()
    # KiCad takes the last rule that is of a track, so the group's is after the class's.
    assert said.index("(min 0.562mm)") < said.index("memberOfGroup('in to U1.3')")
    assert said.count("(rule ") == 2 and said.rstrip().endswith("(min 0.496mm)))")


def test_a_track_narrow_by_no_tight_pin_is_not_kept(tmp_path):
    # By something else on the board, 5 mm from the pin: there is no room there either.
    board = _board(1.5)
    board.track((15, 11.75), (16, 11.75), 0.2, "B", "F.Cu")
    whole = Wire("A", "F.Cu", 0.3, [(10, 11.3), (20, 11.3)])
    router = Scripted(Run((whole,), (), 0))
    built = board.build(tmp_path, "b", router=router)
    # The rest is asked for with nothing laid before it.
    assert [j.neck_down for j in router.asked] == [True, False, False]
    assert list(router.asked[1].wires) == []
    (said,) = built.tight
    assert said.narrow is None and "none was laid narrower" in str(said)
    assert "in to" not in (tmp_path / "b.kicad_dru").read_text()


def test_a_board_whose_pins_all_have_room_is_asked_for_as_it_was(tmp_path):
    router = Scripted(Run((Wire("A", "F.Cu", 0.396, [(10, 11.3), (20, 11.3)]),), (), 0))
    _build(tmp_path, router, 1)
    assert [(j.only, j.neck_down, list(j.wires)) for j in router.asked[:1]] == [
        (frozenset("A"), False, [])]  # fmt: skip
    assert not any(j.neck_down for j in router.asked)


def _router_is_there() -> bool:
    try:
        router_command()
    except RuntimeError:
        return False
    return True


@pytest.mark.skipif(not _router_is_there(), reason="Freerouting is not installed")
@pytest.mark.parametrize(("wide", "unmade"), [(0.496, 0), (0.5, 1)])
def test_the_room_said_is_what_the_router_finds(tmp_path: Path, wide, unmade):
    items = [_put(CHIP, "U1", 10, 10, _2="B", _3="A", _4="B"), _put(PAD, "J1", 20, 11.3, _1="A")]
    job = Job(items, [(0, 0), (30, 0), (30, 20), (0, 20)],
              [NetClass("Default", 0.2, 0.2), NetClass("wide", 0.2, wide)], {"wide": ["A"]},
              neck_down=False, fan_out=False)  # fmt: skip
    assert Freerouting().route(job, tmp_path, "b").unrouted == unmade
    assert bool(_found(items, wide)) == bool(unmade)


@pytest.mark.skipif(not _router_is_there(), reason="Freerouting is not installed")
def test_a_pin_with_no_room_is_reached_by_a_track_narrow_at_the_pin_alone(tmp_path: Path):
    built = _board(1.5).build(tmp_path, "b")
    assert built.routed is not None and built.routed.unmade == 0
    (said,) = built.tight
    assert said.narrow == Length(496_000) and said.past < Length(250_000)
    first, *rest = _laid(parse(built.board.read_text()))
    assert first[2] == 0.496 and rest and {w for *_, w in rest} == {0.562}
