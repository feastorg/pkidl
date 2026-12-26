"""pkidl's staged routing: what each stage asks of a router, and what comes of the runs.

The router here hands back what a test scripts for it and records what it was asked:
the stages are told apart from the engine. ``tests/test_pkidl_route.py`` runs the real
one.
"""

from dataclasses import replace

import pytest

from pkidl.board import Board
from pkidl.dsn import Via, Wire
from pkidl.fill import Cut
from pkidl.project import NetClass
from pkidl.routing import (
    AVOID,
    JOINS,
    TURNS,
    Job,
    Routed,
    Run,
    Sparing,
    _less,
    lay,
    opened,
    path_first,
    poured,
    relieved,
    staged,
)
from pkidl.sexpr import find, find_all, parse

FOOTPRINT = """(footprint "R" (at {x} 10) (property "Reference" "{ref}")
  (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") (net "A"))
  (pad "2" smd rect (at 2 0) (size 1 1) (layers "F.Cu") (net "HV"))
  (pad "3" smd rect (at 4 0) (size 1 1) (layers "F.Cu") (net "GND"))
  (pad "4" smd rect (at 6 0) (size 1 1) (layers "F.Cu") (net ""))
  (pad "5" smd rect (at 8 0) (size 1 1) (layers "F.Cu")))"""
FOOTPRINTS = [parse(FOOTPRINT.format(x=x, ref=ref)) for x, ref in ((10, "R1"), (25, "R2"))]
OUTLINE = [(0.0, 0.0), (40.0, 0.0), (40.0, 30.0), (0.0, 30.0)]
ONE_CLASS = [NetClass("Default", 0.2, 0.5)]
CLASSES = [*ONE_CLASS, NetClass("HV", 1.25, 3.0), NetClass("Motor", 0.5, 2.0)]
MEMBERS = {"HV": ["HV"], "Motor": ["M+"]}
GAPS = {("HV", "Default"): 3.0}

VIA = "Via[0-1]_800:400_um"
AUTHORED = Wire("HV", "F.Cu", 3.0, [(12.0, 10.0), (12.0, 14.0)])
THERMAL = Via("GND", VIA, (14.0, 12.0))
STITCH = Via("HV", VIA, (12.0, 14.0))
KEEPOUT = ("F.Cu", [(30.0, 1.0), (38.0, 1.0), (38.0, 5.0), (30.0, 5.0)])
HV_POUR = ("HV", "F.Cu", [(1.0, 20.0), (20.0, 20.0), (20.0, 29.0), (1.0, 29.0)])
GND_POUR = ("GND", "B.Cu", [(1.0, 1.0), (39.0, 1.0), (39.0, 29.0), (1.0, 29.0)])

HV_ROUTE = Wire("HV", "F.Cu", 3.0, [(12.0, 10.0), (27.0, 10.0)])
A_ROUTE = Wire("A", "F.Cu", 0.5, [(10.0, 10.0), (10.0, 8.0), (25.0, 8.0), (25.0, 10.0)])
GND_ROUTE = Wire("GND", "B.Cu", 0.5, [(14.0, 10.0), (29.0, 10.0)])
A_VIA = Via("A", VIA, (10.0, 8.0))


class Scripted:
    """A router that hands back the run scripted for a stage and records each job."""

    def __init__(self, **runs: Run):
        self.runs = runs
        self.asked: list[tuple[str, Job]] = []
        self.where: list[tuple[object, str]] = []

    def route(self, job, outdir, name, stage=""):
        self.asked.append((stage, job))
        self.where.append((outdir, name))
        return self.runs.get(stage or "rest", Run((), ()))


def job(classes=CLASSES, **said) -> Job:
    return Job(FOOTPRINTS, OUTLINE, classes, MEMBERS, edge_clearance=0.4, **said)


def how(j: Job) -> tuple[bool, bool, bool]:
    return j.neck_down, j.cross_planes, j.quick


def test_a_board_with_one_class_and_no_planes_is_routed_in_one_run(tmp_path):
    router = Scripted(rest=Run((A_ROUTE, HV_ROUTE), (A_VIA,), 0))
    whole = job(ONE_CLASS, wires=[AUTHORED], vias=[THERMAL], keepouts=[KEEPOUT],
                class_clearances=GAPS)  # fmt: skip
    routed = staged(router, whole, tmp_path, "b")
    assert router.asked == [("", whole)]
    assert router.where == [(tmp_path, "b")]
    assert how(router.asked[0][1]) == (True, True, False)
    assert routed == Routed(
        (A_ROUTE, HV_ROUTE, AUTHORED), (A_VIA,), (("", Run((A_ROUTE, HV_ROUTE), (A_VIA,), 0)),)
    )


def test_the_nets_of_every_class_but_the_first_are_routed_first_alone_and_not_necked(tmp_path):
    router = Scripted()
    whole = job(wires=[AUTHORED], vias=[THERMAL], keepouts=[KEEPOUT], class_clearances=GAPS)
    staged(router, whole, tmp_path, "b")
    assert [stage for stage, _ in router.asked] == ["power", ""]
    assert router.where == [(tmp_path, "b")] * 2
    _, power = router.asked[0]
    assert power.only == {"HV", "M+"}
    assert how(power) == (False, True, False)
    # The clearances between classes are the second stage's, from this one's copper.
    assert power.class_clearances is None
    assert (list(power.wires), list(power.vias)) == ([AUTHORED], [THERMAL])
    assert (list(power.keepouts), list(power.planes)) == ([KEEPOUT], [])
    # The board is the one that was given.
    assert power.footprints is FOOTPRINTS
    assert (power.outline, power.netclasses, power.members) == (OUTLINE, CLASSES, MEMBERS)
    assert power.edge_clearance == 0.4


def test_the_first_classes_nets_wait_for_the_second_stage_though_named(tmp_path):
    router = Scripted()
    named = {"Default": ["A"], **MEMBERS}
    staged(router, Job(FOOTPRINTS, OUTLINE, CLASSES, named), tmp_path, "b")
    assert router.asked[0][1].only == {"HV", "M+"}
    router = Scripted()
    staged(router, Job(FOOTPRINTS, OUTLINE, CLASSES, {"Default": ["A"]}), tmp_path, "b")
    assert [stage for stage, _ in router.asked] == [""]


def test_a_class_with_no_nets_on_the_board_makes_no_first_stage(tmp_path):
    router = Scripted()
    staged(router, Job(FOOTPRINTS, OUTLINE, CLASSES, {}), tmp_path, "b")
    assert [stage for stage, _ in router.asked] == [""]


def test_the_rest_is_routed_around_the_first_stages_copper(tmp_path):
    """The first stage's wires and vias are fixed for the second, with what was there
    before routing and did not come back: each once."""
    back = Wire("HV", "F.Cu", 3.0, [(12.0, 14.0), (12.0, 10.0)])  # AUTHORED, handed back
    made = Via("HV", VIA, (27.0, 10.0))  # one the first stage put in
    router = Scripted(power=Run((HV_ROUTE, back), (STITCH, made), 0))
    other = Wire("GND", "B.Cu", 0.5, [(14.0, 10.0), (14.0, 12.0)])
    whole = job(wires=[AUTHORED, other], vias=[STITCH, THERMAL], keepouts=[KEEPOUT],
                class_clearances=GAPS)  # fmt: skip
    staged(router, whole, tmp_path, "b")
    _, rest = router.asked[1]
    assert rest.only is None
    assert how(rest) == (True, True, False)
    assert list(rest.wires) == [HV_ROUTE, back, other]
    assert list(rest.vias) == [STITCH, made, THERMAL]
    assert rest.class_clearances == GAPS
    assert (list(rest.keepouts), list(rest.planes)) == ([KEEPOUT], [])


