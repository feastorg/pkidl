"""What part B writes: the plan, its topology as a file, and a board to look at."""

from __future__ import annotations

import copy
import json
from collections import Counter
from dataclasses import replace
from pathlib import Path

import numpy as np
from check import with_vias
from copper import NM, Copper, Corner, Joint, Pair, Strand, Via, nm, xy
from judge import bench, read
from lay import Laid
from nets import nets
from paper import OUT, Move, Paper, _inside
from same import differences
from shapely.geometry import Point, box
from shapely.ops import unary_union
from sketch import Sheet
from topology import _names, dump, show, topology

from pkidl.fill import _layers, _net, _pad_shape
from pkidl.importer import _property
from pkidl.keep import _Keeper
from pkidl.placement import Pose, _moved, _turned
from pkidl.sexpr import Node, Sym, dumps, find, find_all, num

PULLS = 200  # how often a strand is pulled straighter, to see how short it can be
TRACK_MORE = 0.04  # what the experiment's document allows over the share worked out below


def as_copper(laid: Laid, poses: dict[str, Pose], move: Move) -> Copper:
    """The plan as the reader has a board: its strands by the points they are held by here, and
    each pour by the pads and vias that it joined."""
    was, paper = laid.paper.copper, laid.paper
    corners = dict(was.corners)
    for layer, sheet in paper.sheets.items():
        for n, s in sheet.spots.items():
            if n in was.corners and s.shape is not None:
                old = corners[n]
                corners[n] = Corner(n, old.net, s.at, {**old.shapes, layer: s.shape}, old.part,
                                    old.clearance, old.hole)  # fmt: skip
    named: dict[str, Joint] = {n: ("pad", n) for n in corners}
    vias: list[Via] = []
    olds = _numbers(paper)
    kept: dict[int, int] = {}  # the old number of each via, and its new one
    for n, (net, at, size, on) in paper.vias.items():
        named[n] = ("via", len(vias))
        if n in olds:
            kept[olds[n]] = len(vias)
        vias.append(Via(net, at, Point(at).buffer(size / 2), on))
    for number, via in loose(laid):
        kept[number] = len(vias)
        vias.append(via)
    strands = []
    for layer, sheet in paper.sheets.items():
        for n, s in sheet.spots.items():
            if s.kind == "point":
                named[n] = ("point", *s.at, layer)
        for x in sheet.lines:
            a, b = (named[e] for e in x.ends)
            strands.append(Strand(x.net, layer, (a, b), x.way, x.width, x.poured))
    out = Copper(corners, vias, was.pieces, strands, was.layers, dict(was.poses), was.edges,
                 was.rest, rules=was.rules)  # fmt: skip
    for ref, (x, y, _, face) in was.poses.items():
        if ref in poses:
            p = poses[ref]
            out.poses[ref] = (p.x.nm, p.y.nm, p.rot, face)
        elif ref in move.about and move.moved((x, y)) != (x, y):
            out.poses[ref] = (x + move.by[0], y + move.by[1], out.poses[ref][2], face)
    for net, pairs in was.joins.items():
        now: list[Pair] = []
        for a, b, layer in pairs:
            two = [("via", kept.get(j[1], -1)) if j[0] == "via" else j for j in (a, b)]
            if ("via", -1) not in two:
                now.append((two[0], two[1], layer))
        out.joins[net] = now
    # A via that a pad has been given again is in the pour that has the rest of the other layer.
    for n in paper.vias.keys() - olds.keys():
        net, _, _, on = paper.vias[n]
        some = [(len(p.pads), k) for k, p in enumerate(was.pieces)
                if p.net == net and p.layer in on and was.rest.get(p.layer) == net]  # fmt: skip
        if some:
            k = max(some)[1]
            out.joins[net].append((named[n], ("pour", k), was.pieces[k].layer))
    for n, pad in paper.leads:
        if n in named and pad in corners:
            at, layer = named[n][1:3], named[n][3]
            wide = max(x.width for s in paper.sheets.values() for x in s.lines if n in x.ends)
            out.leads.append(Strand(corners[pad].net, layer, (named[n], ("pad", pad)),
                                    (at, corners[pad].at), wide, True))  # fmt: skip
    for n, k in paper.runs:
        if named.get(n) in {j for s in strands for j in s.ends}:
            piece = was.pieces[k]
            out.runs.setdefault(piece.net, []).append((named[n], ("pour", k), piece.layer))
    # A pour of the ground that has come apart is as many pours.
    for k, some, _ in laid.parted:
        piece, new = out.pieces[k], len(out.pieces)
        mine = {named[n] for n in some}
        out.pieces = [*out.pieces, replace(piece, pads={
            n: how for n, how in piece.pads.items() if n in some})]  # fmt: skip
        out.pieces[k] = replace(piece, pads={
            n: how for n, how in piece.pads.items() if n not in some})  # fmt: skip
        for told in (out.joins, out.runs):
            told[piece.net] = [(a, ("pour", new), on) if b == ("pour", k) and a in mine else
                               (a, b, on) for a, b, on in told.get(piece.net, [])]  # fmt: skip
    return out


