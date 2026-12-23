"""Verify a plan of part B from its files, by other means than the solver's.

``python experiments/topology/check.py build/topology/plans/NAME`` reads the plan, its topology and
its paper board, and holds them to the source's rules: bodies, pads, the edge, holes, and the room
in every cut with the strands that go through it. It exits with 0 if all hold, and 1 if not.

``room.py`` finds the strands through a cut from where they are drawn. Here there is only the
topology, so it is worked out from words: a cut and a strand are each a list of the triangles'
sides. They have to cross where they come together on one hand of each other and part on the
other, and nowhere else.
"""

from __future__ import annotations

import json
import math
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from itertools import groupby
from pathlib import Path

import shapely
from copper import NM, XY, Copper, Corner, Joint, Pair, aside, frame, load
from paper import Move, keeper
from plane import turn
from shapely.affinity import rotate, translate
from shapely.geometry import LineString, Point, box
from topology import Layer, check, dump, parse, topology

from pkidl.placement import _shape

SLACK = 1_000  # nanometres: circles are drawn with straight sides, and points are rounded
NEAR = 5_000  # nanometres: a corner of the outline this near it is on it

Item = str | tuple[str, str]  # a corner, or a side of a triangle by its corners in order
Over = tuple[tuple[str, str], float]  # a side, and how far along it from its first corner


def with_vias(c: Copper, names: dict[int, str]) -> Copper:
    """The board with the vias in *names* told of as corners, as a pin in a hole is: a topology
    then says which hand of each a strand is on. So is an end that is loose in a pour, which is a
    corner of no part."""
    assert c.rules is not None
    corners = dict(c.corners)
    for n, name in names.items():
        v = c.vias[n]
        off = aside(name)
        corners[name] = Corner(name, v.net, (v.at[0] + off[0], v.at[1] + off[1]),
                               dict.fromkeys(v.layers, v.shape), f"via {n}",
                               c.rules.clearance(v.net))  # fmt: skip
    ends = Counter(j for s in c.strands for j in s.ends)
    loose: dict[Joint, str] = {}
    for s in c.strands:
        for j in s.ends:
            if j[0] == "point" and ends[j] == 1:
                loose[j] = f"{s.net}:end:{len(loose)}"
                off = aside(loose[j])
                corners[loose[j]] = Corner(loose[j], s.net, (j[1] + off[0], j[2] + off[1]),
                                           {s.layer: Point(j[1:3])})  # fmt: skip

    def of(j: Joint) -> Joint:
        if j in loose:
            return "pad", loose[j]
        return ("pad", names[j[1]]) if j[0] == "via" and j[1] in names else j

    def told(some: dict[str, list[Pair]]) -> dict[str, list[Pair]]:
        return {net: [(of(a), of(b), on) for a, b, on in pairs] for net, pairs in some.items()}

    pieces = list(c.pieces)
    for a, b, _ in (x for some in (*c.joins.values(), *c.runs.values()) for x in some):
        for k, j in ((b, a), (a, b)):
            if k[0] == "pour" and of(j) != j:
                p = pieces[k[1]]
                pieces[k[1]] = replace(p, pads=p.pads | {of(j)[1]: "solid"})
    strands = [replace(s, ends=(of(s.ends[0]), of(s.ends[1]))) for s in c.strands]
    return replace(c, corners=corners, strands=strands, pieces=pieces, joins=told(c.joins),
                   runs=told(c.runs))  # fmt: skip


# Where a cut and a strand have to cross


@dataclass
class Trail:
    """A way from corner to corner: the sides it goes over, with a corner at each end, and the
    triangles between those."""

    items: list[Item]
    faces: list[frozenset[str]]
    along: list[float]  # how far along each side, from its first corner; 0 for a corner

    def back(self) -> Trail:
        return Trail(self.items[::-1], self.faces[::-1], self.along[::-1])


