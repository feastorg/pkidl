"""The boards that the judge is tried on: the two controls, and copies with one thing broken.

``python experiments/topology/controls.py slide|pours|planned|broken|check`` writes them under
``build/topology/``, unfilled, each with the start board's project beside it. KiCad then
fills, saves and checks each, by the commands in ``README.md``, and ``judge.py`` judges it.
``planned`` is the second control with the parts where part B's plan has them.
``check`` says what of the source holds on the moved layout, and what does not.
"""

from __future__ import annotations

import copy
import json
import runpy
import shutil
import sys
from collections import Counter, defaultdict
from pathlib import Path

from judge import ROOT, bench, read
from shapely.geometry import Point, Polygon
from shapely.geometry.base import BaseGeometry

from pkidl import Board, layout
from pkidl.around import outlines
from pkidl.build import _sized
from pkidl.fill import _layers, _net, _pad_shape
from pkidl.footprint import Placement, place
from pkidl.importer import _property
from pkidl.intent import Pour, Rules, canonical
from pkidl.keep import _Keeper
from pkidl.sexpr import Node, Sym, dumps, find, find_all, num

OUT = ROOT / "build" / "topology"
NEAR = 1e-3  # millimetres: an end of a track this near a thing is on it
CLEARANCE, EDGE = 0.2, 0.5  # millimetres: the rules of both boards

# Each board's move, in millimetres to the right: how far the left edge goes in, and up to
# which x an outline's corner goes with it. `stay` is what is fixed at the far side when the
# whole board slides, and `from_x` where a via there stays with it. `moves` is the moved
# layout: how far each part goes across and down, and turns, in degrees as KiCad counts them.
MOVES: dict[str, dict] = {
    "solar-charger": {
        "by": 1.4, "slides": (1.4, 2.5, 4.0), "upto": 86.0, "stay": {"J101"}, "from_x": 155.4,
        "moves": {"J103": (1.4, 0, 0), "J104": (1.4, 0, 0), "D103": (1.4, 0, 0),
                  "D104": (1.4, 0, 0), "C111": (0.5, 0, 0), "C116": (0.5, 0, 0),
                  "C114": (0, 4.25, 0), "R108": (1, 0.25, 90), "R109": (1, 0, 90)},
    },
    "usb-parallel": {
        "by": 4.0, "slides": (4.0,), "upto": 152.0, "stay": {"J1", "MH1", "MH2"}, "from_x": 185.5,
        "moves": {"P1": (4, 0, 0), "C1": (4, -9.75, 0), "C2": (5.5, -4.75, 90),
                  "C5": (8.75, 5.5, 270), "FB1": (5.5, -3, 90)},
    },
}  # fmt: skip


def start(name: str) -> Path:
    return ROOT / "build" / "start" / f"{name}-revised"


def write(board: Node, name: str, what: str) -> None:
    """*board* as ``build/topology/<name>/<what>.kicad_pcb``, under the start's rules."""
    out = OUT / name
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{what}-drc.json").unlink(missing_ok=True)
    (out / f"{what}.kicad_pcb").write_text(dumps(board) + "\n")
    project = (start(name) / "before.kicad_pro").read_text()
    (out / f"{what}.kicad_pro").write_text(project.replace("before.", f"{what}."))
    print(out / f"{what}.kicad_pcb")


def _at(node: Node, key: str) -> Node:
    found = find(node, key)
    assert found is not None
    return found


def _xy(node: Node, key: str) -> tuple[float, float]:
    at = _at(node, key)
    return float(at[1]), float(at[2])


def _shift(point: Node, dx: float) -> None:
    point[1] = num(float(point[1]) + dx)


# Control 1