def without(c: Copper, refs: set[str]) -> Copper:
    """The board less the parts *refs*, with the strands to them."""
    gone = {("pad", n) for n, k in c.corners.items() if k.part in refs}

    def left(some: dict[str, list[Pair]]) -> dict[str, list[Pair]]:
        return {net: [p for p in pairs if not gone & {*p[:2]}] for net, pairs in some.items()}

    pieces = [replace(p, pads={n: how for n, how in p.pads.items() if ("pad", n) not in gone})
              for p in c.pieces]  # fmt: skip
    return replace(
        c, corners={n: k for n, k in c.corners.items() if k.part not in refs}, pieces=pieces,
        strands=[s for s in c.strands if not gone & {*s.ends}], joins=left(c.joins),
        runs=left(c.runs), leads=[s for s in c.leads if not gone & {*s.ends}],
        poses={r: p for r, p in c.poses.items() if r not in refs})  # fmt: skip


def _numbers(paper: Paper) -> dict[str, int]:
    """The vias that the old board has too, with their numbers there."""
    return {n: int(n.split()[1]) for n in paper.vias if n.split()[1].isdigit()}


def loose(laid: Laid) -> list[tuple[int, Via]]:
    """The vias that only stitch, and are clear of every pad, via and strand's end where those now
    are, and of the edge. The rest are left out: a rule puts such vias in again."""
    paper, out = laid.paper, []
    rules = paper.copper.rules
    assert rules is not None
    gone = {(v[0], v[1]) for v in paper.loose}
    for number, via in enumerate(paper.copper.vias):
        if (via.net, via.at) not in gone:
            continue
        for layer in via.layers:
            sheet = paper.sheets[layer]
            edge = _inside(sheet.spots, sheet.walls)
            if not edge.contains(via.shape) or edge.exterior.distance(via.shape) < rules.edge:
                break
            if any(s.shape is not None and s.kind != "edge" and s.net != via.net
                   and s.shape.distance(via.shape) < max(s.clearance, rules.clearance(via.net))
                   for s in sheet.spots.values()):  # fmt: skip
                break
        else:
            out.append((number, via))
    return out


def track_share(old: Node, k: _Keeper, moved: set[str]) -> tuple[float, float, float]:
    """The share of the track that would differ if only the segments that end on a pad of a part
    in *moved*, or lie under one of those parts where it now is, were drawn again at the same
    length; and the millimetres of each kind."""
    ends, under, total = 0.0, 0.0, 0.0
    pads = [(_net(pad), _layers(pad), _pad_shape(fp, pad)) for fp in find_all(old, "footprint")
            if _property(fp, "Reference") in moved for pad in find_all(fp, "pad")]  # fmt: skip
    bodies = []
    for ref in sorted(moved & k.poses.keys()):
        p, shape = k.poses[ref], k.shapes[ref]
        x0, y0, x1, y1 = _moved(_turned(shape, p.rot, p.back).box, p.x.nm, p.y.nm)
        faces = ("F.Cu", "B.Cu") if shape.through else (("B.Cu",) if p.back else ("F.Cu",))
        bodies.append((faces, box(x0 / NM, y0 / NM, x1 / NM, y1 / NM)))
    for s in (*find_all(old, "segment"), *find_all(old, "arc")):
        line, on = bench._line(s), _layers(s)[0]
        total += line.length
        tips = [Point(line.coords[0]), Point(line.coords[-1])]
        if any(net == _net(s) and on in layers and any(shape.distance(t) < 1e-3 for t in tips)
               for net, layers, shape in pads):  # fmt: skip
            ends += line.length
        elif any(on in faces and body.intersects(line) for faces, body in bodies):
            under += line.length
    # Drawn again at the same length: one board has the old, and the other the new.
    return (ends + under) / (total or 1.0), ends, under


