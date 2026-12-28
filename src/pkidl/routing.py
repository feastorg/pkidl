"""Routing: what a router is asked, what it hands back, and the stages a board is routed in.

A router is an engine behind one interface (``Router``). It is given a ``Job`` and
proposes tracks and vias; nothing here touches a board until ``lay`` puts a proposal on
one. What a router says of its own work (``Run.unrouted``) is reported, not trusted:
KiCad's DRC judges the board the routes are written into.

``staged`` routes a board in up to three runs:

1. **power**: the nets of every class but the first (Default), alone, with neck-down
   off. A router that may neck narrows a wide track along whole runs, not only into
   pins.
2. everything left, around those, fixed, necking where the job lets a track neck.
3. **cross**, only on a board with planes: whatever the corridors between the pours
   left unconnected, which may now cross a signal net's pour and never a power one.

``poured`` routes a board whose pours are to carry their nets: with the pours known to
the router and free to be crossed, then checked. A router told of a pour counts every
pad on it as joined, and tracks across the pour can leave a piece of it apart with
pads on it. Where the check finds that of a run that made every connection, what was
cut off is joined to the rest of its net by a track: the run's tracks are kept, the
router is told of the pours as they fill round them, less each pad its pour joins to
nothing and each piece that joins only pads cut off, and is asked for the nets cut
off alone. The check is asked again of what it lays. Where that does not mend it, the
board is routed again with that net carried by tracks, the pour beside them. Either
way what was cut off is in the result.

``path_first`` routes again a board that was left with connections unmade, where a class
wider than Default is of nets a current goes through: the copper between the ends of
each current's way alone, at its class's width, and then all the rest round it at
Default's, the branches of those nets among it. It is the routing only where it leaves
fewer connections unmade.

``relieved`` mends what the board that is written is then found to have wrong where it
can be mended with no connection changed: a pad starved of its pour that something else joins
to its net is taken off the pour.

``pkidl.route.Freerouting`` is the first router.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from pkidl.dsn import Via, Wire, via_size
from pkidl.fill import unnet
from pkidl.project import NetClass
from pkidl.sexpr import Node, find, find_all

if TYPE_CHECKING:
    from pkidl.board import Board
    from pkidl.fill import Cut
    from pkidl.paths import Measured

Point = tuple[float, float]

POWER, CROSS, POURED, JOIN, PATH = "power", "cross", "poured", "join", "path"
OPEN, EASED = "open", "eased"
# How many times its length a track costs on a layer kept for a pour, and then where that
# leaves connections unmade. Dearer, a track is shorter there; cheaper, a dense board can
# still be routed (docs/design/board-files.md has what each came to).
AVOID = (12.0, 3.0)
TURNS = 5  # the times a board's pours are checked again for pads taken off them
JOINS = 3  # the times what a run left cut off is joined by track, and checked again
Plane = tuple[str, str, Sequence[Point]]  # net, layer, hole-free polygon in board mm
# How a board's pours stand with wires and vias laid and pads off them (``poured``).
Refill = Callable[[Sequence[Wire], Sequence[Via], Sequence[str]],
                  tuple[Mapping[str, str], Sequence[Plane], Sequence[Node],
                        Sequence[Via]]]  # fmt: skip


@dataclass(frozen=True)
class Job:
    """One run of a router: what it routes, around what, and how.

    *footprints* are placed board nodes and *outline* the board edge as a closed
    polygon, in board millimetres, with *cutouts* the closed polygons cut out of the
    board within it; the router is kept *edge_clearance* from both and *hole_clearance*
    from an unplated hole, as KiCad is asked to hold them. *netclasses* and their
    *members* are as ``pkidl.project.write_project`` takes them: the first is Default.
    With *only*, just those nets are routed and every pin stays an obstacle. *wires* and
    *vias* are there before routing and kept; those of *loose* the router starts from,
    and may move. The planes of the nets of *wired* are areas of a face that a track may
    be brought to by either face, and *held* are strokes across those, which keep other
    nets' tracks out and are no copper of the board (``pkidl.around.held``).
    *class_clearances* is the clearance between two classes' nets, in mm, over their
    own. *keepouts* (layer, polygon) hold every track and via out. *planes* (net, layer,
    hole-free polygon, as ``pkidl.fill.prefill`` makes them) are pours the router may
    connect through.

    How: *neck_down* lets a track narrow into a pin; *fan_out* lets the router lead
    each SMD pad out to a via before it routes, which a router may do with a narrower
    track whatever *neck_down* is; *cross_planes* lets another net's track cross a
    plane; *quick* leaves out the router's fan-out and its optimising passes. On each layer
    of *avoid* a track costs the router that many times its length.
    """

    footprints: Sequence[Node]
    outline: Sequence[Point]
    netclasses: Sequence[NetClass]
    members: Mapping[str, Sequence[str]]
    edge_clearance: float = 0.5
    hole_clearance: float = 0.25
    only: frozenset[str] | None = None
    wires: Sequence[Wire] = ()
    vias: Sequence[Via] = ()
    class_clearances: Mapping[tuple[str, str], float] | None = None
    keepouts: Sequence[tuple[str, Sequence[Point]]] = ()
    planes: Sequence[Plane] = ()
    neck_down: bool = True
    fan_out: bool = True
    cross_planes: bool = True
    quick: bool = False
    cutouts: Sequence[Sequence[Point]] = ()
    avoid: Mapping[str, float] = field(default_factory=dict)
    loose: tuple[Sequence[Wire], Sequence[Via]] = ((), ())
    wired: frozenset[str] = frozenset()
    held: Sequence[Wire] = ()


@dataclass(frozen=True)
class Run:
    """What one run of a router hands back: the wiring of the nets it routed, the job's
    own wires and vias on those nets among it, and how many connections the router
    says it left unmade (None where it does not say)."""

    wires: tuple[Wire, ...]
    vias: tuple[Via, ...]
    unrouted: int | None = None


class Router(Protocol):
    def route(self, job: Job, outdir: Path, name: str, stage: str = "") -> Run:
        """Route *job*. What the router reads, writes and logs is left in *outdir*,
        named for the board (*name*) and the *stage* of its routing this run is."""
        ...


@dataclass(frozen=True)
class Routed:
    """The tracks and vias proposed for a board, each once, and the runs they came
    from in the order they were made: (stage, run), the stage with no name being the
    one that routes everything left."""

    wires: tuple[Wire, ...]
    vias: tuple[Via, ...]
    runs: tuple[tuple[str, Run], ...]
    # What a run with the pours known left cut off, and what each check of a track
    # laid to join it still found: for which it was joined by track (``joined``), or
    # the board routed again with those nets carried by tracks (``poured``).
    cut: tuple[Cut, ...] = ()
    # What the same check finds of the board as it was routed last, where that was
    # without its pours: they are still drawn, round the tracks that carry their nets,
    # and what they leave wrong is on the board that is written. Once ``relieved``, what
    # the last check finds of the board that is written, however it was routed.
    left: tuple[Cut, ...] = ()
    # Each pad a join took off its pour (``poured``), a line a pad: the pad, its net, and
    # that a track joins it.
    unjoined: tuple[str, ...] = ()
    # Each pad whose relief a pour starved and that its net joins by something else, which
    # is joined to its pours solidly for it (``relieved``), a line a pad.
    solid: tuple[str, ...] = ()
    # Whose word it is that the pours join what they are left to: ``KiCad``, or
    # ``model`` for pkidl's model of KiCad's fill. Empty where nothing was asked.
    judge: str = ""
    # Each track and via the board that is written has in an area kept clear of copper
    # (``pkidl.build.kept_out``), a line each: nothing is changed for it.
    kept_out: tuple[str, ...] = ()
    # Each path the board file said, as the copper of the board that is written has it
    # (``pkidl.paths``): what the tracks of each stretch come to, and its neck through
    # all the copper of its net, pours among it as pkidl's model fills them
    # (``pkidl.neck``). In the order statements have (``pkidl.intent.canonical``): by
    # the file each was written in, then its line, then what it says. Nothing is
    # changed for it.
    paths: tuple[Measured, ...] = ()
    # Each net that kept its pour though a run left some of it cut off, a line a net:
    # the track and vias laid to join what was cut off to the rest of it, which the
    # check then found joined.
    joined: tuple[str, ...] = ()
    # The pads taken off their pours for those joins, as ``C5.1``: the pour joined each
    # to nothing, and the track does. Each is a line of ``unjoined``.
    taken_off: tuple[str, ...] = ()
    # What came of routing it again with its paths first (``path_first``), as a
    # sentence: empty where that was not tried. Where it is the routing, *first* is the
    # nets whose paths were laid so, each with the width of it in millimetres: the rest
    # of each net is no wider than Default.
    again: str = ""
    first: tuple[tuple[str, float], ...] = ()

    @property
    def unmade(self) -> int | None:
        """How many connections it leaves unmade, at the least: what the last run says it
        did, or the pieces of poured nets the last check found cut off, where those are
        more. Not the two together: a pad of a poured net that no track reaches is one of
        each. None where the run does not say."""
        if not self.runs or self.runs[-1][1].unrouted is None:
            return None
        return max(self.runs[-1][1].unrouted, sum(not c.starved for c in self.left))


def staged(router: Router, job: Job, outdir: Path, name: str) -> Routed:
    """Route the whole board *job* describes, in stages (see the module).

    The job's ``class_clearances`` hold from the second stage on, between the first
    stage's copper and the rest. Its planes are ones every other net keeps out of
    until the last stage. Each stage says which nets it routes and how: what *job*
    has for ``only``, ``cross_planes`` and ``quick`` is not read. Its ``neck_down`` is
    whether a track may neck at all: the power stage never does, and the others do
    only where it is set. With ``fan_out`` off no stage fans out, the power stage
    included; with it on, the stages that are quick still do not.
    """
    power = frozenset(n for c in job.netclasses[1:] for n in job.members.get(c.name, ()))
    authored, vias = list(job.wires), list(job.vias)
    keepouts, planes = list(job.keepouts), list(job.planes)
    # Against planes, two of Freerouting 2.5.0's stages cost minutes for nothing: on one
    # board the optimizer's every pass was rejected (its output is byte-identical without
    # it, 2026-11-11) and fan-out spent 220 s in one pass, oscillating on a ground net.
    # Left out of the runs with planes; the result is checked on the filled board.
    quick = bool(planes)
    runs: list[tuple[str, Run]] = []
    # Every fixed via is an obstacle in every stage, whichever net it is on.
    fixed_wires, fixed_vias = authored, vias
    if power:
        # Only the power nets' pours are planes here: a plane makes its net one the router
        # connects, and the signal nets wait for the second stage. Their pours are plain
        # keepouts meanwhile, so the power routes still keep out of them.
        first = router.route(
            replace(
                job,
                only=power,
                class_clearances=None,
                keepouts=[
                    *keepouts,
                    *((layer, poly) for n, layer, poly in planes if n not in power),
                ],
                planes=[p for p in planes if p[0] in power],
                neck_down=False,
                cross_planes=not planes,
                quick=False,
            ),
            outdir,
            name,
            POWER,
        )
        runs.append((POWER, first))
        # A fixed via on a net this stage does not route may not come back: keep each once.
        kept = {(v.net, v.at) for v in first.vias}
        fixed_wires = _with(list(first.wires), authored)
        fixed_vias = [*first.vias, *(v for v in vias if (v.net, v.at) not in kept)]
    rest = router.route(
        replace(
            job,
            only=None,
            wires=fixed_wires,
            vias=fixed_vias,
            neck_down=job.neck_down,
            cross_planes=not planes,
            quick=quick,
        ),
        outdir,
        name,
    )
    runs.append(("", rest))
    wires, routed_vias = list(rest.wires), list(rest.vias)
    if planes:
        # Everything routed so far is fixed, so only the missing connections are routed,
        # and the pours they cut show in the filled board's regions. The power nets are
        # complete by now, so their pours are plain keepouts here.
        signal_nets = frozenset(
            str(n[-1])
            for fp in job.footprints
            for pad in find_all(fp, "pad")
            if (n := find(pad, "net")) is not None and str(n[-1])
        ) - power  # fmt: skip
        last = router.route(
            replace(
                job,
                only=signal_nets,
                wires=_with(wires, authored),
                vias=routed_vias,
                keepouts=[*keepouts, *((layer, poly) for n, layer, poly in planes if n in power)],
                planes=[p for p in planes if p[0] not in power],
                neck_down=job.neck_down,
                cross_planes=True,
                quick=quick,
            ),
            outdir,
            name,
            CROSS,
        )
        runs.append((CROSS, last))
        # The run hands back only the nets it routes: the rest carry forward.
        wires = [*last.wires, *(w for w in wires if w.net not in signal_nets)]
        routed_vias = [*last.vias, *(v for v in routed_vias if v.net not in signal_nets)]
    return Routed(tuple(_with(wires, authored)), tuple(routed_vias), tuple(runs))


def poured(
    router: Router,
    job: Job,
    outdir: Path,
    name: str,
    cut: Callable[..., Sequence[Cut]],
    refill: Refill | None = None,
) -> Routed:
    """Route the whole board *job* describes with its pours carrying their nets, where
    they can be shown to (see the module).

    The job's planes are the pours. A run of the ``poured`` stage routes everything with
    them known and free to be crossed, without the router's optimising passes, which
    cost minutes against a plane; *cut* is then asked what the wires and vias it
    proposes leave cut off (``pkidl.fill.cut_off`` on the board with them laid). With
    nothing cut off and nothing the router says it left unmade, that run is the
    routing.

    A run that made every connection and left pads of poured nets cut off is mended
    first, where *refill* is given. It is asked how the pours stand with the run's
    wires and vias laid and the pads taken off so far off them: the pads cut off that
    their pour joins to nothing, each with its net, to take off it; the planes the
    pours fill to with those taken off as well, less each piece that joins only pads
    cut off; and the footprints as the router is to be told of them, which have the
    pads one track joins together on no net but for one. A run of the ``join`` stage
    then routes the nets cut off alone, the run's copper fixed, those planes theirs and
    the planes of each net it does not route keepouts: a pad on no plane is one the
    router has to bring to the rest of its net, by a track that ends on a pad or a
    track of the net or in its pour. *cut* is asked of what it lays, with the pads
    taken off as its third argument. Where it finds nothing that is the routing:
    ``Routed.joined`` says what was laid for each net, ``Routed.taken_off`` and
    ``Routed.unjoined`` each pad taken off. A relief it names as starved is something
    found, as it is of a run of ``poured``: a join is not kept for it.
    A connection the router says it left unmade does not undo that: each one it was
    asked for is of a net the check is of. A check that still finds something cut off
    is mended the same way, ``JOINS`` times at most, and not again once the router has
    said it left a connection unmade. Nothing is joined for a run of ``poured`` that
    left a connection unmade, by a run that lays nothing, for a net with no pour, or
    where nothing found is cut off but only starved.

    A run told to avoid a layer that leaves a connection unmade is given back as it is,
    for the board to be routed with the layer open (``opened``).

    Otherwise the nets the run left cut off lose their planes, nothing laid to join
    them is kept, and the board is routed again, by ``staged`` once no plane is left:
    what is routed last is the routing, and ``Routed.cut`` has what each earlier check
    found cut off. A board routed by
    ``staged`` still has its pours drawn, as copper beside the tracks, and *cut* is
    asked of it too: what it finds is ``Routed.left``, and nothing is changed for it.
    Only the nets that have pours are checked. What a router says it left unmade of
    the others, and of a board routed with no pour left, is in each ``Run`` and is its
    own word.
    """
    planes, runs, cuts, turn = list(job.planes), [], [], 0
    stood: list[Routed] = []  # each board that made every connection but for what was cut off
    while planes:
        turn += 1
        stage = POURED if turn == 1 else f"{POURED}-{turn}"
        known = replace(job, planes=planes, cross_planes=True, quick=True)
        run = router.route(known, outdir, name, stage)
        runs.append((stage, run))
        found = list(cut(run.wires, run.vias))
        cuts += found
        if not found and not run.unrouted:
            return Routed(tuple(_with(list(run.wires), list(job.wires))), tuple(run.vias),
                          tuple(runs), tuple(cuts))  # fmt: skip
        if (job.avoid or job.held) and run.unrouted:
            # Too dense for a layer to be kept: ``opened`` has it routed with none.
            return Routed(tuple(_with(list(run.wires), list(job.wires))), tuple(run.vias),
                          tuple(runs), tuple(cuts), left=tuple(found))  # fmt: skip
        if refill is not None and not run.unrouted:
            mended = _join(router, known, outdir, name, stage, run, found, cut, refill,
                           runs, cuts)  # fmt: skip
            if mended is not None and not mended.left:
                return mended
            stood += [mended] if mended is not None else []
        if not run.unrouted:
            stood.append(Routed(tuple(_with(list(run.wires), list(job.wires))), tuple(run.vias),
                                ((stage, run),), left=tuple(found)))  # fmt: skip
        # The nets cut off give up their pours. Where none of them has one left to give,
        # a run that left a connection unmade or a net already carried by tracks, there
        # is no net to blame and every pour gives way: each turn has fewer than the last.
        lost = {c.net for c in found} & {net for net, _, _ in planes}
        planes = [p for p in planes if p[0] not in lost] if lost else []
    rest = staged(router, replace(job, planes=(), held=()), outdir, name)
    left = tuple(cut(rest.wires, rest.vias)) if job.planes else ()
    last = Routed(rest.wires, rest.vias, (*runs, *rest.runs), tuple(cuts), left)
    best = min(stood, key=lambda r: r.unmade or 0, default=last)
    if last.unmade is None or best.unmade is None or best.unmade >= last.unmade:
        return last
    its = best.runs[-1]
    return replace(
        best, runs=(*(r for r in last.runs if r[1] is not its[1]), its), cut=tuple(cuts),
        again=f"routed again with its cut pours' nets carried by tracks: {last.unmade} "
        f"connections unmade, and no fewer than the {best.unmade} it left before",
    )  # fmt: skip


def _join(
    router: Router,
    job: Job,
    outdir: Path,
    name: str,
    stage: str,
    run: Run,
    found: Sequence[Cut],
    cut: Callable[..., Sequence[Cut]],
    refill: Refill,
    runs: list[tuple[str, Run]],
    cuts: list[Cut],
) -> Routed | None:
    """The routing of *job*, a run of ``poured`` with its planes, with what its *run*
    left cut off (*found*) joined to the rest of its net by track, the pours kept: None
    where that is not done or the check does not pass it (``poured``). Each run made
    for it is added to *runs* and what each check of one finds to *cuts*, either way."""
    pours = {net for net, _, _ in job.planes}
    wires, vias = list(run.wires), list(run.vias)
    off: dict[str, str] = {}  # each pad taken off its pour, and its net
    laid: dict[str, tuple[float, set[str], int]] = {}  # a net: mm of track, on, vias
    for turn in range(1, JOINS + 1):
        nets = frozenset(c.net for c in found)
        if not nets <= pours or all(c.starved for c in found):
            return None
        more, pieces, footprints, stitches = refill(wires, vias, tuple(off))
        sewn = {(v.net, v.at) for v in stitches}
        off.update((pad, net) for pad, net in more.items() if net in nets)
        named = f"{stage}-{JOIN}" if turn == 1 else f"{stage}-{JOIN}-{turn}"
        join = router.route(
            replace(
                job,
                footprints=footprints,
                only=nets,
                wires=_with(list(wires), list(job.wires)),
                # The stitches join pieces of pour that are not to be asked for. They are
                # put in afresh round what is laid, so they are not among it.
                vias=[*vias, *stitches],
                # Its tracks are of the nets whose pours are theirs to cut.
                avoid={},
                held=(),
                # The pour of a net not routed here is whole by the check: no track
                # is laid across as much of it as is its plane. The nets that are
                # routed here cross each other's, as in the run with the pours known.
                keepouts=[
                    *job.keepouts,
                    *((layer, poly) for n, layer, poly in pieces if n in pours - nets),
                ],
                planes=[p for p in pieces if p[0] in nets],
            ),
            outdir,
            name,
            named,
        )
        join = replace(join, vias=tuple(v for v in join.vias if (v.net, v.at) not in sewn))
        runs.append((named, join))
        had, holed = {s for w in wires for s in _segments(w)}, {(v.net, v.at) for v in vias}
        new = [s for w in join.wires for s in _segments(w) - had]
        drilled = [v for v in join.vias if (v.net, v.at) not in holed]
        if not (new or drilled):
            break
        for net in sorted(nets & ({of for of, _, _ in new} | {v.net for v in drilled})):
            mm, on, holes = laid.get(net, (0.0, set(), 0))
            laid[net] = (
                mm + _length(join.wires, net) - _length(wires, net),
                on | {layer for of, layer, _ in new if of == net},
                holes + sum(v.net == net for v in drilled),
            )
        wires = [*join.wires, *(w for w in wires if w.net not in nets)]
        vias = [*join.vias, *(v for v in vias if v.net not in nets)]
        # Every connection this run was asked for is of a net the check is of: what
        # it says it left unmade is no verdict where the check finds nothing.
        found = list(cut(wires, vias, tuple(off)))
        cuts += found
        if found and join.unrouted:
            break
        if not found:
            break
    # What is still cut off keeps no word of a join: the pads joined are the rest.
    still = {pad for c in found if not c.starved for pad in c.pads}
    if not laid or (found and not still):
        return None
    said = []
    for net, (mm, on, holes) in laid.items():
        by = [f"{round(mm, 3):g} mm of track on {' and '.join(sorted(on))}"] if on else []
        by += ["1 via"] if holes == 1 else [f"{holes} vias"] if holes else []
        what = "some of what" if any(c.net == net for c in found) else "what"
        said.append(f"{net} keeps its pour: {' and '.join(by)} "
                    f"{'joins' if len(by) == 1 and holes < 2 else 'join'} {what} was "
                    f"cut off to the rest of {net}")  # fmt: skip
    return Routed(
        tuple(_with(wires, list(job.wires))), tuple(vias), ((stage, run),) if found else
        tuple(runs), tuple(cuts), left=tuple(found),
        joined=tuple(said), taken_off=tuple(off),
        unjoined=tuple(f"{pad} is taken off the pour of {net}, which joins it to "
                       f"nothing: a track joins it to the rest of {net}"
                       for pad, net in off.items() if pad not in still),
    )  # fmt: skip


def _length(wires: Sequence[Wire], net: str) -> float:
    """How long the *wires* of *net* are, in mm."""
    return sum(math.dist(a, b) for w in wires if w.net == net
               for a, b in zip(w.points, w.points[1:], strict=False))  # fmt: skip


def relieved(
    routed: Routed,
    found: Sequence[Cut],
    check: Callable[[Sequence[str]], Sequence[Cut]],
    otherwise: Callable[[Sequence[Cut], Sequence[str]], Collection[str]],
    turns: int = TURNS,
) -> Routed:
    """*routed* with each pad whose relief a pour starves, and whose net joins it without
    that relief, joined to its pours solidly.

    *found* is what the check found of the board as routed. *otherwise* says which of the
    pads it names as starved (``Cut.starved``) the net joins by something else, on the
    board with the pads made solid so far (``pkidl.fill.otherwise``). Those are made solid,
    *check* is asked what it finds with them so, and of what it finds the same is asked,
    since a pad joined solidly can change what another's relief reaches. It ends when a
    check names no pad to change, or after *turns* checks.

    ``Routed.solid`` names each pad, and ``Routed.left`` is what the last check found: a
    starved pad that nothing else joins is there, left as it was. No track or via is
    changed, and where no pad is made solid *check* is not asked. A pad a join took off its
    pour (``Routed.taken_off``) stays off it."""
    found, solid, said = list(found), [], []
    for _ in range(turns):
        starved = {pad: c for c in found if c.starved for pad in c.pads
                   if pad not in solid and pad not in routed.taken_off}  # fmt: skip
        joined = otherwise(list(starved.values()), tuple(solid)) if starved else ()
        take = [pad for pad in starved if pad in joined]
        if not take:
            break
        for pad in take:
            c = starved[pad]
            on = f" on {c.layer}" if c.layer else ""
            said.append(f"{pad} is joined solidly to the pour of {c.net}, which starved its "
                        f"relief{on}: it takes more heat to solder")  # fmt: skip
        solid += take
        found = list(check(tuple(solid)))
    return replace(routed, left=tuple(found), solid=tuple(said))


@dataclass(frozen=True)
class _Within:
    """A router whose every stage is one of *stage*, so that what it writes is beside what
    was written before and not over it."""

    router: Router
    stage: str

    def route(self, job: Job, outdir: Path, name: str, stage: str = "") -> Run:
        return self.router.route(job, outdir, name, f"{self.stage}-{stage or 'rest'}")


def path_first(
    router: Router,
    job: Job,
    outdir: Path,
    name: str,
    ends: Mapping[str, Collection[str]],
    cut: Callable[..., Sequence[Cut]],
    refill: Refill | None,
    now: Routed,
) -> Routed:
    """*now*, what ``poured`` made of *job*, or the board routed again with its paths
    first where that leaves fewer connections unmade.

    *ends* is, for each net of a class wider than Default, the pads (``U1.4``) that the
    ways of the currents on it end at. A run of the ``path`` stage lays those nets alone,
    each between those pads and at its class's width: any other pad of the net is kept
    clear of, as one of another net. The whole board is then ``poured`` round that
    copper, every net in Default, so a branch is as wide as any other track. A net with
    a pour has its path laid as well: how much of the pour is between two pads is not
    known, and it may be less than a track.

    It is tried only where *now* leaves a connection unmade and says how many, and is
    dropped where a path is not made whole or where no fewer are left: ``Routed.again``
    says which. A board that *now* makes whole is *now*, and nothing is run."""
    wide = {net: c.track_width for c in job.netclasses[1:]
            for net in job.members.get(c.name, ()) if net in ends}  # fmt: skip
    if not now.unmade or not wide:
        return now
    off = {f"{_ref(fp)}.{pad[1]}" for fp in job.footprints for pad in find_all(fp, "pad")
           if (n := find(pad, "net")) is not None and str(n[-1]) in wide
           and f"{_ref(fp)}.{pad[1]}" not in ends[str(n[-1])]}  # fmt: skip
    first = router.route(
        replace(job, footprints=unnet(list(job.footprints), off), only=frozenset(wide),
                planes=(), held=(), neck_down=False),
        outdir, name, PATH,
    )  # fmt: skip
    if first.unrouted != 0:
        return replace(now, again=f"{now.unmade} connections are unmade, and the board's paths "
                       "could not be made whole by themselves")  # fmt: skip
    kept = {(v.net, v.at) for v in first.vias}
    rest = poured(
        _Within(router, PATH),
        replace(job, netclasses=job.netclasses[:1], members={},
                wires=_with(list(first.wires), list(job.wires)),
                vias=[*first.vias, *(v for v in job.vias if (v.net, v.at) not in kept)]),
        outdir, name, cut, refill,
    )  # fmt: skip
    if rest.unmade is None or rest.unmade >= now.unmade:
        return replace(now, again=f"{now.unmade} connections are unmade, and no fewer with the "
                       f"board's paths routed first: {rest.unmade}")  # fmt: skip
    runs = tuple((f"{PATH}-{stage or 'rest'}", run) for stage, run in rest.runs)
    return replace(
        rest, runs=(*now.runs, (PATH, first), *runs), cut=(*now.cut, *rest.cut),
        first=tuple(sorted(wide.items())),
        again=f"routed again with its paths first: {rest.unmade} connections unmade, where "
        f"{now.unmade} were",
    )  # fmt: skip


@dataclass(frozen=True)
class Sparing:
    """A router that is held hard to the layers a job avoids, and no harder than makes the
    connections. A track there costs it the first of its *costs* times its length. What that
    run leaves unmade it is asked for again with the layers open, from the board as the run
    left it, whose tracks it may move to make way; where some are still unmade, all of the
    job is routed at the next cost, and so on. The run is the first that leaves nothing
    unmade, or the one that leaves the least. Files are named for the stage, with ``eased``
    for each later cost and ``open`` for what was asked for again. The strokes
    a job holds its pours by (``Job.held``) are there at each cost, and not for what is
    asked for again. A job that avoids no layer and holds no pour is the router's as it
    is."""

    router: Router
    costs: Sequence[float] = AVOID

    def route(self, job: Job, outdir: Path, name: str, stage: str = "") -> Run:
        if not (job.avoid or job.held):
            return self.router.route(job, outdir, name, stage)
        held = list(job.held)
        job = replace(job, held=())

        def named(*more: str) -> str:
            return "-".join(filter(None, (stage, *more)))

        best: Run | None = None
        for turn, cost in enumerate(self.costs if job.avoid else self.costs[:1]):
            eased = [EASED] * turn
            hard = replace(job, avoid=dict.fromkeys(job.avoid, cost),
                           wires=[*job.wires, *held])  # fmt: skip
            run = self.router.route(hard, outdir, name, named(*eased))
            run = replace(run, wires=_less(run.wires, held))
            if run.unrouted:
                kept = {(v.net, v.at) for v in job.vias}
                own = {s for w in job.wires for s in _segments(w)}
                rest = replace(
                    job,
                    avoid={},
                    loose=([w for w in run.wires if not _segments(w) <= own],
                           [v for v in run.vias if (v.net, v.at) not in kept]),
                )  # fmt: skip
                more = self.router.route(rest, outdir, name, named(*eased, OPEN))
                if more.unrouted is not None and more.unrouted < run.unrouted:
                    run = more
            if best is None or (run.unrouted or 0) < (best.unrouted or 0):
                best = run
            if not best.unrouted:
                break
        assert best is not None
        return best


def opened(
    router: Router,
    job: Job,
    make: Callable[[Router, Job], Routed],
    now: Routed,
) -> Routed:
    """*now*, what *make* made of *job* with tracks kept off the layers it says to avoid,
    or what it makes with every layer open, where that leaves fewer connections unmade:
    an unmade connection is worse than a pour that is cut. It is the last resort, after
    each run that left some was asked for those alone (``Sparing``). Nothing is run for a board
    *now* makes whole, or a job that avoids no layer. ``Routed.again`` says what came of
    it."""
    if not now.unmade or not (job.avoid or job.held):
        return now
    pours = sorted({w.net for w in job.held})
    of = " and ".join([*sorted(job.avoid), *(f"the pour of {net}" for net in pours)])
    free = make(_Within(router, f"all-{OPEN}"), replace(job, avoid={}, held=()))
    said = [now.again] if now.again else []
    if free.unmade is None or free.unmade >= now.unmade:
        said.append(f"{now.unmade} connections are unmade, and no fewer with {of} open to every "
                    f"track: {free.unmade}")  # fmt: skip
        return replace(now, again="; ".join(said))
    said.append(f"routed again with {of} open to every track: {free.unmade} connections unmade, "
                f"where {now.unmade} were")  # fmt: skip
    runs = tuple((f"all-{OPEN}-{stage or 'rest'}", run) for stage, run in free.runs)
    return replace(free, runs=(*now.runs, *runs), cut=(*now.cut, *free.cut),
                   again="; ".join([*said, *([free.again] if free.again else [])]))  # fmt: skip


def _ref(fp: Node) -> str:
    return next(str(p[2]) for p in find_all(fp, "property") if p[1] == "Reference")


def lay(board: Board, routed: Routed) -> None:
    """Put what was *routed* on *board*: a track for each segment of each wire, and
    each via."""
    for w in routed.wires:
        for a, b in zip(w.points, w.points[1:], strict=False):
            board.track(a, b, w.width, w.net, w.layer)
    for v in routed.vias:
        board.via(v.at, *via_size(v.padstack), v.net)


def _less(wires: Sequence[Wire], strokes: Sequence[Wire]) -> tuple[Wire, ...]:
    """*wires* without what of them lies along one of *strokes* of their net, which a router
    may hand back in pieces, or with a track it brought to one."""
    if not strokes:
        return tuple(wires)
    along: dict[tuple[str, str], list[Wire]] = {}
    for s in strokes:
        along.setdefault((s.net, s.layer), []).append(s)

    def on(at: Point, s: Wire) -> bool:
        (x0, y0), (x1, y1) = s.points[0], s.points[-1]
        long = math.hypot(x1 - x0, y1 - y0)
        t = ((at[0] - x0) * (x1 - x0) + (at[1] - y0) * (y1 - y0)) / long
        off = abs((at[0] - x0) * (y1 - y0) - (at[1] - y0) * (x1 - x0)) / long
        return off < 0.001 and -0.001 < t < long + 0.001

    left = []
    for w in wires:
        own: list[Point] = []
        for a, b in zip(w.points, w.points[1:], strict=False):
            if any(on(a, s) and on(b, s) for s in along.get((w.net, w.layer), ())):
                left += [replace(w, points=own)] if own else []
                own = []
            else:
                own = [*(own or [a]), b]
        left += [replace(w, points=own)] if own else []
    return tuple(left)


def _with(wires: list[Wire], authored: list[Wire]) -> list[Wire]:
    """*wires* plus each *authored* wire the router did not hand back. The router rounds
    what it hands back and may reverse it, so segments are compared to the micrometre."""
    have = {s for w in wires for s in _segments(w)}
    return wires + [w for w in authored if not _segments(w) <= have]


def _segments(w: Wire) -> set[tuple]:
    pts = [(round(x, 3), round(y, 3)) for x, y in w.points]
    return {(w.net, w.layer, frozenset((a, b))) for a, b in zip(pts, pts[1:], strict=False)}