def slide(board: Node, by: float, stay: set[str], from_x: float) -> Node:
    """Everything of *board* moved right by *by*, but the parts that *stay*, the vias past
    *from_x* and the outline's far side. A strand to a part that stays is made shorter in its
    first level stretch that is long enough. A pour over the whole board loses the strip."""
    board = copy.deepcopy(board)
    segments = find_all(board, "segment")

    def key(s: Node, end: str) -> tuple:
        x, y = _xy(s, end)
        return round(x, 3), round(y, 3), str(_at(s, "layer")[1]), _net(s)

    ends: dict[tuple, list[tuple[Node, str]]] = defaultdict(list)
    for s in segments:
        for end in ("start", "end"):
            ends[key(s, end)].append((s, end))
    still: set[tuple] = set()  # the ends that stay, from the pads that do
    for fp in (f for f in find_all(board, "footprint") if _property(f, "Reference") in stay):
        for pad in find_all(fp, "pad"):
            shape = _pad_shape(fp, pad)
            still |= {k for k in ends if k[3] == _net(pad) and k[2] in _layers(pad)
                      and shape.distance(Point(k[:2])) < NEAR}  # fmt: skip
    todo = list(still)
    while todo:
        k = todo.pop()
        for s, end in ends[k]:
            far = key(s, "end" if end == "start" else "start")
            if (abs(k[1] - far[1]) < NEAR and k[0] - far[0] > by + 0.05) or far in still:
                continue  # it is long enough: its far end moves
            still.add(far)
            todo.append(far)
    for s, end in [(s, end) for k, on in ends.items() if k not in still for s, end in on]:
        _shift(_at(s, end), by)
    left = min(_xy(e, end)[0] for e in _outline(board) for end in ("start", "end"))
    for fp in find_all(board, "footprint"):
        if _property(fp, "Reference") not in stay:
            _shift(_at(fp, "at"), by)
    for item in (*find_all(board, "via"), *find_all(board, "gr_text")):
        if _xy(item, "at")[0] <= from_x:
            _shift(_at(item, "at"), by)
    for zone in find_all(board, "zone"):
        corners = find_all(_at(_at(zone, "polygon"), "pts"), "xy")
        xs = [float(p[1]) for p in corners]
        for p in corners:
            if min(xs) > left + NEAR:
                _shift(p, by)
            elif float(p[1]) < left + by:
                p[1] = num(left + by)
    _edge_in(board, left + 3, by)
    return board


def _outline(board: Node) -> list[Node]:
    return [n for kind in ("gr_line", "gr_arc") for n in find_all(board, kind)
            if _at(n, "layer")[1] == "Edge.Cuts"]  # fmt: skip


def _edge_in(board: Node, upto: float, by: float) -> None:
    for item in _outline(board):
        for end in ("start", "mid", "end"):
            if (p := find(item, end)) is not None and float(p[1]) < upto:
                _shift(p, by)


# Control 2


def laid_out(name: str, *, by: float = 0.0, moves: dict | None = None) -> Board:
    """The board of the source, its parts where the start board has them, or with the left
    edge in *by* so many millimetres and the parts of *moves* moved."""
    moved, m = bool(moves), MOVES[name]
    there = OUT / name / ("inputs-moved" if moved else "inputs")
    shutil.rmtree(there, ignore_errors=True)
    shutil.copytree(start(name) / "inputs", there)
    if moved:
        mech = json.loads((there / "mechanical.json").read_text())
        for item in mech["outline"]:
            for end, at in item.items():
                if end != "type" and at[0] <= m["upto"]:
                    at[0] = round(at[0] + by, 6)
        (there / "mechanical.json").write_text(json.dumps(mech))
        was = json.loads((there / "layout.json").read_text())
        for ref, (dx, dy, turn) in (moves or {}).items():
            seat = was["parts"][ref]
            seat["at"] = [seat["at"][0] + round(dx * 1e6), seat["at"][1] + round(dy * 1e6)]
            seat["rot"] = (seat["rot"] + turn) % 360
        (there / "layout.json").write_text(json.dumps(was))
    return runpy.run_path(str(there / "board.py"))["board"]


def planned(name: str) -> dict[str, tuple[float, float, float]]:
    """The moves of part B's plan, in the form that ``MOVES`` has them."""
    said = json.loads((OUT / "plans" / name / "plan.json").read_text())
    out = {r: m for r, m in MOVES[name]["moves"].items() if r in said["move"]["about"]}
    was = json.loads((start(name) / "inputs" / "layout.json").read_text())["parts"]
    for ref, p in said["parts"].items():
        x, y = ((a - b) / 1e6 for a, b in zip(p["at_nm"], was[ref]["at"], strict=True))
        out[ref] = x, y, p["rot"] - was[ref]["rot"]
    return out


