"""Part B, the strands: with parts elsewhere, take each strand along, send round another way
those that cannot stay, and say which gaps are too full if any are."""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from collections.abc import Container, Iterable
from dataclasses import dataclass, field, replace
from itertools import islice

import shapely
from copper import NM, XY, Groups, aside
from paper import Move, Paper, _inside
from plane import Stuck
from shapely.geometry import LineString, Point
from shapely.geometry.base import BaseGeometry
from shapely.ops import substring, unary_union
from sketch import GIVES, POURED, Found, Gap, Line, Sheet, Spot, spot_of

from pkidl.circuit import natural
from pkidl.placement import Pose

NEAR = 5_000  # nanometres: a via this near another is that one
TRIES = 24  # how many strands may be sent another way before it is given up
LOOSE = 2 * NM  # how far round a gap a strand that is sent another way is taken up
POUR = NM // 4  # the least that a pour is wide, as KiCad has it by default
VIA_STEP, VIA_FAR = NM // 4, 6 * NM  # where a pad's own via is looked for
VIA_TRIES = 40  # and how many places for it are tried


@dataclass
class Laid:
    """What came of one placement: the *paper*, the *gaps* that are too full, the nets that are
    not joined, and what was done, each with its reason."""

    paper: Paper
    gaps: list[Gap] = field(default_factory=list)
    unjoined: dict[str, str] = field(default_factory=dict)  # by net, in words
    hops: dict[str, str] = field(default_factory=dict)  # parts taken out and put back, and why
    sent: dict[tuple[str, str], str] = field(default_factory=dict)  # net, layer: why
    vias: list[str] = field(default_factory=list)
    within: dict[str, BaseGeometry] = field(default_factory=dict)  # where a via has to stay
    narrow: dict[int, float] = field(default_factory=dict)  # by row: what part of its width it got
    # What of a pour of the ground no longer joins the rest: its number, and why.
    parted: list[tuple[int, list[str], str]] = field(default_factory=list)
    first: Laid | None = None  # before any strand was sent another way for want of room

    def track(self) -> float:
        return sum(LineString(x.way).length for s in self.paper.sheets.values() for x in s.lines)

    @property
    def ok(self) -> bool:
        return not self.gaps and not self.unjoined


