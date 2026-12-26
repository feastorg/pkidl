"""One source, many boards: each target of ``docs/design/one-source-many-boards.md``, made
from a source's inputs by rule, compiled once, and judged.

``make`` writes every target's inputs under ``build/retarget/<source>/<target>/`` and those no
layout could meet, with why, in ``left-out.json`` beside this file. ``compile`` builds the boards,
several at once, each with a limit. ``bare`` writes a target's footprints on no copper, whose errors
are the footprints' own. ``judge`` writes ``results.jsonl`` from KiCad's reports. ``README.md`` has
the commands and what came of it.
"""

from __future__ import annotations

import argparse
import itertools
import json
import math
import os
import re
import runpy
import shutil
import signal
import subprocess
import sys
import time
import traceback
from collections import Counter
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from typing import Any

import shapely
from shapely import union_all
from shapely.affinity import rotate, translate
from shapely.geometry import LineString, Point, Polygon, box

from pkidl import Board
from pkidl.build import BuildError
from pkidl.edge import shape
from pkidl.footprint import Placement, footprint_path, pad_at, pads, place
from pkidl.importer import circuit, mechanical
from pkidl.intent import Path as Way
from pkidl.intent import Place, Rules, Statement, canonical
from pkidl.paths import measured
from pkidl.placement import _shape as body
from pkidl.sexpr import Node, find, find_all, parse
from pkidl.units import Length

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
OUT = ROOT / "build" / "retarget"
CORPUS = ROOT / "corpus"
XY = tuple[float, float]
LIMIT, AT_ONCE = 900, 5  # seconds a compile may take, and how many run together
VIA = 0.6  # millimetres: the least via that could leave a pad, smaller than pkidl's own

# Each source by a short name: its board file, and the directory its inputs are in.
REVISED = {
    "motor-driver": "t2/bldc-gimbal-1d_gimbal-board",
    "solar-charger": "t1/OpenMPPT_OpenMPPT",
    "usb-parallel": "t3/pcb-usb-ft245r-parallel-adapter_pcb-usb-ft245r-parallel-adapter",
    "usb-serial-card": "t3/NRC2016_usb_sio",
}
SOURCES = {f.parent.name.split("_")[0]: (f, f.parent) for f in sorted(CORPUS.glob("*/*/board.py"))}
SOURCES |= {name: (ROOT / "bench" / "revisions" / f"{name}-revised" / "board.py", CORPUS / at)
            for name, at in REVISED.items()}  # fmt: skip
SCALE = {"W": (1.25, 0.8), "H": (0.8, 1.25), "S": (0.95, 0.95)}
TARGETS = ("own", "W", "H", "S", "C", "R", "P")
COARSER = 1.25
SMALLER = {"0805": "0603", "1206": "0805"}


def _xy(p: Any) -> XY:
    return round(float(p[0]), 6), round(float(p[1]), 6)


def _box(bounds: Iterable[float]) -> Polygon:
    x0, y0, x1, y1 = bounds
    return box(x0, y0, x1, y1)


# The outline and the holes


def _lines(outline: list[dict]) -> list[dict]:
    """The outline as lines and arcs: a rectangle is its four sides."""
    out = []
    for item in outline:
        if item["type"] == "gr_rect":
            (x0, y0), (x1, y1) = _xy(item["start"]), _xy(item["end"])
            ring = [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]
            out += [{"type": "gr_line", "start": a, "end": b}
                    for a, b in zip(ring, ring[1:], strict=False)]  # fmt: skip
        elif item["type"] in ("gr_line", "gr_arc"):
            out.append(item)
        else:
            raise ValueError(f"no rule for an outline with {item['type']}")
    return out