class Words:
    """One layer of a topology, with its corners *at* their places."""

    def __init__(self, layer: Layer, at: dict[str, XY]) -> None:
        self.layer, self.at = layer, at
        self.faces = {frozenset(t): t for t in layer.triangles}
        self.by: dict[tuple[str, str], list[frozenset[str]]] = defaultdict(list)
        for f, t in self.faces.items():
            if turn(*(at[n] for n in t)) <= 0:
                raise ValueError(f"the triangle {' '.join(t)} is the wrong way up")
            for i in range(3):
                self.by[_side(t[i], t[(i + 1) % 3])].append(f)
        self.strands = self._strands()

    def _strands(self) -> list[tuple[str, float, Trail, Trail]]:
        """Each strand from corner to corner, with its net and width, there and back. A point where
        some meet is slid along one of them to its end."""
        far = {
            mark: i / (len(some) + 1) if side == _side(*side) else 1 - i / (len(some) + 1)
            for side, some in self.layer.sides.items()
            for i, mark in enumerate(some, 1)
        }
        left = []
        for s in self.layer.strands.values():
            marks = [(_side(*w), far[s.name, k]) for k, w in enumerate(s.word, 1)]
            left.append((s.net, float(s.width) * NM, s.ends[0], s.ends[1], marks))
        while loose := sorted({e for s in left for e in s[2:4] if e not in self.at}):
            j = loose[0]
            to = next(s for s in left if (s[2] == j) != (s[3] == j))
            on, end = (to[4], to[3]) if to[2] == j else (to[4][::-1], to[2])
            now = []
            for net, wide, a, b, marks in (s for s in left if s is not to):
                if a == j:
                    a, marks = end, on[::-1] + marks
                if b == j:
                    b, marks = end, marks + on
                now.append((net, wide, a, b, marks))
            left = now
        out = []
        for net, wide, a, b, marks in left:
            marks = self._less(marks, a, b)
            if marks or a != b:
                path = self._path(a, marks, b)
                out.append((net, wide, path, path.back()))
        return out

    @staticmethod
    def _less(marks: list[Over], a: str, b: str) -> list[Over]:
        """*marks* less each side gone over and at once back, or that only goes round an end."""
        out: list[Over] = []
        for w, f in marks:
            if out and out[-1][0] == w:
                out.pop()
            elif out or a not in w:
                out.append((w, f))
        while out and b in out[-1][0]:
            out.pop()
        return out

    def _path(self, a: str, marks: list[Over], b: str) -> Trail:
        if not marks:
            return Trail([a, b], [next(f for f in self.faces if {a, b} <= f)], [0, 0])
        faces = [next(f for f in self.by[marks[0][0]] if a in f)]
        for w, _ in marks:
            faces.append(next(f for f in self.by[w] if f != faces[-1]))
        return Trail([a, *(w for w, _ in marks), b], faces, [0, *(f for _, f in marks), 0])

    def cut(self, way: list[XY], a: str, b: str) -> Trail:
        """The line *way* from the corner *a* to *b*."""
        over = []
        far = 0.0
        for u, v in zip(way, way[1:], strict=False):
            for w in self.by if u != v else ():
                p, q = self.at[w[0]], self.at[w[1]]
                x, y = turn(p, q, u), turn(p, q, v)
                if (x > 0) != (y > 0) and (turn(u, v, p) > 0) != (turn(u, v, q) > 0):
                    over.append((far + math.dist(u, v) * abs(x) / (abs(x) + abs(y)), w))
            far += math.dist(u, v)
        return self._path(a, self._less([(w, 0.0) for _, w in sorted(over)], a, b), b)

    def _turned(self, face: frozenset[str], item: Item, start: Item) -> int:
        """How far round the rim of the triangle, clockwise from *start*, the *item* is."""
        t = self.faces[face]
        rim = [x for i in range(3) for x in (t[i], _side(t[i], t[(i + 1) % 3]))]
        return (rim.index(item) - rim.index(start)) % 6

    def _place(self, face: frozenset[str], item: Item, along: float, start: Item) -> float:
        """As ``_turned``, and between that and one more for a place on a side."""
        if isinstance(item, str):
            return self._turned(face, item, start)
        t = self.faces[face]
        clockwise = t[(t.index(item[0]) + 1) % 3] == item[1]
        return self._turned(face, item, start) + (along if clockwise else 1 - along) * 0.99

    def crossings(self, one: Trail, there: Trail, and_back: Trail) -> list[tuple]:
        """Each time that a strand has to cross the cut *one*, as something to put them in order
        by: they are taken to cross as late along the cut as they can."""
        out = []
        a, fa = one.items, one.faces
        for back, other in ((False, there), (True, and_back)):
            b, fb = other.items, other.faces
            for i, j in ((i, j) for i, f in enumerate(fa) for j, g in enumerate(fb) if f == g):
                if a[i] == b[j]:
                    continue  # they came so from the triangle before
                n = 0
                while i + n + 1 < len(fa) and j + n + 1 < len(fb) and (
                    a[i + n + 1] == b[j + n + 1]):  # fmt: skip
                    n += 1
                x, y, last = a[i + n + 1], b[j + n + 1], fa[i + n]
                if x == y:
                    continue  # they end at one corner
                if n:
                    # They cross if the hand on which the strand comes in is not that on which it
                    # goes out. Clockwise is to the left on the way in, and right on that out.
                    right = self._turned(fa[i], a[i], a[i + 1]) < self._turned(
                        fa[i], b[j], a[i + 1])  # fmt: skip
                    if right != (self._turned(last, x, a[i + n]) < self._turned(
                        last, y, a[i + n])):  # fmt: skip
                        continue
                    on = self._place(last, b[j + n], other.along[j + n], a[i + n])
                    ends = [on if right else on + 5, self._place(
                        last, y, other.along[j + n + 1], a[i + n])]  # fmt: skip
                else:  # in one triangle: it is met with again when the strand is read backward
                    some = [self._turned(last, z, a[i]) for z in (b[j], y, x)]
                    if back or 0 in some[:2] or some[2] in some[:2] or (
                        (some[0] < some[2]) == (some[1] < some[2])):  # fmt: skip
                        continue
                    ends = [self._place(last, b[j], other.along[j], a[i]),
                            self._place(last, y, other.along[j + 1], a[i])]  # fmt: skip
                out.append((i + n, min(ends), -max(ends)))
        return out


