"""Part D: the copper of a board whose parts have moved, repaired, and not made afresh.

``python experiments/topology/repair.py OLD PLAN -o NEW`` takes the old board, which KiCad has
filled, and the folder of a plan of part B. What of the old copper is still right stays; the rest
is drawn again round it. It exits with 1 if something does not fit, and names it, with all that was
let go to make room. ``--say FILE`` writes what was kept and what was not, with the causes.
"""

from __future__ import annotations

import argparse
import copy
import json
import math
import sys
import time
from collections import Counter, defaultdict
from collections.abc import Container, Iterable
from dataclasses import dataclass, field, replace
from itertools import combinations
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import shapely
from copper import NM, XY, Copper, Groups, aside, frame, load, turned
from eighths import NONE, Old, at_eighths, drawn
from given import HELD, Run, Scene, Spot, grown, strip
from grow import Growth
from hold import BESIDE, Holder
from judge import bench, read
from make import goals, trimmed, via_of
from paper import Move
from plan import placed
from plane import Side, reduced
from pull import Puller
from redraw import poured, stitched
from shapely.geometry import LineString, Point
from shapely.geometry.base import BaseGeometry
from topology import Topology, parse
from ways import Ways

from pkidl import Board
from pkidl.circuit import natural
from pkidl.fill import _layers, _net, _num, _slit
from pkidl.sexpr import Node, Sym, dumps, find, find_all, num

TRIES = 12  # how often copper is let go, or a pour held open, and all that is free drawn again
NEAR = 3e-3  # millimetres: things of the plan and of the old board this near are one
SAME = 3e-5  # millimetres: a line this near another is on it
SLACK = 5e-4  # millimetres: what stays may be so much too near, for how numbers are rounded
SPARE = 0.007  # millimetres: how much more room than it needs a first way has
DEEP = 6  # branch points of the old board that a strand may go through
ABOUT = 3.0  # millimetres about what is free that is looked at as it grows
FIRST = 2  # how often a strand is taken before the others, for want of room
How = tuple[float, float, int]  # what part of its room a way has, how much more, and ``sides``
EASY: How = (1.0, SPARE, 2)
FULL: How = (1.0, SAME, 8)
# Two that go round one thing after another, the one inside here and outside there, never fit if
# each is drawn taut. If no part is enough for all alike, each gets what those before it left.
LESS: tuple[How, ...] = tuple((part, 0.0, 2) for part in (0.75, 0.5, 0.3, 0.15, 0.05, 0.02))
REACH = 0.5  # millimetres about a place too full from which copper is let go, doubled each time


@dataclass
class Report:
    kept: float = 0.0  # millimetres
    dropped: float = 0.0
    new: float = 0.0
    vias: dict[str, int] = field(default_factory=dict)
    free: dict[str, str] = field(default_factory=dict)  # each strand drawn again, and why
    let_go: dict[str, str] = field(default_factory=dict)  # what stood in the way, and of which gap
    pours: list[str] = field(default_factory=list)
    changed: list[str] = field(default_factory=list)  # pours that are now in one piece
    wrong: list[str] = field(default_factory=list)
    # Of what is wrong, each strand that is too near something, what that is, and by how much.
    short: list[tuple[Run, str, float]] = field(default_factory=list)

    def words(self) -> list[str]:
        out = [f"{self.kept:.1f} mm of track kept, {self.dropped:.1f} taken out and "
               f"{self.new:.1f} drawn new", "vias: " + ", ".join(
                   f"{n} {what}" for what, n in self.vias.items())]  # fmt: skip
        for head, some in (
            ("Drawn again", self.free),
            ("Drawn again to make room, and not lost", self.let_go),
        ):
            out += [f"{head}:" + ("" if some else " nothing"),
                    *(f"  {k}: {v}" for k, v in some.items())]  # fmt: skip
        out += ["Pours drawn again: " + (", ".join(self.pours) or "none")]
        out += [f"the pour of {w}" for w in self.changed]
        return out + [f"WRONG: {w}" for w in self.wrong]


@dataclass
class Plan:
    said: dict
    topology: Topology
    move: Move

    @classmethod
    def of(cls, folder: Path) -> Plan:
        said = json.loads((folder / "plan.json").read_text())
        move = Move.read(said["move"], folder)
        return cls(said, parse((folder / "plan.topology").read_text()), move)

    def poses(self, old: Copper) -> dict[str, tuple[int, int, float]]:
        out = {}
        for ref, (x, y, turn, _) in old.poses.items():
            if ref in self.said["parts"]:
                p = self.said["parts"][ref]
                out[ref] = (*p["at_nm"], p["rot"])
            else:
                hole = ref.startswith(("MH", "H"))
                out[ref] = (*self.move.to(ref, (x, y), hole), turn)
        return out


def label(r: Run) -> str:
    return f"{r.net}, {r.ends[0]} to {r.ends[1]} on {r.layer}"


