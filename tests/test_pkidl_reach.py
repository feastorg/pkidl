"""pkidl.reach: whether a path's track can come to each pin the path goes to."""

from dataclasses import dataclass, field
from pathlib import Path

import pytest

from pkidl import A, Board, Edge, mm
from pkidl.circuit import Circuit
from pkidl.footprint import Placement, place
from pkidl.intent import rules
from pkidl.project import NetClass
from pkidl.reach import tight
from pkidl.route import Freerouting, router_command
from pkidl.routing import Job, Run
from pkidl.sexpr import Node, parse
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
            tight(items, {"A": Length(round(wide * 1e6))}, {"A": {pin}}, said, 0.25)]  # fmt: skip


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
    """A router that lays what it is told to and keeps what it was asked."""

    run: Run = Run((), ())
    asked: list[Job] = field(default_factory=list)

    def route(self, job: Job, outdir: Path, name: str, stage: str = "") -> Run:
        self.asked.append(job)
        return self.run


def test_a_build_says_each_pin_its_path_is_too_wide_for_and_nothing_where_all_fit(tmp_path):
    (said,) = _board(1.5).build(tmp_path / "a", "b", router=Scripted()).tight
    assert (said.pin, said.net, said.wide.mm, said.most.mm) == ("U1.3", "A", 0.562, 0.496)
    assert _board(1).build(tmp_path / "b", "b", router=Scripted()).tight == ()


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
