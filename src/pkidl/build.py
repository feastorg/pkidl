"""Build: a board's KiCad files, from what its board file said.

``build`` solves the statements, puts each part where the solution has it, draws each
area kept clear of copper as a rule area, has a router route the board if the board
file said ``route()``, and writes the board and its project. The ``Board`` is left as
it was: built twice, it gives the same files twice.

A board is not built from statements that conflict or do not hold, or with a part nothing
places: ``BuildError`` says each, with the line it was written on. A router that leaves
connections unmade does not stop the build. What it says is in the result
(``Built.routed``), and KiCad's DRC judges the board that was written. What a run with the
pours known leaves cut off is joined to the rest of its net by a track where one can be
laid, the pour kept, and the result says so (``Routed.joined``). A pad whose relief its pour
starves and that its net joins by something else is joined to the pour solidly, which is no
reason to route again, and the result names it (``Routed.solid``). A track or a via the
routed board has in an area kept clear of copper is in the result too (``Routed.kept_out``):
the router was told of the area, and the board is checked for what it did. Each ``path`` the
board file said is measured on the routed board, and what its copper comes to is in the
result as well (``Routed.paths``). Each pin a path goes to that a track of its width cannot
come to is found before the router is run, and the track is laid narrower for the last of
the way in to it (``Built.tight``, ``pkidl.reach``). Those stretches are in a group for the
pin (``in to U1.17``), and ``<name>.kicad_dru`` lets that group, and nothing else, be as
narrow as it was laid. The reading of a path that goes to such a pin says how narrow and how
far.

A net a ``path`` goes through whose current needs a wider track than the board's
``rules(track=)`` is in a net class of that width, named for it (``0.562 mm``): the
router lays the whole net that wide, the project has the class and its nets, and
``<name>.kicad_dru`` beside it holds KiCad to the width as the least a track of the
class may be, which a class alone does not, and says above each rule the current that
needs it. The file is the build's, by a line under its version (``WRITTEN``): KiCad
reads only the rules file named for the project, so a board with such a net is not
built over a file without that line, or a link, where a rule of one's own would be
lost (``BuildError``). A board with no such net has the one class, and its build
deletes a file with that line, which would hold to a class no net is in, and leaves
anything else there alone.

A board with such nets that is left with connections unmade is routed again with the
paths laid first and alone, and the branches of their nets no wider than any other track
(``pkidl.routing.path_first``). Where that leaves fewer unmade it is the board, and
``Routed.again`` says so. Its nets are then all in the one class: the tracks as wide as a
path are in a group named for the width (``0.562 mm path``), and the rules file holds
KiCad to the width of the group. A track drawn again by hand is in no group.

A pour kept ``whole`` has its layer avoided by the router: a track there costs it many
times its length, so it crosses where it must and in short hops. What a run leaves
unmade is asked for again with the layer open and the rest of the run fixed, and then
the run is made again at a lower cost (``pkidl.routing.Sparing``). Where connections are
unmade at the end the whole board is routed again with the layer open, and is that where
fewer are left (``pkidl.routing.opened``). What is on the layer all the same, net by
net, and how much of the pour is left is in the result (``Built.whole``), of a board
whose tracks were drawn as of one that was routed.

The vias of a net said to be stitched (``stitch``) are worked out from the routed copper
and put in each time a board is tried, before it is asked what its pours leave cut off:
the board that is checked has the vias of the board that is written, and pads that a via
joins are not routed again. ``Built.stitched`` says how many each net has. A board that
is not routed is stitched round the copper it was given.

Last, each ``label`` is printed by its pin or its part, and then each part's reference
goes where it can be read: off pads, holes, other text, other parts and the board's edge
(``pkidl.silk``). A label with no such place is not printed, a reference with none is on
the fabrication layer, and the result says each (``Built.unprinted``). A footprint with no
reference of its own, a mounting hole's ``REF**``, is not printed either, and is not
said. Nothing else moves for them.

A router is given the board's outline as it is drawn and each cut-out in it, as the
placement keeps parts to them and a pour fills to them.
"""

from __future__ import annotations

import copy
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

from shapely.geometry import LinearRing, LineString, Point, Polygon