def poured(board: Board, copper: list[Node]) -> tuple[Node, list[str]]:
    """*board* with its parts where its layout has them, its pours drawn round them as
    ``pkidl.build`` draws them, and *copper* laid; and what its pours say of themselves."""
    assert board.layout is not None
    said = canonical(board.statements())
    clearance = next(s for s in said if isinstance(s, Rules)).clearance.mm
    for ref, seat in layout.read(board.layout).parts.items():
        part, pose = board[ref], seat.pose
        nets = {pin.number: pin.net.name for pin in part.pins() if pin.net is not None}
        at = Placement(part.footprint, ref, part.value, pose.x.mm, pose.y.mm, pose.rot, pose.back,
                       nets=nets)  # fmt: skip
        board.footprint(place(board.library[part.footprint], at))
    around = [s for s in said if isinstance(s, Pour) and s.around]
    drawn, cannot = outlines(around, find_all(board.items, "footprint"), clearance)
    assert not cannot, cannot
    over = 1 + max(s.priority for s in said if isinstance(s, Pour) and not s.around)
    for one in drawn:
        board._draw(one.pour, [list(piece) for piece in one.pieces], over)
    board.items = [_sized(item, board._unsized, clearance) for item in board.items] + copper
    return board.sexpr(), [line for one in drawn for line in one.said]


def _shape(item: Node) -> BaseGeometry:
    """The copper of a track or a via."""
    if item[0] == "via":
        return Point(_xy(item, "at")).buffer(float(_at(item, "size")[1]) / 2)
    return bench._line(item).buffer(float(_at(item, "width")[1]) / 2)


def that_fits(old: Node, now: Board) -> list[Node]:
    """The tracks and vias of the *old* board that are clear of every pad and the edge of the
    one *now*, less each strand that then ends on nothing."""
    placed, _ = poured(copy.deepcopy(now), [])
    inside = now.edge()
    assert inside is not None
    pads = [(_net(pad), set(_layers(pad)), _pad_shape(fp, pad))
            for fp in find_all(placed, "footprint") for pad in find_all(fp, "pad")]  # fmt: skip
    # A track can end in a pour round some parts as well as on a pad.
    lands = list(pads)
    for zone in find_all(placed, "zone"):
        if find(zone, "priority") is not None:
            corners = find_all(_at(_at(zone, "polygon"), "pts"), "xy")
            ring = Polygon([(float(p[1]), float(p[2])) for p in corners])
            lands.append((_net(zone), set(_layers(zone)), ring))
    kept = []
    for item in (*find_all(old, "segment"), *find_all(old, "via")):
        shape, on = _shape(item), set(_layers(item))
        if inside.boundary.distance(shape) >= EDGE and inside.covers(shape) and not any(
            net != _net(item) and on & faces and pad.distance(shape) < CLEARANCE - NEAR
            for net, faces, pad in pads
        ):  # fmt: skip
            kept.append(item)
    while True:
        ends: Counter = Counter()
        for s in kept:
            if s[0] == "segment":
                for end in ("start", "end"):
                    ends[_net(s), _at(s, "layer")[1], _xy(s, end)] += 1

        def held(s: Node, end: str, ends: Counter = ends, kept: list[Node] = kept) -> bool:
            net, layer, at = _net(s), str(_at(s, "layer")[1]), _xy(s, end)
            dot = Point(at)
            return (
                ends[net, layer, at] > 1
                or any(n == net and layer in faces and pad.distance(dot) < NEAR
                       for n, faces, pad in lands)
                or any(o is not s and _net(o) == net and layer in _layers(o)
                       and _shape(o).distance(dot) < NEAR for o in kept)
            )  # fmt: skip

        left = [s for s in kept if s[0] == "via" or (held(s, "start") and held(s, "end"))]
        if len(left) == len(kept):
            return kept
        kept = left


def without_signals(copper: list[Node], ground: str = "GND") -> list[Node]:
    return [item for item in copper if _net(item) == ground]


def keeper(board: Board) -> _Keeper:
    """pkidl's own checks of a placement, with every part where the board's layout has it."""
    assert board.layout is not None
    was = layout.read(board.layout)
    k = _Keeper(was, board.circuit, board.library, board.extent, canonical(board.statements()),
                board.edge(), tuple(board.fixed), board.held, follow=False)  # fmt: skip
    k.poses = {ref: seat.pose for ref, seat in was.parts.items()}
    return k


def holds(board: Board) -> tuple[list[str], list[str]]:
    """What the source says of where a part goes that does not hold where the layout has the
    parts, and what is not as clear as its rules ask."""
    k = keeper(board)
    said = [f"{r}: {p}" for r in k.poses if r not in k.held and (p := k._breaks(r)) is not None]
    k.problems = {}
    k._check()
    return said, [str(p) for p in k.problems]


# Copies with one thing broken