def kept(old: Node, laid: Laid) -> list[Node]:
    """The tracks of the old board that are clear of everything where it now is, less each that
    then ends on nothing."""
    paper = laid.paper
    some = []
    for item in (*find_all(old, "segment"), *find_all(old, "arc")):
        sheet, net = paper.sheets[_layers(item)[0]], _net(item)
        line = nm(bench._line(item))
        wide = line.buffer(float((find(item, "width") or [0, 0])[1]) * NM / 2)
        if sheet.inside.contains(wide) and not any(
            s.shape is not None and s.kind != "edge" and s.net != net
            and s.shape.distance(wide) < s.clearance - 1000 for s in sheet.spots.values()
        ):  # fmt: skip
            some.append((item, sheet, net, line))
    loose_ends = {n for n, _ in paper.runs}
    while True:
        left = []
        for one in some:
            _, sheet, net, line = one
            lands = [s.shape or Point(s.at).buffer(5000) for n, s in sheet.spots.items()
                     if s.net == net and (s.shape is not None or n in loose_ends)]  # fmt: skip
            lands += [x[3] for x in some if x is not one and x[1] is sheet and x[2] == net]
            ends = [Point(line.coords[k]) for k in (0, -1)]
            if all(any(s.distance(e) < 1000 for s in lands) for e in ends):
                left.append(one)
        if len(left) == len(some):
            return [item for item, *_ in some]
        some = left


def pulled(sheet: Sheet, n: int) -> list[np.ndarray]:
    """The strand *n* at its shortest over the sides it goes over, between the shapes at the
    corners of each: nothing else is in its way."""
    way = [np.array(p, float) for p in sheet.lines[n].way]
    sides = []
    for c, _ in sheet.marks[n]:
        p, q = (sheet.plane.at[i].astype(float) for i in c)
        lo, hi = sheet.span(c)
        sides.append((p + (q - p) * lo, p + (q - p) * hi))
    for _ in range(PULLS):
        for k, (p, q) in enumerate(sides, 1):
            a, b, d = way[k - 1], way[k + 1], q - p
            over = (b - a)[0] * d[1] - (b - a)[1] * d[0]
            if over:
                t = ((p - a)[0] * (b - a)[1] - (p - a)[1] * (b - a)[0]) / over
                way[k] = p + d * min(max(t, 0.0), 1.0)
    return way


def taut(sheet: Sheet, n: int) -> float:
    """How long that is."""
    way = pulled(sheet, n)
    return float(sum(np.hypot(*(b - a)) for a, b in zip(way, way[1:], strict=False)))


def track_least(old: Node, laid: Laid) -> tuple[float, float]:
    """The least share of the track that can differ, and about what to expect. For the first, a
    strand is as short as it can be, and lies on the old track wherever a piece of that is clear.
    For the second, only whole segments that still lead somewhere stay."""
    was, clear, now = Counter(), Counter(), Counter()
    paper = laid.paper
    for t in (*find_all(old, "segment"), *find_all(old, "arc")):
        key, line = (_net(t), _layers(t)[0]), nm(bench._line(t))
        sheet, half = paper.sheets[key[1]], float((find(t, "width") or [0, 0])[1]) * NM / 2
        was[key] += line.length
        shut = [s.shape.buffer(s.clearance + half - 1000) for s in sheet.spots.values()
                if s.shape is not None and s.kind != "edge" and s.net != key[0]
                and s.shape.distance(line) < s.clearance + half - 1000]  # fmt: skip
        clear[key] += line.intersection(sheet.inside).difference(unary_union(shut)).length
    stay: Counter = Counter()
    for t in kept(old, laid):
        stay[_net(t), _layers(t)[0]] += nm(bench._line(t)).length
    for layer, sheet in paper.sheets.items():
        for n, x in enumerate(sheet.lines):
            now[x.net, layer] += taut(sheet, n)
    out = []
    for held in (clear, stay):
        new = {k: was[k] if was[k] - stay[k] < NM // 100 else max(now[k], held[k])
               for k in was.keys() | now.keys()}  # fmt: skip
        same = sum(min(was[k], held[k]) if new[k] != was[k] else was[k] for k in new)
        total = was.total() + sum(new.values())
        out.append((total - 2 * same) / (total or 1.0))
    return out[0], out[1]


