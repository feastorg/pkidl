"""Every strand pulled taut, and every via and branch point put where that makes them shortest.

Each strand in turn takes the shortest path of its topology through what the pads and the other
strands leave it, and each via and branch point goes to where the strands that end at it are
shortest together. Nothing is ever nearer to anything than it may be, from one step to the next:
where there is no room for a step it is not taken. So it can be stopped at any time.
"""

from __future__ import annotations

from collections.abc import Callable, Container
from functools import partial

import numpy as np
import shapely
from copper import NM
from given import HELD, Run, Scene, Spot, grown
from shapely.geometry import LineString, Point, Polygon
from shapely.geometry.base import BaseGeometry
from taut import Free

ROUNDS = 12
AROUND = 2.0  # millimetres about a strand that is looked at
NARROW = 4.0  # what a millimetre of a track costs where it is narrower than the rest of it
UNDER = 1.5  # what a millimetre on another layer than the fullest costs: it cuts the ground there
# How far a thing is kept from: a little more than is asked for, SPARE at the most, in steps of STEP
# down to nothing. That is by the measure for tracks at multiples of 45 degrees, with octagons, if
# what is moved is that far off already, and else by circles. So strands stay as far apart as such
# tracks will have to be, but for where there is no room for that. What is kept from is always
# SLIP further in than what is moved, so that no way is pinched off by how numbers are rounded.
SPARE, STEP, SLIP = 0.006, 1e-4, 4e-5  # millimetres
OCTAGONS, CIRCLES, LAST = 2, 8, 0  # the sides of a quarter of a circle, as ``grown`` has it
ROUND = 0.0013  # millimetres: how far inside of a round pad its straight sides may be
CURVED = 12  # corners: a pad with more than this has round ones


