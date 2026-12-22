"""pkidl's Freerouting router: how the command is run, what a job becomes, and what the
router itself does with one.

The first tests run a stand-in for the command through ``$FREEROUTING``. The last run
Freerouting, and are skipped where it is not installed.
"""

import math
import os
import sys
from dataclasses import replace

import pytest
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import unary_union

from pkidl.board import Board
from pkidl.dsn import Via, Wire, write_dsn
from pkidl.project import NetClass
from pkidl.route import Freerouting, RouterError, alone, freerouting, router_command, unrouted
from pkidl.routing import AVOID, Job, lay, staged
from pkidl.sexpr import find, find_all, parse

STUB = """import sys
args = sys.argv[1:]
open(sys.argv[0] + ".args", "w").write("\\n".join(args))
open(args[args.index("-do") + 1], "w").write({session!r})
print({said!r})
"""
SESSION = """(session b (routes (resolution um 10) (network_out
  (net A (wire (path F.Cu 5000 50000 -100000 60000 -100000 60000 -120000))
         (via "Via[0-1]_800:400_um" 60000 -120000))
  (net B (wire (path B.Cu 10000 250000 -100000 70000 -100000))))))"""
# As Freerouting 2.5.0 wrote them, routing the walled board below.
PASS = (
    "2026-11-11 17:36:04.236 INFO   [6D59A4\\36DED3] Auto-routing pass #1 on board "
    "'2063c411b60bcc4962ea24532ea5096d' was completed in 0.13 seconds with score 0.00 "
    "({n} unrouted and 0 violations)."
)
COMPLETED = (
    "2026-11-11 17:36:04.512 INFO   [6D59A4\\36DED3] Auto-routing stage completed: started "
    "with 2 unrouted nets, completed in 0.61 seconds, final score: 0.00 ({n} unrouted and "
    "{v} violations), using 0.00 total CPU seconds, 0.00 GB total allocated, and 0.0 MB "
    "peak heap usage."
)

FOOTPRINT = """(footprint "R" (at {x} 10) (property "Reference" "{ref}")
  (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") (net "{one}"))
  (pad "2" smd rect (at 2 0) (size 1 1) (layers "F.Cu") (net "{two}")))"""
# Two resistors 20 mm apart, each net joining one's first pad to the other's second.
FOOTPRINTS = [parse(FOOTPRINT.format(x=5, ref="R1", one="A", two="B")),
              parse(FOOTPRINT.format(x=25, ref="R2", one="B", two="A"))]  # fmt: skip
PADS = {"A": ((5.0, 10.0), (27.0, 10.0)), "B": ((7.0, 10.0), (25.0, 10.0))}
OUTLINE = [(0.0, 0.0), (40.0, 0.0), (40.0, 20.0), (0.0, 20.0)]
CLASSES = [NetClass("Default", 0.2, 0.5), NetClass("Wide", 0.2, 1.0)]
# A strip across the board on both layers, between the two resistors.
WALL = [(15.0, 0.0), (17.0, 0.0), (17.0, 20.0), (15.0, 20.0)]
WALLS = [("F.Cu", WALL), ("B.Cu", WALL)]


@pytest.fixture
def stub(tmp_path, monkeypatch):
    """Stand a script in for the router: it writes a session, says *said*, and leaves
    the arguments it was run with to be read back."""

    def stand_in(said: str = "", session: str = SESSION):
        script = tmp_path / "router.py"
        script.write_text(STUB.format(session=session, said=said))
        monkeypatch.setenv("FREEROUTING", f"{sys.executable} {script}")
        return lambda: (tmp_path / "router.py.args").read_text().split("\n")

    return stand_in


def test_both_router_stages_run_on_one_thread(tmp_path, stub):
    """-mt 1 limits only the autorouter; the optimizer's threads made the same DSN route
    three different ways in six runs, so its own limit must be passed too."""
    ran_with = stub(session="(session x)")
    (tmp_path / "b.dsn").write_text("(pcb b)")
    freerouting(tmp_path / "b.dsn", tmp_path / "b.ses", options=["--x=1"])
    args = ran_with()
    assert args[args.index("-mt") + 1] == "1"
    assert "--router.optimizer.max_threads=1" in args
    assert args[-1] == "--x=1"  # the caller's options come last