def test_what_was_routed_is_each_stages_copper_once(tmp_path):
    first = Run((HV_ROUTE,), (STITCH,), 0)
    # The second run hands back every net, the first stage's copper among it.
    second = Run((HV_ROUTE, A_ROUTE), (STITCH, A_VIA), 1)
    router = Scripted(power=first, rest=second)
    routed = staged(router, job(wires=[AUTHORED], vias=[STITCH]), tmp_path, "b")
    assert routed.wires == (HV_ROUTE, A_ROUTE, AUTHORED)
    assert routed.vias == (STITCH, A_VIA)
    assert routed.runs == (("power", first), ("", second))


def test_an_authored_wire_the_router_hands_back_is_kept_once(tmp_path):
    """The router rounds a fixed wire to 0.1 um and may reverse it: it is still the same
    wire. One it does not hand back is still on the board."""
    authored = [Wire("HV", "F.Cu", 1.4, [(181.47070000001, 82.1), (191.30070000002, 82.1)]),
                Wire("HV", "F.Cu", 1.4, [(10.0, 10.0), (20.0, 10.0)])]  # fmt: skip
    back = Wire("HV", "F.Cu", 1.4, [(191.3007, 82.1), (181.4707, 82.1)])
    router = Scripted(rest=Run((back,), ()))
    routed = staged(router, job(ONE_CLASS, wires=authored), tmp_path, "b")
    assert routed.wires == (back, authored[1])


@pytest.mark.parametrize(
    ("change", "kept"),
    [
        ({"net": "A"}, True),  # another net's copper over the same ground
        ({"layer": "B.Cu"}, True),  # the other side of the board
        ({"points": [(12.0, 10.0), (12.0, 14.001)]}, True),  # a micrometre longer
        ({"points": [(12.0, 10.0), (12.0, 14.0004)]}, False),  # the same to the micrometre
        ({"points": [(12.0, 10.0), (12.0, 12.0), (12.0, 14.0)]}, True),  # in two pieces
        ({"width": 1.0}, False),  # the router's width for it
    ],
)
def test_a_wire_is_the_same_wire_by_its_net_layer_and_ends(tmp_path, change, kept):
    back = Wire(**{"net": "HV", "layer": "F.Cu", "width": 3.0, "points": AUTHORED.points} | change)
    router = Scripted(rest=Run((back,), ()))
    routed = staged(router, job(ONE_CLASS, wires=[AUTHORED]), tmp_path, "b")
    assert routed.wires == ((back, AUTHORED) if kept else (back,))


def test_a_wire_of_several_segments_is_handed_back_when_all_of_them_are(tmp_path):
    bend = Wire("HV", "F.Cu", 3.0, [(12.0, 10.0), (12.0, 14.0), (16.0, 14.0)])
    halves = (Wire("HV", "F.Cu", 3.0, [(12.0, 10.0), (12.0, 14.0)]),
              Wire("HV", "F.Cu", 3.0, [(16.0, 14.0), (12.0, 14.0)]))  # fmt: skip
    for back, kept in ((halves, False), (halves[:1], True)):
        router = Scripted(rest=Run(back, ()))
        routed = staged(router, job(ONE_CLASS, wires=[bend]), tmp_path, "b")
        assert routed.wires == ((*back, bend) if kept else back)


def test_until_the_last_stage_every_other_net_keeps_out_of_a_plane(tmp_path):
    router = Scripted()
    whole = job(keepouts=[KEEPOUT], planes=[GND_POUR, HV_POUR], class_clearances=GAPS)
    staged(router, whole, tmp_path, "b")
    assert [stage for stage, _ in router.asked] == ["power", "", "cross"]
    _, power = router.asked[0]
    # A plane makes its net one the router connects: only the power nets' pours are
    # planes in their stage, and the others are kept out of like any keepout.
    assert list(power.planes) == [HV_POUR]
    assert list(power.keepouts) == [KEEPOUT, GND_POUR[1:]]
    assert how(power) == (False, False, False)
    _, rest = router.asked[1]
    assert list(rest.planes) == [GND_POUR, HV_POUR]
    assert list(rest.keepouts) == [KEEPOUT]
    assert how(rest) == (True, False, True)


def test_what_is_left_may_cross_a_signal_nets_pour_and_never_a_power_nets(tmp_path):
    second = Run((HV_ROUTE, A_ROUTE), (STITCH, A_VIA), 1)
    router = Scripted(rest=second)
    whole = job(wires=[AUTHORED], keepouts=[KEEPOUT], planes=[GND_POUR, HV_POUR],
                class_clearances=GAPS)  # fmt: skip
    staged(router, whole, tmp_path, "b")
    assert router.where == [(tmp_path, "b")] * 3
    _, cross = router.asked[2]
    # The nets the board's pads are on, but for the power nets. A pad on no net is on none.
    assert cross.only == {"A", "GND"}
    assert list(cross.planes) == [GND_POUR]
    assert list(cross.keepouts) == [KEEPOUT, HV_POUR[1:]]
    assert how(cross) == (True, True, True)
    assert cross.class_clearances == GAPS
    # Everything routed so far is fixed.
    assert list(cross.wires) == [HV_ROUTE, A_ROUTE, AUTHORED]
    assert list(cross.vias) == [STITCH, A_VIA]


def test_the_last_stage_hands_back_the_signal_nets_and_the_power_nets_carry_forward(tmp_path):
    second = Run((HV_ROUTE, A_ROUTE), (STITCH, A_VIA), 1)
    longer = Wire("A", "B.Cu", 0.5, [(10.0, 10.0), (25.0, 10.0)])
    third = Run((longer, GND_ROUTE), (THERMAL,), 0)
    router = Scripted(rest=second, cross=third)
    routed = staged(router, job(wires=[AUTHORED], planes=[GND_POUR]), tmp_path, "b")
    assert routed.wires == (longer, GND_ROUTE, HV_ROUTE, AUTHORED)
    assert routed.vias == (THERMAL, STITCH)
    assert routed.runs == (("power", Run((), ())), ("", second), ("cross", third))


def test_a_board_with_planes_and_one_class_is_routed_then_crossed(tmp_path):
    router = Scripted()
    staged(router, job(ONE_CLASS, planes=[GND_POUR]), tmp_path, "b")
    assert [(stage, how(j)) for stage, j in router.asked] == [
        ("", (True, False, True)),
        ("cross", (True, True, True)),
    ]
    assert router.asked[1][1].only == {"A", "HV", "GND"}


def test_each_stage_says_which_nets_and_how_and_necks_only_where_the_job_lets_it(tmp_path):
    asked = dict(only=frozenset({"A"}), neck_down=False, cross_planes=False, quick=True)
    router = Scripted()
    staged(router, job(**asked), tmp_path, "b")
    assert [(j.only, how(j)) for _, j in router.asked] == [
        ({"HV", "M+"}, (False, True, False)),
        (None, (False, True, False)),
    ]
    router = Scripted()
    staged(router, job(planes=[GND_POUR], neck_down=False, cross_planes=False), tmp_path, "b")
    assert [how(j) for _, j in router.asked] == [
        (False, False, False),
        (False, False, True),
        (False, True, True),
    ]
    # A job that lets a track neck has it neck in every stage but the power one.
    router = Scripted()
    staged(router, job(planes=[GND_POUR]), tmp_path, "b")
    assert [j.neck_down for _, j in router.asked] == [False, True, True]