def broken(board: Node) -> dict[str, Node]:
    """Copies of solar-charger with one thing broken in each. A cut is a strip that KiCad is
    told to keep pours out of."""

    def keepout(layer: str, x0: float, y0: float, x1: float, y1: float) -> Node:
        no = [[Sym(k), Sym("allowed")] for k in ("tracks", "vias", "pads")]
        ring = [[Sym("xy"), num(x), num(y)] for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]
        return [Sym("zone"), [Sym("layer"), layer], [Sym("hatch"), Sym("edge"), num(0.5)],
                [Sym("connect_pads"), [Sym("clearance"), num(0)]],
                [Sym("min_thickness"), num(0.25)],
                [Sym("keepout"), *no, [Sym("copperpour"), Sym("not_allowed")],
                 [Sym("footprints"), Sym("allowed")]],
                [Sym("polygon"), [Sym("pts"), *ring]]]  # fmt: skip

    out = {what: copy.deepcopy(board) for what in ("track", "pour", "slit", "part", "ground")}
    longest = max(find_all(out["track"], "segment"), key=lambda s: bench._line(s).length)
    for end in ("start", "end"):  # it is level, and goes down the board
        _at(longest, end)[2] = num(_xy(longest, end)[1] + 0.5)
    vin = "Net-(C106-Pad1)"
    out["pour"].remove(next(z for z in find_all(out["pour"], "zone") if _net(z) == vin))
    # Across the supply's pour from its top nearly to its bottom, between D101 and Q101.
    out["slit"].append(keepout("F.Cu", 116.2, 70.0, 116.5, 82.0))
    part = next(f for f in find_all(out["part"], "footprint")
                if _property(f, "Reference") == "R115")  # fmt: skip
    _shift(_at(part, "at"), 0.1)
    signal = max((s for s in find_all(board, "segment")
                  if _at(s, "layer")[1] == "F.Cu" and _net(s) != "GND"),
                 key=lambda s: bench._line(s).length)  # fmt: skip
    x0, y0, x1, y1 = bench._line(signal).buffer(0.5).bounds
    out["ground"].append(keepout("B.Cu", x0, y0, x1, y1))
    print("ground is cut under", _net(signal), "for", round(bench._line(signal).length, 1), "mm")
    return out


def main(do: str) -> None:
    if do == "broken":
        for what, board in broken(read(start("solar-charger") / "before.kicad_pcb")).items():
            write(board, "solar-charger", f"broken-{what}")
        return
    for name, m in MOVES.items():
        old = read(start(name) / "before.kicad_pcb")
        if do == "slide":
            for by in m["slides"]:
                write(slide(old, by, m["stay"], m["from_x"]), name, f"slid-{by:g}mm")
            write(old, name, "refilled")
        elif do == "pours":
            was = [*find_all(old, "segment"), *find_all(old, "via")]
            now, _ = poured(laid_out(name), was)
            print("zones as the start board has them:", bench._zones(now) == bench._zones(old))
            write(now, name, "poured")
            fits = that_fits(old, laid_out(name, by=m["by"], moves=m["moves"]))
            kinds = Counter(str(i[0]) for i in was), Counter(str(i[0]) for i in fits)
            print("tracks and vias of", dict(kinds[0]), "that fit:", dict(kinds[1]))
            now, said = poured(laid_out(name, by=m["by"], moves=m["moves"]), fits)
            print(*said, sep="\n")
            write(now, name, "poured-moved")
            # The pours by themselves, with no signal's track through them on either board.
            write(poured(laid_out(name), without_signals(was))[0], name, "bare")
            write(
                poured(laid_out(name, by=m["by"], moves=m["moves"]), without_signals(fits))[0],
                name,
                "bare-moved",
            )
        elif do == "planned":
            moves = planned(name)
            fits = that_fits(old, laid_out(name, by=m["by"], moves=moves))
            now, said = poured(laid_out(name, by=m["by"], moves=moves), fits)
            print(*said, sep="\n")
            write(now, name, "poured-planned")
        elif do == "check":
            for moved in (False, True):
                said, near = holds(
                    laid_out(name, by=m["by"], moves=m["moves"]) if moved else laid_out(name)
                )
                print(f"\n{name}, {'moved' if moved else 'as it was'}")
                print(*(f"  not held: {s}" for s in said), *(f"  too near: {s}" for s in near),
                      sep="\n")  # fmt: skip


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in (
        "slide", "pours", "planned", "broken", "check"):  # fmt: skip
        raise SystemExit(__doc__)
    main(sys.argv[1])