NECK = "--router.automatic_neckdown=false"
OBSTACLE = "--router.plane_as_obstacle=true"
FANOUT = "--router.fanout.enabled=false"
QUICK = [FANOUT, "--router.optimizer.enabled=false"]


@pytest.mark.parametrize(
    ("how", "options"),
    [
        ({}, []),
        ({"neck_down": False}, [NECK]),
        # Fan-out narrows its stubs whatever the neck-down setting is: said on its own.
        ({"fan_out": False}, [FANOUT]),
        ({"fan_out": False, "quick": True}, QUICK),
        ({"cross_planes": False}, [OBSTACLE]),
        ({"quick": True}, QUICK),
        ({"neck_down": False, "cross_planes": False, "quick": True}, [NECK, OBSTACLE, *QUICK]),
    ],
)
def test_how_a_job_is_to_be_routed_is_said_in_the_routers_settings(tmp_path, stub, how, options):
    ran_with = stub()
    Freerouting().route(Job(FOOTPRINTS, OUTLINE, CLASSES, {}, **how), tmp_path, "b")
    args = ran_with()
    assert args[args.index("--router.optimizer.max_threads=1") + 1 :] == options


def test_a_jobs_hole_clearance_is_the_one_its_unplated_holes_are_kept_out_of_by(tmp_path, stub):
    stub()
    holed = parse(
        '(footprint "H" (at 20 10) (property "Reference" "H1") '
        '(pad "" np_thru_hole circle (at 0 0) (size 2 2) (drill 2) (layers "*.Cu")))'
    )
    job = Job([*FOOTPRINTS, holed], OUTLINE, CLASSES, {})
    for asked, across in ((job, 2100), (replace(job, hole_clearance=0.5), 2600)):
        Freerouting().route(asked, tmp_path, "b")
        assert f'(keepout "" (circle signal {across} 0 0))' in (tmp_path / "b.dsn").read_text()


def test_the_router_is_run_for_the_passes_it_was_made_with(tmp_path, stub):
    ran_with = stub()
    for router, passes in ((Freerouting(), "100"), (Freerouting(passes=7), "7")):
        router.route(Job(FOOTPRINTS, OUTLINE, CLASSES, {}), tmp_path, "b")
        args = ran_with()
        assert args[args.index("-mp") + 1] == passes


@pytest.mark.parametrize(("stage", "stem", "log"), [
    ("", "b", "freerouting.log"),
    ("power", "b-power", "freerouting-power.log"),
])  # fmt: skip
def test_a_run_leaves_its_files_named_for_the_board_and_the_stage(tmp_path, stub, stage, stem, log):
    ran_with = stub(said="routing")
    Freerouting().route(Job(FOOTPRINTS, OUTLINE, CLASSES, {}), tmp_path, "b", stage)
    args = ran_with()
    assert args[args.index("-de") + 1] == str(tmp_path / f"{stem}.dsn")
    assert args[args.index("-do") + 1] == str(tmp_path / f"{stem}.ses")
    assert sorted(p.name for p in tmp_path.iterdir() if p.suffix != ".py" and p.suffix != ".args") \
        == sorted([f"{stem}.dsn", f"{stem}.ses", log])  # fmt: skip
    assert (tmp_path / log).read_text() == "routing\n"