def test_what_was_routed_is_laid_as_a_track_a_segment_and_its_vias():
    board = Board()
    lay(
        board,
        Routed(
            (A_ROUTE, HV_ROUTE, GND_ROUTE),
            (A_VIA, Via("HV", "Via[0-1]_1000:500_um", (27, 10))),
            (),
        ),
    )
    drawn = board.sexpr()

    def said(node, *keys):
        return tuple(" ".join(str(v) for v in find(node, k)[1:]) for k in keys)  # type: ignore[index]

    tracks = [said(s, "start", "end", "width", "layer", "net") for s in find_all(drawn, "segment")]
    assert tracks == [
        ("10 10", "10 8", "0.5", "F.Cu", "A"),
        ("10 8", "25 8", "0.5", "F.Cu", "A"),
        ("25 8", "25 10", "0.5", "F.Cu", "A"),
        ("12 10", "27 10", "3", "F.Cu", "HV"),
        ("14 10", "29 10", "0.5", "B.Cu", "GND"),
    ]  # fmt: skip
    assert [said(v, "at", "size", "drill", "net") for v in find_all(drawn, "via")] == [
        ("10 8", "0.8", "0.4", "A"),
        ("27 10", "1", "0.5", "HV"),
    ]


class InTurn:
    """A router that hands back the next of its runs each time it is asked, and a check
    that says the next of what it was told is cut off."""

    def __init__(self, runs, cuts):
        self.runs, self.cuts = list(runs), list(cuts)
        self.asked: list[tuple[str, Job]] = []
        self.checked: list[tuple[tuple[Wire, ...], tuple[Via, ...]]] = []

    def route(self, job, outdir, name, stage=""):
        self.asked.append((stage, job))
        return self.runs.pop(0)

    def cut(self, wires, vias):
        self.checked.append((tuple(wires), tuple(vias)))
        return self.cuts.pop(0)


STRANDED = Cut("GND", ("C5.2",), "B.Cu", ("A",))
STARVED = Cut("GND", ("C6.1",), seen="Thermal relief connection to zone incomplete")


def test_a_board_routed_with_its_pours_known_and_nothing_cut_off_is_routed_once(tmp_path):
    first = Run((A_ROUTE, HV_ROUTE), (A_VIA,), 0)
    router = InTurn([first], [[]])
    whole = job(ONE_CLASS, planes=[GND_POUR], neck_down=False, fan_out=False)
    routed = poured(router, whole, tmp_path, "b", router.cut)
    # One run: the pour known and free to be crossed, without the optimising passes.
    ((stage, asked),) = router.asked
    assert stage == "poured" and asked.planes == [GND_POUR]
    assert (asked.cross_planes, asked.quick, asked.neck_down, asked.fan_out) == (
        True, True, False, False,
    )  # fmt: skip
    # The check was asked about what that run proposed, and found nothing.
    assert router.checked == [((A_ROUTE, HV_ROUTE), (A_VIA,))]
    assert routed == Routed((A_ROUTE, HV_ROUTE), (A_VIA,), (("poured", first),))


def test_a_net_whose_pour_is_left_in_pieces_is_routed_again_by_tracks(tmp_path):
    first, again = Run((A_ROUTE,), (), 0), Run((A_ROUTE, GND_ROUTE), (A_VIA,), 0)
    router = InTurn([first, again], [[STRANDED], [STARVED]])
    routed = poured(router, job(ONE_CLASS, planes=[GND_POUR]), tmp_path, "b", router.cut)
    # The second run has no plane: ground is a net like any other, routed as on a
    # board with no pour, and what it proposes is the routing.
    assert [(stage, list(j.planes)) for stage, j in router.asked] == [
        ("poured", [GND_POUR]),
        ("", []),
    ]
    assert routed.wires == (A_ROUTE, GND_ROUTE) and routed.vias == (A_VIA,)
    assert routed.runs == (("poured", first), ("", again))
    # What was cut off is said. The pour is still drawn on the board routed again, round
    # the tracks that carry its net, so that board is checked as the first was, and what
    # the check finds of it is said apart: it is of the board that stands.
    assert routed.cut == (STRANDED,) and routed.left == (STARVED,)
    assert router.checked == [((A_ROUTE,), ()), ((A_ROUTE, GND_ROUTE), (A_VIA,))]


def test_only_the_net_that_was_cut_off_gives_up_its_pour(tmp_path):
    runs = [Run((A_ROUTE,), (), 0), Run((A_ROUTE, GND_ROUTE), (), 0)]
    router = InTurn(runs, [[STRANDED], []])
    routed = poured(router, job(planes=[GND_POUR, HV_POUR]), tmp_path, "b", router.cut)
    # The other pour is still known the second time, and that run stands.
    assert [(stage, list(j.planes)) for stage, j in router.asked] == [
        ("poured", [GND_POUR, HV_POUR]),
        ("poured-2", [HV_POUR]),
    ]
    assert routed.wires == (A_ROUTE, GND_ROUTE) and routed.cut == (STRANDED,)
    # That run was checked with its pour and found whole: nothing is left to say of it.
    assert routed.left == () and len(router.checked) == 2
    # Each run has its own name, and so its own files.
    assert [stage for stage, _ in routed.runs] == ["poured", "poured-2"]


def test_a_run_with_the_pours_known_that_leaves_a_connection_unmade_is_not_kept(tmp_path):
    first, again = Run((A_ROUTE,), (), 2), Run((A_ROUTE, GND_ROUTE), (), 0)
    router = InTurn([first, again], [[], []])
    routed = poured(router, job(ONE_CLASS, planes=[GND_POUR]), tmp_path, "b", router.cut)
    assert [stage for stage, _ in router.asked] == ["poured", ""]
    assert routed.wires == (A_ROUTE, GND_ROUTE) and routed.cut == () and routed.left == ()
    # A router that does not say what it left unmade is taken at the check's word.
    router = InTurn([Run((A_ROUTE,), (), None)], [[]])
    routed = poured(router, job(ONE_CLASS, planes=[GND_POUR]), tmp_path, "b", router.cut)
    assert [stage for stage, _ in router.asked] == ["poured"]


def test_a_board_with_no_pour_is_routed_in_its_stages(tmp_path):
    router = InTurn([Run((A_ROUTE,), (), 0)], [])
    routed = poured(router, job(ONE_CLASS), tmp_path, "b", router.cut)
    assert [stage for stage, _ in router.asked] == [""] and router.checked == []
    assert routed == staged(InTurn([Run((A_ROUTE,), (), 0)], []), job(ONE_CLASS), tmp_path, "b")


def test_a_net_cut_off_again_with_no_pour_of_its_own_left_ends_the_pours(tmp_path):
    # Ground loses its pour after the first run and is reported cut off again after
    # the second, where only the other net's pour is known: there is nothing of
    # ground's left to give up, so every pour goes and the board is routed plainly.
    runs = [Run((A_ROUTE,), (), 0), Run((A_ROUTE,), (), 0), Run((HV_ROUTE,), (), 0),
            Run((A_ROUTE, HV_ROUTE, GND_ROUTE), (), 0)]  # fmt: skip
    router = InTurn(runs, [[STRANDED], [STRANDED], []])
    routed = poured(router, job(planes=[GND_POUR, HV_POUR]), tmp_path, "b", router.cut)
    assert [(stage, [net for net, _, _ in j.planes]) for stage, j in router.asked] == [
        ("poured", ["GND", "HV"]),
        ("poured-2", ["HV"]),
        ("power", []),
        ("", []),
    ]
    assert routed.cut == (STRANDED, STRANDED) and GND_ROUTE in routed.wires


def test_a_connection_left_unmade_with_nothing_cut_off_ends_every_pour(tmp_path):
    runs = [Run((A_ROUTE,), (), 1), Run((A_ROUTE, GND_ROUTE), (), 0)]
    router = InTurn(runs, [[], []])
    poured(router, job(ONE_CLASS, planes=[GND_POUR, HV_POUR]), tmp_path, "b", router.cut)
    assert [(stage, len(j.planes)) for stage, j in router.asked] == [("poured", 2), ("", 0)]


