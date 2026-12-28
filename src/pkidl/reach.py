"""Reach: how a track as wide as a path needs comes to each pin the path goes to.

A path's track is as wide as its current needs (``pkidl.paths.widths``), and at a pin of
fine pitch that can be wider than the room between the pads beside it. No router can then
bring it in, however long it tries. ``tight`` finds those pins before one is run.

A track ends at the middle of a pad, or at its hole, which is where a router brings it. The
widest that can leave the pad by one of its four sides is twice what is left, once the
clearance is taken off, between the way from there straight out to that side and the
nearest copper that is not of its net; the widest that can leave it is the most of the
four, on any layer the pad has copper on. Where the track goes from there is the
router's to find, and is not looked at. A pad is taken as ``pkidl.fill`` takes it.

Freerouting 2.5.0 keeps a hair more than the clearance: to a pad with 0.5 mm of room it
brought a track 0.496 mm wide and not one of 0.498 mm (2026-12-22). ``HAIR`` is that, and
is taken off the room each side of a track.

``Narrowing`` is what is done about such a pin: a router that may lay a track narrower
there, for as short a way as it can be, and nowhere else. The nets with such a pin are
routed first and alone, by a run that is let narrow a track into a pin
(``Job.neck_down``), and everything else round them by one that is not. The router
narrows more than it has to: by a pin with room enough, and for further. So every stretch
of that first run narrower than its class is made as wide as its class wherever there is
room for that, and as wide as there is room for where there is not. What is still narrow
has to be within ``REACH`` of a pin with no room for the whole width: where any is not,
that run is thrown away.

That is done once in a build for a net. What the run laid from the pin to where there is
room to spare, its *way in*, is fixed in every later run, and is never among the tracks one
may move. The rest of the net's track is what the first of them starts from, and may be
moved: Freerouting 2.5.0 does not take a wide track up again between two pads that leave it
no room to spare, and with all of the net's track fixed the pins it goes round can be shut
in. Given the same track both fixed and loose, it did not finish one pass in 50 s.
"""

from __future__ import annotations

import math
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path

from shapely.geometry import LineString, Polygon
from shapely.geometry import Point as SPoint
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union

from pkidl.circuit import natural
from pkidl.dsn import Via, Wire, via_size
from pkidl.fill import _copper, _grow, _layers, _net, _pad_shape
from pkidl.footprint import pad_at
from pkidl.intent import Rules
from pkidl.routing import Job, Router, Run
from pkidl.sexpr import Node, find, find_all
from pkidl.units import Length

HAIR = 0.002  # mm: what a router keeps to over the clearance
REACH = 2.0  # mm: how far from a pin's copper a track may be narrow for it
SPARE = 0.1  # mm: the room to spare each side of a track that a router can take up again
IN = "in"  # the stage of the run that lays the way in to the pins with no room
_LEAST = 0.001  # mm: a stretch no longer is left as what it is beside

Point = tuple[float, float]
Copper = tuple[BaseGeometry, float]  # what a track keeps clear of, and by how much
Segment = tuple[str, str, Point, Point, float]  # net, layer, ends, width


@dataclass(frozen=True)
class Tight:
    """A pin that a track as wide as its net's path cannot come to: the pin, its net, how
    *wide* the path's track is, and the *most* one that can leave the pin is. Where a
    track was laid narrower to come to it, *narrow* is how wide that is at its least,
    *length* how long, and *past* how much of that is past the pin's own copper. *branch*
    is whether no path goes to the pin, which is on the net of one all the same."""

    pin: str
    net: str
    wide: Length
    most: Length
    narrow: Length | None = None
    length: Length = Length(0)
    past: Length = Length(0)
    branch: bool = False

    def __str__(self) -> str:
        room = (f"has room for a track {self.most} wide at the most" if self.most > Length(0)
                else "has no room for a track")  # fmt: skip
        why = "is laid at" if self.branch else "needs"
        start = f"{self.pin} {room}, and the path on {self.net} {why} {self.wide}: "
        if self.narrow is None:
            return (f"{start}no such track can reach it, and none was laid narrower. A larger "
                    "rise=, a smaller clearance= or thicker copper= would let one")  # fmt: skip
        return f"{start}the track is {self.way_in()}, and {self.wide} from there on"

    def way_in(self) -> str:
        """How the track comes in to the pin: how narrow, and for how long."""
        past = f", {self.past} of it past the pad" if self.past > Length(0) else ""
        return f"{self.narrow} wide for the last {self.length} in to {self.pin}{past}"