def test_the_job_is_written_as_the_dsn_writer_writes_it(tmp_path, stub):
    """Everything a job says of the board reaches the router's input."""
    stub()
    fixed = ([Wire("B", "F.Cu", 1.0, [(7.0, 10.0), (7.0, 14.0)])],
             [Via("B", "Via[0-1]_1000:500_um", (7.0, 14.0))])  # fmt: skip
    plane = [("A", "B.Cu", [(1.0, 1.0), (39.0, 1.0), (39.0, 19.0), (1.0, 19.0)])]
    gaps = {("Wide", "Default"): 0.6}
    whole = Job(FOOTPRINTS, OUTLINE, CLASSES, {"Wide": ["B"]}, edge_clearance=0.3,
                wires=fixed[0], vias=fixed[1], class_clearances=gaps, keepouts=WALLS,
                planes=plane)  # fmt: skip
    (tmp_path / "direct").mkdir()
    written = {}
    for only in (None, frozenset({"B"})):
        Freerouting().route(replace(whole, only=only), tmp_path, "b")
        direct = write_dsn(tmp_path / "direct" / "b.dsn", FOOTPRINTS, OUTLINE, CLASSES,
                           {"Wide": ["B"]}, edge_clearance=0.3,
                           only=None if only is None else set(only), fixed=fixed,
                           class_clearances=gaps, areas=WALLS,
                           planes=plane if only is None else [])  # fmt: skip
        written[only] = (tmp_path / "b.dsn").read_text()
        assert written[only] == direct.read_text()
    # And each of them is in it: the test is not of two empty files.
    for said in ('(net "A"', '(net "B"', "(type protect)", "(class_class", '(keepout ""',
                 '(plane "A"', '(via "Via[0-1]_1000:500_um" 7000'):  # fmt: skip
        assert said in written[None], said
    assert '(net "B"' in written[frozenset({"B"})]
    assert '(net "A"' not in written[frozenset({"B"})]


def test_a_run_hands_back_the_sessions_wires_and_vias_and_what_the_log_says(tmp_path, stub):
    stub(said=COMPLETED.format(n=3, v=0))
    run = Freerouting().route(Job(FOOTPRINTS, OUTLINE, CLASSES, {}), tmp_path, "b")
    assert run.wires == (
        Wire("A", "F.Cu", 0.5, [(5.0, 10.0), (6.0, 10.0), (6.0, 12.0)]),
        Wire("B", "B.Cu", 1.0, [(25.0, 10.0), (7.0, 10.0)]),
    )
    assert run.vias == (Via("A", "Via[0-1]_800:400_um", (6.0, 12.0)),)
    assert run.unrouted == 3


@pytest.mark.parametrize(
    ("log", "left"),
    [
        ("\n".join([PASS.format(n=2), PASS.format(n=1), COMPLETED.format(n=0, v=4)]), 0),
        ("\n".join([PASS.format(n=2), COMPLETED.format(n=12, v=0), "Saving output"]), 12),
        # One violation is written in the singular.
        (COMPLETED.format(n=3, v=1).replace("1 violations", "1 violation"), 3),
        # The last stage to complete is the one that stands.
        ("\n".join([COMPLETED.format(n=5, v=0), PASS.format(n=4), COMPLETED.format(n=1, v=0)]), 1),
        # A router that stopped before its autorouter was done has not said.
        ("\n".join([PASS.format(n=2), PASS.format(n=1)]), None),
        ("\n".join([COMPLETED.format(n=1, v=0).split(", final score")[0], PASS.format(n=2)]), 2),
        ("Auto-routing stage completed", None),
        ("", None),
    ],
)
def test_what_is_left_unrouted_is_what_the_autorouter_ended_on(log, left):
    assert unrouted(log) == left


def test_a_router_that_fails_or_writes_no_session_is_an_error(tmp_path, monkeypatch):
    whole = Job(FOOTPRINTS, OUTLINE, CLASSES, {})
    monkeypatch.setenv("FREEROUTING", f"{sys.executable} -c 'import sys; sys.exit(3)'")
    with pytest.raises(RouterError, match="freerouting exited 3"):
        Freerouting().route(whole, tmp_path, "b")
    monkeypatch.setenv("FREEROUTING", f"{sys.executable} -c 'print(1)'")
    with pytest.raises(RouterError, match="freerouting exited 0"):
        Freerouting().route(whole, tmp_path, "b")
    monkeypatch.setenv("FREEROUTING", "no-such-router-command")
    with pytest.raises(RouterError, match="not found"):
        Freerouting().route(whole, tmp_path, "b")


@pytest.fixture
def router():
    """Freerouting itself, where there is one."""
    try:
        router_command()
    except RouterError as e:
        pytest.skip(str(e))
    return Freerouting()


def joined(wires, net: str) -> bool:
    """Whether *net*'s wires, taken end to end, join its two pads."""
    reach = {PADS[net][0]}
    segments = [(a, b) for w in wires if w.net == net
                for a, b in zip(w.points, w.points[1:], strict=False)]  # fmt: skip
    while True:
        more = {q for a, b in segments for p, q in ((a, b), (b, a)) if p in reach} - reach
        if not more:
            return PADS[net][1] in reach
        reach |= more


