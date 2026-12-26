"""What a source says of where parts are, as wishes that can be asked how far short they fall.

A ``Wish`` is one thing one statement asks: an edge and how far in from it, a place along it, a
distance, an order. ``short`` is how far it is from holding, in millimetres, for one place or for a
whole grid of places at once: each part is given to it as an ``At``, whose coordinates are numbers
or arrays. ``aim`` is where a part would have to be for it to hold, across and down, where that can
be said, so that a search looks at exactly that place too.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from functools import cached_property
from typing import Any

import numpy as np
from strength import firm, held_to

from pkidl.circuit import Pin
from pkidl.intent import Align, Edge, Inside, Place, Row, Statement
from pkidl.placement import _SIDE, _lies, _Shape, _Solver, _swung, _turned

MM = 1_000_000
HOLDS = 2e-6  # millimetres a wish may be short and still hold: rounding, and no more
EDGES = (Edge.LEFT, Edge.TOP, Edge.RIGHT, Edge.BOTTOM)
TURNS = (0, 90, 180, 270)
Get = Callable[[str], "At"]
Short = Callable[[Get], Any]


class Body:
    """A part turned one way round, about its origin: its outline, pads and copper."""

    def __init__(self, shape: _Shape, nets: dict[str, str]) -> None:
        self.shape, self.box, self.through = shape, shape.box, shape.through
        self.pads = shape.pads
        self.nets = [nets.get(n) for n, _ in shape.copper]
        self.copper = [c for _, c in shape.copper]

    @cached_property
    def hold(self) -> tuple[int, int, int, int]:
        """The box round all of its copper, or round the part where it has none."""
        c = self.copper or [self.box]
        return (min(b[0] for b in c), min(b[1] for b in c), max(b[2] for b in c),
                max(b[3] for b in c))  # fmt: skip

    @cached_property
    def spans(self) -> dict[str, tuple[int, int, int, int]]:
        """The box round the middles of its pads on each net."""
        out: dict[str, tuple[int, int, int, int]] = {}
        for (_, x, y), net in zip(self.pads, self.nets, strict=True):
            if net is not None:
                a = out.get(net, (x, y, x, y))
                out[net] = (min(a[0], x), min(a[1], y), max(a[2], x), max(a[3], y))
        return out


@dataclass(slots=True)
class At:
    """A part at a place, or at every place of a grid: *x* and *y* are its origin."""

    body: Body
    rot: int
    x: Any
    y: Any
    memo: dict[tuple, Any] = field(default_factory=dict)

    def side(self, i: int) -> Any:
        return self.body.box[i] + (self.y if i % 2 else self.x)

    def mid(self, axis: int) -> Any:
        b = self.body.box
        return (b[axis] + b[axis + 2]) / 2 + (self.y if axis else self.x)


@dataclass(eq=False)
class Wish:
    refs: tuple[str, ...]
    said: Statement
    what: str  # in the words of the source: "along=0.36"
    must: bool
    short: Short
    aim: Callable[[str, At, Get], tuple[list[Any], list[Any]]] = lambda ref, at, get: ([], [])
    got: Callable[[Get], str] | None = None
    kind: str = ""
    weight: float = 1.0
    pull: list[tuple[str, str, frozenset[str], frozenset[str], float]] = field(default_factory=list)

    def asked(self) -> str:
        return f"{self.said}: {self.what}"


def closest(a: At, b: At, mine: frozenset[str], theirs: frozenset[str]) -> Any:
    """How far apart, squared, the nearest of the pads *mine* of *a* and *theirs* of *b* are."""
    key = (id(b), mine, theirs)
    if key in a.memo:
        return a.memo[key][1]
    best = None
    for n, px, py in a.body.pads:
        for m, qx, qy in b.body.pads:
            if (not mine or n in mine) and (not theirs or m in theirs):
                d = (a.x + px - b.x - qx) ** 2 + (a.y + py - b.y - qy) ** 2
                best = d if best is None else np.minimum(best, d)
    best = 0.0 if best is None else best
    a.memo[key] = b, best  # with *b*, so that its id stays its own
    return best


def more(v: Any) -> Any:
    return np.maximum(v, 0) / MM


def off(v: float) -> str:
    return f"{abs(v) / MM:.2f} mm"


class Said:
    """Everything a board's source says, taken apart into wishes."""

    def __init__(self, k: _Solver, statements: list[Statement]) -> None:
        self.k, self.circuit = k, k.circuit
        self.bodies: dict[tuple[str, int], Body] = {}
        self.refs = [p.ref for p in k.circuit.parts() if p.ref not in k.held]
        self.back = {ref: k._back(ref) if ref in k.asks else False for ref in self.refs}
        for ref, f in k.held.items():
            self.back[ref] = f.back
        self.turns: dict[str, tuple[int, ...]] = {}  # the ways round a part may be
        self.wishes: list[Wish] = []
        self.tied: dict[str, tuple[str, Callable[[At, At], tuple[Any, Any]]]] = {}
        self.rows = [s for s in statements if isinstance(s, Row)]
        for ref in self.refs:
            self._turn(ref)
        for s in statements:
            if isinstance(s, Place):
                self._place(s)
            elif isinstance(s, Row):
                self._row(s)
            elif isinstance(s, Align):
                self._align(s)
            elif isinstance(s, Inside):
                self._inside(s)
        for ref in k.asks:  # what ``decouple`` gives each capacitor
            for s in k.asks[ref]:
                if id(s) in k.origin:
                    self._near(s, k.origin[id(s)], k.pad[id(s)], True)
        self.of: dict[str, list[Wish]] = {ref: [] for ref in self.refs}
        for w in self.wishes:
            for ref in w.refs:
                if ref in self.of:
                    self.of[ref].append(w)

    def body(self, ref: str, rot: int) -> Body:
        if (ref, rot) not in self.bodies:
            shape = _turned(self.k.shapes[ref], rot, self.back[ref])
            self.bodies[ref, rot] = Body(shape, self.k.nets[ref])
        return self.bodies[ref, rot]

    def _add(self, *refs: str, **of: Any) -> None:
        self.wishes.append(Wish(tuple(r for r in refs), **of))

    # Which way round

    def _turn(self, ref: str) -> None:
        k = self.k
        asks = k.asks.get(ref, [])
        told = k.problems
        said = k._turned(ref) if asks else {}
        k.problems = told
        self.turns[ref] = TURNS
        if said:
            rot, s = next(iter(said.items()))
            hard = any("facing" in firm(self.circuit, a) for a in asks)
            if hard:
                self.turns[ref] = (int(rot),)
                return
            what = f"facing={s.facing}" if s.facing else f'outward="{s.outward}"'
            self._add(
                ref,
                said=s,
                what=what,
                must=False,
                kind="facing",
                short=lambda get: 0.0 if get(ref).rot == rot else 1.0,
                got=lambda get: f"turned {(get(ref).rot - rot) % 360} degrees from that",
            )
        elif edges := k._edges(ref):
            ways = k._rots(ref)
            s = next(iter(edges.values()))
            if len(ways) < 4:
                self._add(ref, said=s, what="its longer side along the edge", must=False,
                          kind="lies", short=lambda get: 0.0 if get(ref).rot in ways else 1.0,
                          got=lambda get: "it stands on end")  # fmt: skip

    # A place

    def _place(self, s: Place) -> None:
        ref, hard = s.part.ref, firm(self.circuit, s)
        if ref in self.k.held:
            return
        if s.against is not None:
            self._edge(ref, s, s.against, s.inset, s.overhang, hard)
            axis = 1 if s.against in (Edge.LEFT, Edge.RIGHT) else 0
            if s.along is not None:
                self._along(ref, s, axis, "along" in hard)
            if s.after is not None or s.before is not None:
                self._after(ref, s, axis, hard)
        if s.at is not None:
            self._at(ref, s, "at" in hard)
        if s.centre:
            x0, y0, x1, y1 = self.k.board
            self._point(
                ref,
                s,
                "centre=True",
                "centre" in hard,
                lambda at, get: (
                    (x0 + x1) // 2 - (at.body.box[0] + at.body.box[2]) // 2,
                    (y0 + y1) // 2 - (at.body.box[1] + at.body.box[3]) // 2,
                ),
            )
        if s.between is not None:
            self._between(ref, s, "between" in hard)
        if s.near is not None:
            self._near(s, s, None, "near" in hard)

    def line(self, ref: str, body: Body, edge: Edge, inset: Any, overhang: Any) -> int:
        """Where the origin is, across the edge, for a part to be as far from it as is said."""
        i, out = _SIDE[edge]
        side = self.k.board[i]
        if inset is not None:
            pads = [p[1 + i % 2] for p in body.pads] or [body.box[i]]
            return side - out * inset.nm - (max(pads) if out > 0 else min(pads))
        held = body.hold[i] + (out * self.k.margin if body.copper else 0)
        if overhang is True:
            return side - held
        if overhang is not False:
            return side - body.box[i] + out * overhang.nm
        return side - (max(held, body.box[i]) if out > 0 else min(held, body.box[i]))

    def _edge(self, ref: str, s: Statement, edge: Edge, inset: Any, overhang: Any,
              hard: frozenset[str]) -> None:  # fmt: skip
        i, out = _SIDE[edge]
        axis = i % 2

        def to(at: At) -> int:
            return self.line(ref, at.body, edge, inset, overhang)

        def inward(get: Get) -> Any:
            at = get(ref)
            return ((at.y if axis else at.x) - to(at)) * -out

        def aim(_: str, at: At, __: Get) -> tuple[list, list]:
            return ([], [to(at)]) if axis else ([to(at)], [])

        number = ("inset", inset) if inset is not None else ("overhang", overhang)
        name = "along" if isinstance(s, Row) else "against"
        firmly = name in hard
        if firmly:

            def past(get: Get) -> Any:
                """How much further in it is than was asked: one that hangs over the edge may
                come in as far as the edge."""
                over = 0.0
                if overhang is not False:
                    at = get(ref)
                    over = max(out * (at.body.box[i] + to(at) - self.k.board[i]), 0)
                return more(inward(get) - over)

            self._add(ref, said=s, what=f"{name}={edge}", must=True, short=past, aim=aim,
                      kind="edge", got=lambda get: f"{off(inward(get))} further in")  # fmt: skip
        if not firmly or number[1] not in (None, False):
            must = number[0] in hard and (firmly or number[1] in (None, False))
            what = f"{name}={edge}" + ("" if number[1] in (None, False)
                                      else f", {number[0]}={number[1]}")  # fmt: skip
            self._add(ref, said=s, what=what, must=must, aim=aim, kind="edge",
                      short=lambda get: np.abs(inward(get)) / MM,
                      got=lambda get: f"{off(inward(get))} further "
                                      + ("in" if inward(get) > 0 else "out"))  # fmt: skip

    def _along(self, ref: str, s: Place, axis: int, must: bool) -> None:
        lo, hi = self.k.board[axis], self.k.board[axis + 2]
        d = round(s.along * (hi - lo)) if isinstance(s.along, float) else s.along.nm  # type: ignore[union-attr]

        def aim(_: str, at: At, __: Get) -> tuple[list, list]:
            b = at.body.box
            v = lo + d - (b[axis] + b[axis + 2]) // 2
            return ([], [v]) if axis else ([v], [])

        def got(get: Get) -> str:
            v = float(get(ref).mid(axis)) - lo
            share = "" if not isinstance(s.along, float) else f"{v / (hi - lo):.3f}, "
            return f"{share}{off(v - d)} along the edge from there"

        self._add(ref, said=s, what=f"along={s.along}", must=must, aim=aim, kind="along",
                  short=lambda get: np.abs(get(ref).mid(axis) - lo - d) / MM, got=got)  # fmt: skip

    def _after(self, ref: str, s: Place, axis: int, hard: frozenset[str]) -> None:
        for word, other in (("after", s.after), ("before", s.before)):
            if other is None:
                continue
            by, first = other.ref, word == "before"

            def short(get: Get, by: str = by, first: bool = first) -> Any:
                a, b = (get(ref), get(by)) if first else (get(by), get(ref))
                return more(a.side(axis + 2) - b.side(axis))

            self._add(ref, by, said=s, what=f"{word}={by}", must=word in hard, short=short,
                      kind="order", got=lambda get: "it is not")  # fmt: skip
            # As near the other as there is room, along the edge.
            self.wishes[-1].pull = [(ref, by, frozenset(), frozenset(), 0.3)]

    def _point(self, ref: str, s: Statement, what: str, must: bool,
               to: Callable[[At, Get], tuple[Any, Any]], *others: str) -> None:  # fmt: skip
        def dev(get: Get) -> tuple[Any, Any]:
            at = get(ref)
            x, y = to(at, get)
            return at.x - x, at.y - y

        def short(get: Get) -> Any:
            x, y = dev(get)
            return np.sqrt(x * x + y * y) / MM

        def aim(who: str, at: At, get: Get) -> tuple[list, list]:
            x, y = to(at, get) if who == ref else (None, None)
            return ([], []) if x is None else ([x], [y])

        def got(get: Get) -> str:
            x, y = dev(get)
            ways = [f"{off(v)} {a if v > 0 else b}" for v, a, b in
                    ((x, "right", "left"), (y, "down", "up")) if abs(v) > HOLDS * MM]  # fmt: skip
            return " and ".join(ways) + " of there"

        self._add(ref, *others, said=s, what=what, must=must, short=short, aim=aim, got=got,
                  kind="point")  # fmt: skip

    def _at(self, ref: str, s: Place, must: bool) -> None:
        k = self.k
        assert s.at is not None
        ax, ay = (v.nm for v in s.at)
        what = f"at=({s.at[0]}, {s.at[1]})"

        def pin(at: At) -> tuple[int, int]:
            if s.of is None:
                return 0, 0
            return next((x, y) for n, x, y in at.body.pads if n == s.of.number)

        if (part := held_to(s)) is not None and "at" in firm(self.circuit, s):
            # Held to where another part is: as far from it as the two points are apart.
            by = part.ref
            its = next((a for a in k.asks.get(by, []) if a.at is not None and a.on is None), None)
            if its is None or its.at is None:
                raise ValueError(f"must({s}, to={by}): nothing says a point for {by}")
            dx, dy = ax - its.at[0].nm, ay - its.at[1].nm

            def there(at: At, its: At) -> tuple[Any, Any]:
                return its.x + dx - pin(at)[0], its.y + dy - pin(at)[1]

            self.tied[ref] = by, there  # the two go together
            self._point(ref, s, f"{what}, from {by}", True, lambda at, get: there(at, get(by)), by)
            must = False
        if s.on is not None and s.on in k.things:
            tx, ty = _swung(ax, ay, s.on.rot, s.on.back)
            x, y, what = s.on.x.nm + tx, s.on.y.nm + ty, f"on={s.on}, {what}"
        else:
            x, y = k.board[0] + ax, k.board[1] + ay
        self._point(ref, s, what, must, lambda at, get: (x - pin(at)[0], y - pin(at)[1]))

    def _between(self, ref: str, s: Place, must: bool) -> None:
        assert s.between is not None
        a, b = (p.ref for p in s.between)
        edges = {EDGES.index(e) % 2 for e in self.k._edges(ref)}
        axes = [i for i in (0, 1) if i not in edges] or [0, 1]

        def dev(get: Get, i: int) -> Any:
            return get(ref).mid(i) - (get(a).mid(i) + get(b).mid(i)) / 2

        def aim(who: str, at: At, get: Get) -> tuple[list, list]:
            out: tuple[list, list] = ([], [])
            for i in axes:
                if who == ref:
                    v = (get(a).mid(i) + get(b).mid(i)) / 2
                else:
                    v = 2 * get(ref).mid(i) - get(b if who == a else a).mid(i)
                out[i].append(round(v - (at.body.box[i] + at.body.box[i + 2]) / 2))
            return out

        def got(get: Get) -> str:
            return " and ".join(f"{off(float(dev(get, i)))} {'down' if i else 'across'}"
                                for i in axes) + " from midway"  # fmt: skip

        self._add(ref, a, b, said=s, what=f"between=({a}, {b})", must=must, aim=aim, got=got,
                  short=lambda get: np.sqrt(sum(dev(get, i) ** 2 for i in axes)) / MM,
                  kind="between")  # fmt: skip

    def _near(self, s: Place, said: Statement, only: set[str] | None, must: bool) -> None:
        """A distance from a pin or a part. *only* is the pads that are to be near."""
        assert s.near is not None and s.within is not None
        ref, limit = s.part.ref, s.within.nm
        by = s.near.part.ref if isinstance(s.near, Pin) else s.near.ref
        pin = frozenset([s.near.number] if isinstance(s.near, Pin) else [])
        mine = frozenset(only or ())

        def far(get: Get) -> Any:
            return np.sqrt(closest(get(ref), get(by), mine, pin))

        def got(get: Get) -> str:
            return f"{off(float(far(get)))} from {s.near}"

        # Its own pads, and those of the part it is near, are not turned here: a place where the
        # two are in line is one to look at.
        def aim(who: str, at: At, get: Get) -> tuple[list, list]:
            a, b = (at, get(by)) if who == ref else (at, get(ref))
            names = (mine, pin) if who == ref else (pin, mine)
            pads = [[(x, y) for n, x, y in o.body.pads if not some or n in some][:4]
                    for o, some in zip((a, b), names, strict=True)]  # fmt: skip
            return ([b.x + q[0] - p[0] for p in pads[0] for q in pads[1]],
                    [b.y + q[1] - p[1] for p in pads[0] for q in pads[1]])  # fmt: skip

        self._add(ref, by, said=said, what=f"within={s.within} of {s.near}", must=must, aim=aim,
                  short=lambda get: more(far(get) - limit), got=got, kind="near")  # fmt: skip
        pull = 1.5 if only else 0.5 if must else 0.25
        self.wishes[-1].pull = [(ref, by, mine, pin, pull)]
        if s.at_least is not None:
            least = s.at_least.nm
            self._add(ref, by, said=said, what=f"at_least={s.at_least} from {s.near}",
                      must="at_least" in firm(self.circuit, said), got=got, kind="at_least",
                      short=lambda get: more(least - far(get)))  # fmt: skip
        if s.toward is not None:
            i, out = _SIDE[s.toward]
            whole = by not in self.k.held or not pin

            def side(get: Get) -> Any:
                a, b = get(ref), get(by)
                line = b.side(i)
                if not whole:
                    c = next(c for n, c in b.body.shape.copper if n in pin)
                    line = c[i] + (b.y if i % 2 else b.x)
                near = a.side((i + 2) % 4)
                return more((line - near) * out)

            self._add(
                ref,
                by,
                said=said,
                what=f"toward={s.toward} of {by}",
                short=side,
                must="toward" in firm(self.circuit, said),
                kind="toward",
                got=lambda get: f"{off(float(side(get)) * MM)} short of being past it",
            )

    # The rest

    def _inside(self, s: Inside) -> None:
        x0, y0, x1, y1 = s.area.within(self.k.board)
        for part in s.parts:
            ref = part.ref
            if ref in self.k.held:
                continue

            def short(get: Get, ref: str = ref) -> Any:
                a = get(ref)
                return (more(x0 - a.side(0)) + more(y0 - a.side(1)) + more(a.side(2) - x1)
                        + more(a.side(3) - y1))  # fmt: skip

            self._add(ref, said=s, what=f"{ref} inside {s.area}", must=False, short=short,
                      kind="inside",
                      got=lambda get, f=short: f"{off(float(f(get)) * MM)} out of it")  # fmt: skip

    def _align(self, s: Align) -> None:
        grid = s.grid.nm
        refs = [p.ref for p in s.parts if self.k.shapes[p.ref].pads]
        for a, b in zip(refs, refs[1:], strict=False):

            def short(get: Get, a: str = a, b: str = b) -> Any:
                pa, pb = get(a), get(b)
                total = 0.0
                for d in (pb.x + pb.body.pads[0][1] - pa.x - pa.body.pads[0][1],
                          pb.y + pb.body.pads[0][2] - pa.y - pa.body.pads[0][2]):  # fmt: skip
                    total = total + np.abs(d - np.round(d / grid) * grid)
                return total / MM

            def aim(who: str, at: At, get: Get, a: str = a, b: str = b) -> tuple[list, list]:
                other = get(a if who == b else b)
                x = other.x + other.body.pads[0][1] - at.body.pads[0][1]
                y = other.y + other.body.pads[0][2] - at.body.pads[0][2]
                x0, y0, x1, y1 = self.k.board
                return ([v for n in range(-60, 61) if x0 <= (v := x + n * grid) <= x1],
                        [v for n in range(-60, 61) if y0 <= (v := y + n * grid) <= y1])  # fmt: skip

            self._add(a, b, said=s, what=f"grid={s.grid}", must=True, short=short, aim=aim,
                      kind="grid", got=lambda get: "off it")  # fmt: skip

    def _row(self, s: Row) -> None:
        k, hard = self.k, firm(self.circuit, s)
        refs = [p.ref for p in s.parts]
        if s.along is not None:
            axis = 0 if s.along in (Edge.TOP, Edge.BOTTOM) else 1
            for ref in refs:
                self._edge(ref, s, s.along, s.inset, False, hard)
        else:
            assert s.beside is not None and s.toward is not None
            axis = 1 if s.toward in (Edge.LEFT, Edge.RIGHT) else 0
            by, (i, out) = s.beside.ref, _SIDE[s.toward]

            def beside(get: Get) -> Any:
                line = get(by).side(i)
                return sum(more((line - get(r).side((i + 2) % 4)) * out) for r in refs)

            def lined(get: Get) -> Any:
                near = [get(r).side((i + 2) % 4) for r in refs]
                first = near[0]
                return sum(np.abs(v - first) for v in near[1:]) / MM

            self._add(
                *refs,
                by,
                said=s,
                what=f"beside={by}, toward={s.toward}",
                short=beside,
                must="beside" in hard,
                kind="beside",
                got=lambda get: f"{off(float(beside(get)) * MM)} short of being past it",
            )
            self.wishes[-1].pull = [(r, by, frozenset(), frozenset(), 0.3 / len(refs))
                                    for r in refs]  # fmt: skip
            self._add(*refs, said=s, what="one line", must="turn" in hard, short=lined,
                      kind="line", got=lambda get: "not in one line")  # fmt: skip

        def order(get: Get) -> Any:
            ats = [get(r) for r in refs]
            return sum(more(a.mid(axis) - b.mid(axis) + 1) for a, b in
                       zip(ats, ats[1:], strict=False))  # fmt: skip

        self._add(*refs, said=s, what=f"in the order {', '.join(refs)}", must="order" in hard,
                  short=order, kind="order", got=lambda get: "in another order")  # fmt: skip
        free = [r for r in refs if not any(a.facing or a.outward for a in k.asks[r])]
        lies = {r: k._lie(r, _lies(s)) for r in free}
        if free:

            def turned(get: Get) -> Any:
                ways = {(get(r).rot - lies[r]) % 360 for r in free}
                stand = s.along is None and any(w % 180 for w in ways)
                return float(len(ways) - 1 + stand)

            self._add(*free, said=s, what="all turned one way", must="turn" in hard, short=turned,
                      kind="turned", got=lambda get: "not all turned so")  # fmt: skip
        if s.pitch is None:
            return
        even = s.pitch == "even"

        def spread(get: Get) -> list[Any]:
            """How far each step of the row is from what it should be."""
            ats = [get(r) for r in refs]
            if not even:
                return [b.mid(axis) - a.mid(axis) - s.pitch.nm for a, b in  # type: ignore[union-attr]
                        zip(ats, ats[1:], strict=False)]  # fmt: skip
            lo, hi = k._run(s)
            sizes = [a.body.box[axis + 2] - a.body.box[axis] for a in ats]
            gap = (hi - lo - sum(sizes)) // (len(refs) + 1)
            return [a.side(axis) - (lo + gap * (n + 1) + sum(sizes[:n]))
                    for n, a in enumerate(ats)]  # fmt: skip

        def aim(who: str, at: At, get: Get) -> tuple[list, list]:
            out: list[Any] = []
            if not even and who in refs:
                n = refs.index(who)
                b = (at.body.box[axis] + at.body.box[axis + 2]) / 2
                out = [round(get(refs[m]).mid(axis) + (n - m) * s.pitch.nm - b)  # type: ignore[union-attr]
                       for m in (n - 1, n + 1) if 0 <= m < len(refs)]  # fmt: skip
            return ([], out) if axis else (out, [])

        def got(get: Get) -> str:
            ats = [get(r) for r in refs]
            if even:
                gaps = [b.side(axis) - a.side(axis + 2) for a, b in zip(ats, ats[1:], strict=False)]
                return f"gaps of {', '.join(off(float(g)) for g in gaps)}"
            steps = [b.mid(axis) - a.mid(axis) for a, b in zip(ats, ats[1:], strict=False)]
            return f"steps of {', '.join(off(float(v)) for v in steps)}"

        what = 'pitch="even"' if even else f"pitch={s.pitch}"
        self._add(
            *refs,
            said=s,
            what=what,
            must="pitch" in hard,
            aim=aim,
            got=got,
            kind="pitch",
            short=lambda get: sum(np.abs(v) for v in spread(get)) / MM / len(refs),
        )