def _side(a: str, b: str) -> tuple[str, str]:
    return (a, b) if a < b else (b, a)


# Room


@dataclass(frozen=True)
class Cut:
    layer: str
    a: str
    b: str
    has: float
    needs: float
    nets: tuple[str, ...]

    def __str__(self) -> str:
        return (
            f"{self.layer}: {self.a} to {self.b} has {self.has / NM:.3f} mm and needs "
            f"{self.needs / NM:.3f}, for {', '.join(self.nets) or 'nothing between'}"
        )


def cuts(c: Copper, text: str) -> list[Cut]:
    """Every cut of the board *c*, with the strands that the topology *text* sends through it.
    Every via that is to count is a corner of *c*, by ``with_vias``."""
    out = []
    at = {n: k.at for n, k in c.corners.items()}
    at |= frame([*at.values()])
    rings = [ring for p in shapely.polygonize(list(getattr(c.edges, "geoms", [c.edges]))).geoms
             for ring in (p.exterior, *p.interiors)]  # type: ignore[attr-defined]  # fmt: skip
    for layer in parse(text).layers:
        words = Words(layer, {n: at[n] for n in layer.corners})
        things = [(n, k.shapes[layer.name]) for n, k in c.corners.items()
                  if k.part and layer.name in k.shapes]  # fmt: skip
        ends = [n for n in layer.corners if n.startswith(("edge.", "cutout"))]
        walls = [(ring, LineString(two)) for ring in rings
                 for two in zip(ring.coords, ring.coords[1:], strict=False)]  # fmt: skip
        shapes = [s for _, s in things] + [w for _, w in walls]
        tree = shapely.STRtree(shapes)
        for i, (a, shape) in enumerate(things):
            straight = shapely.shortest_line(shape, shapes[i + 1 :])
            hit, by = tree.query(straight, predicate="intersects")
            seen = set(hit[(by != i) & (by != hit + i + 1)].tolist())
            for m, line in enumerate(straight):
                if m in seen or not line.length:
                    continue
                j = i + 1 + m
                p, q = ((round(x), round(y)) for x, y in line.coords)
                if j < len(things):
                    b = last = things[j][0]
                    way = [at[a], p, q, at[b]]
                else:
                    b = "the edge"
                    path, last = _along(at, q, walls[j - len(things)][0], ends)
                    way = [at[a], p, q, *path]
                row = _row(words, words.cut(way, a, last))
                needs = _needs(c, a, b, row)
                out.append(Cut(layer.name, a, b, line.length, needs, tuple(net for net, _ in row)))
    return out