def test_freerouting_routes_a_board_and_says_it_left_nothing(tmp_path, router):
    run = router.route(Job(FOOTPRINTS, OUTLINE, CLASSES, {}), tmp_path, "b")
    assert run.unrouted == 0
    assert joined(run.wires, "A") and joined(run.wires, "B")
    assert {w.width for w in run.wires} == {0.5}


def test_freerouting_says_what_it_could_not_route(tmp_path, router):
    """With the board walled in two on both layers, neither net can be joined."""
    run = router.route(Job(FOOTPRINTS, OUTLINE, CLASSES, {}, keepouts=WALLS), tmp_path, "b")
    assert run.unrouted == 2
    assert not joined(run.wires, "A") and not joined(run.wires, "B")


def test_freerouting_routes_a_board_in_stages(tmp_path, router):
    """The wide net first and alone, then the other around it; laid, the board has both."""
    whole = Job(FOOTPRINTS, OUTLINE, CLASSES, {"Wide": ["B"]})
    routed = staged(router, whole, tmp_path, "b")
    assert [(stage, run.unrouted) for stage, run in routed.runs] == [("power", 0), ("", 0)]
    first = routed.runs[0][1]
    assert {w.net for w in first.wires} == {"B"} and joined(first.wires, "B")
    assert joined(routed.wires, "A") and joined(routed.wires, "B")
    assert {w.width for w in routed.wires if w.net == "B"} == {1.0}
    for left in ("b-power.dsn", "b-power.ses", "freerouting-power.log", "b.dsn", "b.ses",
                 "freerouting.log"):  # fmt: skip
        assert (tmp_path / left).exists(), left
    # The router's settings and its own log go beside its output, not into the home.
    assert (tmp_path / "freerouting").is_dir()
    assert os.environ.get("FREEROUTING__USER_DATA_PATH") is None
    board = Board()
    lay(board, routed)
    nets = [str(find(s, "net")[1]) for s in find_all(board.sexpr(), "segment")]  # type: ignore[index]
    assert set(nets) == {"A", "B"}
    assert len(nets) == sum(len(w.points) - 1 for w in routed.wires)


NOTCH = [(13.0, 5.0), (19.0, 5.0), (19.0, 20.0), (13.0, 20.0)]
SLOT = [(13.0, 4.0), (19.0, 4.0), (19.0, 16.0), (13.0, 16.0)]


@pytest.mark.parametrize(
    ("cut", "how"),
    [
        (NOTCH, {"outline": [(0.0, 0.0), (40.0, 0.0), (40.0, 20.0), (19.0, 20.0), (19.0, 5.0),
                             (13.0, 5.0), (13.0, 20.0), (0.0, 20.0)]}),
        (SLOT, {"cutouts": [SLOT]}),
    ],
    ids=["notch", "cut-out"],
)  # fmt: skip
def test_freerouting_goes_round_what_is_cut_out_of_the_board(tmp_path, router, cut, how):
    """Across the straight way between the two resistors. Told of the box alone, it
    routes over it."""
    off = Polygon(cut)

    def copper(job):
        run = router.route(job, tmp_path, "b")
        assert run.unrouted == 0
        return unary_union([LineString(w.points).buffer(w.width / 2) for w in run.wires])

    boxed = Job(FOOTPRINTS, OUTLINE, CLASSES, {})
    assert copper(boxed).intersects(off)
    assert copper(replace(boxed, **how)).distance(off) >= 0.5


def _beside(x: float, y: float, net: str, ref: str):
    """A part of one pad, 1 mm square, centred on (x, y)."""
    return parse(f'(footprint "P" (at {x} {y}) (property "Reference" "{ref}") '
                 f'(pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") '
                 f'(net "{net}")))')  # fmt: skip


AS_BUILT = {"neck_down": False, "fan_out": False}  # how ``pkidl.build`` has a board routed
BAY = [(16.0 + 4 - 4 * math.cos(a * math.pi / 60), 12 - 4 * math.sin(a * math.pi / 60))
       for a in range(61)]  # fmt: skip
BOX = [(0.0, 0.0), (40.0, 0.0), (40.0, 30.0)]


