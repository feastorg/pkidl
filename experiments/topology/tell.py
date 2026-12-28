"""What came of a change, told to whoever wrote it: read from the copper that was made and the
places that the parts have, and not from what was planned.

``Made`` has the board that ``putin.py`` and ``repair.py`` made of a change. ``words`` tells each
place, strand and current with ``said`` or ``chosen`` before it, or ``GIVEN UP`` if a wish did not
come true, and ``wrong`` what may not stay so, with its cause.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Iterator
from pathlib import Path

import numpy as np
import shapely
from change import Change, Pass, Way
from copper import NM, XY, Copper, Groups, load
from edges import AT, OF_EDGE, SIDES, by_edge, faces, inset
from given import Scene
from hold import Holder
from lay import Laid
from lead import Passing
from nets import nets
from paper import Paper
from putin import LONG, MORE, Adder, least, names_of
from readable import face, items, sheet_of
from readable import line as said_line
from repair import Repair, Run, label
from shapely.geometry import LineString
from sketch import Gap, Line, Sheet
from topology import parse

from pkidl.circuit import natural
from pkidl.fill import _layers, _net, _num, cut_off, solidly, starved
from pkidl.neck import Necks
from pkidl.sexpr import Node, dumps, find_all

ANGLED = "is at another angle"  # it has its room, and is only not at a multiple of 45 degrees
FAR = 20 * NM  # how far off a strand may go by a thing that it is said to pass
MANY = 4  # so many of the tracks that a long one goes round are named
SHORT = 0.05  # millimetres: less than this of a track is not told of


class Made:
    def __init__(self, nodes: Node, s: Adder, change: Change, laid: Laid, said: dict, plan: Path,
                 fixed: Repair, poses: dict) -> None:  # fmt: skip
        self.nodes, self.s, self.change, self.laid = nodes, s, change, laid
        self.said, self.fixed, self.poses = said, fixed, poses
        self.copper = bare(nodes, s.move.start / "before.kicad_pro", plan / "made.kicad_pcb")
        self.sheets = {layer.name: sheet_of(layer) for layer in parse(
            (plan / "plan.topology").read_text()).layers}  # fmt: skip
        self.runs = {(r.layer, r.name): r for r in fixed.scene.runs}
        # What each via and point of the plan is on the paper that it was written from, and what
        # the writer knows it by: as ``show`` has it on the new board.
        at = {n: c["at_nm"] for n, c in said["corners"].items()} | said["points"]
        spots = {n: x.at for sheet in laid.paper.sheets.values() for n, x in sheet.spots.items()
                 if x.kind in ("via", "point")}  # fmt: skip
        self.sheet_name = {n: min(spots, key=lambda m, p=p: math.dist(spots[m], p))
                           for n, p in at.items() if spots}  # fmt: skip
        _, names = names_of(self.copper)
        self.names = {}
        for n, spot in fixed.scene.spots.items():
            p = np.array(next(iter(spot.at.values()))) * NM
            near = min(names, key=lambda m: math.dist(names[m][1], p), default="")
            if near and math.dist(names[near][1], p) < 5000:
                self.names[n] = near
        self.rows = self._rows()
        self.fill = filling(fixed.scene)
        self.neck = Necks([n for n in nodes if isinstance(n, list)], self.fill)

    def _rows(self) -> dict[tuple[str, str], int]:
        """The row of the change that each strand is laid for, if one is."""
        out = {}
        for key, r in self.runs.items():
            if key[0] not in self.laid.paper.sheets:
                continue
            ends = {self.sheet_name.get(e, e) for e in r.ends}
            for x in self.laid.paper.sheets[key[0]].lines:
                if x.net == r.net and {*x.ends} == ends and x.said:
                    out[key] = x.said
        return out

    def plain(self, text: str) -> str:
        """*text* with the plan's names for vias and points as the writer has them."""
        for n in sorted(self.names, key=len, reverse=True):
            text = text.replace(n, self.names[n])
        return text.replace("%20", " ")

    # Strands

    def widths(self, r: Run) -> dict[float, float]:
        """How many millimetres of the strand *r* are how wide on the board."""
        out: dict[float, float] = defaultdict(float)
        left = r.line
        some = [(s, line) for s in find_all(self.nodes, "segment")
                if _net(s) == r.net and _layers(s)[0] == r.layer
                for line in [_line(s)] if line.dwithin(r.line, 1e-4)]  # fmt: skip
        for s, line in sorted(some, key=lambda s: -_num(s[0], "width")):
            on = left.intersection(line.buffer(2e-4, cap_style="flat"))
            if on.length > SHORT / 5:
                out[_num(s, "width")] += on.length
                left = left.difference(line.buffer(3e-4, cap_style="square"))
        return dict(out) or {r.width: r.line.length}

    def line(self, key: tuple[str, str]) -> str:
        """A strand as ``show`` has it, as wide as it is."""
        sheet, r = self.sheets[key[0]], self.runs[key]
        text = said_line(sheet, sheet.layer.strands[key[1]])
        wide = self.widths(r)
        most = max(wide, key=lambda w: wide[w])
        said = f"{most:g} mm" + "".join(
            f" ({w:g} for {far:.1f} mm of it)" for w, far in sorted(wide.items())
            if w != most and far > SHORT)  # fmt: skip
        return self.plain(text.replace(f", {r.width:g} mm", f", {said}", 1))

    def strands(self) -> Iterator[str]:
        for key, r in self.runs.items():
            if key[1] not in self.sheets[key[0]].layer.strands:
                continue
            if key in self.rows or not r.still:
                yield f"  {'said' if key in self.rows else 'chosen'}: {self.line(key)}"
                continue
            thread = self.sheets[key[0]].layer.strands[key[1]]
            by = [i for i in items(self.sheets[key[0]], thread) if i[0].split(".")[0] in
                  self.change.placed and i[0] not in thread.ends]  # fmt: skip
            if by:
                yield self.plain(f"  as it was: {r.net}: {r.ends[0]} to {r.ends[1]}, {face(key[0])}"
                                 f", passes {'; '.join(f'{n} on its {hand}' for n, hand in by)}"
                                 )  # fmt: skip

    def long(self) -> Iterator[str]:
        """Each way that was drawn and is much longer than it could be, from what it joins to
        what it joins, through necks and vias."""
        arms: dict[str, list[tuple[str, str]]] = defaultdict(list)
        for key, r in self.runs.items():
            for e in r.ends:
                arms[e].append(key)
        inner = {e for e, some in arms.items() if len(some) == 2 and e in self.fixed.scene.spots}
        done: set[tuple[str, str]] = set()
        for first in (k for k, r in self.runs.items() if not r.still and k not in done):
            if first in done:
                continue
            chain, ends = [first], []
            for e in self.runs[first].ends:
                at = first
                while e in inner and (to := next(k for k in arms[e] if k != at)) not in chain:
                    chain.append(to)
                    at = to
                    e = next(x for x in self.runs[to].ends if x != e)
                ends.append(e)
            done |= {*chain}
            far = sum(self.runs[k].line.length for k in chain)
            if far * NM < MORE:
                continue
            best, crossed = math.inf, []
            a, b = (self.sheet_name.get(e, e) for e in ends)
            for layer, sheet in self.laid.paper.sheets.items():
                if a in sheet.spots and b in sheet.spots and a != b:
                    r = self.runs[first]
                    way = least(sheet, Line(r.net, round(r.width * NM), (a, b), ()))
                    best, crossed = min((best, crossed), (way[0] / NM, [
                        f"{sheet.lines[n].net} on the {face(layer)}" for n in way[1]]))  # fmt: skip
            if best < math.inf and far > LONG * best + MORE / NM:
                mark = "said" if any(k in self.rows for k in chain) else "chosen"
                over = ", ".join([*dict.fromkeys(crossed)][:MANY])
                yield self.plain(
                    f"  LONG, {mark}: {self.runs[first].net}: {ends[0]} to {ends[1]} is {far:.1f} "
                    f"mm, and {best:.1f} would do" + f" if {over} left it a way" * bool(over)
                )

    # What was asked for

    def places(self) -> Iterator[str]:
        s, change = self.s, self.change
        for ref in change.placed:
            yield f"  {ref}: {'; '.join(whereabouts(s, ref, self.poses))}"
            for r in s.said(ref):
                so = "chosen" if r.kept else "said, and so"
                yield (f"    {so}: {r.text}" if s.off(ref, r, self.poses) < 1e-6 else
                       f"    GIVEN UP: {r.text}")  # fmt: skip
            if ref in s.homes and all(r.kept for r in s.said(ref)):
                far = math.dist(s._middle(ref, self.poses[ref]), s.homes[ref][0]) / NM
                yield f"    chosen: it stands {far:.1f} mm from where the old one did"
            elif not s.said(ref):
                yield "    chosen: nothing was said of it"
        for ref, p in self.said["parts"].items():
            if ref not in change.placed:
                turn = f", turned {p['turned']:g} degrees" if p["turned"] else ""
                yield (f"  chosen: {ref} moves by {p['by_mm'][0]:g}, {p['by_mm'][1]:g} mm{turn}: "
                       f"{p['why']}")  # fmt: skip
        for e in change.edges:
            yield (f"  the {e.side} edge moves by {e.by[0]:g}, {e.by[1]:g} mm, with "
                   f"{' '.join(e.refs) or 'nothing on it'}")  # fmt: skip
        for x in self.said["given_up"]:
            if x.split(":")[0] not in change.placed:
                yield f"  GIVEN UP, of the old board's source: {x}"

    def ways(self) -> Iterator[tuple[bool, str]]:
        """What is said of the connections and is not so, with whether it is one that must."""
        for way in self.change.ways:
            mine = {k: self.runs[k] for k, row in self.rows.items() if row == way.row}
            asked = min(leg.width or 0 for leg in way.legs)
            thin: dict[float, float] = defaultdict(float)
            for r in mine.values() if not way.olds else self._of(way):
                for w, far in self.widths(r).items():
                    if w < asked - 1e-6 and far > SHORT:
                        thin[w] += far
            if thin:
                yield (
                    any(leg.must for leg in way.legs),
                    (
                        f"line {way.row}: {way.text}: it is only "
                        + " and ".join(
                            f"{w:g} mm wide for {far:.1f} mm" for w, far in sorted(thin.items())
                        )
                    ),
                )
            yield from ((False, f"line {way.row}: {x}") for x in self._passes(way, mine))

    def _of(self, way: Way) -> list[Run]:
        """The strands that lie where those did that *way* is to widen."""
        olds = [(o, LineString([(x / NM, y / NM) for x, y in o.way])) for o in way.olds]
        return [r for k, r in self.runs.items() if any(
            (o.net, o.layer) == (r.net, r.layer) and self.rows.get(k, way.row) == way.row
            and r.line.intersection(line.buffer(0.5)).length > r.line.length / 2
            for o, line in olds)]  # fmt: skip

    def _passes(self, way: Way, mine: dict[tuple[str, str], Run]) -> Iterator[str]:
        """What a written line has its strands pass, or its vias be by, and they do not."""
        paper = None
        for leg in way.legs:
            for r in leg.via or ():
                vias = [
                    n
                    for run in mine.values()
                    for n in run.ends
                    if n in self.fixed.scene.spots and self.fixed.scene.spots[n].kind == "via"
                ]
                at = [next(iter(self.fixed.scene.spots[n].at.values())) * NM for n in vias]
                far = [math.dist(p, q) / NM for p in at for n in r.what
                       for q in self.s._at(n, self.poses)]  # fmt: skip
                if r.how == "near" and r.within and far and min(far) > r.within + 1e-3:
                    yield f"via {r.text}: it is {min(far):.2f} mm off"
            some = [p for p in leg.by if not any(":" in n or n.startswith(("edge", "cutout"))
                                                 for n in (*p.names, *p.others))]  # fmt: skip
            if some and mine:
                paper = paper or Paper.of(self.copper)
                walk = [(paper.sheets[layer], line) for layer, line in self._walk(way, mine)
                        if leg.layer in ("", layer)]  # fmt: skip
                yield from (f"past {p.text}" for p in some if not any(
                    Passing(sheet, [p], True, False).holds(line) or _beyond(sheet, p, line)
                    for sheet, line in walk))  # fmt: skip

    def _walk(self, way: Way, mine: dict[tuple[str, str], Run]) -> list[tuple[str, list[XY]]]:
        """The written *way* as it was drawn, from its first end on: a line for each layer that it
        comes to."""
        at, left, out = way.ends[0], [*mine.values()], []
        if at in self.s.names:
            p = np.array(self.s.names[at][1]) / NM
            at = min(self.fixed.scene.spots.values(), key=lambda s: min(
                math.dist(q, p) for q in s.at.values())).name  # fmt: skip
        while r := next((r for r in left if at in r.ends), None):
            left.remove(r)
            line = [(round(x * NM), round(y * NM)) for x, y in r.way]
            line, at = (line, r.ends[1]) if r.ends[0] == at else (line[::-1], r.ends[0])
            if out and out[-1][0] == r.layer:
                out[-1][1].extend(line)
            else:
                out.append((r.layer, line))
        return out

    def pours(self) -> Iterator[str]:
        """Each pour that was asked for, with the pads that it joins as it will fill."""
        for a in self.change.areas:
            on = self.fixed.within(a.net, a.layer, a.pads)
            some = defaultdict(list)
            for n in a.pads:
                some[on.get(n, n)].append(n)
            what = f"the pour of {a.net} on the {face(a.layer)}"
            if not a.pads:
                yield f"  said, and so: {what} is taken out"
            elif len(some) == 1 and on:
                yield f"  so: {what} joins {' '.join(a.pads)}"
            else:
                each = " / ".join(" ".join(g) for g in some.values())
                yield f"  GIVEN UP: {what} is in pieces: {each}"

    def flows(self) -> Iterator[tuple[bool | None, str]]:
        """Each current with the narrowest copper on its way: None if there is enough, or else
        whether it must have it."""
        for flow in self.change.flows:
            for net, one, two in flow.ends:
                neck = self.neck.between(net, *([p.partition("~")[0] for p in side]
                                                for side in (one, two)))  # fmt: skip
                who = f"{flow.text}: from {' '.join(one)} to {' '.join(two)}"
                if neck is None or neck.width.mm >= flow.wide:
                    has = "they are one piece" if neck is None else f"{neck.width.mm:.2f} mm"
                    yield None, f"{who} {has} at the narrowest, and {flow.wide:.2f} is needed"
                    continue
                x, y = (v.mm for v in neck.across[0].at) if neck.across else (0.0, 0.0)
                yield (
                    flow.must,
                    (
                        f"{who} it is only {neck.width.mm:.2f} mm wide at {x:.1f}, "
                        f"{y:.1f}, by {self._by(x, y)}, and {flow.wide:.2f} is needed"
                    ),
                )

    def _by(self, x: float, y: float) -> str:
        """The pad that is nearest to a place."""
        return min((c for c in self.copper.corners.values() if c.part),
                   key=lambda c: math.dist(c.at, (x * NM, y * NM))).name  # fmt: skip

    # What is wrong

    def wrong(self) -> Iterator[str]:
        """Each thing that is too near another, with the gap that is too narrow for it."""
        seen = set()
        for r, what, by in self.fixed.report.short:
            text = f"{self.plain(label(r))} is {by:.2f} mm too near {self.plain(what)}"
            gap = self._gap(r, what)
            if gap is None or (key := (gap.a.name, gap.b.name)) not in seen:
                yield text + (f": {self._cause(gap)}" if gap else "")
            if gap:
                seen.add(key)
        # That the ground comes apart on one side is told of, and is wrong only if nothing else
        # joins it, which is asked of the board as it fills.
        apart = tuple(f"{net} on {n}: " for n, net in self.fixed.scene.topology.rest.items())
        for w in self.fixed.report.wrong:
            told = "too near" in w or w.endswith(ANGLED)
            if not told and not (w.startswith(apart) and w.endswith("are parted")):
                yield self.plain(w)
        yield from self._parts()

    def _parts(self) -> Iterator[str]:
        """The nets that the copper leaves in parts, and that were whole."""
        poured = {net for net, _ in self.fixed.holder.wanted}
        for name, net in nets(self.copper).items():
            if name not in poured | self.s.open and len(some := net.split()) > 1:
                yield f"{name} is in parts: " + " / ".join(sorted(
                    " ".join(sorted((p[1] for p in g), key=natural)) for g in some))  # fmt: skip
        for cut in cut_off([n for n in self.nodes if isinstance(n, list)], *self.fill):
            if cut.net not in self.s.open:
                yield str(cut)

    def _gap(self, r: Run, what: str) -> Gap | None:
        """The gap that the strand goes through, on the paper, by where it is too near."""
        sheet = self.laid.paper.sheets.get(r.layer)
        if sheet is None:
            return None
        ends = {self.sheet_name.get(e, e) for e in r.ends}
        mine = {n for n, x in enumerate(sheet.lines) if x.net == r.net and {*x.ends} == ends}
        place = shapely.transform(self.fixed._where(r, what), lambda c: c * NM)
        some = [(LineString(g.ends).distance(place) + 2 * (g.has - g.needs), str(g), g)
                for g in sheet.gaps(near=(), of=mine)]  # fmt: skip
        return min(some, key=lambda g: g[:2])[2] if some else None

    def _cause(self, g: Gap) -> str:
        sheet = self.laid.paper.sheets[g.layer]
        back = {v: k for k, v in self.sheet_name.items()}
        a, b = (self.plain(back.get(t.name, t.name)) for t in (g.a, g.b))
        who = [f"{sheet.lines[n].net} ({_row(sheet.lines[n].said)})" for n in g.lines]
        out = (f"between {a} and {b} there are {g.has / NM:.2f} mm, and {', '.join(who)} "
               f"need{'s' * (len(who) == 1)} {g.needs / NM:.2f}. ")  # fmt: skip
        parts = [t.part for t in (g.a, g.b) if t.part in self.change.placed]
        if parts:
            of = self.change
            rows = [f"{p} (line {of._at.get(p) or of.parts[p].row})" for p in parts]
            out += f"Place {' or '.join(rows)} further off, or send"
        else:
            out += "Send"
        return out + " one of them another way, or by the back"