class Layer:
    """The work on one placement."""

    track = NM // 5  # how wide the rules have a track

    def __init__(self, was: Paper, move: Move, poses: dict[str, Pose],
                 put: dict[str, XY] | None = None) -> None:  # fmt: skip
        self.was, self.move, self.poses, self.copper = was, move, poses, was.copper
        self.to = was.moved(poses, move)
        self.sheets = dict(was.sheets)
        self.vias = dict(was.vias)
        self.put = put or {}
        self.poured = {n for n, _ in was.runs}
        self.points, self.weight = was.points, Counter()  # how often each net has given way
        self.changed: dict[str, set[str]] = defaultdict(set)  # nets whose strands are new
        self.banned: dict[tuple[str, str], set[frozenset]] = defaultdict(set)
        self.widths: dict[str, int] = {}  # by pad: how wide a strand of it was, or is to be
        self.out = Laid(was)

    def run(self) -> Laid:
        self._hops()
        while not self._carried():
            pass
        self._put_in()
        if self._written():
            self._joined()
            self._own_vias()
            self._room()
        self.out.parted = self._parted() if self.out.ok else []
        for layer, sheet in self.sheets.items():
            self.sheets[layer] = sheet.again(lines=[x for x in sheet.lines if not x.held])
        self.out.paper = replace(self.was, sheets=self.sheets, vias=self.vias, points=self.points)
        return self.out

    # The parts

    def _hops(self) -> None:
        """A part that is turned, or that goes clear of where it was, is taken out and put back:
        there is no saying which way round the strands it went."""
        shapes: dict[str, list] = defaultdict(list)
        now: dict[str, list] = defaultdict(list)
        for layer, some in self.to.items():
            for n, s in some.items():
                if s.kind == "pad":
                    shapes[s.part].append(self.was.sheets[layer].spots[n].shape)
                    now[s.part].append(s.shape)
        for ref in sorted(shapes, key=natural):
            if ref in self.move.about:
                continue
            a, b = (unary_union(x[ref]).envelope for x in (shapes, now))
            if (self.poses[ref].rot - self.copper.poses[ref][2]) % 360:
                self.out.hops[ref] = "it is turned"
            elif not a.intersects(b):
                self.out.hops[ref] = "it goes clear of where it was"

    def _of(self, layer: str, refs: Iterable[str]) -> set[str]:
        refs = {*refs}
        return {n for n, s in self.sheets[layer].spots.items() if s.part in refs}

    def _name(self, what: str = "point") -> str:
        self.points += 1
        return f"{what} {self.points}"

    def _carried(self) -> bool:
        """Take out what hops, and carry the rest to its place. False if two things met, and one
        more part has to hop."""
        self.own: list[str] = []  # the pads that lost their way to a via
        self.sheets, self.vias = dict(self.was.sheets), dict(self.was.vias)
        for layer, sheet in self.sheets.items():
            out = self._of(layer, self.out.hops)
            moving = out | self.to[layer].keys()
            spots, lines = dict(sheet.spots), []
            for x in sheet.lines:
                ends = [e in out for e in x.ends]
                if not any(ends):
                    lines.append(x)
                    continue
                pad, other = x.ends if ends[0] else x.ends[::-1]
                self.changed[layer].add(x.net)
                self.widths[pad] = max(self.widths.get(pad, 0), x.width)
                if other.startswith("via") and self._alone(other, x):
                    self.own += [pad] if pad not in self.own else []
                    self.vias.pop(other)
                    continue
                if (
                    x.poured
                    and other not in self.own
                    and any(net == x.net and on != layer for on, net in self.copper.rest.items())
                ):
                    self.own += [e for e in x.ends if e in out and e not in self.own]
                # What of it stays: all but the last piece to the pad.
                if other not in moving and not x.poured and len(old := self._old(layer, x)) > 3:
                    old = old if ends[0] else old[::-1]
                    name = self._name()
                    spots[name] = Spot(name, x.net, old[2], kind="point")
                    lines.append(replace(x, ends=(name, other), way=tuple(old[2:])))
            for n in out:
                del spots[n]
            self.sheets[layer] = sheet = sheet.again(spots=spots, lines=lines)
        gone = self.was.vias.keys() - self.vias.keys()
        for layer, sheet in self.sheets.items():
            spots = {n: s for n, s in sheet.spots.items() if n not in gone}
            lines = [x for x in sheet.lines if not gone & {*x.ends}]
            self.sheets[layer] = sheet.again(spots=spots, lines=lines)
        shifted = self._vias_clear()
        for layer, sheet in self.sheets.items():
            out = self._of(layer, self.out.hops)
            to = {n: s for n, s in (self.to[layer] | shifted[layer]).items()
                  if n in sheet.spots and n not in out}  # fmt: skip
            spots = sheet.spots | to
            try:
                self.sheets[layer] = sheet.carried(to, _inside(spots, sheet.walls))
            except Stuck as met:
                refs = {n.split(".")[0] for n in str(met).split(": ")[1].split(", ")}
                more = {s.part for n, s in to.items() if s.part in refs} - self.out.hops.keys()
                more = more or {s.part for s in to.values() if s.part} - self.out.hops.keys()
                if not more:
                    raise
                self.out.hops |= dict.fromkeys(more, f"on its way {met}")
                return False
        return True

    def _old(self, layer: str, x: Line) -> list[XY]:
        """The bends of the strand *x* as it was drawn."""
        for s in self.copper.strands:
            if (s.net, s.layer) == (x.net, layer):
                way = list(s.way)
                for w in (way, way[::-1]):
                    if (math.dist(w[0], x.way[0]) < 5000 and math.dist(w[-1], x.way[-1]) < 5000
                            and len(w) > 1):  # fmt: skip
                        return [x.way[0], *w[1:-1], x.way[-1]]
        return list(x.way)

    def _alone(self, via: str, x: Line) -> bool:
        """Whether the via is there for the strand *x* alone, to join it to a pour."""
        lines = [y for s in self.sheets.values() for y in s.lines if via in y.ends]
        return len(lines) == 1 and any(p.net == x.net for p in self.copper.pieces)

    def _vias_clear(self) -> dict[str, dict[str, Spot]]:
        """A new place for each via that a pad or the edge comes down on: the nearest."""
        out: dict[str, dict[str, Spot]] = {layer: {} for layer in self.sheets}
        for n, (net, at, size, on) in list(self.vias.items()):
            to = self.put.get(n)
            if to is None and self._clear(net, at, size, on, old=True):
                continue
            if to is None:
                to = next(self._places(net, at, size, on), None)
            if to is not None:
                self.vias[n] = (net, to, size, on)
                far = math.dist(at, to) / NM
                self.out.vias.append(f"a via of {net} goes {far:.2f} mm out of the way")
                for layer in on:
                    out[layer][n] = spot_of(n, net, to, Point(to).buffer(size / 2), self.copper)
        return out

    def _clear(self, net: str, at: XY, size: float, on: Iterable[str], old: bool = False) -> bool:
        """Whether a via there is clear of every pad, hole and via, and of the edge. An *old* one
        has only to be clear of what has moved."""
        shape, rules = Point(at).buffer(size / 2), self.copper.rules
        assert rules is not None
        for layer in on:
            to = self.to[layer]
            spots = to if old else self.sheets[layer].spots | to
            if not old or any(s.kind == "edge" for s in to.values()):
                edge = _inside(self.sheets[layer].spots | to, self.sheets[layer].walls)
                if not edge.contains(shape) or edge.boundary.distance(shape) < rules.edge:
                    return False
            for s in spots.values():
                if s.shape is None or s.kind == "edge" or (
                    s.kind == "via" and math.dist(s.at, at) < NEAR):  # fmt: skip
                    continue  # it is the via itself
                if s.net == net and old:
                    continue
                apart = 0.0 if s.net == net else max(s.clearance, rules.clearance(net))
                if s.kind == "via":
                    apart = max(apart, rules.hole)
                if s.shape.distance(shape) <= apart:
                    return False
        return True

    def _places(self, net: str, at: XY, size: float, on: tuple[str, ...]):
        n = VIA_FAR // VIA_STEP
        steps = sorted((i * i + j * j, i, j) for i in range(-n, n + 1) for j in range(-n, n + 1))
        for _, i, j in steps:
            to = (at[0] + i * VIA_STEP, at[1] + j * VIA_STEP)
            if self._clear(net, to, size, on):
                yield to

    def _put_in(self) -> None:
        for layer, sheet in self.sheets.items():
            some = {n: s for n, s in self.to[layer].items() if s.part in self.out.hops}
            some |= {n: s for n, s in self.was.sheets[layer].spots.items()
                     if s.part in self.out.hops and n not in some}  # fmt: skip
            if some:
                self.sheets[layer] = sheet.again(spots=sheet.spots | some)

    # The strands

    def _written(self) -> bool:
        """Lay the strands that are written down, if there are any. False if one cannot be."""
        return True

    def _price(self, sheet: Sheet, n: int) -> float:
        x = sheet.lines[n]
        if x.said:
            return math.inf
        if x.poured:
            return POURED
        return GIVES * (1 + self.weight[x.net])

    def _parts(self, net: str) -> tuple[Groups, set[str]]:
        """What of *net* is joined, and all of its pads."""
        on = Groups((a, b) for a, b in self.was.held if self._net(a) == net == self._net(b))
        pads = set()
        for sheet in self.sheets.values():
            for n, s in sheet.spots.items():
                if s.net == net and s.kind in ("pad", "via"):
                    pads.add(n)
            for x in sheet.lines:
                if x.net == net:
                    on.join(*x.ends)
        return on, pads

    def _net(self, name: str) -> str:
        return next((s.spots[name].net for s in self.sheets.values() if name in s.spots), "")

    def _tidy(self, dead: bool) -> None:
        """Take out points that part nothing, and if *dead* what ends on nothing, vias too."""
        held = self.poured | {n for pair in self.was.held for n in pair}
        while True:
            ends: dict[str, list[tuple[str, Line]]] = defaultdict(list)
            for layer, sheet in self.sheets.items():
                for x in sheet.lines:
                    for e in x.ends:
                        ends[e].append((layer, x))
            points = {n for s in self.sheets.values() for n, p in s.spots.items()
                      if p.kind == "point"} | self.vias.keys()  # fmt: skip
            for name in sorted(points - held, key=natural):
                some = ends[name]
                if dead and len(some) < 2:
                    new = []
                elif name not in self.vias and len(some) == 2 and some[0][1] is not some[1][1] and (
                    some[0][1].width == some[1][1].width):  # fmt: skip
                    (_, x), (_, y) = some
                    a, wa = (x.ends[0], x.way) if x.ends[1] == name else (x.ends[1], x.way[::-1])
                    b, wb = (y.ends[1], y.way) if y.ends[0] == name else (y.ends[0], y.way[::-1])
                    new = [replace(x, ends=(a, b), way=(*wa, *wb[1:]), said=max(x.said, y.said),
                                   fresh=x.fresh or y.fresh)]  # fmt: skip
                else:
                    continue
                self.vias.pop(name, None)
                gone = {id(x) for _, x in some}
                for layer, sheet in self.sheets.items():
                    if name in sheet.spots:
                        self.sheets[layer] = sheet.again(
                            spots={n: p for n, p in sheet.spots.items() if n != name},
                            lines=[x for x in sheet.lines if id(x) not in gone] + new)  # fmt: skip
                break
            else:
                return

    def _wide(self, net: str, pads: Iterable[str] = ()) -> int:
        """How wide a strand of *net* is that nothing is said of: as wide as one of *pads* had it
        or needs it, or as the net's others mostly are, or else as the rules have it."""
        if some := [self.widths[p] for p in pads if p in self.widths]:
            return max(some)
        some = [x.width for s in self.was.sheets.values() for x in s.lines if x.net == net]
        return max(sorted({*some}), key=lambda w: (some.count(w), w)) if some else self.track

    def _joined(self, only: Container[str] | None = None) -> None:
        """Join each net again that is in more parts than it was, or *only* some, the shortest way
        first."""
        for _ in range(TRIES):
            self._tidy(dead=False)
            todo = []
            for net in sorted({n for some in self.changed.values() for n in some
                               if only is None or n in only}, key=natural):  # fmt: skip
                on, pads = self._parts(net)
                pads = {p for p in pads if not p.startswith("via")}
                if len(parts := on.split(pads)) > 1:
                    todo.append((net, on, parts))
            if not todo:
                self._tidy(dead=only is None)
                return
            best = None
            ends = Counter(e for s in self.sheets.values() for x in s.lines for e in x.ends)
            for net, on, parts in todo:
                for part in sorted(parts, key=lambda p: (len(p), sorted(p)))[:-1]:
                    wide = self._wide(net, part)
                    for layer, sheet in self.sheets.items():
                        mine = on.of(next(iter(part)))
                        start = {n for n, s in sheet.spots.items()
                                 if s.net == net and on.of(n) == mine
                                 and (s.kind != "point" or ends[n] == 1)}  # fmt: skip
                        goal = {
                            n
                            for n, s in sheet.spots.items()
                            if s.net == net and s.kind != "point" and on.of(n) != mine
                        }
                        onto = {n for n, x in enumerate(sheet.lines)
                                if x.net == net and on.of(x.ends[0]) != mine}  # fmt: skip
                        # If it has no way as wide as that, a narrower one is told of.
                        for width in dict.fromkeys((wide, max(wide // 2, self.track), self.track)):
                            new = sheet.fitted(Line(net, width, ("", ""), (), fresh=True),
                                               start | goal, min(self.track, wide))  # fmt: skip
                            found = sheet.way(new, start, goal, onto,
                                              lambda n, s=sheet: self._price(s, n),
                                              self._bans(sheet, net))  # fmt: skip
                            if found or width <= self.track:
                                break
                        key = found and (found.far, net, layer)
                        if found and (best is None or key < best[0]):
                            best = key, layer, new, found
            if best is None:
                self.out.unjoined = {net: self._apart(net, parts) for net, _, parts in todo}
                return
            (_, net, _), layer, new, found = best
            self._laid(self.sheets[layer], new, found, f"it stood in the way of {net}")
        self.out.unjoined = {net: self._apart(net, parts) for net, _, parts in todo}

    @staticmethod
    def _apart(net: str, parts: Iterable[Iterable]) -> str:
        some = sorted(" ".join(sorted(map(str, p), key=natural)) for p in parts)
        return f"{net}: there is no way with room between {' and '.join(some)}"

    def _bans(self, sheet: Sheet, net: str) -> set[frozenset]:
        out = set()
        for pair in self.banned[sheet.layer, net]:
            sides = [tuple(sorted(sheet.number[n] for n in c if n in sheet.number)) for c in pair]
            out.add(frozenset(sides))
        return out

    # Vias and room

    def _own_vias(self) -> None:
        """A via beside each pad that had one of its own, where the strands leave it room."""
        for pad in self.own:
            layer = next(n for n, s in self.sheets.items() if pad in s.spots)
            s = self.sheets[layer].spots[pad]
            size, on = next(((v[2], v[3]) for v in self.was.vias.values() if v[0] == s.net),
                            (0.6 * NM, tuple(self.sheets)))  # fmt: skip
            for at in islice(self._places(s.net, s.at, size, on), VIA_TRIES):
                name = self._name("via new")
                spot = spot_of(name, s.net, at, Point(at).buffer(size / 2), self.copper)
                now = {n: self.sheets[n].again(spots=self.sheets[n].spots | {name: spot})
                       for n in on}  # fmt: skip
                if any(g.full for n in on for g in now[n].gaps(near={name})):
                    continue
                stub = Line(s.net, NM // 5, (pad, name), ())
                found = now[layer].way(stub, {pad}, {name}, (), lambda n: math.inf)
                if found is None or found.far > VIA_FAR:
                    continue
                self.sheets |= now
                self.sheets[layer] = now[layer].with_(stub, found, "")
                self.vias[name] = (s.net, at, size, on)
                break
            else:
                self.out.unjoined[s.net] = f"{s.net}: there is no place for a via by {pad}"

    def cut(self) -> tuple[str, str, set[str], set[str]] | None:
        """The first pour whose pads shared a piece and now cannot, on which layer, and what is on
        each side of the cut: there is no way between that goes over no other net's strand. How
        wide the way is, is not asked here."""
        for piece in self.copper.pieces:
            sheet = self.sheets[piece.layer]
            if self.copper.rest.get(piece.layer) == piece.net or len(piece.pads) < 2:
                continue
            left = sorted(piece.pads, key=natural)
            done, new = {left.pop(0)}, Line(piece.net, POUR, ("", ""), ())
            while left:
                found = sheet.way(new, done, {*left}, (), lambda n: math.inf, over_own=True)
                if found is None:
                    return piece.net, piece.layer, done, {*left}
                done.add(str(found.to))
                left.remove(str(found.to))
        return None

    def _parted(self) -> list[tuple[int, list[str], str]]:
        """The pours that have the rest of a layer, and whose pads the other layer joins too, may
        come apart where parts have moved. By the number of the pour, each group of its pads and
        vias but the largest that has no way to the others, and the gap that lacks the least."""
        out = []
        for k, piece in enumerate(self.copper.pieces):
            sheet = self.sheets[piece.layer]
            if self.copper.rest.get(piece.layer) != piece.net or len(piece.pads) < 2:
                continue
            vias = [n for n, s in sheet.spots.items() if s.kind == "via" and s.net == piece.net]
            left, groups = sorted([*piece.pads, *vias], key=natural), []
            new = Line(piece.net, POUR, ("", ""), (), held=True)
            while left:
                done, tried, full = {left.pop(0)}, {*left}, []
                while tried and (found := sheet.way(new, done, tried, (), lambda n: math.inf,
                                                    over_own=True)):  # fmt: skip
                    to = str(found.to)
                    tried.discard(to)
                    # A way over the sides that has room there may still not fit between two pads.
                    lacks = [g for g in sheet.gaps_of(new, found) if g.full]
                    full += [max(lacks, key=lambda g: g.needs - g.has)] if lacks else []
                    if not lacks:
                        done.add(to)
                        left.remove(to)
                        tried = {*left}
                why = str(min(full, key=lambda g: g.needs - g.has)) if full else (
                    "strands go all round them")  # fmt: skip
                groups.append((sorted(done, key=natural), why))
            groups.sort(key=lambda g: len(g[0]))
            out += [
                (k, g, why)
                for g, why in groups[:-1]
                if {*piece.pads} & {*g} and {*piece.pads} - {*g}
            ]
        return out

    def _mend(self, cut: tuple[str, str, set[str], set[str]]) -> bool:
        """Hold a way open for a pour that is cut, and send what cuts it another way."""
        net, layer, done, left = cut
        sheet, new = self.sheets[layer], Line(net, POUR, ("", ""), (), held=True)
        for over in (False, True):
            found = sheet.way(new, done, left, (), lambda n: self._price(sheet, n), over_own=over)
            if found is not None:
                self._laid(sheet, new, found, f"it cut the pour of {net}")
                self._joined()
                return True
        return False

    def _rip(self, sheet: Sheet, n: int, by: BaseGeometry | None) -> Sheet:
        """The *sheet* less what of the strand *n* is near *by*, or less all of it."""
        x, spots = sheet.lines[n], dict(sheet.spots)
        lines = [y for k, y in enumerate(sheet.lines) if k != n]
        line = LineString(x.way)
        if by is not None and not x.poured and not x.held:
            far = [line.project(Point(p)) for p in shapely.get_coordinates(
                line.intersection(by.buffer(LOOSE)))]  # fmt: skip
            for end, d in ((0, min(far, default=0)), (1, max(far, default=line.length))):
                left = line.length - d if end else d
                if left < LOOSE:
                    continue
                part = substring(line, d, line.length) if end else substring(line, 0, d)
                way = [(round(a), round(b)) for a, b in part.coords]
                name = self._name()
                at = way[0] if end else way[-1]
                off = aside(name)
                at = (at[0] + off[0], at[1] + off[1])
                spots[name] = Spot(name, x.net, at, kind="point")
                ends = (name, x.ends[1]) if end else (x.ends[0], name)
                way = [at, *way[1:]] if end else [*way[:-1], at]
                lines.append(replace(x, ends=ends, way=tuple(way)))
        return sheet.again(spots=spots, lines=lines)

    def _laid(self, sheet: Sheet, new: Line, found: Found, why: str) -> Sheet:
        """Lay the *new* strand, and take out what of the others stands in its way."""
        for n in found.cuts:
            other = sheet.lines[n]
            self.weight[other.net] += 1
            self.changed[sheet.layer].add(other.net)
            if not other.poured and not other.held:
                self.out.sent.setdefault((other.net, sheet.layer), why)
        self.changed[sheet.layer].add(new.net)
        out = sheet.with_(new, found, self._name())
        over = LineString([p for n in out.laid for p in out.lines[n].way])
        self.sheets[sheet.layer] = out
        for n in found.cuts:  # what is far from the new strand stays
            laid = out.laid
            out = self._rip(out.again(lines=[*out.lines, sheet.lines[n]]), len(out.lines), over)
            self.sheets[sheet.layer], out.laid = out, laid
        return out

    def _full(self) -> list[Gap]:
        out = []
        for layer, sheet in self.sheets.items():
            of = {n for n, x in enumerate(sheet.lines) if x.net in self.changed[layer]}
            near = set(self.to[layer]) | {n for n in self.vias if n not in self.was.vias}
            near |= {"the edge"}
            out += [g for g in sheet.gaps(near=near, of=of or {-1}) if g.full]
        return sorted(out, key=lambda g: (g.has - g.needs, str(g)))

    def _room(self) -> None:
        """Send strands another way until no gap is too full, one at a time: the one that leaves
        the fewest such gaps, and then the least of them."""
        full = self._full()
        if full and not self.out.unjoined:
            now = replace(self.was, sheets=dict(self.sheets), vias=dict(self.vias))
            self.out.first = Laid(now, full)
        tried = 0
        while tried < TRIES:
            tried += 1
            if self.out.unjoined:
                break
            if not full:
                if (cut := self.cut()) is None:
                    break
                if not self._mend(cut):
                    net, layer, *some = cut
                    said = " and ".join(" ".join(sorted(x, key=natural)) for x in some)
                    self.out.unjoined[net] = f"{net}: its pour on {layer} is cut between {said}"
                    break
                full = self._full()
                continue
            best = None
            for g in full[:1]:
                for n, by in ((n, by) for n in dict.fromkeys(g.lines)
                              for by in (LineString(g.ends), None)):  # fmt: skip
                    if self.sheets[g.layer].lines[n].held or self.sheets[g.layer].lines[n].said:
                        continue
                    tried += 1
                    was = self._state()
                    x = self.sheets[g.layer].lines[n]
                    self._ban(g, n)
                    self.sheets[g.layer] = self._rip(self.sheets[g.layer], n, by)
                    self.changed[g.layer].add(x.net)
                    self.weight[x.net] += 1
                    self.out.sent.setdefault((x.net, g.layer), str(g))
                    self._joined()
                    now = self._full()
                    key = (
                        len(self.out.unjoined),
                        len(now),
                        sum(h.needs - h.has for h in now),
                        self._track(),
                        n,
                    )
                    if best is None or key < best[0]:
                        best = key, self._state(), now
                    self._state(was)
            if best is None or best[0][:3] >= (0, len(full), sum(h.needs - h.has for h in full)):
                break
            self._state(best[1])
            full = best[2]
        self.out.gaps = full

    def _track(self) -> float:
        return sum(LineString(x.way).length for s in self.sheets.values() for x in s.lines)

    def _ban(self, g: Gap, n: int) -> None:
        """The strand *n* is not to go through the gap *g* again."""
        sheet = self.sheets[g.layer]
        x, cut = sheet.lines[n], LineString(g.ends)
        marks = sheet.marks[n]
        for k in range(1, len(marks)):
            if LineString(x.way[k : k + 2]).intersects(cut):
                pair = frozenset(frozenset(sheet.names[i] for i in marks[j][0]) for j in (k - 1, k))
                self.banned[g.layer, x.net].add(pair)

    def _state(self, to: tuple | None = None) -> tuple:
        if to is not None:
            (
                self.sheets,
                self.vias,
                self.points,
                self.weight,
                self.changed,
                self.banned,
                self.out.sent,
                self.out.unjoined,
            ) = (  # fmt: skip
                dict(to[0]),
                dict(to[1]),
                to[2],
                Counter(to[3]),
                defaultdict(set, {k: set(v) for k, v in to[4].items()}),
                defaultdict(set, {k: set(v) for k, v in to[5].items()}),
                dict(to[6]),
                dict(to[7]),
            )
        return (dict(self.sheets), dict(self.vias), self.points, Counter(self.weight),
                {k: set(v) for k, v in self.changed.items()},
                {k: set(v) for k, v in self.banned.items()}, dict(self.out.sent),
                dict(self.out.unjoined))  # fmt: skip


def lay(was: Paper, move: Move, poses: dict[str, Pose], put: dict[str, XY] | None = None
        ) -> Laid:  # fmt: skip
    """The strands with the parts at *poses*, and the vias that *put* has at its places."""
    return Layer(was, move, poses, put).run()
