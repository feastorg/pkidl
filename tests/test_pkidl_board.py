"""pkidl.Board.pour: a net's pour by intent, the whole board or around its pads."""

from fractions import Fraction
from typing import Any

import pytest

from pkidl.board import Board
from pkidl.circuit import Circuit
from pkidl.intent import Side
from pkidl.sexpr import find, find_all, parse
from pkidl.units import mm

PART = """(footprint "R" (at {x} {y}) (property "Reference" "{ref}")
  (pad "1" smd rect (at 0 0) (size 1 2) (layers "F.Cu") (net "VS"))
  (pad "2" smd rect (at 3 0) (size 1 1) (layers "F.Cu") (net "GND")))"""


def _outline(board: Board) -> list[tuple[float, float]]:
    zone = board.items[-1]
    pts = find(find(zone, "polygon"), "pts")  # type: ignore[arg-type]
    return [(float(p[1]), float(p[2])) for p in find_all(pts, "xy")]  # type: ignore[arg-type]


def test_a_pour_with_nothing_around_covers_the_board():
    board = Board()
    board.outline_rounded_rect(0, 0, 40, 30, 2)
    board.pour("GND", "B.Cu", solid=True)
    assert _outline(board) == [(0, 0), (40, 0), (40, 30), (0, 30)]
    assert find(board.items[-1], "layer") == ["layer", "B.Cu"]


def test_a_whole_board_pour_needs_the_outline_first():
    with pytest.raises(ValueError, match="outline"):
        Board().pour("GND", "B.Cu")


def test_a_pour_around_parts_hulls_its_nets_pads_grown_by_the_margin():
    parts = [parse(PART.format(x=10, y=10, ref="R1")), parse(PART.format(x=20, y=14, ref="R2"))]
    board = Board()
    board.pour("VS", "F.Cu", around=parts, margin=0.5)
    # Each VS pad, 1 x 2, is a 2 x 2 square grown to 3 x 3: about (10, 10) and (20, 14).
    assert sorted(_outline(board)) == sorted(
        [(8.5, 8.5), (11.5, 8.5), (21.5, 12.5), (21.5, 15.5), (18.5, 15.5), (8.5, 11.5)]
    )


def test_a_pour_around_parts_without_the_net_says_so():
    with pytest.raises(ValueError, match="no pad on net 'OUT1'"):
        Board().pour("OUT1", "F.Cu", around=[parse(PART.format(x=0, y=0, ref="R1"))])


def _with_nets() -> Board:
    """A board 40 by 30 mm with a circuit of three nets, one of them named by the board."""
    pads = {"1": "GND", "2": "VS", "3": "Net-(C2-Pad1)"}
    part = {"ref": "R1", "value": "", "footprint": "R", "pads": pads}
    board = Board(circuit=Circuit({"parts": [part], "nets": list(pads.values())}))
    board.name_nets({"Net-(C2-Pad1)": "VOUT"})
    board.outline_rounded_rect(0, 0, 40, 30, 0)
    return board


def _zones(board: Board) -> list[tuple[str, str]]:
    return [(str(find(z, "net")[1]), str(find(z, "layer")[1]))  # type: ignore[index]
            for z in find_all(board.sexpr(), "zone")]  # fmt: skip


def test_a_pour_over_the_board_is_a_statement_said_once():
    board = _with_nets()
    said = board.pour("GND", "B.Cu", priority=1, clearance=0.3)
    assert said is not None and board.statements() == (said,)
    assert str(said) == 'pour(GND, layer="B.Cu", clearance=0.3, priority=1)'
    assert said.data() == {"pour": "GND", "layer": "B.Cu", "clearance": 300_000, "priority": 1}
    assert said.source is not None and said.source.file == __file__
    # The same again, and with a default spelled out, is the same pour and one zone.
    board.pour("GND", "B.Cu", clearance=0.3, priority=1, solid=False)
    assert board.statements() == (said,) and _zones(board) == [("GND", "B.Cu")]
    assert board.conflicts() == ()


def test_a_pour_said_twice_with_other_settings_is_a_conflict():
    board = _with_nets()
    one = board.pour("GND", "B.Cu")
    two = board.pour("GND", "B.Cu", solid=True)
    board.pour("GND", "F.Cu", solid=True)  # another layer, and another net, are others
    board.pour("VS", "B.Cu", priority=1)
    assert one is not None and two is not None
    assert [str(c) for c in board.conflicts()] == [
        f"the board: pour of GND on B.Cu is plain ({one.source}) and solid=True ({two.source})"
    ]