def test_copper_the_job_came_with_is_kept_where_the_run_with_pours_stands(tmp_path):
    router = InTurn([Run((A_ROUTE,), (), 0)], [[]])
    whole = job(ONE_CLASS, planes=[GND_POUR], wires=[AUTHORED])
    assert poured(router, whole, tmp_path, "b", router.cut).wires == (A_ROUTE, AUTHORED)


class Mending(InTurn):
    """An ``InTurn`` that says as well how the pours stand, the next of what it was told
    each time, and keeps what it was asked and the pads each check was asked with."""

    def __init__(self, runs, cuts, stands):
        super().__init__(runs, cuts)
        self.stands, self.stood, self.off = list(stands), [], []

    def cut(self, wires, vias, off=()):
        self.off.append(tuple(off))
        return super().cut(wires, vias)

    def refill(self, wires, vias, off):
        self.stood.append((tuple(wires), tuple(vias), tuple(off)))
        stood = self.stands.pop(0)
        return stood if len(stood) == 4 else (*stood, [])


APART = Cut("GND", ("C5.2",))  # no pour reaches it
ISLAND = Cut("GND", ("R1.3", "R2.3"), "B.Cu", ("A",))  # two pads on a piece apart
# The pours as they fill round what was routed, where a track can end in them.
GND_LAND = ("GND", "B.Cu", [(1.5, 1.5), (38.5, 1.5), (38.5, 28.5), (1.5, 28.5)])
HV_LAND = ("HV", "F.Cu", [(1.5, 20.5), (19.5, 20.5), (19.5, 28.5), (1.5, 28.5)])
# The footprints with a pad of ground on no net: one of two that a piece apart joins.
ONE_SHOWN = [parse(FOOTPRINT.format(x=10, ref="R1").replace('(net "GND")', '(net "")')),
             FOOTPRINTS[1]]  # fmt: skip
JOINING = Wire("GND", "F.Cu", 0.5, [(14.0, 10.0), (14.0, 13.0), (16.0, 13.0)])
DOWN = Via("GND", VIA, (16.0, 13.0))
OFF_C5 = ("C5.2 is taken off the pour of GND, which joins it to nothing: a track joins it "
          "to the rest of GND")  # fmt: skip


def test_a_run_that_leaves_nothing_cut_off_is_not_asked_how_its_pours_stand(tmp_path):
    first = Run((A_ROUTE, HV_ROUTE), (A_VIA,), 0)
    router = Mending([first], [[]], [])
    whole = job(ONE_CLASS, planes=[GND_POUR])
    routed = poured(router, whole, tmp_path, "b", router.cut, router.refill)
    assert [stage for stage, _ in router.asked] == ["poured"]
    assert router.stood == [] and router.off == [()]
    # As it is with no such question to ask.
    assert routed == Routed((A_ROUTE, HV_ROUTE), (A_VIA,), (("poured", first),))
    plain = InTurn([first], [[]])
    assert routed == poured(plain, whole, tmp_path, "b", plain.cut)


def test_a_pad_cut_off_is_joined_by_a_track_and_the_pour_kept(tmp_path):
    first, join = Run((A_ROUTE,), (A_VIA,), 0), Run((JOINING,), (DOWN,), 0)
    router = Mending([first, join], [[APART], []], [({"C5.2": "GND"}, [GND_LAND], FOOTPRINTS)])
    whole = job(ONE_CLASS, planes=[GND_POUR], wires=[AUTHORED], keepouts=[KEEPOUT])
    routed = poured(router, whole, tmp_path, "b", router.cut, router.refill)
    # One run more, named for the run it mends: no net gives up its pour.
    assert [stage for stage, _ in router.asked] == ["poured", "poured-join"]
    # It was asked how the pours stand with the first run's copper laid, and routes
    # ground alone, that copper fixed, with the pour as it stands for its plane.
    assert router.stood == [((A_ROUTE,), (A_VIA,), ())]
    _, asked = router.asked[1]
    assert asked.only == {"GND"} and list(asked.planes) == [GND_LAND]
    assert asked.footprints is FOOTPRINTS
    assert (list(asked.wires), list(asked.vias)) == ([A_ROUTE, AUTHORED], [A_VIA])
    assert list(asked.keepouts) == [KEEPOUT]
    assert (asked.cross_planes, asked.quick) == (True, True)
    # What it laid was checked with the pad off its pour, and found whole.
    assert router.checked == [((A_ROUTE,), (A_VIA,)), ((JOINING, A_ROUTE), (DOWN, A_VIA))]
    assert router.off == [(), ("C5.2",)]
    assert routed == Routed(
        (JOINING, A_ROUTE, AUTHORED),
        (DOWN, A_VIA),
        (("poured", first), ("poured-join", join)),
        (APART,),
        unjoined=(OFF_C5,),
        joined=("GND keeps its pour: 5 mm of track on F.Cu and 1 via join what was cut off "
                "to the rest of GND",),
        taken_off=("C5.2",),
    )  # fmt: skip


@pytest.mark.parametrize(
    "join",
    [
        Run((), (), 0),  # nothing laid
        Run((), (), 1),
        Run((), (), None),
    ],
)
def test_a_join_that_is_not_laid_leaves_the_net_to_give_up_its_pour_as_before(tmp_path, join):
    first, again = Run((A_ROUTE,), (), 0), Run((A_ROUTE, GND_ROUTE), (A_VIA,), 0)
    router = Mending(
        [first, join, again], [[APART], [STARVED]], [({"C5.2": "GND"}, [GND_LAND], FOOTPRINTS)]
    )
    whole = job(ONE_CLASS, planes=[GND_POUR])
    routed = poured(router, whole, tmp_path, "b", router.cut, router.refill)
    assert [(stage, list(j.planes)) for stage, j in router.asked] == [
        ("poured", [GND_POUR]),
        ("poured-join", [GND_LAND]),
        ("", []),
    ]
    # Nothing was laid to join it, so there is nothing to check, and no pad is off
    # its pour.
    assert routed.wires == (A_ROUTE, GND_ROUTE) and routed.vias == (A_VIA,)
    assert router.checked == [((A_ROUTE,), ()), ((A_ROUTE, GND_ROUTE), (A_VIA,))]
    assert router.off == [(), ()]
    assert routed.joined == () and routed.taken_off == () and routed.unjoined == ()
    # The run made for it is among the runs, and what was cut off is said as it was.
    assert routed.runs == (("poured", first), ("poured-join", join), ("", again))
    assert routed.cut == (APART,) and routed.left == (STARVED,)
    # But for that run it is the routing of a build that asks nothing of joins.
    plain = InTurn([first, again], [[APART], [STARVED]])
    before = poured(plain, whole, tmp_path, "b", plain.cut)
    assert replace(routed, runs=before.runs) == before


def test_a_join_the_router_says_it_left_unmade_is_judged_by_the_check(tmp_path):
    first, join = Run((A_ROUTE,), (), 0), Run((JOINING,), (), 1)
    stands = [({"C5.2": "GND"}, [GND_LAND], FOOTPRINTS)]
    whole = job(ONE_CLASS, planes=[GND_POUR])
    # The check finds nothing cut off: the pour is kept, and the run says what it said.
    router = Mending([first, join], [[APART], []], stands)
    routed = poured(router, whole, tmp_path, "b", router.cut, router.refill)
    assert [stage for stage, _ in router.asked] == ["poured", "poured-join"]
    assert routed.wires == (JOINING, A_ROUTE) and len(routed.joined) == 1
    assert routed.runs[-1] == ("poured-join", join) and routed.taken_off == ("C5.2",)
    # The check still finds it cut off: the router has said it can do no more, so it
    # is not asked again, and ground gives up its pour with nothing of the join kept.
    again = Run((A_ROUTE, GND_ROUTE), (), 0)
    router = Mending([first, join, again], [[APART], [APART], []], list(stands))
    routed = poured(router, whole, tmp_path, "b", router.cut, router.refill)
    assert [stage for stage, _ in router.asked] == ["poured", "poured-join", ""]
    assert routed.wires == (A_ROUTE, GND_ROUTE) and routed.cut == (APART, APART)
    assert routed.joined == () and routed.taken_off == () and routed.unjoined == ()