def _beyond(sheet: Sheet, p: Pass, line: list[XY]) -> bool:
    """Whether the *line* goes by straight above, below or beside a thing that it is to pass so."""
    dx, dy = {"above": (0, -1), "below": (0, 1), "left of": (-1, 0), "right of": (1, 0)}.get(
        p.how, (0, 0))  # fmt: skip
    ends = [(x, y, x + dx * FAR, y + dy * FAR) for n in p.names if n in sheet.spots
            for x, y in [sheet.spots[n].at]]  # fmt: skip
    return bool(dx or dy) and any(LineString([(a, b), (c, d)]).intersects(LineString(line))
                                  for a, b, c, d in ends)  # fmt: skip


def _row(said: int) -> str:
    return f"line {said}" if said else "chosen"


def _line(s: Node) -> LineString:
    a, b = (next(k for k in s if isinstance(k, list) and k[0] == end) for end in ("start", "end"))
    return LineString([(float(a[1]), float(a[2])), (float(b[1]), float(b[2]))])


def bare(nodes: Node, rules: Path, to: Path) -> Copper:
    """The board *nodes* as the reader has it, less its pours, which are not filled yet."""
    to.write_text(dumps([n for n in nodes if not isinstance(n, list) or n[0] != "zone"]) + "\n")
    to.with_suffix(".kicad_pro").write_text(rules.read_text())
    out = load(to)
    for path in (to, to.with_suffix(".kicad_pro")):
        path.unlink()
    return out


