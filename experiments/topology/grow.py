"""Room for every strand at once: all of them are thickened together from nothing.

A strand is a chain of points. In each step the points are pulled straight and what is too near
is pushed apart, while the pads, the widths and the clearances grow from nothing to what they
are. Nothing moves by half of its distance to what is next to it, so nothing is ever passed:
the topology that the scene was set out with is the one that comes out. Vias and branch points
are points like any others. A via has one on each layer, which are drawn together.

Gao's method gives each strand its shortest path by itself, from the count of the strands that
have to go between. It needs the ends fixed. Here the vias and branch points have no place yet,
and where they can go depends on every strand near them, so all are found together.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import shapely
from copper import NM
from given import Run, Scene
from shapely.geometry.base import BaseGeometry

STEP = 0.25  # millimetres between the points of a chain
APART = 1000.0  # millimetres: the layers are laid side by side, this far apart
SEEN = 0.3  # millimetres: what is nearer than its room and this is watched
SPARE = 0.014  # millimetres: more room than is asked for, for what the last step leaves
GROW, FADE, SETTLE = 160, 280, 1000  # steps: growing, the pull dying away, and at the most
PATIENCE = 80  # steps: how long octagons are tried for, before circles have to do
POINTS = 5000  # moved once: as much work as one step of any other kind
TIGHT = 0.5  # millimetres: how far about a place without room for octagons there are circles


@dataclass
class Pads:
    """The pads, holes and other still things of every layer, in convex parts of straight sides,
    which grow about the middle of the thing that each is of."""

    at: np.ndarray
    ring: np.ndarray  # each part's corners, the last repeated until all have as many
    reach: np.ndarray
    room: np.ndarray
    net: np.ndarray
    name: np.ndarray
    corner: np.ndarray  # the part that each corner is of, and which of its corners


def convex(shape: BaseGeometry) -> list[BaseGeometry]:
    hull = shape.convex_hull
    if hull.area < shape.area * 1.01:
        return [hull]
    return list(shapely.constrained_delaunay_triangles(shape).geoms)


class Growth:
    def __init__(self, scene: Scene, goals: dict[str, BaseGeometry]) -> None:
        self.scene, self.goals = scene, goals
        self.nets: dict[str, int] = {}
        self.names: dict[str, int] = {}
        self.pads = self._pads()
        self.off = {layer: APART * n for n, layer in enumerate(scene.copper.layers)}
        rings = [shapely.get_coordinates(p) for p in shapely.get_parts(scene.inside.boundary)]
        self.walls = np.concatenate([np.stack([c[:-1], c[1:]], 1) for c in rings])
        self.rooms = {s.name: scene.room_of(s) for s in scene.spots.values() if s.kind == "via"}
        self.tied = np.zeros((len(scene.runs) + 1, len(self.names)), bool)
        for n, some in enumerate(scene.tied().values()):
            self.tied[n, [self.names[p] for p in some if p in self.names]] = True
        self.tied[-1] = True  # a via, which has a room of its own
        self.round: list[np.ndarray] = []  # where octagons do not fit, and circles have to do
        self._chain([r.way for r in scene.runs])

    def _id(self, some: dict[str, int], key: str) -> int:
        return some.setdefault(key, len(some))

    def _pads(self) -> Pads:
        copper = self.scene.copper
        assert copper.rules is not None
        rows = []
        for n, layer in enumerate(copper.layers):
            for c in copper.corners.values():
                if c.part and layer in c.shapes:
                    room = copper.rules.hole if c.hole else max(
                        c.clearance, copper.rules.clearance(c.net))  # fmt: skip
                    for part in convex(c.shapes[layer]):
                        few = shapely.simplify(part, 0.002 * NM)
                        ring = shapely.get_coordinates(few)[:-1] / NM + (APART * n, 0)
                        rows.append(
                            (
                                np.array(c.at) / NM + (APART * n, 0),
                                ring,
                                room / NM,
                                self._id(self.nets, c.net),
                                self._id(self.names, c.name),
                            )
                        )
        most = max(len(r[1]) for r in rows)
        rings = np.array([np.vstack([r, np.repeat(r[-1:], most - len(r), 0)])
                          for _, r, *_ in rows])  # fmt: skip
        at = np.array([r[0] for r in rows])
        corner = np.array([(n, k) for n, (_, r, *_) in enumerate(rows) for k in range(len(r))])
        return Pads(at, rings, np.hypot(*(rings - at[:, None]).transpose(2, 0, 1)).max(1),
                    *(np.array([r[k] for r in rows]) for k in (2, 3, 4)), corner)  # fmt: skip

    def _chain(self, ways: list[np.ndarray]) -> None:
        """Lay the points out along *ways*, evenly. Ends that are one place are one point."""
        scene = self.scene
        points: list[np.ndarray] = []
        rows: list[tuple[int, float, float, bool, bool, int]] = []
        self.ends: dict[tuple[str, str], int] = {}
        links, owner = [], []

        def add(p: np.ndarray, net: str, r: float, still: bool, spot: bool, run: int) -> int:
            points.append(p)
            rows.append((self._id(self.nets, net), r, scene.clearance(net), still, spot, run))
            return len(points) - 1

        for s in scene.spots.values():
            for layer, p in s.at.items():
                r = scene.via[0] / 2 if s.kind == "via" else 0.0
                self.ends[s.name, layer] = add(p + (self.off[layer], 0), s.net, r,
                                               s.still or s.kind == "fixed", True, 0)  # fmt: skip
        self.chains: list[list[int]] = []
        for n, (run, way) in enumerate(zip(scene.runs, ways, strict=True)):
            inner = _spaced(way)[1:-1]
            off = (self.off[run.layer], 0)
            chain = []
            for end, p in zip(run.ends, (way[0], way[-1]), strict=True):
                if (end, run.layer) not in self.ends:
                    self.ends[end, run.layer] = add(p + off, run.net, run.width / 2, True, False,
                                                    n)  # fmt: skip
                chain.append(self.ends[end, run.layer])
            mid = [add(p + off, run.net, run.width / 2, run.still, False, n) for p in inner]
            chain[1:1] = mid
            self.chains.append(chain)
            links += list(zip(chain, chain[1:], strict=False))
            owner += [n] * (len(chain) - 1)
        self.x = np.array(points)
        columns = [np.array(c) for c in zip(*rows, strict=True)]
        self.net, self.r, self.gap, self.still, self.spot, self.of = columns
        self.link, self.owner = np.array(links).reshape(-1, 2), np.array(owner)
        # A branch point is as wide as the widest strand that it joins.
        width = np.array([r.width / 2 for r in scene.runs])
        np.maximum.at(self.r, self.link.ravel(), np.repeat(width[self.owner], 2))
        self.vias = [[self.ends[s.name, layer] for layer in scene.copper.layers]
                     for s in scene.spots.values() if s.kind == "via"]  # fmt: skip
        joined = {self.ends[n, layer] for n, s in scene.spots.items() for layer in s.at
                  if s.kind == "end"}  # fmt: skip
        self.loose = sorted(joined)
        # The bodies that others keep from: every link, and every via by itself.
        lone = np.array([i for v in self.vias for i in v], int)
        self.body = np.vstack([self.link, np.stack([lone, lone], 1)]).astype(int)
        self._look_again()

    def _look_again(self) -> None:
        """Forget which things are near each other, but for what is still so."""
        self.watched: tuple[np.ndarray, np.ndarray] | None = None
        self.by_pads: tuple[np.ndarray, np.ndarray] | None = None
        self.by_edge: np.ndarray | None = None
        self.lacking = np.zeros(0, int)
        self.circle = np.zeros(len(self.x), bool)
        if self.round:
            tree = shapely.STRtree(shapely.points(np.vstack(self.round)))
            near = tree.query(shapely.points(self.x), predicate="dwithin", distance=TIGHT)
            self.circle[near[0]] = True

    def ways(self) -> list[np.ndarray]:
        out = []
        for run, chain in zip(self.scene.runs, self.chains, strict=True):
            out.append(self.x[chain] - (self.off[run.layer], 0))
        return out

    def run(self, grown: float = 0.0) -> float:
        """Grow everything, from what is *grown* already; how far short of its room the worst is
        at the end, in millimetres."""
        short = 0.0
        for n in range(round(grown * GROW), GROW + SETTLE):
            size = min(1.0, (n + 1) / GROW)
            if n % 20 == 0:
                self._put()
                self._chain(self.ways())
            if n % 5 == 0:
                self._look_again()
            pull = 0.3 if n < GROW else 0.3 * max(0.0, 1 - (n - GROW) / FADE)
            if n % 20 == 0 and n > GROW + FADE + PATIENCE and len(self.lacking):
                self.round.append(self.x[self.lacking])
                self._look_again()
            short = self._step(size, pull)
            self.scene.spent += len(self.x) / POINTS
            if n > GROW + FADE and short < SPARE * (
                1 / 3 if n < GROW + FADE + 2 * PATIENCE else 0.8
            ):
                break
        self._put()
        return short

    def _put(self) -> None:
        """Tell the scene where everything is."""
        for (name, layer), i in self.ends.items():
            if name in self.scene.spots and not self.still[i]:
                self.scene.spots[name].at[layer] = self.x[i] - (self.off[layer], 0)
        for run, way in zip(self.scene.runs, self.ways(), strict=True):
            if not run.still:
                run.way = way

    def _step(self, size: float, pull: float) -> float:
        x, count = self.x, len(self.x)
        move, times = np.zeros_like(x), np.zeros(count)
        near = np.full(count, SEEN)  # what each point is from the nearest thing

        def add(i: np.ndarray, d: np.ndarray, weight: np.ndarray | float = 1.0) -> None:
            for k in (0, 1):
                move[:, k] += np.bincount(i, d[:, k] * weight, count)
            times[:] += np.bincount(i, np.broadcast_to(weight, len(i)), count)

        short = 0.0
        i, j = self._watch()
        if len(i):
            p = self.pads
            n, k = p.corner.T
            # The corners of the pads are kept from the links, as the points are from the pads.
            y = np.vstack([x, p.at[n] + (p.ring[n, k] - p.at[n]) * size])
            k = self.body[j]
            t, d, far = _to(y[i], x[k[:, 0]], x[k[:, 1]])
            need = size * (self._needs(i, j) + SPARE)
            free = i < count
            true = far
            k0, k1 = k.T
            tight = self.circle[k0] | self.circle[k1]
            far = np.where(tight, far, _eighths(d, t))
            for m, some in ((i[free], true[free]), (k[:, 0], true), (k[:, 1], true)):
                np.minimum.at(near, m, some)
            bad = far < need
            by = ((need - far) / np.maximum(true, 1e-9))[:, None] * d
            short = float((need - far)[bad].max(initial=0.0))
            self.lacking = np.unique(k[far < need - SPARE / 3])
            i, k, t, by, free = i[bad], k[bad], t[bad], by[bad], free[bad]
            by[free] /= 2
            add(i[free], by[free])
            add(k[:, 0], -by, 1 - t)
            add(k[:, 1], -by, t)
        i, by, lack = self._from_pads(size)
        add(i, by)
        short = max(short, lack)
        i, by, lack = self._into_rooms()
        add(i, by)
        short = max(short, lack)
        i, by, lack = self._from_edge(size)
        add(i, by)
        short = max(short, lack)
        push = move / np.maximum(times, 1.0)[:, None]
        if pull:
            push += pull * self._straighter() * (times == 0)[:, None]
            push += 0.1 * pull * self._straighter() * (times > 0)[:, None]
        self._to_goals(push)
        for v in self.vias:  # drawn together, and once together they move as one
            on = [x[i] - (APART * n, 0) for n, i in enumerate(v)]
            mid, by = np.mean(on, 0), np.sum(push[v], 0) / max(1, sum(times[v] > 0))
            if max(math.dist(p, mid) for p in on) < 1e-9:
                push[v], near[v] = by, near[v].min()
            else:
                for n, i in enumerate(v):
                    push[i] = by + (0.3 if size < 1 else 1.0) * (mid - on[n])
        push[self.still] = 0
        far = np.hypot(*push.T)
        push *= np.minimum(1.0, 0.45 * near / np.maximum(far, 1e-12))[:, None]
        self.x = x + push
        return short

    def _needs(self, i: np.ndarray, j: np.ndarray) -> np.ndarray:
        """How far the points *i*, of which the last are the pads' corners, are to be from the
        bodies *j*."""
        width = np.array([r.width / 2 for r in self.scene.runs])
        lone = np.full(len(self.body) - len(self.owner), self.scene.via[0] / 2)
        wide = np.concatenate([width[self.owner], lone])
        n = self.pads.corner[:, 0]
        r = np.concatenate([self.r, np.zeros(len(n))])
        gap = np.concatenate([self.gap, self.pads.room[n]])
        return r[i] + wide[j] + np.maximum(gap[i], self.gap[self.body[j, 0]])

    def _watch(self) -> tuple[np.ndarray, np.ndarray]:
        """Each point, and corner of a pad, with each body that may come too near it."""
        if self.watched is None:
            x, p, count = self.x, self.pads, len(self.x)
            n, k = p.corner.T
            points = np.vstack([x, p.ring[n, k]])
            tree = shapely.STRtree(shapely.linestrings(x[self.body]))
            most = 2 * self.r.max() + self.gap.max() + SEEN
            i, j = tree.query(shapely.points(points), predicate="dwithin", distance=most)
            a = self.body[j, 0]
            net = np.concatenate([self.net, np.full(len(n), -1)])
            via = np.zeros(len(points), bool)
            via[self.body[len(self.link) :, 0]] = True
            keep = (net[i] != self.net[a]) | (via[i] & (j >= len(self.link)) & (i != a))
            run = np.concatenate([self.owner, np.full(len(self.body) - len(self.owner), -1)])
            corner = i >= count
            keep[corner] &= ~self.tied[run[j[corner]], p.name[n[i[corner] - count]]]
            _, _, far = _to(points[i], x[a], x[self.body[j, 1]])
            keep &= far < self._needs(i, j) + SEEN
            self.watched = i[keep], j[keep]
        return self.watched

    def _from_pads(self, size: float) -> tuple[np.ndarray, np.ndarray, float]:
        p, x = self.pads, self.x
        if self.by_pads is None:
            far = np.hypot(*(x[:, None, :] - p.at[None]).transpose(2, 0, 1))
            most = self.r[:, None] + np.maximum(self.gap[:, None], p.room) + SPARE
            close = far < p.reach + most + SEEN
            close &= ~self.still[:, None] & ~self.tied[self.of][:, p.name]
            # A branch or an end may be on a pad of its own net. A via has a room of its own.
            close &= ~(self.spot[:, None] & (self.net[:, None] == p.net))
            close[[i for v in self.vias for i in v]] = False
            self.by_pads = np.nonzero(close)
        i, j = self.by_pads
        need = size * (self.r[i] + np.maximum(self.gap[i], p.room[j]) + SPARE)
        close = np.hypot(*(x[i] - p.at[j]).T) < size * p.reach[j] + need
        i, j, need = i[close], j[close], need[close]
        if not len(i):
            return i, np.zeros((0, 2)), 0.0
        ring = p.at[j][:, None] + (p.ring[j] - p.at[j][:, None]) * size
        a, b = ring, np.roll(ring, -1, axis=1)
        t, d, gap = _to(x[i][:, None], a, b)
        best = gap.argmin(1)
        rows = np.arange(len(i))
        t, d, gap = t[rows, best], d[rows, best], gap[rows, best]
        e = b - a
        side = e[..., 0] * (x[i][:, None, 1] - a[..., 1]) - e[..., 1] * (
            x[i][:, None, 0] - a[..., 0]
        )
        within = (side >= -1e-12).all(1) | (side <= 1e-12).all(1)
        signed = np.where(within, -gap, gap)
        lack = need - np.where(within | self.circle[i], signed, _eighths(d, t))
        bad = lack > 0
        way = np.where(within, -1.0, 1.0)[:, None] * d / np.maximum(gap, 1e-9)[:, None]
        # On the line itself there is no telling which way is out: from the middle.
        flat = gap < 1e-9
        mid = x[i] - p.at[j]
        way[flat] = (mid / np.maximum(np.hypot(*mid.T), 1e-9)[:, None])[flat]
        self.lacking = np.union1d(self.lacking, i[lack > SPARE / 3])
        return i[bad], (way * lack[:, None])[bad], float(lack[bad].max(initial=0.0))

    def _into_rooms(self) -> tuple[np.ndarray, np.ndarray, float]:
        """A via keeps from the pads of every layer as it will in the end, from the start on: grown
        with the rest, it could be caught where it fits on neither side."""
        i = np.array([v for v in self.vias], int).reshape(-1, len(self.off))
        if not len(i):
            return i.ravel(), np.zeros((0, 2)), 0.0
        lines = shapely.shortest_line(shapely.points(self.x[i[:, 0]]), np.array(
            [*self.rooms.values()]))  # fmt: skip
        ends = shapely.get_coordinates(lines).reshape(-1, 2, 2)
        by = ends[:, 1] - ends[:, 0]
        far = np.hypot(*by.T)
        out = far > 1e-9
        n = len(self.off)
        return i[out].ravel(), np.repeat(by[out], n, 0), float(far.max(initial=0.0))

    def _from_edge(self, size: float) -> tuple[np.ndarray, np.ndarray, float]:
        rules = self.scene.copper.rules
        assert rules is not None
        x = self.x - np.stack([np.round(self.x[:, 0] / APART) * APART, np.zeros(len(self.x))], 1)
        if self.by_edge is None:
            far = shapely.distance(self.scene.inside.boundary, shapely.points(x))
            out = ~shapely.contains_xy(self.scene.inside, x[:, 0], x[:, 1])
            self.by_edge = np.flatnonzero(
                (out | (far < self.r + rules.edge / NM + SPARE + SEEN)) & ~self.still)  # fmt: skip
        i = self.by_edge
        x = x[i]
        _, d, far = _to(x[:, None], self.walls[None, :, 0], self.walls[None, :, 1])
        best = far.argmin(1)
        rows = np.arange(len(x))
        d, far = d[rows, best], far[rows, best]
        out = ~shapely.contains_xy(self.scene.inside, x[:, 0], x[:, 1])
        lack = size * (self.r[i] + rules.edge / NM + SPARE) - np.where(out, -far, far)
        bad = lack > 0
        way = np.where(out, -1.0, 1.0)[:, None] * d / np.maximum(far, 1e-9)[:, None]
        return i[bad], (way * lack[:, None])[bad], float(lack[bad].max(initial=0.0))

    def _straighter(self) -> np.ndarray:
        """From each point to the mean of those it is joined to."""
        i, j = np.vstack([self.link, self.link[:, ::-1]]).T
        some = np.maximum(np.bincount(i, minlength=len(self.x)), 1)
        mean = (
            np.stack([np.bincount(i, self.x[j, k], len(self.x)) for k in (0, 1)], 1) / some[:, None]
        )
        alone = np.bincount(i, minlength=len(self.x)) == 0
        return np.where((alone | self.still)[:, None], 0.0, mean - self.x)

    def _to_goals(self, push: np.ndarray) -> None:
        """A loose end goes into the pour that it is of, and rests there."""
        for (name, layer), i in self.ends.items():
            if name in self.goals and i in self.loose:
                p = shapely.Point(self.x[i] - (self.off[layer], 0))
                line = shapely.shortest_line(p, self.goals[name])
                a, b = shapely.get_coordinates(line)
                push[i] = push[i] * 0.5 + 0.2 * (b - a)


def _spaced(way: np.ndarray) -> np.ndarray:
    """*way* with points put in where they are far apart, and left out where they are close and
    nearly in line. No corner is cut by more than a thousandth of a millimetre: a neighbour could
    be passed by it."""
    out = [way[0]]
    for k in range(1, len(way) - 1):
        a, p, b = out[-1], way[k], way[k + 1]
        e = b - a
        far = float(np.hypot(*e))
        off = abs(e[0] * (p[1] - a[1]) - e[1] * (p[0] - a[0])) / max(far, 1e-9)
        if off > 1e-3 or far > STEP or np.dot(p - a, b - p) < 0:
            out.append(p)
    out.append(way[-1])
    some = [out[0][None]]
    for a, b in zip(out, out[1:], strict=False):
        n = max(1, math.ceil(float(np.hypot(*(b - a))) / (1.3 * STEP)))
        some.append(a + (b - a) * (np.arange(1, n + 1) / n)[:, None])
    line = np.vstack(some)
    return line if len(line) > 2 else np.array([line[0], line.mean(0), line[-1]])


def _eighths(d: np.ndarray, t: np.ndarray) -> np.ndarray:
    """How far apart things are in the measure for tracks at multiples of 45 degrees, 0.92 to 1 of
    the true distance: how large an octagon with a side facing each of those ways fits between.
    *d* are the ways from the nearest place on a straight line to a point, and *t* how far along
    the line that is: from amid it a corner of the octagon may come to the line first."""
    x, y = np.abs(d[..., 0]), np.abs(d[..., 1])
    ends = np.maximum(np.maximum(x, y), (x + y) / math.sqrt(2))
    off = np.abs(np.arctan2(d[..., 1], d[..., 0]) % (math.pi / 4) - math.pi / 8)
    amid = np.hypot(x, y) * math.cos(math.pi / 8) / np.cos(off)
    return np.where((t > 0) & (t < 1), amid, ends)


def _to(p: np.ndarray, a: np.ndarray, b: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """From the nearest place on each line a-b to *p*: how far along that is, the way from it to
    *p*, and how long that is."""
    e = b - a
    t = ((p - a) * e).sum(-1) / np.maximum((e * e).sum(-1), 1e-18)
    t = np.clip(t, 0.0, 1.0)
    d = p - (a + e * t[..., None])
    return t, d, np.hypot(d[..., 0], d[..., 1])


__all__ = ["Growth", "Run"]