@dataclass(frozen=True)
class _Pad:
    """A pad on a path's net: its middle, its copper, and the point straight out from the
    middle at each of its four sides."""

    pin: str
    net: str
    layers: tuple[str, ...]
    at: Point
    copper: BaseGeometry
    sides: tuple[Point, ...]


def tight(
    items: list[Node], wide: Mapping[str, Length], ends: Mapping[str, Collection[str]],
    rules: Rules, hole_clearance: float,
) -> list[Tight]:  # fmt: skip
    """Each pin among a board's *items*, its parts placed, that a track as *wide* as its
    net's path cannot come to: *ends* is the pads (``U1.4``) the paths on each net go to,
    and any other pad of the net is a *branch*, found only where the net has a pin of a
    path among them. Copper is kept as far from other nets' as
    *rules* say, and *hole_clearance* millimetres from an unplated hole."""
    others = {(net, layer): _others(items, net, layer, rules.clearance.mm, hole_clearance)
              for net in wide for layer in ("F.Cu", "B.Cu")}  # fmt: skip
    found: dict[str, Tight] = {}
    for pad in _pads(items, wide):
        most = max(_room(LineString([pad.at, side]), others[pad.net, layer])
                   for layer in pad.layers for side in pad.sides)  # fmt: skip
        if most < wide[pad.net] and (pad.pin not in found or most < found[pad.pin].most):
            found[pad.pin] = Tight(pad.pin, pad.net, wide[pad.net], most,
                                   branch=pad.pin not in ends.get(pad.net, ()))  # fmt: skip
    nets = {t.net for t in found.values() if not t.branch}
    return [t for t in found.values() if t.net in nets]


def _pads(items: list[Node], nets: Collection[str]) -> list[_Pad]:
    """The pads on *nets*, in the order of their names."""
    found = []
    for fp in items:
        if str(fp[0]) != "footprint":
            continue
        ref = next(str(p[2]) for p in find_all(fp, "property") if p[1] == "Reference")
        for pad in find_all(fp, "pad"):
            layers = tuple(n for n in ("F.Cu", "B.Cu") if n in _layers(pad))
            if _net(pad) not in nets or not layers:
                continue
            at, shape = pad_at(fp, pad), _pad_shape(fp, pad)
            node = find(pad, "at")
            angle = math.radians(float(node[3]) if node is not None and len(node) > 3 else 0.0)
            far = shape.length  # further than any side of it
            sides = []
            for turn in range(4):
                a = -angle + turn * math.pi / 2
                ray = LineString([at, (at[0] + far * math.cos(a), at[1] + far * math.sin(a))])
                inside = ray.intersection(shape)
                x, y = max(inside.coords, key=lambda p: math.dist(p[:2], at))[:2]
                sides.append((float(x), float(y)))
            found.append(_Pad(f"{ref}.{pad[1]}", _net(pad), layers, at, shape, tuple(sides)))
    return sorted(found, key=lambda p: (natural(p.pin), p.at))


def _others(items: list[Node], net: str, layer: str, clearance: float, hole: float
            ) -> list[Copper]:  # fmt: skip
    """What a track of *net* on *layer* keeps clear of."""
    return [(shape, max(clearance, own, hole if of and str(of[1][2]) == "np_thru_hole" else 0))
            for on, shape, own, of in _copper(items, layer) if on != net]  # fmt: skip


def _room(line: LineString, others: Sequence[Copper]) -> Length:
    """How wide a track along *line* can be, to the whole micrometre below."""
    room = min((shape.distance(line) - gap - HAIR for shape, gap in others), default=math.inf)
    return Length(max(0, math.floor(min(room, 1000.0) * 2000 + 1e-6)) * 1000)