from pkidl import layout
from pkidl.around import held, outlines
from pkidl.copper import PASSES, Few, Recalled
from pkidl.copper import Kept as Stayed
from pkidl.dsn import Via, Wire, via_padstack
from pkidl.fill import (
    Cut,
    Plane,
    cut_off,
    grounded,
    otherwise,
    prefill,
    solidly,
    standing,
    starved,
    unjoin,
)
from pkidl.footprint import Placement, place
from pkidl.intent import Fixed, Label, Pour, Route, Rules, Stitch, canonical
from pkidl.intent import Path as Said
from pkidl.kicad import kicad_command, unconnected
from pkidl.measure import Kept, left_of
from pkidl.paths import carried, measured, widths
from pkidl.placement import Solution
from pkidl.project import DruRule, NetClass, width_rules, write_project, write_rules
from pkidl.reach import Narrowing, Segment, Tight, tight
from pkidl.route import Freerouting
from pkidl.routing import (
    AVOID,
    Job,
    Routed,
    Router,
    Sparing,
    lay,
    opened,
    path_first,
    poured,
    relieved,
)
from pkidl.sexpr import Node, Sym, find, num
from pkidl.silk import STROKE, place_labels, place_references, reference
from pkidl.stitch import Stitched, stitches
from pkidl.units import Length

if TYPE_CHECKING:
    from pkidl.board import Board


class BuildError(ValueError):
    """A board that cannot be built: ``problems`` is each reason, as a sentence."""

    def __init__(self, name: str, problems: list[str]) -> None:
        super().__init__(f"{name} is not built:\n" + "\n".join(f"  {p}" for p in problems))
        self.problems = tuple(problems)


@dataclass(frozen=True)
class Built:
    """What ``build`` wrote and what it was built from: the board file, the project
    file (None for a board with no ``rules``), where each part was put, what the
    router proposed (None for a board that did not say ``route()``), the vias that stitch
    each net said to be stitched, which are not among the router's, what is left of each
    pour kept ``whole``, each text that has no clear place on the silkscreen, as a
    sentence, each pin of a routed board that its path's track is too wide to come to,
    with how it was laid there, and what each pour round some parts gave up to another,
    as a sentence."""

    board: Path
    project: Path | None
    solution: Solution
    routed: Routed | None
    stitched: tuple[Stitched, ...] = ()
    whole: tuple[Kept, ...] = ()
    unprinted: tuple[str, ...] = ()
    tight: tuple[Tight, ...] = ()
    shared: tuple[str, ...] = ()
    # What stayed of the copper of the layout it started from, where that had any, and why
    # its layout was not written, where the board has one and it was not.
    kept: Stayed | None = None
    unsaved: str = ""


KICAD, MODEL = "KiCad", "model"  # whose word a build's pours are checked by
# The line under the version of a rules file a build wrote, by which a build knows it.
WRITTEN = "pkidl's build of this board writes this file, and deletes it when no rule is left"
NAMELESS = "**"  # what a reference nobody gave ends with: REF** and H***
_SLIVER = 1e-9  # square millimetres: copper that only touches an area is not in it


def _ours(path: Path) -> bool | None:
    """Whether the rules file at *path* is one a build wrote (``WRITTEN``): None where
    nothing is there, and False for a link or anything but a file."""
    if path.is_symlink():
        return False
    if not path.exists():
        return None
    return path.is_file() and f"# {WRITTEN}".encode() in path.read_bytes().splitlines()


def _corners(ring: LinearRing) -> list[tuple[float, float]]:
    """A ring's corners as a router is given them, the same however it was drawn: clockwise
    as the front shows them, from the leftmost and of those the topmost, and none on the
    straight between two others."""
    pts = [(x, y) for x, y in ring.coords[:-1]]
    if not ring.is_ccw:  # counter-clockwise with y up is clockwise with y down
        pts.reverse()
    first = pts.index(min(pts))
    pts = pts[first:] + pts[:first]
    return [(x, y) for x, y in LinearRing(pts).simplify(0).coords[:-1]]


def _sized(item: Node, unsized: Mapping[str, tuple[str, ...]], clearance: float) -> Node:
    """*item*, or where it is a pour whose clearance or thermal gap was not said, a copy
    with them as the board's rules have its *clearance*. The thermal gap is between a
    pad and its own net's pour, which no rule widens: it is the clearance where that is
    less than the gap the zone was drawn with, and never more."""
    uid = find(item, "uuid") if item[0] == "zone" else None
    unsaid = unsized.get(str(uid[1]), ()) if uid is not None else ()
    if not unsaid:
        return item
    sized = copy.deepcopy(item)
    for key, inside in (("clearance", "connect_pads"), ("thermal_gap", "fill")):
        holder = find(sized, inside)
        value = find(holder, key) if holder is not None else None
        if key in unsaid and value is not None:
            drawn = float(str(value[1]))
            value[1] = num(min(clearance, drawn) if key == "thermal_gap" else clearance)
    return sized