def test_a_join_whose_check_finds_a_relief_starved_and_nothing_cut_off_is_not_kept(tmp_path):
    # KiCad's check says the pads it joins by too few spokes as well as what it leaves
    # unconnected. One such, of a pad the join had nothing to do with, is not nothing
    # found: as for the first run, the run does not stand, and a track would not mend it.
    first, join = Run((A_ROUTE,), (), 0), Run((JOINING,), (), 0)
    again = Run((A_ROUTE, GND_ROUTE), (), 0)
    stands = [({"C5.2": "GND"}, [GND_LAND], FOOTPRINTS)]
    router = Mending([first, join, again], [[APART], [C5], []], stands)
    whole = job(ONE_CLASS, planes=[GND_POUR])
    routed = poured(router, whole, tmp_path, "b", router.cut, router.refill)
    assert [stage for stage, _ in router.asked] == ["poured", "poured-join", ""]
    assert len(router.stood) == 1
    assert routed.wires == (A_ROUTE, GND_ROUTE) and routed.cut == (APART, C5)
    assert routed.joined == () and routed.taken_off == () and routed.unjoined == ()


def test_a_join_the_check_does_not_pass_is_tried_a_set_number_of_times(tmp_path):
    more = [Wire("GND", "F.Cu", 0.5, [(16.0, 13.0), (16.0 + n, 13.0)]) for n in (1, 2)]
    joins = [Run((JOINING,), (), 0), Run((JOINING, more[0]), (), 0),
             Run((JOINING, *more), (), 0)]  # fmt: skip
    first, again = Run((A_ROUTE,), (), 0), Run((A_ROUTE, GND_ROUTE), (), 0)
    stands = [
        ({"C5.2": "GND"}, [GND_LAND], FOOTPRINTS),
        ({}, [GND_LAND], FOOTPRINTS),
        ({"C6.1": "GND"}, [GND_LAND], FOOTPRINTS),
    ]
    router = Mending([first, *joins, again], [[APART]] * 4 + [[]], stands)
    whole = job(ONE_CLASS, planes=[GND_POUR])
    routed = poured(router, whole, tmp_path, "b", router.cut, router.refill)
    assert JOINS == 3
    assert [stage for stage, _ in router.asked] == [
        "poured", "poured-join", "poured-join-2", "poured-join-3", "",
    ]  # fmt: skip
    # Each is asked with what the one before laid, and the pads taken off so far.
    assert [list(j.wires) for _, j in router.asked[1:4]] == [
        [A_ROUTE], [JOINING, A_ROUTE], [JOINING, more[0], A_ROUTE],
    ]  # fmt: skip
    assert [off for _, _, off in router.stood] == [(), ("C5.2",), ("C5.2",)]
    assert router.off == [(), ("C5.2",), ("C5.2",), ("C5.2", "C6.1"), ()]
    # Then ground gives up its pour, and none of it is kept: every check is said.
    assert list(router.asked[4][1].planes) == [] and list(router.asked[4][1].wires) == []
    assert routed.wires == (A_ROUTE, GND_ROUTE) and routed.cut == (APART,) * 4
    assert routed.joined == () and routed.taken_off == () and routed.unjoined == ()


def test_what_a_join_leaves_cut_off_is_joined_in_its_turn(tmp_path):
    longer = Wire("GND", "F.Cu", 0.5, [(16.0, 13.0), (18.5, 13.0)])
    first = Run((A_ROUTE,), (), 0)
    joins = [Run((JOINING,), (DOWN,), 0), Run((JOINING, longer), (DOWN,), 0)]
    stands = [({"C5.2": "GND"}, [GND_LAND], FOOTPRINTS), ({"C6.1": "GND"}, [GND_LAND], FOOTPRINTS)]
    other = Cut("GND", ("C6.1",))
    router = Mending([first, *joins], [[APART], [other], []], stands)
    whole = job(ONE_CLASS, planes=[GND_POUR])
    routed = poured(router, whole, tmp_path, "b", router.cut, router.refill)
    assert [stage for stage, _ in router.asked] == ["poured", "poured-join", "poured-join-2"]
    assert routed.wires == (JOINING, longer, A_ROUTE) and routed.vias == (DOWN,)
    assert routed.cut == (APART, other) and routed.left == ()
    # One line for the net, of all that was laid for it, and one for each pad.
    assert routed.joined == (
        "GND keeps its pour: 7.5 mm of track on F.Cu and 1 via join what was cut off to the "
        "rest of GND",
    )
    assert routed.taken_off == ("C5.2", "C6.1") and len(routed.unjoined) == 2


def test_pads_on_a_piece_of_pour_apart_are_joined_by_one_track_and_stay_on_it(tmp_path):
    first, join = Run((A_ROUTE,), (), 0), Run((JOINING,), (), 0)
    router = Mending([first, join], [[ISLAND], []], [({}, [GND_LAND], ONE_SHOWN)])
    whole = job(ONE_CLASS, planes=[GND_POUR])
    routed = poured(router, whole, tmp_path, "b", router.cut, router.refill)
    # The piece apart is no plane, so its pads are ones to bring to the rest, and the
    # router is told of one of them: the footprints are the ones it was handed, with
    # the other on no net. The first run had the board's own.
    assert [(stage, list(j.planes)) for stage, j in router.asked] == [
        ("poured", [GND_POUR]),
        ("poured-join", [GND_LAND]),
    ]
    assert router.asked[0][1].footprints is FOOTPRINTS
    assert router.asked[1][1].footprints is ONE_SHOWN
    # Neither is taken off the piece that joins them, and the check is of the board.
    assert router.off == [(), ()]
    assert routed.taken_off == () and routed.unjoined == ()
    assert routed.cut == (ISLAND,) and routed.joined == (
        "GND keeps its pour: 5 mm of track on F.Cu joins what was cut off to the rest of GND",
    )


def test_a_join_is_of_the_net_cut_off_and_keeps_out_of_every_other_pour(tmp_path):
    first, join = Run((A_ROUTE, HV_ROUTE), (STITCH,), 0), Run((), (DOWN,), 0)
    router = Mending([first, join], [[APART], []], [({}, [GND_LAND, HV_LAND], FOOTPRINTS)])
    whole = job(planes=[GND_POUR, HV_POUR], keepouts=[KEEPOUT])
    routed = poured(router, whole, tmp_path, "b", router.cut, router.refill)
    assert [stage for stage, _ in router.asked] == ["poured", "poured-join"]
    _, asked = router.asked[1]
    # The other net's pour is whole: it is no plane to route, and nothing crosses it.
    assert asked.only == {"GND"} and list(asked.planes) == [GND_LAND]
    assert list(asked.keepouts) == [KEEPOUT, HV_LAND[1:]]
    # Its copper is fixed, and carried forward as it was.
    assert (list(asked.wires), list(asked.vias)) == ([A_ROUTE, HV_ROUTE], [STITCH])
    assert routed.wires == (A_ROUTE, HV_ROUTE) and routed.vias == (DOWN, STITCH)
    assert routed.joined == (
        "GND keeps its pour: 1 via joins what was cut off to the rest of GND",
    )  # fmt: skip