def filling(scene: Scene) -> tuple:
    """What pkidl's model of how KiCad fills a board has to know."""
    rules = scene.copper.rules
    assert rules is not None
    some = {c.net for c in scene.copper.corners.values()}
    return scene.inside, rules.edge / NM, {"": rules.hole / NM} | {
        n: scene.clearance(n) for n in some}  # fmt: skip


def spoked(nodes: Node, old: Node, scene: Scene) -> tuple[Node, list[str]]:
    """The board *nodes* with each pad joined solidly to its pour that has no room for the spokes
    that KiCad asks for, and had on the *old* board; and those pads."""
    some = [[n for n in b if isinstance(n, list)] for b in (nodes, old)]
    now, was = ({n for cut in starved(b, *filling(scene)) for n in cut.pads} for b in some)
    pads = sorted(now - was, key=natural)
    out = solidly(some[0], pads) if pads else some[0]
    head = [n for n in nodes if not isinstance(n, list)]
    return [*head, *out], pads


def parted(holder: Holder, old: Copper) -> Iterator[str]:
    """The pads that shared a piece of the ground, or whatever has the rest of a layer, on the
    *old* board and do not on the new one, as it will fill."""
    for layer, net in holder.scene.topology.rest.items():
        now = Groups((min(f.pads), n) for f in holder.fill(net, layer) for n in f.pads)
        for piece in old.pieces:
            if (piece.net, piece.layer) != (net, layer):
                continue
            here = [n for n in piece.pads if n in holder.scene.copper.corners]
            for group in sorted(now.split(here), key=lambda g: (len(g), min(map(str, g))))[:-1]:
                yield (f"  chosen: the pour of {net} on the {face(layer)} comes apart: "
                       f"{' '.join(sorted(map(str, group), key=natural))} from the rest of it"
                       )  # fmt: skip