def kept_out(
    items: Sequence[Node], areas: Sequence[tuple[str, str, Sequence[tuple[float, float]]]]
) -> tuple[str, ...]:
    """Each track and via among a board's *items* that is in one of *areas*, each what
    a sentence calls it, the layer it is kept clear of copper on, and its corners: a
    line for a net's tracks in an area on a layer, and one for a via, which is on every
    layer. A track is in an area where its copper is, to its width; how much of it is
    said by its middle line. A pad is not looked at: it is no copper that is kept out."""
    shapes = [(what, layer, Polygon(corners)) for what, layer, corners in areas]
    tracks: dict[tuple[str, str, str], list[float]] = {}
    vias: dict[tuple[str, float, float, str], None] = {}
    for item in items if shapes else ():
        head = str(item[0])
        if head not in ("segment", "via"):
            continue
        net = find(item, "net")
        of = str(net[1]) if net is not None else ""
        if head == "via":
            at, size = find(item, "at"), find(item, "size")
            assert at is not None and size is not None
            x, y = float(str(at[1])), float(str(at[2]))
            dot = Point(x, y).buffer(float(str(size[1])) / 2)
            for what, _, shape in shapes:
                if dot.intersection(shape).area > _SLIVER:
                    vias.setdefault((of, x, y, what))
            continue
        start, end, width, on = (find(item, key) for key in ("start", "end", "width", "layer"))
        assert start is not None and end is not None and width is not None and on is not None
        line = LineString([(float(str(p[1])), float(str(p[2]))) for p in (start, end)])
        copper = line.buffer(float(str(width[1])) / 2)
        for what, layer, shape in shapes:
            if layer == str(on[1]) and copper.intersection(shape).area > _SLIVER:
                found = tracks.setdefault((of, layer, what), [0, 0.0])
                found[0] += 1
                found[1] += line.intersection(shape).length
    said = []
    for (of, layer, what), (count, long) in tracks.items():
        segments = "1 segment" if count == 1 else f"{count:g} segments"
        said.append(f"{of} has {segments} of track in {what} on {layer}, which is kept "
                    f"clear of copper: {round(long, 3):g} mm of it")  # fmt: skip
    for of, x, y, what in vias:
        said.append(f"a via of {of} at ({x:g}, {y:g}) is in {what}, which is kept clear of copper")
    return tuple(said)


def _grouped(board: Board, wide: Mapping[str, float]) -> set[str]:
    """Put each track of *board* that is as wide as its net's path (*wide*, in millimetres
    by net) in a group with the others of that width, ``0.926 mm path``, and say which
    widths there are, as ``0.926 mm``."""
    groups: dict[str, list[str]] = {}
    for item in board.items:
        if str(item[0]) != "segment":
            continue
        net, width, uid = find(item, "net"), find(item, "width"), find(item, "uuid")
        assert net is not None and width is not None and uid is not None
        path = wide.get(str(net[-1]))
        if path is not None and float(str(width[1])) >= path - 1e-6:
            groups.setdefault(str(Length(round(path * 1_000_000))), []).append(str(uid[1]))
    for width, ids in groups.items():
        name = f"{width} path"
        board.items.append([Sym("group"), name, [Sym("uuid"), board._uuid("group", name)],
                            [Sym("members"), *sorted(ids)]])  # fmt: skip
    return set(groups)


def _ways_in(board: Board, narrow: Sequence[tuple[str, Segment]]) -> dict[str, float]:
    """Put each track of *board* that was laid *narrow* for a pin in a group with the
    others of that pin, ``in to U1.17``, and say how narrow each group is."""
    pin_of = {(net, layer, frozenset((a, b)), width): pin
              for pin, (net, layer, a, b, width) in narrow}  # fmt: skip
    groups: dict[str, list[str]] = {}
    least: dict[str, float] = {}
    for item in board.items if narrow else ():
        if str(item[0]) != "segment":
            continue
        net, on, width, uid, start, end = (
            find(item, key) for key in ("net", "layer", "width", "uuid", "start", "end")
        )
        assert net and on and width and uid and start and end
        wide = float(str(width[1]))
        ends = frozenset((float(str(p[1])), float(str(p[2]))) for p in (start, end))
        if (pin := pin_of.get((str(net[-1]), str(on[1]), ends, wide))) is not None:
            groups.setdefault(pin, []).append(str(uid[1]))
            least[pin] = min(wide, least.get(pin, wide))
    for pin, ids in groups.items():
        name = f"in to {pin}"
        board.items.append([Sym("group"), name, [Sym("uuid"), board._uuid("group", name)],
                            [Sym("members"), *sorted(ids)]])  # fmt: skip
    return least