def _along(at: dict[str, XY], q: XY, ring: LineString, ends: list[str]) -> tuple[list[XY], str]:
    """A cut that comes to the outline goes on along it to its nearest corner, to have an end that
    no strand can get round."""
    here, whole = ring.project(Point(q)), ring.length
    best = []
    for n in ends:
        if ring.distance(p := Point(at[n])) < NEAR:
            by = (ring.project(p) - here) % whole
            best += [(by, n), (by - whole, n)]
    by, name = min(best, key=lambda b: (abs(b[0]), b[1]))
    marks = sorted((d for x in ring.coords for d in [(ring.project(Point(x)) - here) % whole]
                    for d in (d, d - whole) if 0 < d / (by or 1) < 1), key=abs)  # fmt: skip
    way = [ring.interpolate((here + d) % whole).coords[0] for d in marks]
    return [*((round(x), round(y)) for x, y in way), at[name]], name


def _row(words: Words, cut: Trail) -> list[tuple[str, float]]:
    """The strands that have to cross the *cut*, by net and width, in order along it."""
    faces = {*cut.faces}
    found = [(at, net, wide) for net, wide, there, back in words.strands
             if not faces.isdisjoint(there.faces)
             for at in words.crossings(cut, there, back)]  # fmt: skip
    return [(net, wide) for _, net, wide in sorted(found)]


def _needs(c: Copper, a: str, b: str, strands: list[tuple[str, float]]) -> float:
    """What the *strands* take up between two things: those of one net that are next to each other
    may lie on one another, and on a thing of that net."""
    assert c.rules is not None
    rules, one = c.rules, c.corners[a]
    other = c.corners.get(b)
    if not strands and (other is None or one.part == other.part):
        return 0.0

    def own(k: Corner) -> float:
        return rules.hole if k.hole else max(k.clearance, rules.clearance(k.net))

    row = [(one.net, own(one), 0.0), *((net, rules.clearance(net), w) for net, w in strands)]
    if other is not None:
        row.append((other.net, own(other), 0.0))
    some = [[*g] for _, g in groupby(row, key=lambda r: r[0])]
    wide = [max(w for *_, w in g) for g in some]
    apart = [max(gap for _, gap, _ in g) for g in some]
    wide[0] = 0.0
    if other is not None:
        wide[-1] = 0.0
    total = sum(wide) + sum(max(two) for two in zip(apart, apart[1:], strict=False))
    return total + (rules.edge if other is None else 0.0)


def room(board: Path) -> list[Cut]:
    """The cuts of a board that is drawn, by way of its topology alone."""
    c = load(board)
    full = with_vias(c, {n: f"{v.net}:via:{n}" for n, v in enumerate(c.vias)})
    return cuts(full, dump(topology(full)))


# A plan


def planned(where: Path) -> tuple[dict, Copper]:
    """The plan, and its paper board with the vias that its topology has as corners."""
    said = json.loads((where / "plan.json").read_text())
    c = load(where / "paper.kicad_pcb")
    assert c.rules is not None
    corners = dict(c.corners)
    for n, k in said["corners"].items():
        shape = Point(k["at_nm"]).buffer(k["size_nm"] / 2)
        x, y = k["at_nm"]
        corners[n] = Corner(n, k["net"], (x, y), dict.fromkeys(k["layers"], shape),
                            f"part of {n}" if k["size_nm"] else "",
                            c.rules.clearance(k["net"]))  # fmt: skip
    return said, replace(c, corners=corners)