class Repair:
    """The old board of *path*, with the copper of the *plan*. Pieces of a pour that were apart
    are kept so by *bars*, if there are to be any."""

    def __init__(self, path: Path, plan: Plan, bars: bool = True) -> None:
        self.keeps_apart = bars
        self.old, self.plan, t = load(path), plan, plan.topology
        self.nodes = read(path)
        self.board = placed(self.nodes, plan.poses(self.old), plan.move)
        with TemporaryDirectory() as tmp:
            bare = Path(tmp) / "bare.kicad_pcb"
            bare.write_text(dumps(strip(self.board)))
            bare.with_suffix(".kicad_pro").write_text(path.with_suffix(".kicad_pro").read_text())
            copper = load(bare)
        self.scene = scene = Scene.of(copper, t, via_of(path))
        self.moved = {n for n, c in copper.corners.items() if c.at != self.old.corners[n].at
                      or not all(s.equals_exact(self.old.corners[n].shapes[k], 100)
                                 for k, s in c.shapes.items())}  # fmt: skip
        self.report = Report()
        self.tracks: dict[tuple[str, str], list[tuple[Node, LineString]]] = defaultdict(list)
        for s in (*find_all(self.nodes, "segment"), *find_all(self.nodes, "arc")):
            self.tracks[_net(s), _layers(s)[0]].append((s, bench._line(s)))
        self._spots()
        at = {n: np.array(p) / NM for n, p in corners_at(copper, plan.said).items()}
        self.words = {layer.name: Ways(layer, at) for layer in t.layers}
        self._carry()
        self.tied = scene.tied()

    # What the plan has, and what of the old board is that

    def _spots(self) -> None:
        """A place for each via, branch point and loose end: where the plan has it, or where the
        old board has it if that is the same but for rounding."""
        scene, said = self.scene, self.plan.said
        ends: dict[str, np.ndarray] = {
            net: np.unique(np.vstack([shapely.get_coordinates(line)[[0, -1]]
                                      for (n, _), some in self.tracks.items() if n == net
                                      for _, line in some]), axis=0)
            for net in {n for n, _ in self.tracks}}  # fmt: skip
        vias = np.array([v.at for v in self.old.vias]).reshape(-1, 2) / NM
        count = len(self.old.layers)
        for layer in scene.topology.layers:
            branches = {n: (net, said["points"][n]) for n, (net, _) in layer.points.items()}
            corners = {n: (net, said["corners"][n]["at_nm"]) for n, net in layer.corners.items()
                       if n in said["corners"]}  # fmt: skip
            for name, (net, at) in (branches | corners).items():
                via = name in corners and len(said["corners"][name]["layers"]) == count
                off = aside(name) if name in corners else (0, 0)
                p = (np.array(at) - off) / NM
                some = vias if via else ends.get(net, np.zeros((0, 2)))
                if len(some):
                    far = np.hypot(*(some - p).T)
                    p = some[far.argmin()] if far.min() < NEAR else p
                kind = "via" if via else "branch" if name in branches else "end"
                spot = scene.spots.setdefault(name, Spot(name, net, kind, still=True))
                spot.at[layer.name] = p
                if area := said["corners"].get(name, {}).get("within"):
                    spot.within = _mm(shapely.from_wkt(area))

    def _carry(self) -> None:
        """Every strand of the plan: as the old board has it, if that has it, or free."""
        scene = self.scene
        words: dict[str, tuple[Side, ...]] = {}  # by strand, from its first end to its last
        for layer in scene.topology.layers:
            seen = set()
            for s in layer.strands.values():
                word = tuple(s.word)
                key = min((s.ends, word), (s.ends[::-1], word[::-1]))
                if key in seen:
                    continue  # two of a net with nothing between them are one
                seen.add(key)
                run = Run(s.name, s.net, layer.name, float(s.width), s.ends, np.zeros((0, 2)))
                scene.runs.append(run)
                words[label(run)] = self.words[layer.name].word(s.word, s.ends)
                way, why = self._as_it_was(run, run.ends, words[label(run)])
                if way is not None:
                    run.way, run.still = way, True
                    for k in (0, -1):  # in a pad the old track went to its own end
                        run.way[k] = self._end(run, k)
                else:
                    self.report.free[label(run)] = why
        for name in sorted(n for n, s in scene.spots.items() if s.kind == "branch"):
            self._branch(name, words)
        self.first = [r for r in scene.runs if not r.still]

    def _branch(self, name: str, words: dict[str, tuple[Side, ...]]) -> None:
        """If the branch point *name* is new, and two of its strands together are one that the old
        board had, put it on that, so that only the others are drawn."""
        arms = [r for r in self.scene.runs if name in r.ends]
        if any(r.still for r in arms) or len(arms) < 3:
            return
        spot, best = self.scene.spots[name], None
        for x, y in combinations(arms, 2):
            ways = self.words[x.layer]
            out = [(r, k, words[label(r)][:: 1 if k else -1])  # each from the point to its far end
                   for r in (x, y) for k in [int(r.ends[0] == name)]]  # fmt: skip
            (_, k, u), (_, m, v) = out
            ends = x.ends[k], y.ends[m]
            whole = tuple(reduced((*u[::-1], *v), ways.ends(ends)))
            way, why = self._as_it_was(x, ends, whole) if x.width == y.width else (None, "")
            if way is None:
                for r in (x, y) if "in its way" in why else ():
                    self.report.free[label(r)] = why
                continue
            line = LineString(way)
            for far in np.arange(0.05, line.length, 0.05).tolist():
                first = shapely.get_coordinates(shapely.ops.substring(line, 0, far))
                if ways.of(first, (ends[0], name)) == tuple(reduced(u[::-1], ways.ends(
                        (ends[0], name)))):  # fmt: skip
                    by = math.dist(first[-1], spot.at[x.layer])
                    if best is None or by < best[0]:
                        rest = shapely.get_coordinates(shapely.ops.substring(
                            line, far, line.length))  # fmt: skip
                        best = by, ((x, k, first), (y, m, rest[::-1]))
        if best is not None:
            for r, k, way in best[1]:  # each way is from the far end to the point
                r.way, r.still = way if k == 0 else way[::-1], True
                spot.at[r.layer] = way[-1]
                r.way[-1 if k == 0 else 0] = way[-1]
                r.way[k and -1] = self._end(r, k)
                del self.report.free[label(r)]

    def _as_it_was(self, run: Run, ends: tuple[str, str], word: tuple[Side, ...]
                   ) -> tuple[np.ndarray | None, str]:  # fmt: skip
        """The old way between *ends*, if they and its topology are the old ones and it has room;
        or else why not. A point where only the old board branches is gone through."""
        gone = [e for e in ends if e in self.moved]
        if gone:
            return None, f"{' and '.join(gone)} moved"
        ways, why = self.words[run.layer], "the old board has none like it"
        near: dict[tuple, list[tuple[tuple, np.ndarray]]] = defaultdict(list)
        at: dict[tuple, np.ndarray] = {}
        for old in self.old.strands:
            if (old.net, old.layer, old.width) == (run.net, run.layer, round(run.width * NM)):
                way = np.array(old.way) / NM
                near[old.ends[0]].append((old.ends[1], way))
                near[old.ends[1]].append((old.ends[0], way[::-1]))
                at |= {old.ends[0]: way[0], old.ends[1]: way[-1]}
        todo = [([j], [p[None]]) for j, p in at.items() if self._is(ends[0], j, p)]
        while todo:
            been, parts = todo.pop(0)
            for j, way in near[been[-1]]:
                if self._is(ends[1], j, at[j]):
                    whole = np.vstack([*parts, way[1:]])
                    if ways.of(whole, ends) != word:
                        why = "it is sent another way"
                    elif thing := self._too_near(run, LineString(whole)):
                        return None, f"{thing} is in its way now"
                    else:
                        return whole, ""
                elif j[0] == "point" and j not in been and len(been) < DEEP:
                    todo.append(([*been, j], [*parts, way[1:]]))
        return None, why

    def _is(self, end: str, j: tuple, at: np.ndarray) -> bool:
        """Whether the end *j* of an old strand, *at* that place, is what the plan calls *end*."""
        if end not in self.scene.spots:
            return j == ("pad", end)
        spot = self.scene.spots[end]
        if j[0] == "pad" or (j[0] == "via") != (spot.kind == "via"):
            return False
        return any(math.dist(p, at) < NEAR for p in spot.at.values())

    def _too_near(self, run: Run, line: LineString) -> str:
        """What *line* is too near now, of the pads, the vias and the edge; "" for nothing."""
        scene, rules = self.scene, self.scene.copper.rules
        assert rules is not None
        half, gap = run.width / 2, scene.clearance(run.net)
        for c in scene.copper.corners.values():
            if c.part and run.layer in c.shapes and c.net != run.net and c.name in self.moved:
                need = half + max(gap, (rules.hole if c.hole else c.clearance) / NM,
                                  scene.clearance(c.net))  # fmt: skip
                if _mm(c.shapes[run.layer]).distance(line) < need - SLACK:
                    return c.name
        for s in scene.spots.values():
            need = half + scene.via[0] / 2 + max(gap, scene.clearance(s.net))
            if s.kind == "via" and s.net != run.net and _dot(s).distance(line) < need - SLACK:
                return s.name
        by = half + rules.edge / NM - SLACK
        inside = scene.inside.covers(line) and scene.inside.boundary.distance(line) >= by
        return "" if inside else "the edge"

    # Letting go

    def _let_go(self, run: Run, why: str) -> None:
        self.report.let_go[label(run)] = why
        run.still = False

    def _free_spots(self) -> None:
        """A branch point or a new via of which every strand is free may go elsewhere."""
        arms: dict[str, list[Run]] = defaultdict(list)
        for r in self.scene.runs:
            for e in r.ends:
                arms[e].append(r)
        old = [v.at for v in self.old.vias]
        for s in self.scene.spots.values():
            mine = arms.get(s.name, [])
            free = bool(mine) and not any(r.still for r in mine)
            if s.kind == "via" and free:
                at = next(iter(s.at.values()))
                was = any(math.dist(at, np.array(v) / NM) < NEAR for v in old)
                free = not was or s.name in self.report.let_go
            s.still = not free

    # Drawing

    def _end(self, run: Run, k: int) -> np.ndarray:
        """Where the strand ends on its pad: where the old track did, or else in its middle."""
        end = run.ends[k]
        if end in self.scene.spots:
            return self.scene.spots[end].at[run.layer]
        c = self.scene.copper.corners[end]
        off = turned(aside(end), self.scene.copper.poses[c.part][2])
        middle = np.round((np.array(c.at) - off) / NM, 5)
        if end in self.moved:
            return middle
        shape = _mm(c.shapes[run.layer])
        some = [p for _, line in self.tracks[run.net, run.layer]
                for p in shapely.get_coordinates(line)[[0, -1]].tolist()
                if shape.covers(Point(p))]  # fmt: skip
        return np.array(min(some, key=lambda p: (math.dist(p, middle), p))) if some else middle

    def _room(self, run: Run, among: list[Run], how: How = EASY) -> BaseGeometry:
        """What is free for the middle line of *run* amid the pads, the vias and what is *among*;
        with as much of the room that it needs as *how* says."""
        scene, rules = self.scene, self.scene.copper.rules
        assert rules is not None
        half, gap = run.width / 2, scene.clearance(run.net)
        part, spare, sides = how
        tied, out = self.tied[f"{run.layer} {run.name}"], []
        for c in scene.copper.corners.values():
            if c.part and run.layer in c.shapes and c.name not in tied:
                need = max(
                    gap, (rules.hole if c.hole else c.clearance) / NM, scene.clearance(c.net)
                )
                out.append(grown(_mm(c.shapes[run.layer]), part * (half + need) + spare, sides))
        for s in scene.spots.values():
            if s.kind == "via" and s.net != run.net:
                need = scene.via[0] / 2 + half + max(gap, scene.clearance(s.net))
                out.append(grown(Point(s.at[run.layer]), part * need + spare, sides))
        for r in among:
            if r.layer == run.layer and r.net != run.net and len(r.way) > 1:
                need = half + r.width / 2 + max(gap, scene.clearance(r.net))
                out.append(grown(r.line, part * need + spare, sides))
        by = part * (half + rules.edge / NM) + spare
        return scene.inside.buffer(-by).difference(shapely.union_all(out))

    def _places(self, free: list[Run], there: list[Run]) -> None:
        """Put each free branch point where there is room for it, in its own triangle."""
        for layer in self.scene.topology.layers:
            for name, (_, corners) in layer.points.items():
                spot, arms = self.scene.spots[name], [r for r in free if name in r.ends]
                if spot.kind == "branch" and not spot.still and arms:
                    here = shapely.Polygon([self.words[layer.name].at[
                        self.words[layer.name].number[c]] for c in corners])  # fmt: skip
                    room = shapely.intersection_all([here, *(self._room(r, there) for r in arms)])
                    if not room.is_empty:
                        line = shapely.shortest_line(room, Point(spot.at[layer.name]))
                        spot.at[layer.name] = shapely.get_coordinates(line)[0]

    def _lay(self, free: list[Run]) -> float:
        """A first way for every strand that is *free*, one after another. One that finds no way
        is taken before the others, and they give way. What part of its room the worst off has
        then: all of it, or else the rest has to be grown."""
        threads = {(n.name, s.name): s for n in self.scene.topology.layers
                   for s in n.strands.values()}  # fmt: skip
        still = [r for r in self.scene.runs if r.still]
        self._places(free, still)
        todo = []
        for r in free:
            ends = self._end(r, 0), self._end(r, 1)
            word = self.words[r.layer].word(threads[r.layer, r.name].word, r.ends)
            todo.append((r, ends, word))
        todo.sort(key=lambda t: (math.dist(*t[1]), t[0].layer, t[0].name))
        lost = None
        for hows in ((EASY, FULL), *((how,) for how in LESS), LESS):
            first: Counter[str] = Counter()  # how often each has been taken before the others
            while True:
                there, lost, least = [*still], None, 1.0
                for one in todo:
                    way, part = self._way(*one, there, hows)
                    if way is None:
                        lost = one
                        break
                    least = min(least, part)
                    one[0].way = way
                    there.append(one[0])
                if lost is None:
                    return least
                key = label(lost[0])
                if FULL in hows and not first[key] and self._way(*lost, still, hows)[0] is None:
                    self._make_way(*lost, still)
                if first[key] == FIRST:
                    break
                first[key] += 1
                todo.remove(lost)
                todo.insert(0, lost)
        assert lost is not None
        raise NoWay(f"{label(lost[0])}: its topology leaves it no way")

    def _way(self, run: Run, ends: tuple, word: tuple, there: list[Run], hows: tuple[How, ...]
             ) -> tuple[np.ndarray | None, float]:  # fmt: skip
        """The shortest way past what is *there* with the most room of *hows* that has one."""
        for how in hows:
            self.scene.spent += 1
            way = self.words[run.layer].find(self._room(run, there, how), *ends, run.ends, word)
            if way is not None:
                return way if len(way) > 1 else np.vstack([way, way]), how[0]
        return None, 0.0

    def _make_way(self, run: Run, ends: tuple, word: tuple, still: list[Run]) -> None:
        """Let go of what is kept in the way of *run*: by its shortest way past pads and vias."""
        way, _ = self._way(run, ends, word, [], (EASY, FULL))
        if way is None:
            return  # it is no strand that is in its way
        line, done = LineString(way), False
        for o in still:
            if o.layer == run.layer and o.net != run.net:
                need = (run.width + o.width) / 2 + max(map(self.scene.clearance, (run.net, o.net)))
                if (has := o.line.distance(line)) < need:
                    self._let_go(o, f"{label(run)} needs {need:.2f} mm from it at "
                                 f"{_near(line, o.line)}, and would have {has:.2f}")  # fmt: skip
                    done = True
        if done:
            raise Again

    def olds(self, run: Run) -> Old:
        """The old track that *run* may lie on: what its net had and nobody has now, and that of
        the strands that it meets at an end."""
        mine = [r for r in self.scene.runs if r is not run and (r.net, r.layer) == (
            run.net, run.layer) and len(r.way) > 1]  # fmt: skip
        there = [r.line for r in mine if {*r.ends} & {*run.ends}]
        others = shapely.union_all([r.line for r in mine if r.still]).buffer(SAME)
        had = [p for _, line in self.tracks[run.net, run.layer]
               for p in shapely.get_parts(line.difference(others)) if p.length > NEAR]  # fmt: skip
        if not had and not there:
            return NONE
        return Old.of(shapely.MultiLineString(had), shapely.union_all(there))

    def run(self, limit: float = math.inf) -> Report:
        """Draw all that is free, and let go what stands in its way, until all of it has room. No
        try is begun after *limit* steps of work: they are counted, and not timed, or another
        machine would make another board."""
        scene, reach, passages, grown = self.scene, REACH, 0, False
        self.holder = self._holder()
        ends = goals(self.board, scene)
        best: tuple[int, tuple] | None = None  # how many were at another angle, and the rest
        for n in range(TRIES):
            if n and scene.spent > limit:
                self.report.wrong = self.report.wrong or ["it was given up before all was in order"]
                if best is not None and not passages:
                    self._state(best[1])
                    self.report.wrong, self.report.short = [], []
                break
            self.report.wrong, self.report.short = [], []
            free = [r for r in scene.runs if not r.still]
            if not free:
                break
            self._free_spots()
            loose = {e: a for e, a in ends.items() if not scene.spots[e].still}
            if passages:  # they lie amid the strands as those are, which make room for them
                self._grow(0.5, loose)
            else:
                for r in free:
                    r.way = np.zeros((0, 2))
                try:
                    part = self._lay(free)
                except Again:
                    continue
                except NoWay as no:
                    self.report.wrong = [str(no)]
                    break
                if part < 1 or grown:
                    self._grow(min(part, 0.75), loose)
            puller = Puller(scene)
            puller.run()
            angled = drawn(puller, self.olds)
            trimmed([r for r in free if {*r.ends} & loose.keys()], loose)
            short = [
                (r, what, by) for r, what, by in puller.short() if not r.still or self._loose(what)
            ]
            self.report.short = short
            self.report.wrong = [
                f"{label(r)} is {by:.3f} mm too near {what}" for r, what, by in short
            ]
            if angled and not short and not passages and (best is None or len(angled) < best[0]):
                best = len(angled), self._state()
                if self._straighten(angled):
                    continue
                if not grown:  # what is free beside it may be what has to move
                    grown = True
                    continue
            elif best is not None and not passages and (short or angled):
                self._state(best[1])  # it was better before, and there is no more to be tried
                self.report.wrong, self.report.short, short = [], [], []
            if not short:
                said, passages = self.holder.amend()
                # What the move has let come together is no fault, and is told.
                self.report.changed = [w for w in said if w.endswith(("are joined", BESIDE))]
                self.report.wrong = [w for w in said if w not in self.report.changed]
                if not passages:
                    break
                continue
            if passages:  # it is the last of them that do not fit
                self.holder.withdraw()
                passages = 0
                continue
            if n == TRIES - 1 or not self._outward(short, reach):
                break
            reach *= 2
        self.report.wrong += [f"{label(r)} is at another angle" for r in scene.runs
                              if not r.still and not r.name.startswith(HELD) and len(r.way) > 1
                              and not at_eighths(r.way)]  # fmt: skip
        return self.report

    def _state(self, to: tuple | None = None) -> tuple:
        """Where all is that may move; with *to*, as it was then."""
        runs, spots = self.scene.runs, self.scene.spots
        if to is not None:
            for r, (way, still) in zip(runs, to[0], strict=True):
                r.way, r.still = way, still
            for spot, at in zip(spots.values(), to[1], strict=True):
                spot.at = dict(at)
            self.report.let_go = dict(to[2])
        return ([(r.way, r.still) for r in runs], [dict(s.at) for s in spots.values()],
                dict(self.report.let_go))  # fmt: skip

    def _grow(self, part: float, loose: dict[str, BaseGeometry]) -> None:
        """Give all that is free its room, from the *part* of it that it has, with what is kept
        about it where it is."""
        every = self.scene.runs
        near = shapely.union_all([r.line for r in every if not r.still]).buffer(ABOUT)
        self.scene.runs = [r for r in every if not r.still or r.line.intersects(near)]
        Growth(self.scene, loose).run(part)
        self.scene.runs = every

    def _loose(self, what: str) -> bool:
        """Whether *what* a strand is too near is free, or a via that may still be moved."""
        return any(not r.still and what == f"{r.net} from {r.ends[0]} to {r.ends[1]}"
                   for r in self.scene.runs)  # fmt: skip

    def _outward(self, short: list[tuple[Run, str, float]], reach: float) -> bool:
        """Let go what is kept about each place that is too full. False if nothing is."""
        done = False
        for r, what, by in short:
            for o in self.scene.runs:
                if o.still and o.layer == r.layer and o.net != r.net:
                    named = what == f"{o.net} from {o.ends[0]} to {o.ends[1]}"
                    if named or o.line.distance(self._where(r, what)) < reach:
                        self._let_go(o, f"{label(r)} was {by:.2f} mm too near {what}")
                        done = True
        return done

    def _straighten(self, angled: list[Run]) -> bool:
        """Let go what is kept beside each strand that has room, but not at multiples of 45
        degrees, which take up to 8 % more. False if there is nothing."""
        done = False
        for r in angled:
            for o in self.scene.runs:
                if o.still and o.layer == r.layer and o.net != r.net:
                    need = (r.width + o.width) / 2 + max(map(self.scene.clearance, (r.net, o.net)))
                    if o.line.distance(r.line) < need * 1.02:
                        self._let_go(o, f"{label(r)} has room beside it, at {_near(r.line, o.line)}"
                                     ", but not at multiples of 45 degrees")  # fmt: skip
                        done = True
        return done

    def _where(self, run: Run, what: str) -> BaseGeometry:
        """The place on *run* that is nearest to *what*."""
        corners, thing = self.scene.copper.corners, None
        if what in corners:
            thing = _mm(corners[what].shapes[run.layer])
        elif what in self.scene.spots:
            thing = _dot(self.scene.spots[what])
        elif what == "the edge":
            thing = self.scene.inside.boundary
        else:
            thing = next(r.line for r in self.scene.runs
                         if what == f"{r.net} from {r.ends[0]} to {r.ends[1]}")  # fmt: skip
        return Point(shapely.get_coordinates(shapely.shortest_line(run.line, thing))[0])

    # The board

    def _holder(self) -> Holder:
        self.zones, self.report.pours = poured(
            self.nodes, self.board, self.scene, self.plan.move, self.plan.said.get("areas", {})
        )
        areas: dict[tuple[str, str], BaseGeometry] = {}
        for zone, area in self.zones:
            key = _net(zone), _layers(zone)[0]
            if self.scene.topology.rest.get(key[1]) != key[0]:
                areas[key] = areas.get(key, Point()).union(area)
        return Holder(self.scene, self.board, areas, self.keeps_apart)

    def agreed(self, solid: Container[str]) -> Topology:
        """The topology of the plan, with its pours in the pieces that they have come to, and the
        pads in *solid* joined so."""
        t, pours, name = self.scene.topology, [], {}
        for net, layer in dict.fromkeys((p[1], p[2]) for p in t.pours):
            mine = [p for p in t.pours if (p[1], p[2]) == (net, layer)]
            had = {n: how for p in mine for n, how in p[3]}
            # And what may have come to be in it: other pads of the net, and its vias.
            more = self.holder.maybe.get((net, layer), {}) | {
                n: "solid" for n, x in self.scene.spots.items() if x.kind == "via" and x.net == net
            }
            points = {n for p in mine for n in p[4]}
            on = self.within(net, layer, {*had, *more, *points})
            hows = {n: "solid" if n.partition("~")[0] in solid else how
                    for n, how in (more | had).items() if n in on or n in had}  # fmt: skip
            # What is in no piece stays with what it was with.
            joined = Groups((n, k) for n, k in on.items())
            for p in mine:
                some = [n for n in (*(n for n, _ in p[3]), *p[4])]
                near = [n for n in some if n in on]
                for n in (n for n in some if n not in on):
                    joined.join(n, near[0] if near else some[0])
            left = {p[0]: {n for n, _ in p[3]} | {*p[4]} for p in mine}
            for k, group in enumerate(sorted(joined.split({*hows, *points}), key=lambda g: min(
                    natural(str(n)) for n in g))):  # fmt: skip
                old = max(sorted(left), key=lambda n: len(left[n] & group), default="")
                called = old if left.pop(old, None) else f"{net}:pour:{k}:{layer}"
                name |= {(p[0], n): called for p in mine for n in group}
                pours.append((called, net, layer, sorted(
                    ((n, hows[n]) for n in group if n in hows), key=lambda x: natural(x[0])),
                    sorted(group & points, key=natural)))  # fmt: skip
        vias = [(v, net, carries, sorted({name.get((x, v), x) for x in to}, key=natural))
                for v, net, carries, to in t.vias]  # fmt: skip
        return replace(t, pours=pours, vias=vias)

    def within(self, net: str, layer: str, names: Iterable[str]) -> dict[str, int]:
        """Which piece of the pour of *net* each of *names* is in, by its number, as it will
        fill: pads that it joins, and vias and ends of strands that are on it. Pieces that a pad
        joins are one."""
        on: dict[str, list[int]] = defaultdict(list)
        for k, f in enumerate(self.holder.fill(net, layer)):
            for n in names:
                spot = self.scene.spots.get(n)
                if n in f.pads or (
                    spot is not None
                    and layer in spot.at
                    and f.shape.dwithin(Point(spot.at[layer]), self.scene.via[0] / 2)
                ):
                    on[n].append(k)
        one = Groups((some[0], k) for some in on.values() for k in some)
        first: dict[object, int] = {}
        for k in sorted({k for some in on.values() for k in some}):
            first.setdefault(one.of(k), k)
        return {n: first[one.of(some[0])] for n, some in on.items()}

    def written(self) -> Node:
        """The old board, with what was moved and what was drawn again."""
        if not self.moved and not self.first and self.keeps_apart:
            self.report.kept = sum(line.length for some in self.tracks.values() for _, line in some)
            self.report.vias["kept"] = len(self.old.vias)
            return self.nodes
        scene = self.scene
        runs = [r for r in scene.runs if not r.name.startswith(HELD) and len(r.way) > 1]
        new, stay = Board(), set()
        for key in sorted({(r.net, r.layer) for r in runs} | self.tracks.keys()):
            mine = [r for r in runs if (r.net, r.layer) == key]
            stay |= self._tracks(key, mine, new)
        vias = [(s.net, next(iter(s.at.values()))) for s in scene.spots.values() if s.kind == "via"]
        out: list = []
        count: Counter[str] = Counter()
        for old, node in zip(self.nodes, self.board, strict=True):
            kind = str(node[0]) if isinstance(node, list) else ""
            if kind in ("segment", "arc") and id(old) not in stay:
                continue
            if kind == "via":
                at = np.array([float(v) for v in find(node, "at")[1:3]])  # type: ignore[index]
                same = [v for v in vias if v[0] == _net(node) and math.dist(v[1], at) < 1e-5]
                vias = [v for v in vias if not any(v is s for s in same)]
                if not same and not self._stitches(node, at, runs):
                    count["taken out"] += 1
                    continue
                count["kept"] += 1
            if kind != "zone" or find(node, "keepout"):
                out.append(node)
        for net, p in vias:
            new.via((round(float(p[0]), 6), round(float(p[1]), 6)), *scene.via, net)
            count["put in for a strand or a pad"] += 1
        for n, bar in enumerate(self.holder.bars):
            ring = [(round(float(x), 4), round(float(y), 4))
                    for x, y in shapely.get_coordinates(bar.shape)[:-1]]  # fmt: skip
            new.rule_area(f"bar {n + 1} of a repair", bar.layer, ring, tracks=True, vias=True)
        out += new.items
        for zone, area in self.zones:
            out += _zones(zone, self.holder, area)
        more = stitched(self.nodes, out, scene, self.old)
        for net, p in more:
            again = Board()
            again.via(p, *scene.via, net)
            out += again.items
        count["put in to stitch"] = len(more)
        self.report.vias = dict(count)
        return out

    def _tracks(self, key: tuple[str, str], runs: list[Run], new: Board) -> set[int]:
        """Which old segments stay, and what is new beside them, drawn on the board *new*."""
        corners = self.scene.copper.corners.values()
        pads = [_mm(c.shapes[key[1]]) for c in corners if c.net == key[0] and key[1] in c.shapes
                and c.name not in self.moved]  # fmt: skip
        pads += [_dot(s).buffer(self.scene.via[0] / 2) for s in self.scene.spots.values()
                 if s.kind == "via" and s.net == key[0]]  # fmt: skip
        own = shapely.union_all(pads)
        # An old segment stays only where a strand is now that is as wide.
        cover = {w: shapely.union_all([r.line for r in runs if round(r.width, 6) == w]).buffer(
            SAME * 2) for w in {round(r.width, 6) for r in runs}}  # fmt: skip
        whole = shapely.union_all([own, *(r.line.buffer(r.width / 2) for r in runs)])
        stay, done = set(), []
        for node, line in self.tracks[key]:
            width = _num(node, "width")
            left = line.difference(own).difference(cover.get(round(width, 6), Point()))
            # What is left of it may be in the copper of the rest, beside another's end.
            if left.is_empty or (left.length < width and whole.covers(left)):
                stay.add(id(node))
                done.append((line, width))
                self.report.kept += line.length
            else:
                self.report.dropped += line.length
        for r in (r for r in runs if not r.still):
            points = np.round(r.way, 6)
            for a, b in zip(points, points[1:], strict=False):
                for p, q in _less(a, b, [line for line, w in done if w > r.width - 1e-6]):
                    (x0, y0), (x1, y1) = p.tolist(), q.tolist()
                    new.track((x0, y0), (x1, y1), r.width, r.net, r.layer)
                    self.report.new += math.dist(p, q)
                    done.append((LineString([p, q]), r.width))
        return stay

    def _stitches(self, node: Node, at: np.ndarray, runs: list[Run]) -> bool:
        """Whether an old via that only stitches is clear of all that is there now."""
        scene, rules, net = self.scene, self.scene.copper.rules, _net(node)
        assert rules is not None
        t = scene.topology
        if net not in {*t.rest.values(), *(pour[1] for pour in t.pours)}:
            return False  # it was a strand's, and the plan has it no longer
        size, p = float(find(node, "size")[1]) / 2, Point(at)  # type: ignore[index]
        if not scene.inside.buffer(-size - rules.edge / NM + SLACK).covers(p):
            return False
        gap = scene.clearance(net)
        for c in scene.copper.corners.values():
            if c.part and c.name in self.moved:
                need = size + (0.0 if c.net == net else max(gap, scene.clearance(c.net), (
                    rules.hole if c.hole else c.clearance) / NM))  # fmt: skip
                if any(_mm(s).distance(p) < need - SLACK for s in c.shapes.values()):
                    return False
        if any(r.net != net and not r.still and r.line.distance(p) < size + r.width / 2
               + max(gap, scene.clearance(r.net)) - SLACK for r in runs):  # fmt: skip
            return False
        return not any(s.kind == "via" and _dot(s).distance(p) < size + scene.via[0] / 2
                       + max(gap, rules.hole / NM) - SLACK for s in scene.spots.values()
                       )  # fmt: skip