@pytest.mark.parametrize(
    "notch", [[(24.0, 8.0), (16.0, 8.0)], BAY[::-1]], ids=["square", "round"]
)  # fmt: skip
@pytest.mark.parametrize("gap", [0.3, 0.5])
def test_freerouting_goes_round_a_notch_from_pads_beside_it(tmp_path, router, notch, gap):
    """From a pad over its boundary Freerouting goes outside it, across the notch, and
    says it left nothing: so a notch is a keepout as well."""
    outline = [*BOX, (24.0, 30.0), *notch, (16.0, 30.0), (0.0, 30.0)]
    parts = [_beside(x, y, net, f"{net}{side}")
             for net, y in (("A", 20.0), ("B", 24.0))
             for side, x in ((1, 15.5 - gap), (2, 24.5 + gap))]  # fmt: skip
    off = Polygon([(16, 30), (24, 30), *notch])
    job = Job(parts, outline, [NetClass("Default", 0.2, 0.25)], {})
    run = router.route(job, tmp_path, "b")
    assert run.unrouted == 0 and run.wires
    # As a build routes it may not find the way round, and says so.
    for found in (run, router.route(replace(job, **AS_BUILT), tmp_path, "b")):
        for w in found.wires:
            assert LineString(w.points).buffer(w.width / 2).distance(off) >= 0.5


def test_freerouting_stays_in_from_a_curved_edge_from_pads_that_are_at_its_limit(tmp_path, router):
    """Two pads 0.5 mm from a round board's edge, and between them a wall to 0.55 mm from
    it: no way past. From a pad over its boundary the router goes past the wall's end,
    0.2 mm from the edge, and says it left nothing."""
    edge = Point(20, 20).buffer(14, quad_segs=180)
    up = math.sqrt(13.4998**2 - 3.3**2) - 0.3  # the outer corner of each 0.6 mm square
    pads = [parse(f'(footprint "P" (at {x} {20 - up}) (property "Reference" "{ref}") '
                  '(pad "1" smd rect (at 0 0) (size 0.6 0.6) (layers "F.Cu") (net "A")))')
            for ref, x in (("R1", 17), ("R2", 23))]  # fmt: skip
    wall = [(19.5, 6.55), (20.5, 6.55), (20.5, 33.0), (19.5, 33.0)]
    outline = [(x, y) for x, y in edge.exterior.coords[:-1]]
    run = router.route(Job(pads, outline, [NetClass("Default", 0.2, 0.25)], {},
                           keepouts=[("F.Cu", wall), ("B.Cu", wall)]), tmp_path, "b")  # fmt: skip
    assert run.unrouted == 1 and run.wires == ()


def test_freerouting_goes_through_a_neck_a_track_fits(tmp_path, router):
    """A track of 0.25 mm with 0.5 mm either side of it, through 1.3 mm and not 1.2 mm."""
    for neck, unmade in ((1.3, 0), (1.2, 1)):
        top, bottom = 15 - neck / 2, 15 + neck / 2
        outline = [(0, 0), (15, 0), (15, top), (25, top), (25, 0), (40, 0), (40, 30), (25, 30),
                   (25, bottom), (15, bottom), (15, 30), (0, 30)]  # fmt: skip
        parts = [_beside(8, 15, "A", "A1"), _beside(32, 15, "A", "A2")]
        run = router.route(Job(parts, outline, [NetClass("Default", 0.2, 0.25)], {}), tmp_path, "b")
        assert run.unrouted == unmade, neck


def test_freerouting_routes_on_board_closed_in_by_a_slot(tmp_path, router):
    slot = [(10, 8), (30, 8), (30, 14.75), (29, 14.75), (29, 9), (11, 9), (11, 21), (29, 21),
            (29, 15.25), (30, 15.25), (30, 22), (10, 22)]  # fmt: skip
    parts = [_beside(13, 15, "A", "A1"), _beside(27, 15, "A", "A2"), _beside(5, 15, "B", "B1"),
             _beside(20, 12, "B", "B2")]  # fmt: skip
    job = Job(parts, [*BOX, (0.0, 30.0)], [NetClass("Default", 0.2, 0.25)], {}, cutouts=[slot])
    run = router.route(job, tmp_path, "b")
    # A is joined on the island, and B, from outside it, is left unmade and not laid over.
    assert run.unrouted == 1 and any(w.net == "A" for w in run.wires)
    copper = unary_union([LineString(w.points).buffer(w.width / 2) for w in run.wires])
    assert copper.distance(Polygon(slot)) >= 0.5