def _segments(wires: Sequence[Wire]) -> list[Segment]:
    return [(w.net, w.layer, a, b, w.width)
            for w in wires for a, b in zip(w.points, w.points[1:], strict=False)]  # fmt: skip


@dataclass
class Narrowing:
    """*router*, let narrow a track into the pins that are *tight*, and nowhere else (see
    the module). *items* is the board with its parts placed. ``laid`` is each stretch laid
    narrower, with the pin it is for; ``held`` the way in to the pins of each net that has
    been routed so, and ``rest`` the rest of its track."""

    router: Router
    items: list[Node]
    tight: Sequence[Tight]
    laid: list[tuple[str, Segment]] = field(default_factory=list)
    held: dict[str, list[Wire]] = field(default_factory=dict)
    rest: dict[str, tuple[list[Wire], list[Via]]] = field(default_factory=dict)

    def route(self, job: Job, outdir: Path, name: str, stage: str = "") -> Run:
        nets = frozenset(
            net for c in job.netclasses[1:] for net in job.members.get(c.name, ())
            if net in {t.net for t in self.tight} and (job.only is None or net in job.only)
            and net not in {w.net for w in job.wires})  # fmt: skip
        if new := nets - self.held.keys():
            alone = replace(job, only=new, neck_down=True, loose=((), ()))
            named = "-".join(filter(None, (stage, IN)))
            run = self.router.route(alone, outdir, name, named)
            run = self._mended(alone, run) or Run((), ())
            for net in new:
                self._keep(alone, net, run)
        return self.router.route(self._round(job, nets), outdir, name, stage)

    def _keep(self, job: Job, net: str, run: Run) -> None:
        """Hold the way in to each tight pin of *net* as *run* has it, as far as where
        there is room to spare, and set the rest of its track aside for a later run to
        start from."""
        wide = next(t.wide.mm for t in self.tight if t.net == net)
        gap = max(c.clearance for c in job.netclasses)
        inside = Polygon(job.outline, job.cutouts).buffer(-job.edge_clearance - wide / 2)
        roomy = {}
        for layer in ("F.Cu", "B.Cu"):
            shut = [
                _grow(shape, off + wide / 2)
                for shape, off in _others(self.items, net, layer, gap, job.hole_clearance)
            ]
            shut += [_grow(Polygon(area), wide / 2) for on, area in job.keepouts if on == layer]
            # Where the middle of a track can be, less every way narrower than twice SPARE,
            # and less what only such a way leads out of: the largest piece is the way out.
            free = inside.difference(unary_union(shut))
            core = free.buffer(-SPARE)
            pieces = getattr(core, "geoms", [core])
            most = max(pieces, key=lambda piece: piece.area)
            roomy[layer] = most.buffer(SPARE + _LEAST)
        narrow = {_key(s) for _, s in self.laid}
        held: list[Segment] = []
        close: list[Segment] = []
        spare: list[Segment] = []
        for s in _segments([w for w in run.wires if w.net == net]):
            _, layer, a, b, width = s
            if _key(s) in narrow:
                held.append(s)
                continue
            for p, q, room in _split(LineString([a, b]), Polygon(), roomy[layer]):
                (spare if room else close).append((net, layer, p, q, width))
        # From each pin out: what is close by something else is no part of its way in.
        pins = {t.pin for t in self.tight}
        ends = {(s[1], end) for s in held for end in s[2:4]}
        ends |= {(layer, end) for p in _pads(self.items, {net}) if p.pin in pins
                for _, layer, a, b, _ in close for end in (a, b)
                if layer in p.layers and p.copper.distance(SPoint(end)) < _LEAST}  # fmt: skip
        while more := [s for s in close if (s[1], s[2]) in ends or (s[1], s[3]) in ends]:
            held += more
            close = [s for s in close if s not in more]
            ends |= {(s[1], end) for s in more for end in s[2:4]}
        self.held[net] = [Wire(net, s[1], s[4], [s[2], s[3]]) for s in dict.fromkeys(held)]
        self.rest[net] = ([Wire(net, s[1], s[4], [s[2], s[3]]) for s in [*spare, *close]],
                          [v for v in run.vias if v.net == net])  # fmt: skip

    def _round(self, job: Job, nets: frozenset[str]) -> Job:
        """*job* with what is held of *nets* there, and none of it loose. A net the job
        has no track on starts from the rest of its own."""
        held = [w for net in sorted(nets) for w in self.held[net]]
        if not held:
            return job
        there = {(net, layer): unary_union([LineString(w.points) for w in held
                                            if (w.net, w.layer) == (net, layer)]).buffer(_LEAST)
                 for net, layer in {(w.net, w.layer) for w in held}}  # fmt: skip
        loose: list[Wire] = []
        for w in job.loose[0]:
            over = there.get((w.net, w.layer))
            parts = [(a, b) for a, b in zip(w.points, w.points[1:], strict=False)
                     if over is None or not over.covers(LineString([a, b]))]  # fmt: skip
            whole = len(parts) == len(w.points) - 1
            loose += [w] if whole else [replace(w, points=[a, b]) for a, b in parts]
        vias = list(job.loose[1])
        for net in sorted(nets - {w.net for w in job.loose[0]}):
            loose += self.rest[net][0]
            vias += self.rest[net][1]
        return replace(job, wires=[*held, *job.wires], loose=(loose, vias))

    def _mended(self, job: Job, run: Run) -> Run | None:
        """*run* with each stretch as wide as its class has it wherever there is room, and
        as there is room for where there is not: None where that is by no tight pin."""
        width = {net: c.track_width for c in job.netclasses for net in job.members.get(c.name, ())}
        least = job.netclasses[0].track_width
        gap = max(c.clearance for c in job.netclasses)
        pins = {t.pin for t in self.tight}
        pads = [p for p in _pads(self.items, {t.net for t in self.tight}) if p.pin in pins]
        given = {_key(s) for s in _segments(job.wires)}
        done = _segments(run.wires)
        # What was there before and is not in the run is in the way all the same.
        there = {_key(s) for s in done}
        done += [s for s in _segments(job.wires) if _key(s) not in there]
        count = len(done)
        inside = Polygon(job.outline, job.cutouts).buffer(-job.edge_clearance)
        found: list[tuple[str, Segment]] = []
        pieces: dict[int, list[Segment]] = {}
        for n in range(count):
            net, layer, a, b, now = done[n]
            want = width.get(net, least)
            if now >= want - 1e-6 or _key(done[n]) in given:
                continue
            others = _others(self.items, net, layer, gap, job.hole_clearance)
            others += [(LineString([p, q]).buffer(w / 2), gap)
                       for m, (of, on, p, q, w) in enumerate(done) if m != n and m not in pieces
                       and of != net and on == layer]  # fmt: skip
            others += [(LineString([p, q]).buffer(w / 2), gap) for made in pieces.values()
                       for of, on, p, q, w in made if of != net and on == layer]  # fmt: skip
            others += [(SPoint(v.at).buffer(via_size(v.padstack)[0] / 2), gap)
                       for v in {(v.net, v.at): v for v in (*run.vias, *job.vias)}.values()
                       if v.net != net]  # fmt: skip
            others += [(Polygon(area), 0.0) for on, area in job.keepouts if on == layer]
            line = LineString([a, b])
            near = [(shape, off) for shape, off in others
                    if shape.distance(line) < off + HAIR + want / 2]  # fmt: skip
            shut = unary_union([_grow(shape, off + HAIR + want / 2) for shape, off in near])
            pieces[n] = []
            for p, q, whole in _split(line, shut, inside.buffer(-want / 2)):
                if whole:
                    pieces[n].append((net, layer, p, q, want))
                    continue
                part = LineString([p, q])
                by = [pad for pad in pads if pad.net == net and layer in pad.layers
                      and pad.copper.buffer(REACH).covers(part)]  # fmt: skip
                if not by:
                    return None
                pin = min(by, key=lambda pad: pad.copper.distance(part)).pin
                made = max(now, min(want, _room(part, others).mm))
                if made < least - 1e-6:
                    return None
                pieces[n].append((net, layer, p, q, made))
                found.append((pin, pieces[n][-1]))
        self.laid += found
        wires: list[Wire] = []
        n = 0
        for w in run.wires:
            runs = range(n, n + len(w.points) - 1)
            n += len(runs)
            if not any(m in pieces for m in runs):
                wires.append(w)
                continue
            wires += [Wire(net, layer, wide, [p, q]) for m in runs
                      for net, layer, p, q, wide in pieces.get(m, [done[m]])]  # fmt: skip
        return replace(run, wires=tuple(wires))

    def narrow(self, wires: Sequence[Wire]) -> list[tuple[str, Segment]]:
        """The stretches of *wires*, those a board is written with, that were laid
        narrower, each with the pin it is for."""
        found = []
        for s in _segments(wires):
            for pin, (net, layer, a, b, width) in self.laid:
                if (
                    (net, layer) == (s[0], s[1])
                    and abs(width - s[4]) < 1e-6
                    and LineString([a, b]).buffer(_LEAST).covers(LineString([s[2], s[3]]))
                ):
                    found.append((pin, s))
                    break
        return found

    def said(self, wires: Sequence[Wire]) -> list[Tight]:
        """Each tight pin, with how the track of *wires* comes in to it: one a path goes to
        whatever was done, and a branch where a track was laid narrower for it."""
        laid = self.narrow(wires)
        copper: dict[str, list[BaseGeometry]] = {}
        for pad in _pads(self.items, {t.net for t in self.tight}):
            copper.setdefault(pad.pin, []).append(pad.copper)
        out = []
        for t in self.tight:
            mine = [s for pin, s in laid if pin == t.pin]
            if not mine:
                if not t.branch:
                    out.append(t)
                continue
            lines = [LineString([a, b]) for _, _, a, b, _ in mine]
            past = [line.difference(unary_union(copper[t.pin])) for line in lines]
            out.append(replace(
                t, narrow=_mm(min(s[4] for s in mine)), length=_mm(sum(p.length for p in lines)),
                past=_mm(sum(p.length for p in past))))  # fmt: skip
        return out