class Again(Exception):
    """Something was let go, and all that is free is to be drawn again."""


class NoWay(Exception):
    """A strand has no way of its topology, whatever is let go."""


def corners_at(copper: Copper, said: dict) -> dict[str, XY]:
    """Where each corner of the plan *said* is, a little aside, as its triangles have it."""
    at = {n: c.at for n, c in copper.corners.items()}
    at |= {n: (c["at_nm"][0], c["at_nm"][1]) for n, c in said["corners"].items()}
    return at | frame([*at.values()])


def _mm(shape: BaseGeometry) -> BaseGeometry:
    return shapely.transform(shape, lambda c: c / NM)


def _near(line: LineString, other: LineString) -> str:
    x, y = shapely.get_coordinates(shapely.shortest_line(line, other))[0]
    return f"{x:.2f}, {y:.2f}"


def _dot(spot: Spot) -> Point:
    return Point(next(iter(spot.at.values())))


def _less(a: np.ndarray, b: np.ndarray, some: list[LineString]
          ) -> list[tuple[np.ndarray, np.ndarray]]:  # fmt: skip
    """What of the line from *a* to *b* none of *some* lies on."""
    far = float(np.hypot(*(b - a)))
    if far < 1e-6:
        return []
    d, taken = (b - a) / far, []
    for line in some:
        way = shapely.get_coordinates(line)
        for p, q in zip(way, way[1:], strict=False):
            off = [abs(d[0] * (x - a)[1] - d[1] * (x - a)[0]) for x in (p, q)]
            if max(off) < SAME:
                t = sorted((float(d @ (x - a)), tuple(x)) for x in (p, q))
                if t[1][0] > 1e-6 and t[0][0] < far - 1e-6 and t[1][0] - t[0][0] > 1e-4:
                    taken.append(t)
    out, at, where = [], 0.0, a
    for (lo, p), (hi, q) in sorted(taken):
        if lo > at + 1e-5:
            out.append((where, np.array(p)))
        if hi > at:
            at, where = hi, np.array(q)
    if at < far - 1e-5:
        out.append((where, b))
    return out