def test_freerouting_crosses_a_layer_it_is_to_avoid_in_a_short_hop(tmp_path, router):
    """A track of another net runs the height of the board on the front between the two
    resistors, and the back is ground's pour. The settings stand before the plane: after
    it, Freerouting 2.5.0 would lay nothing and say nothing was left."""
    fence = Wire("C", "F.Cu", 0.5, [(16.0, 0.5), (16.0, 19.5)])
    job = Job(
        FOOTPRINTS,
        OUTLINE,
        CLASSES[:1],
        {},
        wires=[fence],
        fan_out=False,
        quick=True,
        planes=[("GND", "B.Cu", [(0.5, 0.5), (39.5, 0.5), (39.5, 19.5), (0.5, 19.5)])],
    )

    def back(run) -> float:
        assert run.unrouted == 0 and joined(run.wires, "A") and joined(run.wires, "B")
        return sum(math.dist(a, b) for w in run.wires if w.layer == "B.Cu"
                   for a, b in zip(w.points, w.points[1:], strict=False))  # fmt: skip

    open_ = back(router.route(job, tmp_path, "b"))
    kept = back(router.route(replace(job, avoid={"B.Cu": AVOID[0]}), tmp_path, "b", "kept"))
    assert kept < 6 and kept < open_ / 2


def test_freerouting_brings_a_track_to_a_pour_on_the_front_by_way_of_the_back(tmp_path, router):
    """A wall across the front between a pour with a pad in it and the pad to join. As a
    plane, Freerouting 2.5.0 leaves the one connection unmade."""
    pad = ('(footprint "R" (at {x} 10) (property "Reference" "{ref}") '
           '(pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") (net "C")))')  # fmt: skip
    pour = [(3.0, 5.0), (10.0, 5.0), (10.0, 15.0), (3.0, 15.0)]
    job = Job([parse(pad.format(x=x, ref=ref)) for x, ref in ((5, "C1"), (8, "C2"), (25, "C3"))],
              OUTLINE, CLASSES[:1], {}, keepouts=[("F.Cu", WALL)], planes=[("C", "F.Cu", pour)],
              fan_out=False, quick=True, wired=frozenset({"C"}))  # fmt: skip
    run = router.route(job, tmp_path, "b")
    assert run.unrouted == 0 and len(run.vias) == 2
    assert {w.layer for w in run.wires} == {"F.Cu", "B.Cu"}


def test_a_run_of_some_nets_is_told_of_the_others_copper_as_areas():
    vias = (Via("A", "Via[0-1]_800:400_um", (10.0, 5.0)),
            Via("B", "Via[0-1]_800:400_um", (10.0, 15.0)))  # fmt: skip
    wires = (Wire("A", "F.Cu", 0.2, [(5.0, 5.0), (25.0, 5.0)]),
             Wire("B", "F.Cu", 0.2, [(5.0, 15.0), (25.0, 15.0)]))  # fmt: skip
    square = [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0)]
    job = Job([], [], [NetClass("Default", 0.2, 0.2)], {}, wires=wires, vias=vias,
              planes=[("A", "B.Cu", square), ("B", "B.Cu", square)])  # fmt: skip
    assert alone(job) is job
    asked = alone(replace(job, only=frozenset({"B"})))
    assert list(asked.wires) == [wires[1]] and list(asked.vias) == [vias[1]]
    assert [net for net, _, _ in asked.planes] == ["B"]
    track, front, back = asked.keepouts
    assert [track[0], front[0], back[0]] == ["F.Cu", "F.Cu", "B.Cu"]
    assert Polygon(front[1]).buffer(1e-6).covers(Point(10, 5).buffer(0.4))
    line = LineString([(5, 5), (25, 5)])
    assert Polygon(track[1]).buffer(1e-6).covers(line.buffer(0.1))
    assert line.buffer(0.11).covers(Polygon(track[1]))