def placed(old: Node, poses: dict[str, tuple[int, int, float]], move: Move) -> Node:
    """The *old* board with its parts at *poses*, and with the edge of the *move* gone."""
    board = copy.deepcopy(old)
    for fp in find_all(board, "footprint"):
        x, y, turn = poses[_property(fp, "Reference")]
        at = find(fp, "at")
        assert at is not None
        by = (turn - (float(at[3]) if len(at) > 3 else 0)) % 360
        if not by and (x, y) == xy(fp, "at"):
            continue
        at[1:] = [num(x / NM), num(y / NM), num(turn)]
        for item in fp:
            if by and isinstance(item, list) and item[0] in ("pad", "fp_text", "property"):
                own = find(item, "at")
                if own is not None:
                    own[3:] = [num(((float(own[3]) if len(own) > 3 else 0) + by) % 360)]
    for kind in ("gr_line", "gr_arc", "gr_rect", "gr_circle", "gr_poly"):
        for item in find_all(board, kind):
            on = find(item, "layer")
            if on is None or on[1] != "Edge.Cuts":
                continue
            for end in ("start", "mid", "end", "center"):
                p = find(item, end)
                if p is not None and move.moved(xy(item, end)) != xy(item, end):
                    p[1:3] = [num(v / NM) for v in move.moved(xy(item, end))]
    return board


def paper_board(laid: Laid, poses: dict[str, Pose], move: Move, cu: Copper) -> Node:
    """The old board with its parts and edge where the plan has them. The old tracks that clear
    everything stay, no pour is on it, and each strand's way is a thin line on a layer of notes:
    it says which side of things the strand goes, and nothing of where its copper would be."""
    old = read(move.start / "before.kicad_pcb")
    board = placed(old, {r: p[:3] for r, p in cu.poses.items()}, move)
    paper = laid.paper
    nodes = sorted(find_all(board, "via"), key=lambda v: (_net(v), xy(v, "at")))
    stay = {id(t) for t in kept(board, laid)}
    keep = [t for t in board if not isinstance(t, list) or not t or (
        id(t) in stay if t[0] in ("segment", "arc") else t[0] not in ("via", "zone"))]  # fmt: skip
    board[:] = keep
    olds = _numbers(paper)
    for n, (net, at, _, _) in paper.vias.items():
        if n not in olds and not nodes:
            continue
        like = nodes[olds[n]] if n in olds else next(
            (v for v in nodes if _net(v) == net), nodes[0])  # fmt: skip
        node = copy.deepcopy(like)
        node[1:] = [x for x in node[1:] if not (isinstance(x, list) and x[0] == "uuid")]
        place, on = find(node, "at"), find(node, "net")
        assert place is not None and on is not None
        on[-1] = net
        place[1:3] = [num(c / NM) for c in at]
        board.append(node)
    board += [nodes[n] for n, _ in loose(laid)]
    for layer, sheet in paper.sheets.items():
        on = "Cmts.User" if layer == "F.Cu" else "Eco1.User"
        for x in sheet.lines:
            for a, b in zip(x.way, x.way[1:], strict=False):
                board.append([Sym("gr_line"), [Sym("start"), *(num(c / NM) for c in a)],
                              [Sym("end"), *(num(c / NM) for c in b)],
                              [Sym("stroke"), [Sym("width"), num(0.05)],
                               [Sym("type"), Sym("solid")]],
                              [Sym("layer"), on]])  # fmt: skip
    return board


def write(name: str, said: dict, laid: Laid, poses: dict[str, Pose], move: Move) -> Path:
    out = OUT / "plans" / name
    out.mkdir(parents=True, exist_ok=True)
    cu = as_copper(laid, poses, move)
    # The strands of a part that is put back are decided afresh, and are told of as they are.
    back = {*laid.hops}
    said["topology"] = differences(without(laid.paper.copper, back), without(cu, back))[0]
    names = {k: f"{v.net}:via:{k}" for k, v in enumerate(cu.vias[: len(laid.paper.vias)])}
    pinned = with_vias(cu, names)
    said["corners"] = {n: {"net": k.net, "at_nm": [*k.at], "layers": [*k.shapes], "size_nm": round(
        next(iter(k.shapes.values())).bounds[2] - next(iter(k.shapes.values())).bounds[0])}
        for n, k in pinned.corners.items() if n not in cu.corners}  # fmt: skip
    said["points"] = {name: [j[1], j[2]] for j, name in _names(pinned, nets(pinned)).items()
                      if j[0] == "point"}  # fmt: skip
    file = topology(pinned)
    said["laid_afresh"] = [line for line in show(file).splitlines() if not line.startswith("pour")
                           and any(f" {r}." in line.split(", ")[0] for r in back)]  # fmt: skip
    (out / "plan.topology").write_text(dump(file))
    (out / "plan.json").write_text(json.dumps(said, indent=1) + "\n")
    (out / "paper.kicad_pcb").write_text(dumps(paper_board(laid, poses, move, cu)) + "\n")
    project = (move.start / "before.kicad_pro").read_text()
    (out / "paper.kicad_pro").write_text(project.replace("before.", "paper."))
    return out