@pytest.mark.parametrize(
    ("first", "found"),
    [
        (Run((A_ROUTE,), (), 2), [APART]),  # the run left connections unmade
        (Run((A_ROUTE,), (), 0), [Cut("A", ("R1.1",))]),  # of a net with no pour
        (Run((A_ROUTE,), (), 0), [APART, Cut("A", ("R1.1",))]),
        (Run((A_ROUTE,), (), 0), [Cut("GND", ("C5.1",), "B.Cu", starved=True)]),  # none cut off
    ],
)
def test_nothing_is_joined_where_a_track_for_the_net_cut_off_would_not_mend_it(
    tmp_path, first, found
):
    router = Mending([first, Run((A_ROUTE, GND_ROUTE), (), 0)], [found, []], [])
    whole = job(ONE_CLASS, planes=[GND_POUR])
    routed = poured(router, whole, tmp_path, "b", router.cut, router.refill)
    assert [stage for stage, _ in router.asked] == ["poured", ""] and router.stood == []
    assert routed.cut == tuple(found) and routed.joined == ()


def test_two_nets_cut_off_are_joined_in_one_run_and_each_has_its_line(tmp_path):
    hv_apart = Cut("HV", ("R2.2",))
    hv_join = Wire("HV", "B.Cu", 3.0, [(27.0, 10.0), (27.0, 12.0)])
    first, join = Run((A_ROUTE, HV_ROUTE), (), 0), Run((JOINING, HV_ROUTE, hv_join), (), 0)
    # The model names a pad of a net the check did not: it is not taken off for that.
    stands = [({"C5.2": "GND", "R2.2": "HV", "R1.1": "A"}, [GND_LAND, HV_LAND], FOOTPRINTS)]
    router = Mending([first, join], [[hv_apart, APART], []], stands)
    whole = job(planes=[GND_POUR, HV_POUR])
    routed = poured(router, whole, tmp_path, "b", router.cut, router.refill)
    _, asked = router.asked[1]
    assert asked.only == {"GND", "HV"} and list(asked.planes) == [GND_LAND, HV_LAND]
    assert list(asked.keepouts) == []
    assert routed.taken_off == ("C5.2", "R2.2") and router.off == [(), ("C5.2", "R2.2")]
    assert routed.wires == (JOINING, HV_ROUTE, hv_join, A_ROUTE)
    assert routed.joined == (
        "GND keeps its pour: 5 mm of track on F.Cu joins what was cut off to the rest of GND",
        "HV keeps its pour: 2 mm of track on B.Cu joins what was cut off to the rest of HV",
    )


def test_a_net_that_gives_up_its_pour_after_a_join_leaves_the_next_run_its_own_name(tmp_path):
    runs = [Run((A_ROUTE,), (), 0), Run((), (), 0), Run((A_ROUTE, GND_ROUTE), (), 0)]
    router = Mending(runs, [[APART], []], [({}, [GND_LAND, HV_LAND], FOOTPRINTS)])
    routed = poured(router, job(planes=[GND_POUR, HV_POUR]), tmp_path, "b", router.cut,
                    router.refill)  # fmt: skip
    assert [stage for stage, _ in routed.runs] == ["poured", "poured-join", "poured-2"]
    assert [net for net, _, _ in router.asked[2][1].planes] == ["HV"]


# As KiCad 10.0.6 said them of the next-bus clock with its parts apart for hand assembly.
C5 = Cut("GND", ("C5.1",), "B.Cu", starved=True,
         seen="Thermal relief connection to zone incomplete (layer B.Cu; 4 spokes connected "
              "to isolated island): Zone [GND] on B.Cu and PTH pad 1 [GND] of C5")  # fmt: skip
ESP1 = Cut("GND", ("ESP1.2",), "B.Cu", starved=True,
           seen="Thermal relief connection to zone incomplete (layer B.Cu; 1 spokes connected "
                "to isolated island): Zone [GND] on B.Cu and PTH pad 2 [GND] of ESP1")  # fmt: skip
ROUTED = Routed((A_ROUTE, GND_ROUTE), (A_VIA,), (("", Run((A_ROUTE, GND_ROUTE), (A_VIA,), 0)),),
                (STRANDED,), (C5, ESP1))  # fmt: skip


class Judge:
    """A check that answers the next of what it was told, and keeps what it was asked."""

    def __init__(self, *answers):
        self.answers, self.asked, self.of = list(answers), [], []

    def check(self, off):
        self.asked.append(tuple(off))
        return self.answers.pop(0)

    def otherwise(self, pads=("C5.1", "ESP1.2", "R1.1")):
        def said(cuts, solid):
            self.of.append((tuple(cuts), tuple(solid)))
            return set(pads)

        return said


def test_a_starved_pad_its_net_joins_otherwise_is_joined_solidly_and_the_check_asked_again():
    judge = Judge([])
    routed = relieved(ROUTED, ROUTED.left, judge.check, judge.otherwise())
    # Asked once more, with both pads solid, and it names none: that is all.
    assert judge.asked == [("C5.1", "ESP1.2")]
    assert routed.solid == (
        "C5.1 is joined solidly to the pour of GND, which starved its relief on B.Cu: it "
        "takes more heat to solder",
        "ESP1.2 is joined solidly to the pour of GND, which starved its relief on B.Cu: it "
        "takes more heat to solder",
    )
    assert routed.left == ()
    # Nothing that was routed is changed, and what was cut off before is still said.
    assert routed == replace(ROUTED, left=(), solid=routed.solid)


def test_a_starved_pad_that_nothing_else_joins_is_left_and_said():
    judge = Judge([ESP1])
    routed = relieved(ROUTED, ROUTED.left, judge.check, judge.otherwise(["C5.1"]))
    assert judge.asked == [("C5.1",)]
    assert [line.split()[0] for line in routed.solid] == ["C5.1"]
    assert routed.left == (ESP1,)
    # With no pad to change the check is not asked again at all.
    judge = Judge()
    routed = relieved(ROUTED, ROUTED.left, judge.check, judge.otherwise([]))
    assert judge.asked == [] and routed == ROUTED and routed.solid == ()


def test_what_a_check_finds_with_a_pad_solid_is_asked_about_in_its_turn():
    # With C5's pad solid KiCad names ESP1's, and then one that is cut off.
    judge = Judge([ESP1], [STRANDED])
    routed = relieved(replace(ROUTED, left=(C5,)), [C5], judge.check, judge.otherwise())
    assert judge.asked == [("C5.1",), ("C5.1", "ESP1.2")]
    assert [line.split()[0] for line in routed.solid] == ["C5.1", "ESP1.2"]
    assert routed.left == (STRANDED,)
    # What joins a pad is asked of the board with those before it solid.
    assert judge.of == [((C5,), ()), ((ESP1,), ("C5.1",))]


def test_a_board_whose_pours_starve_no_pad_is_asked_about_no_more():
    judge = Judge()
    plain = replace(ROUTED, left=(STRANDED, STARVED))
    # What is cut off is not a pad to change, nor is what KiCad said in words alone.
    assert relieved(plain, plain.left, judge.check, judge.otherwise()) == plain
    assert relieved(replace(plain, left=()), [], judge.check, judge.otherwise()).solid == ()
    assert judge.asked == [] and judge.of == []


def test_a_pad_the_check_still_names_once_it_is_solid_is_not_changed_twice():
    judge = Judge([C5])
    routed = relieved(ROUTED, [C5], judge.check, judge.otherwise())
    assert judge.asked == [("C5.1",)] and len(routed.solid) == 1
    assert routed.left == (C5,)