def _sharp(arc: dict) -> XY:
    """The corner that *arc* rounds: where the edges it joins would meet."""
    (ax, ay), (mx, my), (bx, by) = (_xy(arc[k]) for k in ("start", "mid", "end"))
    # It is on the line from the arc's circle through its middle: at r / cos(half the span).
    cx, cy = (ax + bx) / 2, (ay + by) / 2
    half, rise = math.dist((ax, ay), (bx, by)) / 2, math.dist((mx, my), (cx, cy))
    r = (half**2 + rise**2) / (2 * rise)
    out = half**2 / (r - rise)
    return round(cx + (mx - cx) / rise * out, 3), round(cy + (my - cy) / rise * out, 3)


def _corners(outline: list[dict]) -> list[XY]:
    """The corners of the outline, a rounded one where its edges would meet."""
    square = []
    for item in _lines(outline):
        if item["type"] == "gr_arc":
            at = _sharp(item)
            square += [{"type": "gr_line", "start": item["start"], "end": at},
                       {"type": "gr_line", "start": at, "end": item["end"]}]  # fmt: skip
        else:
            square.append(item)
    ring = shapely.get_coordinates(shape(square).simplify(0.02).normalize())
    pts = [_xy(p) for p in ring[:-1]]
    # The point a ring starts at stays though it is on the straight between two others.
    return [p for i, p in enumerate(pts)
            if Polygon([pts[i - 1], p, pts[(i + 1) % len(pts)]]).area > 0.01]  # fmt: skip