class Puller:
    def __init__(self, scene: Scene) -> None:
        self.scene = scene
        copper = scene.copper
        assert copper.rules is not None
        self.edge = copper.rules.edge / NM
        self.pads = {
            layer: [(c.name, c.net, (copper.rules.hole if c.hole else max(
                c.clearance, copper.rules.clearance(c.net))) / NM,
                shapely.transform(c.shapes[layer], lambda c: c / NM))
                for c in copper.corners.values() if c.part and layer in c.shapes]
            for layer in copper.layers}  # fmt: skip
        self.trees = {n: shapely.STRtree([s for *_, s in some]) for n, some in self.pads.items()}
        self.grown: dict[tuple[str, str, float, int], BaseGeometry] = {}
        self.whole: dict[tuple[int, float], tuple[LineString, tuple]] = {}
        self.rim: dict[float, BaseGeometry] = {}
        self.tied = scene.tied()
        self.moves: list[
            tuple[str, BaseGeometry]
        ] = []  # what has moved: its layer, and about where
        self.seen: dict[tuple[str, str, str], int] = {}
        some = [r.layer for r in scene.runs]
        self.main = max(copper.layers, key=some.count)

    def _pad(self, layer: str, k: int, by: float, sides: int) -> BaseGeometry:
        name, *_, shape = self.pads[layer][k]
        if (key := (layer, name, round(by, 7), sides)) not in self.grown:
            curved = shapely.get_num_coordinates(shape) > CURVED
            self.grown[key] = grown(shape, by + ROUND * curved, sides)
        return self.grown[key]

    def _octagons(self, line: LineString, by: float) -> tuple[BaseGeometry, BaseGeometry]:
        """What a whole strand takes, a little more than is asked for, and that."""
        key = id(line), by
        if key not in self.whole or self.whole[key][0] is not line:
            both = [grown(line, by + SPARE + more, OCTAGONS) for more in (SLIP, 0.0)]
            self.whole[key] = line, (both[0], both[1])
        return self.whole[key][1]

    def _inside(self, by: float) -> BaseGeometry:
        if by not in self.rim:
            self.rim[by] = self.scene.inside.buffer(-by)
        return self.rim[by]

    def stirred(self, what: str, run: Run) -> bool:
        """Whether anything near *run* has moved since this was last asked for *what*."""
        key = what, run.layer, run.name
        last, self.seen[key] = self.seen.get(key), len(self.moves)
        near = _box(run.line, AROUND / 2)
        return last is None or any(
            on == run.layer and near.intersects(at) for on, at in self.moves[last:])  # fmt: skip

    def move(self, run: Run, way: np.ndarray) -> None:
        if way.shape != run.way.shape or np.abs(way - run.way).max() > SLIP:
            self.moves.append((run.layer, _box(run.line, 0.0).union(_box(LineString(way), 0.0))))
        run.way = way

    def taken(self, layer: str, net: str, half: float, now: BaseGeometry, near: BaseGeometry,
              tied: Container[str] | None, but: str = "") -> list[BaseGeometry]:  # fmt: skip
        """What each thing *near* on *layer* takes from the middle of something of *net* that
        reaches *half* a width out and is *now* where it is. The pads *tied* to it take nothing;
        with None no pad does. A via, *but*, keeps from every other, and a strand from those of
        other nets."""
        scene, out = self.scene, []
        gap = scene.clearance(net)

        def keep(shape: Callable[[float, int], BaseGeometry], by: float) -> None:
            for sides in (OCTAGONS, CIRCLES):
                if clear(shape(by + SPARE + SLIP, sides)):
                    out.append(shape(by + SPARE, sides))
                    return
                low, high = 0, round(SPARE / STEP)  # steps: how much of the spare there is
                if clear(shape(by + SLIP, sides)):
                    while high - low > 1:
                        mid = (low + high) // 2
                        low, high = (mid, high) if clear(
                            shape(by + mid * STEP + SLIP, sides)) else (low, mid)  # fmt: skip
                    out.append(shape(by + low * STEP, sides))
                    return
            out.append(shape(by - STEP, LAST))

        def clear(shape: BaseGeometry) -> bool:
            return not shape.intersects(now)

        if tied is not None:
            for k in self.trees[layer].query(near.buffer(1.0)):
                name, _, room, _ = self.pads[layer][k]
                if name not in tied:
                    keep(partial(self._pad, layer, int(k)), half + max(gap, room))
        for s in scene.spots.values():
            if s.kind == "via" and s.name != but and (s.net != net or but):
                by = half + scene.via[0] / 2 + max(gap, scene.clearance(s.net))
                if (p := Point(s.at[layer])).dwithin(near, by):
                    keep(partial(grown, p), by)
        for r in scene.runs:
            if r.layer == layer and r.net != net:
                by = half + r.width / 2 + max(gap, scene.clearance(r.net))
                if (line := r.line).dwithin(near, by):
                    wide, less = self._octagons(line, by)
                    if not clear(wide):
                        for two in zip(r.way, r.way[1:], strict=False):
                            keep(partial(grown, LineString(two)), by)
                    else:
                        out.append(less)
        return out

    def about(self, run: Run, more: float = AROUND) -> tuple[BaseGeometry, list[BaseGeometry]]:
        """Where the middle line of *run* may be, about where it is, and what it is kept out of."""
        half = run.width / 2
        near = _box(run.line, more)
        taken = self.taken(run.layer, run.net, half, run.line, near,
                           self.tied[f"{run.layer} {run.name}"])  # fmt: skip
        free = (
            self._inside(half + self.edge).intersection(near).difference(shapely.union_all(taken))
        )
        return free, taken

    def free(self, run: Run) -> BaseGeometry:
        return self.about(run)[0]

    def tighten(self, run: Run) -> bool:
        """Give *run* the shortest way of its topology in what is free, if it is in that."""
        if run.still or not self.stirred("taut", run):
            return True
        for more in (AROUND, 4 * AROUND):
            if (found := within(self.about(run, more)[0], run)) is None:
                return False
            part, way = found
            try:
                new = Free(part).tightened(way)
            except ValueError:  # it is not in there as it goes
                return False
            new = new if len(new) > 1 else np.vstack([new, new])  # it goes nowhere
            if _box(run.line, more - 0.01).covers(LineString(new)):
                break
        self.move(run, new)
        return True

    def short(self) -> list[tuple[Run, str, float]]:
        """Each strand that is nearer to something than it may be, what that is, and by how much."""
        out = []
        drawn = [r for r in self.scene.runs if not r.name.startswith(HELD)]
        for r in drawn:
            half, gap = r.width / 2, self.scene.clearance(r.net)
            out_by = half + self.edge - r.line.distance(self.scene.inside.boundary)
            near = [("the edge", out_by if self.scene.inside.covers(r.line) else half + self.edge)]
            for k in self.trees[r.layer].query(r.line.buffer(half + 0.5)):
                name, net, room, shape = self.pads[r.layer][k]
                if net != r.net:
                    near.append((name, half + max(gap, room) - r.line.distance(shape)))
            for o in drawn:
                if o.layer == r.layer and o.net != r.net:
                    need = half + o.width / 2 + max(gap, self.scene.clearance(o.net))
                    near.append((f"{o.net} from {o.ends[0]} to {o.ends[1]}",
                                 need - r.line.distance(o.line)))  # fmt: skip
            for s in self.scene.spots.values():
                if s.kind == "via" and s.net != r.net:
                    need = half + self.scene.via[0] / 2 + max(gap, self.scene.clearance(s.net))
                    near.append((s.name, need - r.line.distance(Point(s.at[r.layer]))))
            out += [(r, name, by) for name, by in near if by > 3 * STEP]
        return out

    def room(self, spot: Spot, arms: list[Run]) -> BaseGeometry:
        """Where the middle of *spot* may be."""
        if spot.kind != "via":
            return shapely.intersection_all([self.free(r) for r in arms])
        now = Point(next(iter(spot.at.values())))
        near = _box(shapely.geometrycollections([now, *(r.line for r in arms)]), 1.0)
        taken = []
        for layer in self.scene.copper.layers:
            taken += self.taken(layer, spot.net, self.scene.via[0] / 2, now, near, None, spot.name)
        return self.scene.room_of(spot).intersection(near).difference(
            shapely.union_all(taken))  # fmt: skip

    def settle(self, spot: Spot) -> float:
        """Move *spot* to where its strands are shorter; by how much they are."""
        arms = [(r, r.ends[0] == spot.name) for r in self.scene.runs if spot.name in r.ends]
        if not arms or spot.still or spot.kind in ("end", "fixed"):
            return 0.0
        if not any([self.stirred(f"settle {spot.name}", r) for r, _ in arms]):
            return 0.0
        old = next(iter(spot.at.values()))
        to = np.array([r.way[1] if first else r.way[-2] for r, first in arms])
        cost = np.array([1.0 if r.layer == self.main else UNDER for r, _ in arms])
        wide = [r.width for r, _ in arms]
        if len(arms) == 2 and wide[0] != wide[1]:  # a neck, which is for a fine pin
            cost[np.argmin(wide)] *= NARROW

        def far(p: np.ndarray) -> float:
            return float((cost * np.hypot(*(to - p).T)).sum())

        want = min([_middle(to, cost, old), *to], key=far)
        if far(want) > far(old) - 1e-4:
            return 0.0
        room = self.room(spot, [r for r, _ in arms])
        if room.is_empty:
            return 0.0
        frees = [self.free(r) for r, _ in arms]
        for part in (1.0, 0.5, 0.25, 0.1, 0.03):
            p = Point(old + part * (want - old))
            if not room.covers(p):
                p = Point(shapely.get_coordinates(shapely.shortest_line(room, p))[0])
            new = shapely.get_coordinates(p)[0]
            if far(new) > far(old) - 1e-4 or not room.covers(LineString([old, new])):
                continue
            if all(f.covers(_swept(old, new, q)) for f, q in zip(frees, to, strict=True)):
                for r, first in arms:
                    self.move(r, np.vstack([new, r.way[1:]] if first else [r.way[:-1], new]))
                for layer in spot.at:
                    spot.at[layer] = new
                    self.moves.append((layer, LineString([old, new]).envelope))
                return far(old) - far(new)
        return 0.0

    def run(self) -> None:
        """Pull until nothing gets much shorter."""
        last = np.inf
        for _ in range(ROUNDS):
            for r in self.scene.runs:
                self.tighten(r)
            for spot in self.scene.spots.values():
                self.settle(spot)
            now = sum(r.line.length for r in self.scene.runs)
            if last - now < 0.02:
                break
            last = now
        for r in self.scene.runs:
            self.tighten(r)