def test_the_pours_are_checked_again_no_more_than_a_set_number_of_times():
    def named(n):
        return Cut("GND", (f"R{n}.1",), "B.Cu", starved=True)

    judge = Judge(*([named(n)] for n in range(2, 20)))
    every = judge.otherwise([f"R{n}.1" for n in range(1, 20)])
    routed = relieved(ROUTED, [named(1)], judge.check, every)
    assert TURNS == 5 and len(judge.asked) == 5
    assert [line.split()[0] for line in routed.solid] == ["R1.1", "R2.1", "R3.1", "R4.1", "R5.1"]
    # What the last check names is still starved, and is said.
    assert routed.left == (named(6),)
    judge = Judge(*([named(n)] for n in range(2, 20)))
    assert len(relieved(ROUTED, [named(1)], judge.check, every, turns=2).solid) == 2


def test_a_pad_starved_by_a_pour_whose_layer_is_not_known_is_said_without_it():
    judge = Judge([])
    unknown = Cut("GND", ("C5.1",), starved=True, seen="x")
    assert relieved(ROUTED, [unknown], judge.check, judge.otherwise()).solid == (
        "C5.1 is joined solidly to the pour of GND, which starved its relief: it takes more "
        "heat to solder",
    )


def test_a_pad_a_join_took_off_its_pour_stays_off():
    joined = replace(ROUTED, left=(), unjoined=(OFF_C5,), taken_off=("C5.2",),
                     joined=("GND keeps its pour",))  # fmt: skip
    again = Cut("GND", ("C5.2",), "B.Cu", starved=True)
    judge = Judge([again])
    routed = relieved(joined, [again, ESP1], judge.check, judge.otherwise(["C5.2", "ESP1.2"]))
    assert judge.asked == [("ESP1.2",)]
    assert [line.split()[0] for line in routed.solid] == ["ESP1.2"]
    assert routed.unjoined == (OFF_C5,) and routed.left == (again,)
    assert (routed.taken_off, routed.joined) == (("C5.2",), ("GND keeps its pour",))
    # With nothing starved it is as it was, and the check is not asked.
    judge = Judge()
    assert relieved(joined, [], judge.check, judge.otherwise()) == joined and judge.asked == []


# The paths first.

ENDS = {"HV": {"R1.2", "R2.2"}}


def first(router, whole, tmp_path, now, ends=ENDS, cut=lambda *_: ()):
    return path_first(router, whole, tmp_path, "b", ends, cut, None, now)


def left(unmade: int | None, *cuts: Cut) -> Routed:
    return Routed((A_ROUTE,), (), (("", Run((A_ROUTE,), (), unmade)),), left=cuts)


def test_a_board_made_whole_is_not_routed_again(tmp_path):
    for now in (left(0), left(None), left(0, Cut("GND", ("R1.3",), "B.Cu", starved=True))):
        router = Scripted()
        assert first(router, job(), tmp_path, now) is now and router.asked == []
    # Nor is one whose nets are all as wide as each other, or whose wide net has no path.
    router = Scripted()
    assert first(router, job(ONE_CLASS), tmp_path, left(4)) == left(4)
    assert first(router, job(), tmp_path, left(4), ends={}) == left(4)
    assert router.asked == []


def test_the_paths_are_laid_alone_between_their_ends_and_the_rest_round_them(tmp_path):
    router = Scripted(path=Run((HV_ROUTE,), (STITCH,), 0),
                      **{"path-rest": Run((HV_ROUTE, A_ROUTE), (STITCH,), 1)})  # fmt: skip
    whole = job(wires=[AUTHORED], vias=[THERMAL], keepouts=[KEEPOUT], class_clearances=GAPS)
    now = left(5)
    routed = first(router, whole, tmp_path, now, ends={"HV": {"R1.2"}, "A": {"R1.1"}})
    assert [stage for stage, _ in router.asked] == ["path", "path-rest"]
    (_, alone), (_, rest) = router.asked
    # Only the wide nets, at their classes, not necked and with no pour; the pad of the
    # net that no path ends at is on none, and the board's own footprint is as it was.
    assert alone.only == {"HV"} and alone.netclasses == CLASSES
    assert how(alone) == (False, True, False) and list(alone.planes) == []
    nets = [[str(n[-1]) for pad in find_all(fp, "pad") for n in find_all(pad, "net")]
            for fp in (*alone.footprints, FOOTPRINTS[1])]  # fmt: skip
    assert nets == [["A", "HV", "GND", ""], ["A", "", "GND", ""], ["A", "HV", "GND", ""]]
    # The rest is in one class, so there is no power stage, round that copper.
    assert rest.netclasses == ONE_CLASS and dict(rest.members) == {}
    assert list(rest.wires) == [HV_ROUTE, AUTHORED] and list(rest.vias) == [STITCH, THERMAL]
    assert rest.footprints is FOOTPRINTS
    # It is the routing, and says what it was and what each run was.
    assert routed.unmade == 1 and routed.first == (("HV", 3.0),)
    assert routed.wires == (HV_ROUTE, A_ROUTE, AUTHORED)
    assert [stage for stage, _ in routed.runs] == ["", "path", "path-rest"]
    assert routed.again == ("routed again with its paths first: 1 connections unmade, where 5 were")


@pytest.mark.parametrize("unmade", [5, 6, None])
def test_a_board_no_better_for_its_paths_first_is_left_as_it_was(tmp_path, unmade):
    router = Scripted(path=Run((HV_ROUTE,), (), 0), **{"path-rest": Run((HV_ROUTE,), (), unmade)})
    routed = first(router, job(), tmp_path, left(5))
    assert replace(routed, again="") == left(5) and routed.first == ()
    assert routed.again.startswith("5 connections are unmade, and no fewer with the board's paths")


@pytest.mark.parametrize("unmade", [1, None])
def test_a_path_that_is_not_made_whole_alone_is_not_gone_on_with(tmp_path, unmade):
    router = Scripted(path=Run((), (), unmade))
    routed = first(router, job(), tmp_path, left(5))
    assert [stage for stage, _ in router.asked] == ["path"]
    assert replace(routed, again="") == left(5) and "could not be made whole" in routed.again


def test_what_is_cut_off_from_a_pour_is_a_connection_unmade(tmp_path):
    off = Cut("GND", ("R1.3",), "B.Cu")
    assert (left(0, off).unmade, left(None, off).unmade) == (1, None)
    # It is one the router counts as well, where it was to join the pad by a track.
    assert (left(2, off).unmade, left(1, off, off, off).unmade) == (2, 3)
    # Made whole by the router's count, and with a pad off its pour: tried, and kept.
    router = Scripted(path=Run((HV_ROUTE,), (), 0),
                      **{"path-poured": Run((HV_ROUTE, A_ROUTE), (), 0)})  # fmt: skip
    routed = first(router, job(planes=[GND_POUR]), tmp_path, left(0, off))
    assert [stage for stage, _ in router.asked] == ["path", "path-poured"]
    assert list(router.asked[0][1].planes) == [] and routed.unmade == 0


def test_the_path_of_a_net_with_a_pour_is_laid_as_well(tmp_path):
    """The pour may join its ends by less than a track: a ground return of 2 A went by
    0.2 mm of it."""
    router = Scripted(path=Run((HV_ROUTE,), (), 0), **{"path-poured": Run((HV_ROUTE,), (), 0)})
    routed = first(router, job(planes=[HV_POUR]), tmp_path, left(4))
    (_, alone), (stage, rest) = router.asked
    assert alone.only == {"HV"} and list(alone.planes) == []
    assert stage == "path-poured" and list(rest.planes) == [HV_POUR]
    assert list(rest.wires) == [HV_ROUTE] and routed.first == (("HV", 3.0),)