def _zones(zone: Node, holder: Holder, area: BaseGeometry) -> list[Node]:
    """The pour *zone* with its outline round *area*, less what others have to have open, and with
    no fill: KiCad fills it."""
    net, layer = _net(zone), _layers(zone)[0]
    cut = area if holder.scene.topology.rest.get(layer) == net else holder.cut(net, layer, area)
    out = []
    for part in shapely.get_parts(cut):
        node = [k for k in copy.deepcopy(zone) if not (isinstance(k, list) and str(k[0]) in (
            "filled_polygon", "polygon"))]  # fmt: skip
        ring = [[Sym("xy"), *map(_said, p)] for p in _slit(part)]
        if cut is area and (old := find(zone, "polygon")) is not None and area.equals(_ring(old)):
            node.append(old)
        else:
            node.append([Sym("polygon"), [Sym("pts"), *ring]])
        out.append(node)
    return out


def _said(v: float) -> Sym:
    return num(round(float(v), 6))


def _ring(polygon: Node) -> BaseGeometry:
    pts = find(polygon, "pts")
    assert pts is not None
    return shapely.Polygon([(float(p[1]), float(p[2])) for p in find_all(pts, "xy")])


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("old", type=Path)
    parser.add_argument("plan", type=Path, help="the folder of a plan of part B")
    parser.add_argument("-o", dest="out", type=Path, required=True)
    a = parser.parse_args(argv)
    start = time.monotonic()
    one = Repair(a.old, Plan.of(a.plan))
    one.run()
    board = one.written()
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(a.old.read_text() if board is one.nodes else dumps(board) + "\n")
    project = a.old.with_suffix(".kicad_pro").read_text()
    a.out.with_suffix(".kicad_pro").write_text(project.replace(f"{a.old.stem}.", f"{a.out.stem}."))
    a.out.with_name(f"{a.out.stem}-drc.json").unlink(missing_ok=True)
    print(*one.report.words(), sep="\n")
    print(f"made in {time.monotonic() - start:.1f} s, {len(one.report.wrong)} wrong")
    return 1 if one.report.wrong else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