def _box(line: BaseGeometry, more: float) -> BaseGeometry:
    x0, y0, x1, y1 = line.bounds
    return shapely.box(x0 - more, y0 - more, x1 + more, y1 + more)


def _middle(to: np.ndarray, cost: np.ndarray, p: np.ndarray) -> np.ndarray:
    """The point from which the ways to all of *to* are least together (Weiszfeld)."""
    p = to.mean(0) if len(to) > 2 else p
    for _ in range(60):
        w = cost / np.maximum(np.hypot(*(to - p).T), 1e-6)
        p = (to * w[:, None]).sum(0) / w.sum()
    return p


def _swept(a: np.ndarray, b: np.ndarray, q: np.ndarray) -> BaseGeometry:
    """What the straight way from a point to *q* goes over as the point moves from *a* to *b*."""
    area = Polygon([a, b, q])
    return area if area.area > 1e-9 else LineString([a, b, q])


def within(free: BaseGeometry, run: Run) -> tuple[BaseGeometry, np.ndarray] | None:
    """The piece of what is *free* that *run* is in, and its way with what is a little outside of
    that brought in, or None if it is far out."""
    line = run.line.buffer(SLIP, quad_segs=1)
    part = max(shapely.get_parts(free), key=lambda p: p.intersection(line).area, default=None)
    if part is None or part.covers(run.line):
        return None if part is None else (part, run.way)
    dense = shapely.get_coordinates(shapely.segmentize(run.line, 0.05))
    lines = shapely.get_coordinates(shapely.shortest_line(part, shapely.points(dense)))
    inner = lines.reshape(-1, 2, 2)[:, 0]
    off = np.hypot(*(inner - dense).T)
    if off.max() > 0.08 or off[[0, -1]].max() > 1e-4:
        return None  # an end has no room, and stays where it is
    inner[[0, -1]] = run.way[[0, -1]]
    return part, inner