# A layer kept for its pour, opened where that leaves less unmade.


@pytest.mark.parametrize(("now", "avoid"), [(0, {"B.Cu": 9.0}), (None, {"B.Cu": 9.0}), (3, {})])
def test_a_layer_is_not_opened_for_a_whole_board_or_where_none_is_avoided(now, avoid):
    asked = job(avoid=avoid)
    assert opened(Scripted(), asked, lambda *_: pytest.fail("run"), left(now)) == left(now)


@pytest.mark.parametrize("free", [2, 3, 4, None])
def test_the_board_with_every_layer_open_stands_only_where_it_leaves_fewer_unmade(tmp_path, free):
    router = Scripted(open=Run((), (), 0))
    asked = []

    def make(router, job):
        asked.append(job.avoid)
        router.route(job, tmp_path, "b", "poured")
        return left(free)

    routed = opened(router, job(avoid={"B.Cu": 9.0}), make, left(3))
    assert asked == [{}] and router.asked[0][0] == "all-open-poured"
    if free == 2:
        assert routed.unmade == 2 and [stage for stage, _ in routed.runs] == ["", "all-open-rest"]
        assert routed.again == (
            "routed again with B.Cu open to every track: 2 connections unmade, where 3 were"
        )
    else:
        assert replace(routed, again="") == left(3)
        assert routed.again.startswith("3 connections are unmade, and no fewer with B.Cu open")


def test_only_what_an_avoided_layer_leaves_unmade_is_routed_with_it_open(tmp_path):
    one, both = Run((A_ROUTE, AUTHORED), (A_VIA, STITCH), 1), Run((A_ROUTE, GND_ROUTE), (A_VIA,), 0)
    router = Scripted(poured=one, **{"poured-open": both})
    asked = job(avoid={"B.Cu": AVOID[0]}, wires=[AUTHORED], vias=[STITCH])
    assert Sparing(router).route(asked, tmp_path, "b", "poured") == both
    (_, first), (stage, more) = router.asked
    assert first == asked and stage == "poured-open" and more.avoid == {}
    # From what the first run laid, which it may move, and round what was there before.
    assert more.loose == ([A_ROUTE], [A_VIA])
    assert replace(more, avoid=asked.avoid, loose=asked.loose) == asked


@pytest.mark.parametrize(("unmade", "avoid", "stages"), [
    (0, {"B.Cu": 9.0}, ["rest"]), (None, {"B.Cu": 9.0}, ["rest"]), (2, {}, ["rest"]),
    (2, {"B.Cu": 9.0}, ["rest", "open", "eased", "eased-open"]),
])  # fmt: skip
def test_a_run_no_better_for_an_open_layer_is_left_as_it_was(tmp_path, unmade, avoid, stages):
    run = Run((A_ROUTE,), (), unmade)
    router = Scripted(rest=run, open=Run((), (), 2), eased=Run((), (), 3),
                      **{"eased-open": Run((), (), 2)})  # fmt: skip
    assert Sparing(router).route(job(avoid=avoid), tmp_path, "b") == run
    assert [stage or "rest" for stage, _ in router.asked] == stages


def test_a_layer_costs_less_where_connections_are_unmade_at_the_first_cost(tmp_path):
    made = Run((A_ROUTE,), (), 0)
    router = Scripted(poured=Run((), (), 2),
                      **{"poured-open": Run((), (), 1), "poured-eased": made})  # fmt: skip
    asked = job(avoid={"B.Cu": AVOID[0]})
    assert Sparing(router).route(asked, tmp_path, "b", "poured") == made
    assert [(stage, dict(j.avoid)) for stage, j in router.asked] == [
        ("poured", {"B.Cu": AVOID[0]}), ("poured-open", {}), ("poured-eased", {"B.Cu": AVOID[1]}),
    ]  # fmt: skip


def test_a_join_is_told_of_the_stitches_and_hands_none_of_them_back(tmp_path):
    first, stitch = Run((A_ROUTE,), (), 0), Via("GND", VIA, (30.0, 20.0))
    join = Run((JOINING,), (DOWN, stitch), 0)
    router = Mending([first, join], [[APART], []],
                     [({"C5.2": "GND"}, [GND_LAND], FOOTPRINTS, [stitch])])  # fmt: skip
    whole = job(ONE_CLASS, planes=[GND_POUR], avoid={"B.Cu": 9.0})
    routed = poured(router, whole, tmp_path, "b", router.cut, router.refill)
    assert list(router.asked[-1][1].vias) == [stitch]
    assert routed.vias == (DOWN,) and "1 via join" in routed.joined[0]
    # Its tracks are of the pours' own nets: no layer is dearer to it.
    assert router.asked[-1][1].avoid == {}


@pytest.mark.parametrize(("unmade", "kept"), [(0, False), (1, False), (2, True)])
def test_a_board_whose_pour_left_a_pad_cut_off_stands_where_the_next_is_worse(
    tmp_path, unmade, kept
):
    first, join = Run((A_ROUTE,), (), 0), Run((), (), 1)
    again = Run((A_ROUTE, GND_ROUTE), (), unmade)
    router = Mending([first, join, again], [[APART], []],
                     [({"C5.2": "GND"}, [GND_LAND], FOOTPRINTS)])  # fmt: skip
    whole = job(ONE_CLASS, planes=[GND_POUR])
    routed = poured(router, whole, tmp_path, "b", router.cut, router.refill)
    assert routed.unmade == min(unmade, 1)
    if kept:
        assert routed.wires == (A_ROUTE,) and routed.left == (APART,)
        assert [stage for stage, _ in routed.runs] == ["poured-join", "", "poured"]
        assert routed.again == (
            "routed again with its cut pours' nets carried by tracks: 2 connections unmade, "
            "and no fewer than the 1 it left before"
        )
    else:
        assert routed.wires == (A_ROUTE, GND_ROUTE) and routed.again == ""


def test_what_a_join_did_mend_is_kept_where_the_board_with_no_pour_is_worse(tmp_path):
    other = Cut("GND", ("R9.1",))
    first, join = Run((A_ROUTE,), (), 0), Run((JOINING,), (), 1)
    router = Mending([first, join, Run((), (), 5)], [[APART, other], [other], []],
                     [({"C5.2": "GND", "R9.1": "GND"}, [GND_LAND], FOOTPRINTS)])  # fmt: skip
    whole = job(ONE_CLASS, planes=[GND_POUR])
    routed = poured(router, whole, tmp_path, "b", router.cut, router.refill)
    assert routed.wires == (JOINING, A_ROUTE) and routed.left == (other,)
    assert routed.unmade == 1 and routed.unjoined == (OFF_C5,)
    assert "join some of what was cut off" in routed.joined[0].replace("joins", "join")


def test_what_lies_along_a_stroke_is_taken_out_of_a_track():
    stroke = Wire("A", "F.Cu", 0.2, [(0.0, 5.0), (10.0, 5.0)])
    # A stroke handed back in pieces, and with a track that ends on it.
    pieces = [replace(stroke, points=[(0.0, 5.0), (4.0, 5.0)]),
              replace(stroke, points=[(9.0, 5.0), (4.0, 5.0), (4.0, 9.0), (6.0, 9.0)])]  # fmt: skip
    assert _less(pieces, [stroke]) == (
        replace(stroke, points=[(4.0, 5.0), (4.0, 9.0), (6.0, 9.0)]),
    )
    # Another net's, another layer's, and a track across it are as they were.
    others = [replace(stroke, net="B"), replace(stroke, layer="B.Cu"),
              replace(stroke, points=[(5.0, 0.0), (5.0, 9.0)])]  # fmt: skip
    assert _less(others, [stroke]) == tuple(others) and _less(pieces, []) == tuple(pieces)