def _goes_with(at: XY, corners: list[XY]) -> XY:
    """The corner nearest *at*, or the middle of an edge where that is nearer."""
    middles = [((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
               for a, b in zip(corners, corners[1:] + corners[:1], strict=True)]  # fmt: skip
    return min([*corners, *middles], key=lambda p: round(math.dist(p, at), 6))


def _move_holes(mech: dict, to: Callable[[XY], XY]) -> None:
    for hole in mech["holes"]:
        by = to(_xy(hole["at"]))
        hole["at"] = _xy((hole["at"][0] + by[0], hole["at"][1] + by[1]))
        hole["drills"] = [[*_xy((d[0] + by[0], d[1] + by[1])), *d[2:]] for d in hole["drills"]]


def scaled(mech: dict, kx: float, ky: float) -> None:
    """The outline wider and higher by *kx* and *ky*, each rounded corner with its radius,
    and each hole as far from what it goes with as it was."""
    items = _lines(mech["outline"])
    corners = _corners(items)
    x0, y0 = min(x for x, _ in corners), min(y for _, y in corners)

    def off(p: XY) -> XY:
        return (p[0] - x0) * (kx - 1), (p[1] - y0) * (ky - 1)

    ends = {_xy(a[k]): off(_sharp(a)) for a in items if a["type"] == "gr_arc"
            for k in ("start", "end")}  # fmt: skip

    def moved(p: XY, by: XY | None = None) -> XY:
        near = min(ends, key=lambda e: math.dist(e, p), default=None)
        with_arc = near is not None and math.dist(near, p) < 0.02
        dx, dy = by or (ends[near] if near is not None and with_arc else off(p))
        return _xy((p[0] + dx, p[1] + dy))

    _move_holes(mech, lambda at: off(_goes_with(at, corners)))
    mech["outline"] = [
        {**item, **{k: moved(_xy(item[k]), off(_sharp(item)) if item["type"] == "gr_arc" else None)
                    for k in ("start", "mid", "end") if k in item}}
        for item in items]  # fmt: skip


def cornered(mech: dict) -> str:
    """The outline with a square cut from a corner, and which corner."""
    items, corners = _lines(mech["outline"]), _corners(mech["outline"])
    xs, ys = [x for x, _ in corners], [y for _, y in corners]
    side = min(max(xs) - min(xs), max(ys) - min(ys)) / 5
    found = []
    for name, x, y in (("lower right", max(xs), max(ys)), ("lower left", min(xs), max(ys)),
                       ("upper right", max(xs), min(ys)), ("upper left", min(xs), min(ys)),
                       ):  # fmt: skip
        if min(math.dist((x, y), c) for c in corners) < 0.02:
            inner = (x + math.copysign(side, sum(xs) / len(xs) - x),
                     y + math.copysign(side, sum(ys) / len(ys) - y))  # fmt: skip
            square = _box(LineString([(x, y), inner]).bounds)
            held = sum(square.intersects(Point(h["at"])) for h in mech["holes"])
            found.append((held, name, (x, y), inner, square))
    held, name, (x, y), (ix, iy), square = min(found, key=lambda f: f[0])
    grown, new = square.buffer(0.01), []
    for item in items:
        if all(grown.covers(Point(item[k])) for k in ("start", "end")):
            continue
        ends = {k: _xy(item[k]) for k in ("start", "end")}
        if item["type"] == "gr_line":
            for k, p in ends.items():
                if grown.covers(Point(p)):
                    ends[k] = _xy((ix, y) if abs(p[1] - ends["end" if k == "start" else "start"][1])
                                  < 0.02 else (x, iy))  # fmt: skip
        new.append({**item, **ends})
    new += [{"type": "gr_line", "start": _xy((ix, y)), "end": _xy((ix, iy))},
            {"type": "gr_line", "start": _xy((ix, iy)), "end": _xy((x, iy))}]  # fmt: skip
    was, now = shape(mech["outline"]), shape(new)
    if was.difference(square).symmetric_difference(now).area > 0.05:
        raise ValueError("the corner is not cut as it was meant to be")
    mech["outline"] = new
    # The corner is where the cut comes in to now, and a hole in the square goes with it. Any
    # other hole stays: what it goes with is where it was.
    _move_holes(mech, lambda at: (ix - x, iy - y) if square.intersects(Point(at)) else (0.0, 0.0))
    return f"{side:.2f} mm off the {name} corner, with {held} holes in it"


# The footprints


def _smaller(name: str) -> str | None:
    """The footprint a size down of a resistor's or capacitor's, or None for any other."""
    lib, _, own = name.rpartition(":")
    if (size := re.match(r"(?:[RC]|SM)_?(0805|1206)", own)) is None or "LED" in lib:
        return None
    return name.replace(size[1], SMALLER[size[1]])


def _footprint(name: str) -> Path | None:
    """A corpus board's footprint of that name, the first in the order of their paths."""
    return next(iter(sorted(CORPUS.glob(f"*/*/footprints/{footprint_path(name)}"))), None)


# Targets


def rules_of(target: str) -> None:
    """Have a board file's ``rules()`` reach its board as *target* has them. The file is run
    as it is: only a statement of rules is looked at as it is added, and only its track and
    its clearance are replaced. It keeps the line it was written on."""
    if target != "R":
        return
    add = Board.add

    def coarser(self: Board, *said: Statement) -> tuple[Statement, ...]:
        return add(self, *(replace(s, track=s.track * COARSER, clearance=s.clearance * COARSER)
                           if isinstance(s, Rules) else s for s in said))  # fmt: skip

    Board.add = coarser


def load(d: Path) -> Board:
    """The board of the board file in *d*, with everything it says."""
    return runpy.run_path(str(d / "board.py"))["board"]


def make(source: str, target: str) -> str:
    """Write the inputs of *target*, and say what is not to be read off its name: where it
    begins with ``-`` there is no such target."""
    file, given = SOURCES[source]
    d = OUT / source / target / "inputs"
    shutil.rmtree(d.parent, ignore_errors=True)
    d.mkdir(parents=True)
    said = ""
    mech, parts = (json.loads((given / f).read_text()) for f in ("mechanical.json", "circuit.json"))
    shutil.copytree(given / "footprints", d / "footprints")
    if target in SCALE:
        scaled(mech, *SCALE[target])
    elif target == "C":
        said = cornered(mech)
    elif target == "P":
        changed: Counter[str] = Counter()
        for part in parts["parts"]:
            if (name := _smaller(part["footprint"])) is None:
                continue
            if (lib := _footprint(name)) is None:
                return f"-no footprint {name} is to be had"
            there = d / "footprints" / footprint_path(name)
            there.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(lib, there)
            changed[f"{part['footprint']} is {name}, from {lib.relative_to(CORPUS).parts[1]}"] += 1
            part["footprint"] = name
        if not changed:
            return "-it has no resistor or capacitor in 0805 or 1206: it would be the board it is"
        said = "; ".join(f"{n} of {what}" for what, n in changed.items())
    (d / "mechanical.json").write_text(json.dumps(mech, indent=1, sort_keys=True) + "\n")
    (d / "circuit.json").write_text(json.dumps(parts, indent=1, sort_keys=True) + "\n")
    shutil.copy(file, d)
    return said


# What no layout could meet


def _copper(lib: Node) -> list[tuple[str, Polygon]]:
    """The box round each pad of a footprint, about its origin, in millimetres."""
    return [(n, _box(v / 1e6 for v in b)) for n, b in body(lib).copper]


def _shut_in(lib: Node, nets: dict[str, str], joined: set[str], track: float, gap: float
             ) -> list[str]:  # fmt: skip
    """The pads no track of width *track* can leave with *gap* to the pads beside it, nor a
    via near it: the nets of *nets* that are among *joined* have to."""
    copper, out = _copper(lib), []
    for number, pad in copper:
        net = nets.get(number)
        if net not in joined:
            continue
        others = union_all([p for n, p in copper if nets.get(n) != net or n == ""])
        around = _box(pad.bounds).buffer(5)
        free = around.difference(others.buffer(gap + track / 2 - 1e-4))
        room = around.difference(others.buffer(gap + VIA / 2 - 1e-4))
        ways = [g for g in getattr(free, "geoms", [free])
                if g.distance(pad) < track / 2 and not g.is_empty
                and (g.intersects(around.exterior) or g.intersects(room))]  # fmt: skip
        if not ways:
            out.append(number)
    return out


def _fits(lib: Node, inside: Polygon) -> bool:
    """Whether there is a place on the board for a footprint's pads, turned by quarters."""
    around = union_all([p for _, p in _copper(lib)]).envelope
    for turn in (0, 90):
        x0, y0, x1, y1 = rotate(around, turn, origin=(0, 0)).bounds
        room = translate(inside, -x0, -y0)
        for x, y in ((x1, y0), (x1, y1), (x0, y1)):
            room = room.intersection(translate(inside, -x, -y))
        if not room.is_empty:
            return True
    return False


def impossible(board: Board) -> list[str]:
    """Why no layout could meet this target, whatever its board file says: nothing where one
    might. Each test is one a possible board cannot fail."""
    rules = next(s for s in board.statements() if isinstance(s, Rules))
    edge = board.edge()
    assert edge is not None
    inside, why = edge.buffer(-rules.edge.mm + 1e-4), []
    parts = [p for p in board.circuit.parts() if p.ref not in board.held]
    over = {s.part.ref for s in board.statements() if isinstance(s, Place) and s.overhang}
    x0, y0, x1, y1 = edge.bounds
    size = f"{x1 - x0:.2f} x {y1 - y0:.2f} mm"
    for part in parts:
        if not _fits(board.library[part.footprint], inside):
            around = union_all([p for _, p in _copper(board.library[part.footprint])]).bounds
            why.append(f"{part.ref}: its pads take {around[2] - around[0]:.2f} x "
                       f"{around[3] - around[1]:.2f} mm, and no place on a board of {size} has "
                       f"that {rules.edge} from the edge")  # fmt: skip
    ring = [_xy(p) for p in shapely.get_coordinates(edge.simplify(0.02))]
    longest = max(math.dist(a, b) for a, b in itertools.pairwise(ring))
    for ref in sorted(over):
        pad_row = union_all([p for _, p in _copper(board.library[board[ref].footprint])]).bounds
        if (row := max(pad_row[2] - pad_row[0], pad_row[3] - pad_row[1])) > longest:
            why.append(
                f"{ref} hangs over an edge, its pads take {row:.2f} mm along it, and the "
                f"longest straight edge of a board of {size} is {longest:.2f} mm"
            )
    boxes = [_box(v / 1e6 for v in body(board.library[p.footprint]).box)
             for p in parts if p.ref not in over]  # fmt: skip
    if (need := sum(b.area for b in boxes)) > 2 * edge.area:
        why.append(f"the bodies take {need:.0f} mm², and both faces have {2 * edge.area:.0f}")
    drills = []
    for f in board.fixed:
        lib = place(board.library[f.footprint],
                    Placement(f.footprint, "H", "", f.x.mm, f.y.mm, f.rot, f.back))  # fmt: skip
        for pad in pads(lib):
            if (drill := find(pad, "drill")) is not None and drill[1] != "oval":
                hole = Point(pad_at(lib, pad)).buffer(float(str(drill[1])) / 2)
                drills.append((f.label, hole))
    for i, (label, hole) in enumerate(drills):
        if not edge.contains(hole):
            why.append(f"{label} is not on the board")
        why += [f"{label} is on {other}" for other, h in drills[:i]
                if other != label and h.intersects(hole)]  # fmt: skip
    ends = Counter(p.net.name for part in board.circuit.parts() for p in part.pins() if p.net)
    joined = {net for net, n in ends.items() if n > 1}
    for part in parts:
        nets = {p.number: p.net.name for p in part.pins() if p.net is not None}
        shut = _shut_in(board.library[part.footprint], nets, joined, rules.track.mm,
                        rules.clearance.mm)  # fmt: skip
        if shut:
            why.append(f"{part.ref}: no track {rules.track} wide leaves pins {', '.join(shut)} "
                       f"with {rules.clearance} to the pads beside them")  # fmt: skip
    return why


def make_all() -> None:
    left, notes = [], []
    for source in SOURCES:
        for target in TARGETS:
            said = make(source, target)
            why = [said[1:]] if said.startswith("-") else []
            if not why:
                keep = Board.add
                rules_of(target)
                try:
                    why = impossible(load(OUT / source / target / "inputs"))
                finally:
                    Board.add = keep
            if why:
                left.append({"source": source, "target": target, "why": why})
                (OUT / source / target / "left-out").write_text("\n".join(why) + "\n")
            elif said:
                notes.append({"source": source, "target": target, "what": said})
    said = json.dumps({"left_out": left, "made": notes}, indent=1, ensure_ascii=False)
    (HERE / "left-out.json").write_text(said + "\n")


# Compiling


def compile_here(source: str, target: str) -> None:
    """Build one target, in this process: ``built.kicad_pcb``, and ``built.json``."""
    d = OUT / source / target
    rules_of(target)
    said: dict[str, Any]
    try:
        built = load(d / "inputs").build(d, "built")
        r = built.routed
        said = {"built": True, "unmade": r.unmade if r else None, "judge": r.judge if r else "",
                "routed": [[stage, run.unrouted] for stage, run in r.runs] if r else [],
                "left": [str(c) for c in r.left] if r else [],
                "paths": [str(m) for m in r.paths] if r else [],
                "whole": [str(k) for k in built.whole],
                "tight": [str(t) for t in built.tight], "shared": list(built.shared),
                "unprinted": list(built.unprinted)}  # fmt: skip
    except BuildError as e:
        said = {"built": False, "problems": list(e.problems)}
    except Exception as e:
        said = {"built": False, "raised": f"{type(e).__name__}: {e}",
                "trace": traceback.format_exc()}  # fmt: skip
    (d / "built.json").write_text(json.dumps(said, indent=1, ensure_ascii=False) + "\n")


def compile_one(job: tuple[str, str]) -> None:
    """Build one target in a process of its own, with the limit. One tried before is not
    tried again."""
    source, target = job
    d = OUT / source / target
    if (d / "built.json").exists() or (d / "left-out").exists():
        return
    began = time.monotonic()
    with (d / "log").open("w") as log:
        p = subprocess.Popen([sys.executable, __file__, "one", source, target], stdout=log,
                             stderr=subprocess.STDOUT, start_new_session=True)  # fmt: skip
        try:
            p.wait(LIMIT)
        except subprocess.TimeoutExpired:
            os.killpg(p.pid, signal.SIGKILL)  # the router with it
            p.wait()
    took = round(time.monotonic() - began, 1)
    try:
        said = json.loads((d / "built.json").read_text())
    except FileNotFoundError:
        ran_out = p.returncode == -signal.SIGKILL
        said = {"built": False, "raised": f"stopped after {LIMIT} s" if ran_out
                else f"it ended with {p.returncode}"}  # fmt: skip
    said["seconds"] = took
    (d / "built.json").write_text(json.dumps(said, indent=1, ensure_ascii=False) + "\n")
    print(source, target, "built" if said["built"] else "not built", took, flush=True)


# Judging


def bare(source: str, target: str) -> None:
    """The board with its footprints in rows beside it on no copper, under the rules the
    target was built with: ``bare.kicad_pcb``."""
    d = OUT / source / target
    board = Board.from_inputs(d / "inputs")
    assert board.extent is not None
    _, top, right, _ = board.extent
    x, y, column = right + 15.0, top, 0.0
    for part in board.circuit.parts():
        lib = board.library[part.footprint]
        nets = {pin.number: pin.net.name for pin in part.pins() if pin.net is not None}
        if (held := board.held.get(part.ref)) is not None:
            where = (held.x.mm, held.y.mm, held.rot, held.back)
        else:
            x0, y0, x1, y1 = (side / 1e6 for side in body(lib).box)
            if y > top + 60:
                x, y, column = x + column, top, 0.0
            where = (round(x - x0, 3), round(y - y0, 3), 0.0, False)
            y, column = y + y1 - y0 + 3, max(column, x1 - x0 + 3)
        board.footprint(place(lib, Placement(part.footprint, part.ref, part.value, *where,
                                             nets=nets)))  # fmt: skip
    board.write(d / "bare.kicad_pcb")
    shutil.copy(d / "built.kicad_pro", d / "bare.kicad_pro")


def errors(report: Path) -> Counter[str]:
    """KiCad's errors by kind, but for the two about a footprint library it is not given."""
    found = json.loads(report.read_text())["violations"]
    return Counter(
        v["type"]
        for v in found
        if v["severity"] == "error" and not v["type"].startswith("lib_footprint")
    )


def outside(board: Node, given: dict, edge: Polygon) -> list[str]:
    """Each part with a pad off the board, which KiCad's check does not always mind."""
    refs = {p["ref"] for p in given["parts"]}
    out = set()
    for fp in find_all(board, "footprint"):
        ref = next((str(p[2]) for p in find_all(fp, "property") if p[1] == "Reference"), "")
        if ref in refs and not all(edge.covers(Point(pad_at(fp, p))) for p in pads(fp)):
            out.add(ref)
    return sorted(out)


def judge(source: str, target: str) -> dict:
    """Whether a target passed, and why not: a row of ``results.jsonl``."""
    d = OUT / source / target
    row: dict[str, Any] = {"source": source, "target": target}
    if (d / "left-out").exists():
        return {**row, "left_out": (d / "left-out").read_text().splitlines()}
    said = json.loads((d / "built.json").read_text())
    row |= {"built": said["built"], "seconds": said["seconds"]}
    if not said["built"]:
        why = said.get("problems") or [said["raised"]]
        return {**row, "passes": False, "fails": why}
    report = json.loads((d / "drc.json").read_text())
    board = parse((d / "built.kicad_pcb").read_text())
    rules_of(target)
    source_said = load(d / "inputs")
    given, mech = (json.loads((d / "inputs" / f).read_text())
                   for f in ("circuit.json", "mechanical.json"))  # fmt: skip
    fails = []
    found = errors(d / "drc.json")
    # A target that changes neither a footprint nor a rule has its source's own bare board. One
    # that was not checked is of a board with no errors to let be.
    alone = (d if target in "RP" else d.parent / "own") / "bare-drc.json"
    own = errors(alone) if alone.exists() else Counter()
    row |= {"errors": dict(found), "footprints_own": dict(own)}
    fails += [f"{n} errors of {kind}, the footprints alone {own[kind]}"
              for kind, n in sorted(found.items()) if n > own[kind]]  # fmt: skip
    if n := len(report["unconnected_items"]):
        fails.append(f"{n} connections are not made")
    if circuit(board) != given:
        fails.append("the circuit is not the source's")
    off = shape(mechanical(board)["outline"]).symmetric_difference(shape(mech["outline"])).area
    if off > 0.01:
        fails.append(f"the outline is not the target's: {off:.2f} mm² differ")
    if refs := outside(board, given, shape(mech["outline"])):
        fails.append(f"a pad is off the board of {', '.join(refs)}")
    rules = next(s for s in source_said.statements() if isinstance(s, Rules))
    ways = [s for s in canonical(source_said.statements()) if isinstance(s, Way)]
    thin = []
    for m in measured([n for n in board if isinstance(n, list)], ways, source_said.circuit,
                      rules.copper, rules.rise, plating=rules.plating,
                      thickness=Length(round(source_said.thickness * 1e6))):  # fmt: skip
        for r in m.stretches:
            if r.failed or r.neck_failed:
                thin.append(f"{r.stretch}: not measured: {r.failed or r.neck_failed}")
            elif r.neck is not None and r.needs is not None and r.neck < r.needs:
                thin.append(f"{r.stretch}: a neck of {r.neck} where {m.path.current} needs "
                            f"{r.needs}")  # fmt: skip
    row |= {"unmade_by_router": said["unmade"], "checked_by": said["judge"]}
    return {**row, "passes": not fails and not thin, "fails": fails, "thin": thin}


def _judged(job: tuple[str, str]) -> dict:
    """``judge`` in a process of its own: a target's rules are not the next one's."""
    done = subprocess.run([sys.executable, __file__, "row", *job], capture_output=True, text=True)
    if done.returncode:
        raise SystemExit(done.stderr)
    return json.loads(done.stdout)


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("do", choices=("make", "compile", "bare", "judge", "one", "row"))
    parser.add_argument("source", nargs="?", choices=SOURCES)
    parser.add_argument("target", nargs="?", choices=TARGETS)
    a = parser.parse_args()
    if a.do == "one":
        return compile_here(a.source, a.target)
    if a.do == "row":
        return print(json.dumps(judge(a.source, a.target), ensure_ascii=False))
    if a.do == "bare":
        return bare(a.source, a.target)
    if a.do == "make":
        return make_all()
    # Every source's own board before any target.
    jobs = [(s, t) for t in ([a.target] if a.target else TARGETS)
            for s in ([a.source] if a.source else SOURCES)]  # fmt: skip
    with ThreadPoolExecutor(AT_ONCE) as pool:
        if a.do == "compile":
            list(pool.map(compile_one, jobs))
            return None
        rows = list(pool.map(_judged, jobs))
    return write_rows(rows)


def write_rows(rows: list[dict]) -> None:
    """``results.jsonl``: each failure with its one cause, which is put down by hand in
    ``causes.json`` and is not worked out here."""
    causes = json.loads((HERE / "causes.json").read_text())
    for row in rows:
        if row.get("passes") is False:
            row |= causes.get(f"{row['source']} {row['target']}", {})
    (HERE / "results.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))  # fmt: skip


if __name__ == "__main__":
    main()