def test_a_pour_kept_whole_says_so_and_is_the_only_one_its_layer_is_kept_for():
    board = _with_nets()
    ground = board.pour("GND", "B.Cu", whole=True)
    assert ground is not None and str(ground) == 'pour(GND, layer="B.Cu", whole=True)'
    assert ground.data() == {"pour": "GND", "layer": "B.Cu", "whole": True}
    plain = _with_nets()
    plain.pour("GND", "B.Cu")
    assert board.items == plain.items  # it is the same zone
    board.pour("VOUT", "F.Cu", whole=True)
    assert board.conflicts() == ()
    vs = board.pour("VS", "B.Cu", whole=True, priority=1)
    assert vs is not None
    assert [str(c) for c in board.conflicts()] == [
        f"the board: the pour B.Cu is kept whole for is GND ({ground.source}) and VS ({vs.source})"
    ]
    with pytest.raises(TypeError, match="whole= 1 is not True or False"):
        board.pour("GND", "B.Cu", whole=1)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="whole= keeps a layer"):
        board.pour("GND", "B.Cu", around=[], whole=True)


def test_a_pour_is_of_a_net_of_the_circuit_by_either_of_its_names():
    board = _with_nets()
    with pytest.raises(LookupError, match="no net 'GDN'"):
        board.pour("GDN", "B.Cu")
    with pytest.raises(LookupError, match="no net 'GDN'"):
        board.pour("GDN", "B.Cu", around=[parse(PART.format(x=10, y=10, ref="R1"))])
    assert board.statements() == () and _zones(board) == []
    by_name, by_net = board.pour("VOUT", "F.Cu"), board.pour(board.circuit.net("VOUT"), "F.Cu")
    # The zone is on the net as the circuit, and so each pad, has it.
    assert by_name == by_net and _zones(board) == [("Net-(C2-Pad1)", "F.Cu")]


@pytest.mark.parametrize("layer", ["B.CU", "In1.Cu", "F.SilkS"])
def test_a_pour_is_on_a_face_of_the_board(layer):
    board = _with_nets()
    for around in (None, [parse(PART.format(x=10, y=10, ref="R1"))]):
        with pytest.raises(ValueError, match=f'"{layer}" is not a layer of the board'):
            board.pour("GND", layer, around=around)
    assert _zones(board) == []


def test_a_pour_added_from_another_board_is_drawn():
    said = _with_nets().pour("GND", "B.Cu", clearance=0.3)
    assert said is not None
    board, bare = _with_nets(), Board()
    assert board.add(said) == (said,)
    board.add(said)
    assert _zones(board) == [("GND", "B.Cu")]
    with pytest.raises(ValueError, match="outline"):
        bare.add(said)
    assert bare.statements() == ()


def test_a_pour_from_another_board_is_on_the_net_as_this_one_has_it():
    other = Board()  # no circuit: any name is a net
    other.outline_rounded_rect(0, 0, 10, 10, 0)
    named, unknown = other.pour("VOUT", "F.Cu"), other.pour("GDN", "B.Cu")
    assert named is not None and unknown is not None
    board = _with_nets()
    board.add(named)
    assert _zones(board) == [("Net-(C2-Pad1)", "F.Cu")]
    # Said here as well, it is the same pour.
    board.pour("VOUT", "F.Cu")
    assert len(board.statements()) == 1 and len(_zones(board)) == 1
    # One of a net this board has not got is refused, and nothing said with it is kept.
    ground = _with_nets().pour("GND", "B.Cu")
    assert ground is not None
    with pytest.raises(LookupError, match="no net 'GDN'"):
        board.add(ground, unknown)
    assert len(board.statements()) == 1 and len(_zones(board)) == 1


def test_everything_a_pour_says_is_in_its_zone():
    said = {"clearance": 0.3, "min_thickness": 0.4, "thermal_gap": 0.6, "thermal_bridge": 0.7,
            "priority": 2}  # fmt: skip
    poured, drawn = _with_nets(), _with_nets()
    for solid in (True, False):
        poured.pour("GND", "F.Cu" if solid else "B.Cu", **said, solid=solid)
        drawn.zone("GND", "F.Cu" if solid else "B.Cu", [(0, 0), (40, 0), (40, 30), (0, 30)],
                   **said, solid=solid)  # fmt: skip
    assert poured.items == drawn.items