def whereabouts(s: Adder, ref: str, poses: dict) -> Iterator[str]:
    """Where a part is, by its neighbours."""
    x0, y0, x1, y1 = s._box(ref, poses)[0]
    near: dict[str, tuple[float, str]] = {}
    for o in poses:
        if o == ref:
            continue
        a0, b0, a1, b1 = s._box(o, poses)[0]
        off = {"right of": x0 - a1, "left of": a0 - x1, "below": y0 - b1, "above": b0 - y1}
        how = max(off, key=lambda k: off[k])
        across = (min(y1, b1) - max(y0, b0)) if how in ("right of", "left of") else (
            min(x1, a1) - max(x0, a0))  # fmt: skip
        if across > 0:
            near[how] = min(near.get(how, (math.inf, "")), (off[how], o))
    yield ", ".join(f"{how} {o} ({far / NM:.1f} mm)" for how, (far, o) in sorted(near.items()))
    yield from at_edges(s, ref, poses)
    pads = [f"{ref}.{n}" for n in s.k.nets[ref]]
    yield f"turned {poses[ref].rot}, with {_first(s, pads, poses)}"


def at_edges(s: Adder, ref: str, poses: dict) -> Iterator[str]:
    """How the body of a part stands to each edge that it is at or is to be against, and where its
    front is."""
    pose, said = poses[ref], {r.what[0]: r for r in s.rims(ref)}
    far = {side: inset(s.rim, side, s.body(ref, pose)) for side in SIDES}
    some = [side for side in SIDES if side in said or far[side] <= AT]
    for side in some:
        out = f"its body, by its {s.bodies[ref][1]}, is {by_edge(side, far[side])}"
        if side in said and said[side].within is None and (
            far[side] / NM > said[side].by[0] + 0.005):  # fmt: skip
            pad = s._needs(ref, side, pose.rot, pose.back)[1]
            out += f", for {ref}.{pad} is to be {s.k.margin / NM:g} mm from it"
        yield out
    if (known := s.front[ref]) and some:
        way = faces(known[0], pose.rot, pose.back)
        yield f"its front is {way or 'askew'}, for {known[1]}"
        mark = known[2]
        if mark is not None and way == OF_EDGE[some[0]] and abs(mark + far[some[0]] / NM) > 0.05:
            how = f"over it by {mark:.2f} mm" if mark > 0 else f"inset {-mark:.2f} mm"
            yield f"that mark is at the edge with '{how}'"
    elif said and not any(r.how in ("turned", "facing") for r in s.said(ref)):
        yield "nothing says which side is its front: if it has one, say how it is turned"


def _first(s: Adder, pads: list[str], poses: dict) -> str:
    pad = min(pads, key=natural)
    (x, y), every = s._at(pad, poses)[0], s._at(pad.split(".")[0], poses)
    xs, ys = zip(*every, strict=True)
    tall = "at the top" if y < (min(ys) + max(ys)) / 2 - 1000 else (
        "at the bottom" if y > (min(ys) + max(ys)) / 2 + 1000 else "")  # fmt: skip
    wide = "left" if x < (min(xs) + max(xs)) / 2 - 1000 else (
        "right" if x > (min(xs) + max(xs)) / 2 + 1000 else "")  # fmt: skip
    return f"{pad} {' '.join(w for w in (tall, wide) if w)}".strip()
