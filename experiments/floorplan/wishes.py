"""What a source says of where parts are, as wishes that can be asked how far short they fall.

A ``Wish`` is one thing one statement asks: an edge and how far in from it, a place along it, a
distance, an order. ``short`` is how far it is from holding, in millimetres, for one place or for a
whole grid of places at once: each part is given to it as an ``At``, whose coordinates are numbers
or arrays. ``aim`` is where a part would have to be for it to hold, across and down, where that can
be said, so that a search looks at exactly that place too.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from functools import cached_property
from typing import Any

import numpy as np
from kinds import AtEdge, Close, Legible, Mates
from strength import firm, held_to, marked

from pkidl.circuit import Pin
from pkidl.intent import Align, Edge, Inside, Label, Place, Row, Statement
from pkidl.placement import _SIDE, _lies, _Shape, _Solver, _swung, _turned

MM = 1_000_000
PRINT = 1_000_000  # nanometres: how high and how wide a letter is that is printed
HOLDS = 2e-6  # millimetres a wish may be short and still hold: rounding, and no more
EDGES = (Edge.LEFT, Edge.TOP, Edge.RIGHT, Edge.BOTTOM)
TURNS = (0, 90, 180, 270)
ROUND = (Edge.TOP, Edge.LEFT, Edge.BOTTOM, Edge.RIGHT)  # as a footprint is turned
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


def gap(a: At, b: At, mine: frozenset[str], theirs: frozenset[str]) -> Any:
    """How much room there is between the copper of the nearest of two parts' pads."""
    key = ("gap", id(b), mine, theirs)
    if key in a.memo:
        return a.memo[key][1]
    best = None
    for n, p in a.body.shape.copper:
        for m, q in b.body.shape.copper:
            if (not mine or n in mine) and (not theirs or m in theirs):
                x = np.maximum(np.maximum(a.x + p[0] - b.x - q[2], b.x + q[0] - a.x - p[2]), 0)
                y = np.maximum(np.maximum(a.y + p[1] - b.y - q[3], b.y + q[1] - a.y - p[3]), 0)
                d = x * x + y * y
                best = d if best is None else np.minimum(best, d)
    best = np.sqrt(0.0 if best is None else best)
    a.memo[key] = b, best  # with *b*, as in ``closest``
    return best


def axis(pads: Sequence[tuple[str, int, int]], box: Sequence[int]) -> int | None:
    """The way a part's row of pins lies as its footprint is drawn, across or down, or that of its
    longer side: None where neither is the longer."""
    xs, ys = [p[1] for p in pads] or [0], [p[2] for p in pads] or [0]
    w, h = max(xs) - min(xs), max(ys) - min(ys)
    w, h = (w, h) if w != h else (box[2] - box[0], box[3] - box[1])
    return None if w == h else int(h > w)