def places(said: dict, old: Copper, new: Copper) -> list[str]:
    """What is not where the plan says, or moved and is not in the plan."""
    move, out = Move.read(said["move"], Path()), []
    for ref, (x, y, turned, face) in old.poses.items():
        px, py, now, on = new.poses[ref]
        want = said["parts"].get(ref)
        if want:
            x, y, turned = *want["at_nm"], want["rot"]
        elif (px, py) != (x, y):
            x, y = move.to(ref, (x, y))
        if math.dist((x, y), (px, py)) > 1 or (now - turned) % 360 or on != face:
            out.append(f"{ref} is not where the plan has it")
    if len(said["parts"]) > said["limit"]:
        out.append(f"{len(said['parts'])} parts move, and {said['limit']} may")
    return out


def apart(said: dict, start: Path, old: Copper, new: Copper) -> list[str]:
    """Bodies, pads, the edge and holes that are nearer than the source's rules let them be, but
    for two that neither moved nor were further apart before."""
    k = keeper(Move(said["move"]["name"], start))
    (rule,) = k.rules
    bodies, pads, clear = (v.nm if v is not None else 0 for v in (
        rule.bodies_apart, rule.pads_apart, rule.clearance))  # fmt: skip
    assert new.rules is not None
    shapes = {ref: _shape(k.library[k.circuit.part(ref).footprint]).box for ref in k.poses}

    def body(c: Copper, ref: str):
        x, y, turned, _ = c.poses[ref]
        return translate(rotate(box(*shapes[ref]), -turned, origin=(0, 0)), x, y)

    def near(c: Copper) -> dict[tuple[str, str], str]:
        out = {}
        refs = sorted(shapes)
        solid = {r: body(c, r) for r in refs}
        edges = shapely.polygonize(list(getattr(c.edges, "geoms", [c.edges])))
        inside = max(edges.geoms, key=lambda p: p.area)
        for i, a in enumerate(refs):
            for b in refs[:i]:
                d = solid[a].distance(solid[b])
                if solid[a].intersection(solid[b]).area > 1 or d < bodies - 1:
                    out[b, a] = f"{b} and {a} have {d / NM:.3f} mm between their bodies"
            if solid[a].difference(inside).area > 1:
                out[a, ""] = f"{a} is past the edge"
        every = [x for x in c.corners.values() if x.part]
        for i, p in enumerate(every):
            for layer, shape in p.shapes.items():
                if not p.hole and (d := shape.distance(c.edges)) < new.rules.edge - SLACK:
                    out[p.name, "edge"] = f"{p.name} is {d / NM:.3f} mm from the edge"
                for q in every[:i]:
                    if p.part == q.part or layer not in q.shapes:
                        continue
                    need = 0.0 if p.net == q.net else max(clear, p.clearance, q.clearance)
                    if p.part in shapes and q.part in shapes:
                        need = max(need, pads)
                    if p.hole or q.hole:
                        need = max(need, new.rules.hole)
                    d = shape.distance(q.shapes[layer])
                    if d < need - SLACK:
                        out[q.name, p.name] = (f"{q.name} and {p.name} are {d / NM:.3f} mm apart "
                                               f"and need {need / NM:g}")  # fmt: skip
        return out

    moved = {*said["parts"], *Move.read(said["move"], start).about}
    was = near(old)
    return [
        text
        for pair, text in near(new).items()
        if pair not in was or moved & {n.split(".")[0] for n in pair} and text != was[pair]
    ]


def verify(where: Path) -> tuple[list[str], list[Cut]]:
    from asked import asked  # the moves of the experiment, which nothing else needs

    said, new = planned(where)
    start = asked(said["move"]["name"]).start
    old = load(start / "before.kicad_pcb")
    text = (where / "plan.topology").read_text()
    out = places(said, old, new) + apart(said, start, old, new) + check(text)
    found = cuts(new, text) if not out else []
    return out + [str(c) for c in found if c.has + SLACK < c.needs], found


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        raise SystemExit(__doc__)
    said, found = verify(Path(argv[0]))
    full = sorted((c for c in found if c.nets), key=lambda c: (c.has - c.needs, str(c)))
    print(f"{len(found)} cuts tested, {sum(bool(c.nets) for c in found)} with strands in them")
    print("the fullest:", *full[:3], sep="\n  ")
    print(*(["The plan does not hold:", *said] if said else ["The plan holds."]), sep="\n")
    return 1 if said else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