def _print(built: Board, labels: Sequence[Label]) -> tuple[str, ...]:
    """Print *labels* on *built*, put the references of its parts where they can be read,
    and say each that is not printed."""
    # A hole's footprint is the board file's own, which stays as it was.
    built.items = [copy.deepcopy(item) if item[0] == "footprint" else item
                   for item in built.items]  # fmt: skip
    for item in built.items:
        if item[0] == "footprint":
            prop = reference(item)
            if prop is not None and prop[2].endswith(NAMELESS) and (on := find(prop, "layer")):
                on[1] = str(on[1]).replace(".SilkS", ".Fab")
    outline = built.edge() or built.extent
    assert outline is not None  # a board with no outline has no solution
    texts: dict[str, dict[str, str]] = {}
    said: dict[tuple[str, str], Label] = {}
    for label in labels:
        for number, text in label.texts().items():
            texts.setdefault(label.part.ref, {})[number] = text
            said.setdefault((label.part.ref, number), label)
    printed, missed = place_labels(built.items, texts, outline)
    for p in printed:
        built.text(p.text, p.at, layer=p.layer, size=p.size, thickness=STROKE, angle=p.angle,
                   justify=p.justify)  # fmt: skip
    without = []
    for ref, number in missed:
        by = f"{ref}.{number}" if number else ref
        at = f" ({source})" if (source := said[ref, number].source) else ""
        without.append(f'{by}\'s label "{texts[ref][number]}"{at} has no clear place by it on '
                       "the silkscreen: it is not printed")  # fmt: skip
    moved = place_references(built.items, outline, legible=True)
    return (*without, *(f"{ref}'s reference has no clear place on the silkscreen: it is on "
                        f"{layer}, and not printed" for ref, layer in moved.items()))  # fmt: skip