def faced(side: Edge, rot: int, back: bool) -> Edge:
    """The edge that a side of a footprint is turned to."""
    if back and side in (Edge.TOP, Edge.BOTTOM):  # mirrored before it is turned
        side = Edge.BOTTOM if side is Edge.TOP else Edge.TOP
    return ROUND[(ROUND.index(side) + rot // 90) % 4]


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
        for s in statements:
            if isinstance(s, AtEdge):
                self._at_edge(s, bool(marked(s)))
            elif isinstance(s, Mates):
                for a, b in zip(s.parts, s.parts[1:], strict=False):
                    self._mates(s, a.ref, b.ref, bool(marked(s)))
            elif isinstance(s, Close):
                self._close(s, bool(marked(s)))
        self.of: dict[str, list[Wish]] = {ref: [] for ref in self.refs}
        for w in self.wishes:
            for ref in w.refs:
                if ref in self.of:
                    self.of[ref].append(w)
        labels = [s for s in statements if isinstance(s, Label)]
        for s in statements:
            for part in s.parts if isinstance(s, Legible) else ():
                self._legible(s, part.ref, [b for b in labels if b.part == part], bool(marked(s)))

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
        elif edges := k._edges(ref) if ref in k.asks else {}:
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

    # The kinds of need that pkidl has no word for

    def _at_edge(self, s: AtEdge, must: bool) -> None:
        ref, k = s.part.ref, self.k
        if ref in k.held:
            return
        back = self.back[ref]
        if s.opens is not None and s.to is not None and must:
            ways = tuple(r for r in self.turns[ref] if faced(s.opens, r, back) is s.to)
            self.turns[ref] = ways or self.turns[ref]
        lies = axis(k.shapes[ref].pads, k.shapes[ref].box)

        def edges(rot: int) -> list[Edge]:
            """The edges it may be at, turned so."""
            if s.opens is not None:
                way = faced(s.opens, rot, back)
                return [way] if s.to in (None, way) else []
            some = [s.to] if s.to is not None else [Edge.LEFT, Edge.TOP, Edge.RIGHT, Edge.BOTTOM]
            along = None if lies is None else (lies + rot // 90) % 2
            return [e for e in some if along is None or along == (_SIDE[e][0] + 1) % 2]

        def span(at: At, edge: Edge) -> tuple[Any, Any]:
            """Between what its origin may be, across the edge: further out, and further in."""
            i, out = _SIDE[edge]
            side, line = k.board[i], self.line(ref, at.body, edge, None, False)
            if s.opens is None:
                if s.within is None:
                    return line, line
                pads = [p[1 + i % 2] for p in at.body.pads] or [at.body.box[i]]
                near = max(pads) if out > 0 else min(pads)
                return side - near, side - out * s.within.nm - near
            most, least = (0, 0) if s.past is None else (s.past[1].nm, s.past[0].nm)
            far = side - at.body.box[i] + out * most
            if s.past is not None and least:
                return far, side - at.body.box[i] + out * least
            within = side - at.body.box[i] - out * (s.within.nm if s.within is not None else 0)
            return far, within if s.within is not None else min(line, within, key=lambda v: v * out)

        def short(get: Get) -> Any:
            at, best = get(ref), None
            for edge in edges(at.rot):
                i, out = _SIDE[edge]
                v = at.y if i % 2 else at.x
                far, near = span(at, edge)
                d = more((v - far) * out) + more((near - v) * out)
                best = d if best is None else np.minimum(best, d)
            return 10.0 if best is None else best

        def aim(_: str, at: At, __: Get) -> tuple[list, list]:
            out: tuple[list, list] = ([], [])
            for edge in edges(at.rot):
                out[_SIDE[edge][0] % 2].extend(dict.fromkeys(span(at, edge)))
            return out

        what = f"opens over {s.to or 'an edge'}" if s.opens is not None else (
            f"along {s.to or 'an edge'}")  # fmt: skip
        self._add(ref, said=s, what=what, must=must, short=short, aim=aim, kind="edge",
                  got=lambda get: f"{off(float(short(get)) * MM)} from it"
                  if edges(get(ref).rot) else "turned another way")  # fmt: skip

    def _mates(self, s: Mates, a: str, b: str, must: bool) -> None:
        """What *b* is to *a*, the one before it."""
        if a in self.k.held and b in self.k.held:
            return

        def first(at: At) -> tuple[int, int]:
            pads = [p for p in at.body.pads if p[0]]
            return next((p for p in pads if p[0] == "1"), pads[0])[1:]

        def way(at: At) -> tuple[int, bool]:
            """The axis its row of pins is along, and whether the first is at the near end."""
            spans = [(min(v), max(v)) for v in zip(*(p[1:] for p in at.body.pads if p[0]),
                                                   strict=True)]  # fmt: skip
            i = int(spans[1][1] - spans[1][0] > spans[0][1] - spans[0][0])
            return i, 2 * first(at)[i] <= sum(spans[i])

        def turned(get: Get) -> float:
            one, two = way(get(a)), way(get(b))
            return float(one != two if s.next is not None or s.level else one[0] != two[0])

        said = f"{a} and {b} "
        self._add(b, a, said=s, what=said + ("turned one way" if s.next or s.level else "parallel"),
                  must=must, short=turned, kind="turned", got=lambda get: "not so")  # fmt: skip
        least, most = (v.nm for v in s.apart) if s.apart is not None else (0, None)
        grid = s.grid.nm if s.grid is not None else 0

        def steps(at: At) -> tuple[int, int, list[int]]:
            """The axis from *a* to *b*, which way along it, and each distance there may be."""
            i = way(at)[0] if s.in_line else 1 - way(at)[0]
            sign = 0
            if s.next is not None:
                j, sign = _SIDE[faced(s.next, at.rot, self.back[a])]
                if j % 2 != i:
                    raise ValueError(f"{s}: {s.next} of {a} is not the way its next one is")
            long = self.k.board[2 + i] - self.k.board[i]
            top = long if most is None else min(most, long)
            if not grid or least == most:
                return i, sign, [least, top]
            steps = range(-(-(least - 1000) // grid), (top + 1000) // grid + 1)
            return i, sign, [n * grid for n in steps]

        def short(get: Get) -> Any:
            one, two = get(a), get(b)
            (ax, ay), (bx, by) = first(one), first(two)
            d = (two.x + bx - one.x - ax, two.y + by - one.y - ay)
            i, sign, some = steps(one)
            far = d[i] * sign if sign else np.abs(d[i])
            if not some:
                return 10.0
            if grid and least != most:
                total = np.minimum.reduce([np.abs(far - v) for v in some])
            else:
                total = np.maximum(some[0] - far, 0) + np.maximum(far - some[1], 0) * (
                    most is not None)  # fmt: skip
            side = d[1 - i]
            if s.in_line or s.level:
                total = total + np.abs(side)
            elif grid:
                total = total + np.abs(side - np.round(side / grid) * grid)
            return total / MM

        def aim(who: str, at: At, get: Get) -> tuple[list, list]:
            other = get(a if who == b else b)
            i, sign, some = steps(other if who == b else at)
            there, mine = first(other), first(at)
            by = 1 if who == b else -1
            out: tuple[list, list] = ([], [])
            for j, v in enumerate((other.x, other.y)):
                zero = v + there[j] - mine[j]
                if j == i:
                    out[j].extend(zero + by * w * d for d in some for w in
                                  ((sign,) if sign else (1, -1)))  # fmt: skip
                elif s.in_line or s.level:
                    out[j].append(zero)
                elif grid:
                    lo, hi = self.k.board[j], self.k.board[j + 2]
                    out[j].extend(
                        at_ for n in range(-60, 61) if lo <= (at_ := zero + n * grid) <= hi
                    )
            return out

        def got(get: Get) -> str:
            one, two = get(a), get(b)
            (ax, ay), (bx, by) = first(one), first(two)
            return (f"{b} is {off(two.x + bx - one.x - ax)} across and "
                    f"{off(two.y + by - one.y - ay)} down from {a}")  # fmt: skip

        self._add(b, a, said=s, what=said + "as far apart as that", must=must, short=short, aim=aim,
                  got=got, kind="mates")  # fmt: skip
        self.wishes[-1].pull = [(b, a, frozenset(), frozenset(), 0.3)]
        if must and s.next is not None and least == most and (s.in_line or s.level):

            def there(at: At, its: At) -> tuple[Any, Any]:
                x, y = aim(b, at, lambda _: its)
                return x[0], y[0]

            self.tied.setdefault(b, (a, there))  # the two go together

    def _legible(self, s: Legible, ref: str, labels: list[Label], must: bool) -> None:
        """Room for what is printed by a part: for its pins in a strip along either side of their
        row, or along both for a double one, and for the part itself along any side."""
        k, back = self.k, self.back[ref]
        if ref in k.held or not labels:
            return

        def strips(rot: int) -> list[list[tuple[int, int, int, int]]]:
            """What may be free, of which one of each list has to be."""
            body, out = self.body(ref, rot), []
            x0, y0, x1, y1 = box = body.box
            pins = {pin.number: len(text) for b in labels for pin, text in b.pins}
            at = [(x, y, pins[n]) for n, x, y in body.pads if n in pins]
            if at:
                along = axis(body.pads, box) or 0
                lines = sorted({p[1 - along] for p in at})
                for line in {lines[0], lines[-1]}:
                    some = [p for p in at if p[1 - along] == line]
                    a = min(p[along] for p in some) - PRINT // 2
                    b = max(p[along] for p in some) + PRINT // 2
                    deep = max(p[2] for p in some) * PRINT + PRINT // 2
                    pair = [(x0 - deep, a, x0, b), (x1, a, x1 + deep, b)] if along else (
                        [(a, y0 - deep, b, y0), (a, y1, b, y1 + deep)])  # fmt: skip
                    one = len(lines) == 1
                    out.append(pair if one else pair[:1] if line == lines[0] else pair[1:])
            for b in labels:
                if b.text is not None:
                    n, deep = len(b.text) * PRINT // 2, PRINT * 3 // 2
                    x, y = (x0 + x1) // 2, (y0 + y1) // 2
                    out.append([(x - n, y0 - deep, x + n, y0), (x - n, y1, x + n, y1 + deep)])
                    out[-1] += [(x0 - deep, y - n, x0, y + n), (x1, y - n, x1 + deep, y + n)]
            return out

        ways = {rot: strips(rot) for rot in TURNS}
        through = k.shapes[ref].through
        others = [o for o in k.shapes if o != ref and o not in k.held
                  and (k.shapes[o].through or self.back[o] == back)]  # fmt: skip
        fixed = [box for f, box, holed in k.fixed if holed or f.back == back or through]
        lo, hi = [k.board[i] + 500_000 for i in (0, 1)], [k.board[i] - 500_000 for i in (2, 3)]

        def short(get: Get) -> Any:
            at, still, moving = get(ref), list(fixed), []
            for o in others:
                try:
                    a = get(o)
                except KeyError:  # it has no place yet
                    continue
                box = (a.x + a.body.box[0], a.y + a.body.box[1], a.x + a.body.box[2],
                       a.y + a.body.box[3])  # fmt: skip
                (moving if isinstance(a.x, np.ndarray) else still).append(box)
            grid = isinstance(at.x, np.ndarray)
            there: Any = np.array(still, dtype=np.float64).reshape(-1, 4).T
            if grid:
                there = there[:, :, None, None]

            def taken(s: tuple[int, int, int, int]) -> Any:
                x0, y0, x1, y1 = at.x + s[0], at.y + s[1], at.x + s[2], at.y + s[3]
                past = (np.maximum(lo[0] - x0, 0) + np.maximum(lo[1] - y0, 0)
                        + np.maximum(x1 - hi[0], 0) + np.maximum(y1 - hi[1], 0))  # fmt: skip

                def over(b: Any) -> Any:
                    across = np.minimum(x1 - b[0], b[2] - x0)
                    return np.maximum(np.minimum(across, np.minimum(y1 - b[1], b[3] - y0)), 0)

                return past + over(there).sum(axis=0) + sum(over(b) for b in moving)

            total: Any = 0.0
            for some in ways[at.rot]:
                total = total + np.minimum.reduce([taken(s) for s in some])
            return total / MM

        self._add(ref, said=s, what=f"room for what is printed by {ref}", must=must, short=short,
                  kind="name",
                  got=lambda get: f"{off(float(short(get)) * MM)} of it is taken")  # fmt: skip
        for o in (ref, *others):
            if o in self.of:
                self.of[o].append(self.wishes[-1])

    def _close(self, s: Close, must: bool) -> None:
        one, other = ((e.part.ref, frozenset((e.number,))) if isinstance(e, Pin)
                      else (e.ref, frozenset()) for e in (s.one, s.other))  # fmt: skip
        if one[0] in self.k.held:
            one, other = other, one
        (ref, mine), (by, pin) = one, other
        if ref in self.k.held:
            return
        limit = s.within.nm

        def far(get: Get) -> Any:
            return gap(get(ref), get(by), mine, pin)

        def aim(who: str, at: At, get: Get) -> tuple[list, list]:
            o = get(by if who == ref else ref)
            names = (mine, pin) if who == ref else (pin, mine)
            pads = [[(x, y) for n, x, y in p.body.pads if not some or n in some][:4]
                    for p, some in zip((at, o), names, strict=True)]  # fmt: skip
            return ([o.x + q[0] - p[0] for p in pads[0] for q in pads[1]],
                    [o.y + q[1] - p[1] for p in pads[0] for q in pads[1]])  # fmt: skip

        self._add(ref, by, said=s, what=f"within {s.within}", must=must, aim=aim, kind="near",
                  short=lambda get: more(far(get) - limit),
                  got=lambda get: f"{off(float(far(get)))} from {s.other}")  # fmt: skip
        self.wishes[-1].pull = [(ref, by, mine, pin, 1.0 if mine and pin else 0.5)]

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