def _mm(value: float) -> Length:
    """*value* millimetres, to the micrometre."""
    return Length(round(value * 1000) * 1000)


def _key(s: Segment) -> tuple:
    """A segment whichever way it was drawn, to the micrometre a router's file keeps."""
    return s[0], s[1], frozenset((round(x, 3), round(y, 3)) for x, y in s[2:4])


def _split(line: LineString, shut: BaseGeometry, inside: BaseGeometry
           ) -> list[tuple[Point, Point, bool]]:  # fmt: skip
    """*line* cut where it goes into or out of what is *shut* or not *inside*, in order,
    and whether each piece is open. One too short to matter goes with the one before."""
    free = line.intersection(inside).difference(shut)
    at = {0.0, line.length}
    for piece in getattr(free, "geoms", [free]):
        if isinstance(piece, LineString) and not piece.is_empty:
            at |= {line.project(SPoint(p)) for p in piece.coords}
    cuts = [0.0]
    for d in sorted(at):
        if d - cuts[-1] > _LEAST and (line.length - d > _LEAST or d == line.length):
            cuts.append(d)
    cuts[-1] = line.length
    if len(cuts) == 1:
        cuts = [0.0, line.length]
    ends = [tuple(line.coords[0]), *(_at(line, d) for d in cuts[1:-1]), tuple(line.coords[-1])]
    return [
        (p, q, free.distance(line.interpolate((d + e) / 2)) < 1e-9)
        for p, q, d, e in zip(ends, ends[1:], cuts, cuts[1:], strict=False)
    ]  # type: ignore[misc]


def _at(line: LineString, d: float) -> Point:
    """A point along *line*, to the tenth of a micrometre a router's file keeps."""
    p = line.interpolate(d)
    return round(p.x, 4), round(p.y, 4)