def build(board: Board, outdir: Path, name: str, router: Router | None = None) -> Built:
    """Write *board*'s KiCad files into *outdir* as ``<name>.kicad_pcb`` and
    ``<name>.kicad_pro``, with what the router read and wrote beside them. *router*
    routes a board that says ``route()``: Freerouting where none is given."""
    said = board.statements()
    solution = board.solve()
    there = board.layout is not None and board.layout.exists()
    was = layout.read(board.layout) if board.layout is not None and there else None
    problems = [str(p) for p in solution.problems]  # a conflict is one of them
    problems += [f"{ref} is not placed: nothing says where it goes" for ref in solution.free]
    rules = next((s for s in said if isinstance(s, Rules)), None)
    routes = next((s for s in said if isinstance(s, Route)), None)
    if routes is not None and rules is None:
        at = f" ({routes.source})" if routes.source else ""
        problems.append(f"route(){at} needs the board's rules: say rules(track=, clearance=)")
    sewn = {s.net.name: s for s in canonical(said) if isinstance(s, Stitch)}
    for s in sewn.values():
        at = f" ({s.source})" if s.source else ""
        if rules is None:
            problems.append(f"{s}{at} needs the board's rules: say rules(track=, clearance=)")
        elif s.every.mm < NetClass.via_diameter + rules.clearance.mm:
            problems.append(f"{s}{at}: vias {NetClass.via_diameter:g} mm across, kept "
                            f"{rules.clearance} from each other, are no nearer than "
                            f"{NetClass.via_diameter + rules.clearance.mm:g} mm")  # fmt: skip
    if problems:
        raise BuildError(name, problems)

    built = replace(board, items=list(board.items), _uuids=set(board._uuids),
                    _unsized=dict(board._unsized))  # fmt: skip
    # Each part where the solution puts it, a part held where the board has it there.
    for ref, pose in solution.poses.items():
        part = board[ref]
        nets = {pin.number: pin.net.name for pin in part.pins() if pin.net is not None}
        built.footprint(
            place(board.library[part.footprint],
                  Placement(part.footprint, ref, part.value, pose.x.mm, pose.y.mm, pose.rot,
                            pose.back, nets=nets))
        )  # fmt: skip

    # Each pour round some parts, now that they are placed, before what it is sized by.
    rounds = [s for s in canonical(said) if isinstance(s, Pour) and s.around]
    gap = rules.clearance.mm if rules is not None else 0.4  # as ``Board.zone`` has it
    drawn, cannot = outlines(rounds, [i for i in built.items if i[0] == "footprint"], gap)
    if cannot:
        raise BuildError(name, cannot)
    over = 1 + max((s.priority for s in said if isinstance(s, Pour) and not s.around), default=0)
    for one in drawn:
        built._draw(one.pour, [list(piece) for piece in one.pieces], over)

    if rules is not None:
        built.items = [_sized(item, built._unsized, rules.clearance.mm)
                       for item in built.items]  # fmt: skip

    keepouts: list[tuple[str, list[tuple[float, float]]]] = []
    called: list[str] = []  # what a sentence calls each of them
    for kept in solution.keepouts:
        x0, y0, x1, y1 = (side.mm for side in kept.box)
        box = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
        what = kept.statement.area
        if isinstance(what, Fixed):
            label = spoken = what.label
        else:
            label, spoken = f"{what.part.ref} {what.name}", f"{what.part.ref}'s {what.name} area"
        for layer, on in (("F.Cu", kept.front), ("B.Cu", kept.back)):
            if on and (layer, box) not in keepouts:
                built.rule_area(label, layer, box)
                keepouts.append((layer, box))
                called.append(spoken)

    outdir.mkdir(parents=True, exist_ok=True)
    whole = [s for s in canonical(said) if isinstance(s, Pour) and s.whole]
    # A pour fills inside the outline as it is drawn, as far from its edge as the rules
    # say and from an unplated hole as KiCad asks. Said once, so the pour the router is
    # told of, the one stitched and the one checked are one.
    assert board.extent is not None  # a board with no outline has no solution
    inside = board.edge() or Polygon.from_bounds(*board.extent)
    fill_as = (inside, rules.edge.mm if rules is not None else Job.edge_clearance,
               {"": Job.hole_clearance})  # fmt: skip
    project = routed = None
    grouped: set[str] = set()
    stitched: tuple[Stitched, ...] = ()
    narrow: list[Tight] = []
    ways_in: dict[str, float] = {}
    recalled: Recalled | None = None
    off: tuple[str, ...] = ()  # the pads taken off their pours
    solid: list[str] = []  # the pads joined to them solidly, as last asked
    if rules is not None:
        classes = [NetClass("Default", rules.clearance.mm, rules.track.mm)]
        # A net a path makes wider is in a class of its width, named for the width.
        paths = [s for s in canonical(said) if isinstance(s, Said)]
        members: dict[str, list[str]] = {}
        # A stretch with both ends in one piece of a pour round some parts is carried by
        # it, as is one of a net with a layer kept whole for its pour. A net with no other
        # stretch has no need of wider tracks.
        stretches = [s for path in paths for s in path.stretches(board.circuit)[0]]
        planes = {s.net.name for s in whole}
        poured_in = [s for s in stretches if s.net.name in planes or any(
            one.pour.net == s.net and {str(pin) for end in s.ends for pin in end} <= pads
            for one in drawn for pads in one.pads)]  # fmt: skip
        tracked = {s.net.name for s in stretches if s not in poured_in}
        for net, wide in widths(paths, board.circuit, rules).items():
            if net not in tracked:
                continue
            if str(wide) not in members:
                classes.append(NetClass(str(wide), rules.clearance.mm, wide.mm))
            members.setdefault(str(wide), []).append(net)
        classes.sort(key=lambda c: (c.name != "Default", c.track_width))
        dru = outdir / f"{name}.kicad_dru"
        if len(classes) > 1 and _ours(dru) is False:
            raise BuildError(
                name,
                [
                    f"{dru} is not a rules file a build wrote, and this "
                    "board's build writes one there: move it out of the way"
                ],
            )
        # Why each is as wide as it is, for whoever opens the rules file: the most a
        # path carries on a net of the class.
        most = carried(paths, board.circuit)
        why = {c.name: (c.track_width,
                        f"a path's {max(most[net] for net in members[c.name])} needs {c.name} "
                        f"to warm by no more than {rules.rise} in {rules.copper} copper")
               for c in classes[1:]}  # fmt: skip

        def projected(path: Path) -> Path:
            """The board's rules as a KiCad project at *path*."""
            return write_project(
                path,
                netclasses=classes,
                members=members,
                rules={"min_clearance": rules.clearance.mm, "min_track_width": rules.track.mm,
                       "min_copper_edge_clearance": rules.edge.mm},
                severities={},
            )  # fmt: skip

        via = {net: c for c in classes for net in members.get(c.name, ())}

        known: list[tuple[tuple, tuple[Stitched, ...]]] = []

        def sew(onto: Board, *copper: tuple) -> tuple[Stitched, ...]:
            """Stitch the pours of *onto*, a net after another, round what is on it.
            *copper* is what was laid on it, by which a board tried before is known and
            given the vias it had."""
            had = next((vias for what, vias in known if what == copper), None)
            done = []
            for n, (net, s) in enumerate(sorted(sewn.items())):
                of = via.get(net, classes[0])
                at = had[n].vias if had is not None else tuple(
                    stitches(onto.items, net, *fill_as, every=s.every.mm,
                             diameter=of.via_diameter, clearance=rules.clearance.mm))  # fmt: skip
                for p in at:
                    onto.via(p, of.via_diameter, of.via_drill, net)
                done.append(Stitched(net, at))
            if had is None:
                known.append((copper, tuple(done)))
            return tuple(done)

        if routes is not None:
            unrouted = list(built.items)  # the board as it is before a track is laid
            ends: dict[str, set[str]] = {}
            for stretch in (s for path in paths for s in path.stretches(board.circuit)[0]):
                ends.setdefault(stretch.net.name, set()).update(
                    str(pin) for end in stretch.ends for pin in end)  # fmt: skip
            # A net its pours carry is laid no wider than any other, and comes to any pin.
            wider = {net: w for net, w in widths(paths, board.circuit, rules).items()
                     if net in tracked}  # fmt: skip
            narrow = tight(unrouted, wider, ends, rules, Job.hole_clearance)

            judged: list[str] = []  # who was asked, each time

            def laid(wires: Sequence[Wire], vias: Sequence[Via], off: Sequence[str] = (),
                     solid: Sequence[str] = ()) -> Board:  # fmt: skip
                """The board with these laid, the pads *off* taken off their pours, those
                *solid* joined to them so, and its pours stitched."""
                items = solidly(unjoin(unrouted, off), solid)
                tried = replace(built, items=items, _uuids=set(built._uuids))
                lay(tried, Routed(tuple(wires), tuple(vias), ()))
                sew(tried, tuple(wires), tuple(vias), tuple(off), tuple(solid))
                return tried

            thin: list[tuple[tuple, list[Cut]]] = []  # what KiCad called starved and is no fault

            def joined(cuts: Sequence[Cut], on: Board) -> set[str]:
                """The pads *cuts* names as starved that their net joins without that."""
                return otherwise(on.items, *fill_as, cuts=cuts)

            def cut(wires: Sequence[Wire], vias: Sequence[Via], off: Sequence[str] = (),
                    solid: Sequence[str] | None = None) -> list[Cut]:  # fmt: skip
                """What the board's pours would leave cut off with these laid and the
                pads *off* taken off their pours: by KiCad's own fill where KiCad is
                installed, and by pkidl's model of it where it is not or does not
                finish. Asked of the board to be written, with the pads made *solid* on
                it, it is told with the pads the pours starve. Before that a starved pad is
                a fault only where KiCad names it and nothing else joins it to its net."""
                tried = laid(wires, vias, off, solid or ())
                if kicad_command() is not None:
                    # KiCad fills to the board's own rules: its project goes with it.
                    projected(outdir / f"{name}-poured-check.kicad_pro")
                    found = unconnected(tried.write(outdir / f"{name}-poured-check.kicad_pcb"))
                    if found is not None:
                        judged.append(KICAD)
                        if solid is not None:
                            return found
                        fine = joined(found, tried)
                        mended = [c for c in found if c.starved and fine.issuperset(c.pads)]
                        thin.append(((tuple(wires), tuple(vias), tuple(off)), mended))
                        return [c for c in found if c not in mended]
                judged.append(MODEL)
                found = cut_off(tried.items, *fill_as)
                return found if solid is None else [*found, *starved(tried.items, *fill_as)]

            def refill(wires: Sequence[Wire], vias: Sequence[Via], off: Sequence[str]
                       ) -> tuple[dict[str, str], list[Plane], list[Node], list[Via]]:  # fmt: skip
                """How the pours stand with these laid and the pads *off* taken off
                them, by pkidl's model, which steers the router as ``prefill`` does and
                judges nothing (``pkidl.fill.standing``): the pads cut off that the
                pour joins to nothing; the pours as they fill with those off as well,
                where a track of the board's widest class can end in them and less
                each piece that joins only pads cut off; and the footprints, with the
                pads cut off together that one track joins on no net but for one; and the
                vias that stitch the pours."""
                wide = max(c.track_width for c in classes)
                tried = laid(wires, vias, off)
                apart, planes, items = standing(tried.items, *fill_as, wide=wide)
                copper = (tuple(wires), tuple(vias), tuple(off), ())
                sewn_in = next(done for what, done in known if what == copper)
                holes = [
                    Via(s.net, via_padstack(of.via_diameter, of.via_drill), at)
                    for s in sewn_in for of in [via.get(s.net, classes[0])] for at in s.vias
                ]  # fmt: skip
                footprints = [item for item in items if item[0] == "footprint"]
                return apart, planes, footprints, holes

            job = Job(
                footprints=[item for item in built.items if item[0] == "footprint"],
                outline=_corners(inside.exterior),
                cutouts=[_corners(ring) for ring in inside.interiors],
                netclasses=classes,
                members=members,
                edge_clearance=rules.edge.mm,
                keepouts=keepouts,
                # A class's track width is its minimum: a track that necks into a pin
                # is narrower than the rules allow, and so is a fan-out stub.
                neck_down=False,
                fan_out=False,
                # Each pour as it fills round the parts before there is a track, sized
                # as it is built: a net with a pour is joined through it where the
                # routed board shows it still is.
                planes=grounded(prefill(unrouted, *fill_as), {s.net.name: s.layer for s in whole}),
                avoid={s.layer: AVOID[0] for s in whole},
                wired=frozenset(s.net.name for s in rounds)
                - {s.net.name for s in said if isinstance(s, Pour) and not s.around},
            )
            job = replace(job, held=held(job.planes, job.wired, unrouted, gap, rules.track.mm,
                                         NetClass.via_diameter))  # fmt: skip
            given = router
            narrowing = Narrowing(router or Freerouting(), unrouted, narrow) if narrow else None
            router = Sparing(narrowing or router or Freerouting())

            def made(router: Router, job: Job) -> Routed:
                now = poured(router, job, outdir, name, cut, refill)
                if job.avoid or job.held:  # the paths go first with it all open, if at all
                    return now
                return path_first(router, job, outdir, name, ends, cut, refill, now)

            def round_it(router: Router, job: Job, copper: layout.Copper) -> Routed:
                """*job* routed round *copper*, the pads off their pours with it left off."""
                off = copper.off
                return poured(router, job, outdir, name,
                              lambda w, v, more=(): cut(w, v, (*off, *more)),
                              lambda w, v, more: refill(w, v, (*off, *more)))  # fmt: skip

            def anew() -> Routed:
                return opened(router, job, made, made(router, job))

            if was is not None and (was.copper.wires or was.copper.vias):
                recalled = Recalled(
                    was, built.items, solution, [net.name for net in board.nets()],
                    {"": rules.track.mm, **{net: c.track_width for net, c in via.items()}},
                    ends, keepouts, list(job.avoid), *fill_as,
                    rules.clearance.mm, (outdir, name), narrow)  # fmt: skip
                # Round kept copper a router makes all of it in few passes or not at all,
                # and at the first cost of a layer kept for its pour.
                quick = Few(given or Freerouting(PASSES))
                again_in = Narrowing(quick, unrouted, narrow, recalled.ways_in) if narrow else None
                routed = recalled.routed(Sparing(again_in or quick, AVOID[:1]), job, round_it,
                                         anew, cut)  # fmt: skip
                narrowing = narrowing if recalled.anew else again_in
            else:
                routed = anew()
            if board.layout is not None:  # in the order the next build has them from it
                in_wires, in_vias = layout.in_order(routed.wires, routed.vias)
                routed = replace(routed, wires=in_wires, vias=in_vias)
            off = routed.taken_off
            stays = recalled.solid if recalled is not None and not recalled.anew else ()
            if judged:
                solid += stays
                # The board to be written: as routed with its pours where that run
                # stood, which the check passed, with any pad a join took off its pour
                # off it, or as routed again, of which it found ``left``. What its pours
                # starve was no fault there: KiCad said it, and the model was not asked.
                wires, vias, found = routed.wires, routed.vias, list(routed.left)
                if judged[-1] == MODEL:
                    found += starved(laid(wires, vias, off, stays).items, *fill_as)
                else:
                    mild = next((c for of, c in thin if of == (wires, vias, off)), None)
                    found = (cut(wires, vias, off, stays) if mild is None or stays
                             else found + mild)  # fmt: skip

                def again(pads: Sequence[str]) -> list[Cut]:
                    solid[:] = [*stays, *pads]
                    return cut(wires, vias, off, tuple(solid))

                def by_others(cuts: Sequence[Cut], pads: Sequence[str]) -> set[str]:
                    return joined(cuts, laid(wires, vias, off, (*stays, *pads)))

                routed = relieved(routed, found, again, by_others)
                stay = tuple(f"{pad} stays joined solidly to its pour" for pad in stays)
                routed = replace(routed, solid=(*stay, *routed.solid))
                built.items = solidly(unjoin(built.items, off), solid)
            lay(built, routed)
            stitched = sew(built, routed.wires, routed.vias, off, tuple(solid))
            if routed.first:
                # The paths are wide and the rest of their nets is not: no class of a net
                # says so. KiCad is held to the width of the tracks in a group.
                classes, members = classes[:1], {}
                grouped = _grouped(built, dict(routed.first))
            if narrowing is not None:
                narrow = narrowing.said(routed.wires)
                ways_in = _ways_in(built, narrowing.narrow(routed.wires))
            areas = [(spoken, layer, box) for spoken, (layer, box)
                     in zip(called, keepouts, strict=True)]  # fmt: skip
            routed = replace(routed, judge=judged[-1] if judged else "",
                             kept_out=kept_out(built.items, areas),
                             paths=measured(built.items, paths, board.circuit,
                                            rules.copper, rules.rise, fill_as,
                                            thickness=Length(round(board.thickness * 1_000_000)),
                                            plating=rules.plating,
                                            ways_in={t.pin: t.way_in() for t in narrow
                                                     if t.narrow is not None},
                                            carried=poured_in))  # fmt: skip
        else:
            stitched = sew(built)
        project = projected(outdir / f"{name}.kicad_pro")
        kept_to: list[DruRule] = []
        if members:
            # A class's width is what KiCad draws a track at, and no minimum: this is.
            kept_to = width_rules(classes[1:], "error", why)
        elif grouped:
            kept_to = [DruRule(f"{wide} path", "track_width", why[wide][0],
                            f"A.memberOfGroup('{wide} path')", "error", why[wide][1])
                    for wide in why if wide in grouped]  # fmt: skip
        # KiCad holds a track to the last rule that is of it, so these are after the rest.
        kept_to += [DruRule(f"in to {t.pin}", "track_width", ways_in[t.pin],
                         f"A.memberOfGroup('in to {t.pin}')", "error",
                         f"{t.pin} has no room for a track {t.wide} wide: it is {t.way_in()}")
                 for t in narrow if t.pin in ways_in]  # fmt: skip
        if kept_to:
            write_rules(dru, kept_to, WRITTEN)
        elif _ours(dru):
            dru.unlink()
    left = tuple(left_of(built.items, s.net.name, s.layer, *fill_as) for s in whole)
    unprinted = _print(built, [s for s in canonical(said) if isinstance(s, Label)])
    path = built.write(outdir / f"{name}.kicad_pcb")
    unsaved = ""
    if board.layout is not None and routed is not None and routed.unmade:
        unsaved = f"{board.layout.name} is not written: {routed.unmade} connections are unmade"
    elif board.layout is not None:
        copper = layout.Copper() if routed is None else layout.Copper(
            routed.wires, routed.vias, off, routed.first,
            tuple(sorted(s.layer for s in whole)), tuple(solid))  # fmt: skip
        layout.write(board.layout, layout.settled(board.circuit, said, solution, copper))
    shared = tuple(line for one in drawn for line in one.said)
    return Built(path, project, solution, routed, stitched, left, unprinted, tuple(narrow),
                 shared, recalled.said if recalled is not None else None, unsaved)  # fmt: skip