@pytest.mark.parametrize("value", [-0.1, float("nan"), 0.3 * mm, "0.3"])
def test_a_pour_takes_its_lengths_as_millimetres(value):
    board = _with_nets()
    for key in ("clearance", "min_thickness", "thermal_gap", "thermal_bridge"):
        with pytest.raises(ValueError, match=f"{key}= .* is not a number of millimetres"):
            board.pour("GND", "B.Cu", **{key: value})
    for key in ("min_thickness", "thermal_bridge"):  # these are not the rules' to give
        unsaid: dict[str, Any] = {key: None}
        with pytest.raises(ValueError, match=f"{key}= None is not a number of millimetres"):
            board.pour("GND", "B.Cu", **unsaid)
    assert board.statements() == () and _zones(board) == []
    for number in (0, 1, 0.3, Fraction(3, 10)):
        board.pour("GND", "B.Cu", min_thickness=number)


def test_a_pour_around_parts_is_drawn_and_is_no_statement():
    board = _with_nets()
    parts = [parse(PART.format(x=10, y=10, ref="R1"))]
    assert board.pour("VS", "F.Cu", around=parts) is None
    assert board.statements() == () and _zones(board) == [("VS", "F.Cu")]


@pytest.mark.parametrize(
    ("tented", "front", "back"),
    [
        (True, "yes", "yes"),
        (False, "no", "no"),
        ("front", "yes", "no"),
        (Side.BACK, "no", "yes"),
    ],
)
def test_a_via_says_each_face_its_mask_covers(tented, front, back):
    # Face by face: KiCad 10 passes over a via's `(tenting none)`.
    board = Board()
    board.via((5, 5), 2.0, 1.0, "", tented=tented)
    said = [[str(v) for v in face] for face in find(board.items[-1], "tenting")[1:]]  # type: ignore[index]
    assert said == [["front", front], ["back", back]]


def test_a_via_that_does_not_say_is_left_to_the_boards_default():
    board = Board()
    board.via((5, 5), 2.0, 1.0, "")
    assert find(board.items[-1], "tenting") is None


@pytest.mark.parametrize("tented", ["top", 1, 0])
def test_a_via_tented_as_nothing_there_is_says_so(tented):
    with pytest.raises(ValueError, match=f"tented= {tented!r} is not"):
        Board().via((5, 5), 2.0, 1.0, "", tented=tented)


def test_an_outline_with_no_radius_has_square_corners_and_no_arcs():
    board = Board()
    board.outline_rounded_rect(0, 0, 70, 30, 0)
    assert [str(item[0]) for item in board.items] == ["gr_line"] * 4
    edge = board.edge()
    assert edge is not None and edge.area == 70 * 30


def test_a_stitch_is_a_statement_said_once_with_5_mm_where_nothing_says():
    board = _with_nets()
    said = board.stitch("GND")
    assert board.stitch("GND", every="5mm") == said and board.statements() == (said,)
    assert str(said) == "stitch(GND)" and str(board.stitch("VS", every=2 * mm)) == (
        "stitch(VS, every=2 mm)"
    )
    assert said.data() == {"stitch": "GND", "every": 5_000_000}
    assert said.source is not None and said.source.file == __file__
    other = board.stitch("GND", every=3 * mm)
    assert [str(c) for c in board.conflicts()] == [
        "the board: distance between the vias that stitch GND is "
        f"5 mm ({said.source}) and 3 mm ({other.source})"
    ]


def test_a_stitch_is_of_a_net_of_the_circuit_and_every_is_a_length():
    board = _with_nets()
    with pytest.raises(LookupError, match="no net 'GDN'"):
        board.stitch("GDN")
    with pytest.raises(TypeError, match="has no unit"):
        board.stitch("GND", every=5)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="is not a distance between vias"):
        board.stitch("GND", every=0 * mm)
    assert board.statements() == ()
    other = Board()  # no circuit: its net has only the name it was given
    board.add(other.stitch("VOUT"))
    (said,) = board.statements()
    assert said.data()["stitch"] == "Net-(C2-Pad1)"
    assert board.stitch("VOUT") == said


def test_a_stitch_of_a_net_not_poured_on_both_faces_is_a_problem_with_its_line():
    board = Board()
    board.outline_rounded_rect(0, 0, 40, 30, 0)
    said = board.stitch("GND")

    def ours() -> list[str]:
        return [str(p) for p in board.solve().problems]

    assert ours() == [
        "stitch(GND): GND has no pour on F.Cu or B.Cu to stitch: say "
        f'board.pour("GND", layer="F.Cu") and board.pour("GND", layer="B.Cu") ({said.source})'
    ]
    board.pour("VS", "F.Cu")
    board.pour("GND", "B.Cu")
    assert ours() == [
        "stitch(GND): GND has no pour on F.Cu to stitch: say "
        f'board.pour("GND", layer="F.Cu") ({said.source})'
    ]
    # A pour may be said after, and one around parts is a pour.
    board.pour("GND", "F.Cu", around=[parse(PART.format(x=10, y=10, ref="R1"))])
    assert ours() == []
