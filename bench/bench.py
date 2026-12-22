"""The agent benchmark: make an attempt's starting files, and score what came back.

``python bench/bench.py prepare <task> <arm> <dir>`` writes what an agent starts from.
``python bench/bench.py check <task> <board.kicad_pcb> <dir>`` has KiCad check a
finished board under the task's own rules and writes ``score.json``.
``python bench/bench.py build <task> <dir>`` lays out the board a revision starts from, once
for both arms. ``prepare`` and ``check`` are given it by ``--start <dir>``.
``python bench/bench.py reference <task> <dir>`` scores the board's reference the same way.
``python bench/bench.py pair <task> <one> <other> <dir>`` renders two finished boards as
A and B, in an order drawn at random and kept in ``<dir>.key.json``.
``python bench/bench.py usage <dir>`` adds up the tokens of an attempt's transcripts.
``python bench/bench.py ended <events>`` fails for an attempt that was cut short.

``bench/README.md`` says how an attempt is run and what the score means.
"""

from __future__ import annotations

import argparse
import json
import math
import runpy
import secrets
import shutil
import subprocess
import sys
import tempfile
import tomllib
from collections import Counter, defaultdict
from functools import cache
from pathlib import Path

from shapely import unary_union
from shapely.affinity import translate
from shapely.geometry import LineString, Point

from pkidl import A, Board
from pkidl.edge import _arc, shape
from pkidl.footprint import Placement, footprint_path, pad_at, pads, place
from pkidl.importer import _pad_form, _property, circuit, footprints, mechanical
from pkidl.intent import Path as Way
from pkidl.intent import path as way
from pkidl.kicad import kicad_command
from pkidl.measure import regions
from pkidl.paths import measured
from pkidl.placement import _shape as outline
from pkidl.project import NetClass, write_project
from pkidl.sexpr import Node, find, find_all, parse
from pkidl.units import degC, mm

BENCH = Path(__file__).resolve().parent
ROOT = BENCH.parent
ARMS = ("free", "pkidl")
INPUTS = ("circuit.json", "mechanical.json", "footprints")
TASKS: dict[str, dict] = tomllib.loads((BENCH / "tasks.toml").read_text())
REVISIONS = sorted(name for name, t in TASKS.items() if "revises" in t)
for _name in REVISIONS:  # one has the rules, power and brief of the board it revises
    TASKS[_name] = {**TASKS[TASKS[_name]["revises"]], **TASKS[_name]}
LAYOUTS = BENCH / "revisions"  # <task>/board.py: the board each revision starts from
POINTS = 0.2  # the share of its parts that board may put at a point
# Findings about a footprint library an attempt does not have, and not about its layout.
NOT_LAYOUT = {"lib_footprint_issues", "lib_footprint_mismatch"}
NEAR = 0.001  # millimetres: KiCad saves a position to the nanometre


def source(task: str) -> Path:
    """The directory with *task*'s inputs: its corpus board's, or a revision's own."""
    if task in REVISIONS:
        return Path(_revised(task).name)
    return ROOT / "corpus" / TASKS[task]["board"]


@cache
def _revised(task: str) -> tempfile.TemporaryDirectory:
    """The inputs of the board a revision is of, with what the revision changes in them."""
    t, made = TASKS[task], tempfile.TemporaryDirectory()
    old, new = source(t["revises"]), Path(made.name)
    parts = {p["ref"]: p for p in json.loads((old / "circuit.json").read_text())["parts"]}
    taken = {}  # the corpus board each footprint that is not the old board's own is from
    for ref, part in t["parts"].items():
        parts[ref] = {"ref": ref, **{k: part[k] for k in ("value", "footprint", "pads")}}
        if "from" in part:
            taken[part["footprint"]] = ROOT / "corpus" / part["from"]
    nets = sorted({net for p in parts.values() for net in p["pads"].values()})
    given = {"nets": nets, "parts": sorted(parts.values(), key=lambda p: p["ref"])}
    (new / "circuit.json").write_text(json.dumps(given, indent=1))

    def moved(at: list[float]) -> list[float]:
        low, high = t["moves"]["x"]
        return [round(at[0] + t["moves"]["by"], 6), *at[1:]] if low <= at[0] <= high else at

    mech = json.loads((old / "mechanical.json").read_text())
    for item in mech["outline"]:
        item.update({k: moved(at) for k, at in item.items() if k != "type"})
    for hole in mech["holes"]:
        hole.update(at=moved(hole["at"]), drills=[moved(d) for d in hole["drills"]])
    (new / "mechanical.json").write_text(json.dumps(mech, indent=1))
    for name in {p["footprint"] for p in [*parts.values(), *mech["holes"]]}:
        there = new / "footprints" / footprint_path(name)
        there.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(taken.get(name, old) / "footprints" / footprint_path(name), there)
    return made


def project(task: str, path: Path) -> Path:
    """The task's rules as a KiCad project: the ones an agent starts with, and the ones
    its board is checked under whatever became of its own copy."""
    r = TASKS[task]["rules"]
    return write_project(
        path,
        netclasses=[NetClass("Default", r["clearance"], r["track"])],
        members={},
        rules={"min_clearance": r["clearance"], "min_track_width": r["track"],
               "min_copper_edge_clearance": r["edge"]},
        severities={},
    )  # fmt: skip


def start(task: str) -> Board:
    """The board an agent starts from: its outline and holes, and every other part in
    rows to the right of it, on no copper."""
    board = Board.from_inputs(source(task))
    assert board.extent is not None
    _, top, right, bottom = board.extent
    x, y, column = right + 15.0, top, 0.0
    for part in board.circuit.parts():
        lib = board.library[part.footprint]
        nets = {pin.number: pin.net.name for pin in part.pins() if pin.net is not None}
        if (held := board.held.get(part.ref)) is not None:  # a hole on a net: it is fixed
            where = (held.x.mm, held.y.mm, held.rot, held.back)
        else:
            # Apart by their outlines, so that no two of them are an error together: the
            # errors of this board are let be on the finished one.
            x0, y0, x1, y1 = (side / 1_000_000 for side in outline(lib).box)
            if y > top and y + y1 - y0 > max(bottom, top + 60):
                x, y, column = x + column, top, 0.0
            where = (round(x - x0, 3), round(y - y0, 3), 0.0, False)
            y, column = y + y1 - y0 + 3, max(column, x1 - x0 + 3)
        board.footprint(place(lib, Placement(part.footprint, part.ref, part.value, *where,
                                             nets=nets)))  # fmt: skip
    return board


def _inputs(task: str, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    for name in INPUTS:
        there = source(task) / name
        if there.is_dir():
            shutil.copytree(there, out / name, dirs_exist_ok=True)
        else:
            shutil.copy(there, out / name)


def build(task: str, out: Path) -> None:
    """Lay out the board a revision starts from into *out*, by its ``board.py`` and the
    inputs from before the revision. ``board.py`` is copied there last, once the board
    passes every gate of the task it is a finished board of."""
    file, was = LAYOUTS / task / "board.py", TASKS[task]["revises"]
    if not file.is_file():
        raise SystemExit(f"{task} has no board to start from: {file} is not written")
    _inputs(was, out / "inputs")
    copy = shutil.copy(file, out / "inputs")
    runpy.run_path(str(copy))["board"].build(out, "start")
    drc(out / "start.kicad_pcb")  # fills its pours
    found = check(was, out / "start.kicad_pcb", out / "check")
    if not found["passes"]:
        raise SystemExit("\n".join([f"{file} is not a finished {was}:", *found["fails"]]))
    shutil.copy(file, out)


def prepare(task: str, arm: str, out: Path, layout: Path | None = None) -> None:
    """Write what an agent of *arm* starts from into *out*, which must not be there. The
    two arms differ in the guide and the lines of the prompt that name it alone, and in a
    revision, which starts from the *layout* that ``build`` made, in its ``board.py``."""
    if arm not in ARMS:
        raise ValueError(f"arm {arm!r} is not one of {', '.join(ARMS)}")
    if (task in REVISIONS) != (layout is not None):
        raise ValueError("a revision starts from a layout, and nothing else does")
    out.mkdir(parents=True)
    _inputs(task, out)
    if layout is None:
        start(task).write(out / "start.kicad_pcb")
        project(task, out / "start.kicad_pro")
    else:
        for name in ("start.kicad_pcb", "start.kicad_pro", *["board.py"][: arm == "pkidl"]):
            shutil.copy(layout / name, out)
    # The free agent is not told of pkidl, and every file it wrote names it as the writer.
    for path in [out / "start.kicad_pcb", *(out / "footprints").rglob("*.kicad_mod")]:
        path.write_text(path.read_text().replace('(generator "pkidl")', '(generator "pcbnew")'))
    r = TASKS[task]["rules"]
    head = "prompt.md" if layout is None else "prompt-revision.md"
    text = (BENCH / head).read_text() + "\n" + (BENCH / "prompt-tools.md").read_text()
    text = text.replace("{brief}", TASKS[task]["brief"].strip())
    text = text.replace("{changes}", TASKS[task].get("changes", "").strip())
    text = text.replace("{rules}", f"tracks at least {r['track']} mm wide, {r['clearance']} mm "
                        f"between copper of two nets, copper {r['edge']} mm from the "
                        "board's edge")  # fmt: skip
    if arm == "pkidl":
        text += "\n" + (BENCH / "prompt-pkidl.md").read_text()
        shutil.copy(BENCH / "pkidl-guide.md", out / "pkidl-guide.md")
    (out / "TASK.md").write_text(text)


def _moved(board: Node, task: str) -> list[str]:
    """What of the outline and the holes is not as the task gave it."""
    given = json.loads((source(task) / "mechanical.json").read_text())
    has = mechanical(board)
    out = []
    try:
        off = shape(has["outline"]).symmetric_difference(shape(given["outline"])).area
        if off > 0.01:
            out.append(f"the outline is not the one given: {off:.2f} mm² differ")
    except ValueError as e:
        out.append(f"the outline cannot be read: {e}")
    for hole in given["holes"]:
        if not any(math.dist(h["at"], hole["at"]) <= NEAR and h["footprint"] == hole["footprint"]
                   for h in has["holes"]):  # fmt: skip
            out.append(f"the hole {hole['ref']} is not at {hole['at']}")
    return out


def _altered(board: Node, task: str) -> list[str]:
    """What of the circuit and its footprints is not as the task gave it."""
    given = json.loads((source(task) / "circuit.json").read_text())
    has = circuit(board)
    want = {p["ref"]: p for p in given["parts"]}
    got = {p["ref"]: p for p in has["parts"]}
    out = [f"{ref} is not on the board" for ref in sorted(want.keys() - got.keys())]
    out += [f"{ref} is not a part of the circuit" for ref in sorted(got.keys() - want.keys())]
    for ref in sorted(want.keys() & got.keys()):
        out += [f"{ref}: its {key} are not the ones given" if key == "pads"
                else f"{ref}: its {key} is not the one given"
                for key in ("footprint", "pads") if want[ref][key] != got[ref][key]]  # fmt: skip
    for name, lib in footprints(board)[0].items():
        path = source(task) / "footprints" / footprint_path(name)
        if path.is_file() and _pad_form(lib) != _pad_form(parse(path.read_text())):
            out.append(f"the pads of {name} were changed")
    return out


def _outside(board: Node, task: str) -> list[str]:
    """Each part of the circuit with a pad outside the outline, which KiCad's check does
    not mind."""
    given = json.loads((source(task) / "mechanical.json").read_text())
    refs = {p["ref"] for p in json.loads((source(task) / "circuit.json").read_text())["parts"]}
    inside = shape(given["outline"])
    out = []
    for fp in find_all(board, "footprint"):
        ref = next((str(p[2]) for p in find_all(fp, "property") if p[1] == "Reference"), "")
        if ref in refs and not all(inside.covers(Point(pad_at(fp, p))) for p in pads(fp)):
            out.append(f"{ref} is not on the board: a pad of it is outside the outline")
    return sorted(out)


def errors(report: dict) -> Counter[str]:
    """How many errors of each kind KiCad's report has, of the layout."""
    return Counter(v["type"] for v in report["violations"]
                   if v["severity"] == "error" and v["type"] not in NOT_LAYOUT)  # fmt: skip


def gates(task: str, board: Node, report: dict, own: dict) -> list[str]:
    """Why a finished *board* fails, a line each: nothing where it passes. *report* is
    KiCad's of it, and *own* KiCad's of the board it started from, which has the errors
    the footprints have by themselves: so many of each kind are let be."""
    out = _altered(board, task) + _moved(board, task) + _outside(board, task)
    let = errors(own)
    for kind, n in sorted(errors(report).items()):
        if n > let[kind]:
            had = f", where the footprints alone have {let[kind]}" if let[kind] else ""
            out.append(f"{n} DRC errors of {kind}{had}")
    if n := len(report.get("unconnected_items", [])):
        out.append(f"{n} connections are not made")
    return out


def _ways(task: str, board: Board) -> list[Way]:
    refs = {p.ref for p in board.circuit.parts()}
    return [way(*(board[s] if s in refs else s for s in w["stops"]), current=w["amps"] * A)
            for w in TASKS[task]["power"]]  # fmt: skip


def power(task: str, board: Node) -> list[dict]:
    """The copper each current of the task has on a finished *board*: the neck of each
    stretch, the least width to cut to part its ends, and the width of track the current
    needs in 1 oz copper to warm by 20 °C. It fails nothing."""
    given = Board.from_inputs(source(task))
    items = [node for node in board if isinstance(node, list)]
    found = measured(items, _ways(task, given), given.circuit, 0.035 * mm, 20 * degC)
    return [{"stretch": str(r.stretch),
             "neck_mm": None if r.neck is None else r.neck.mm,
             "needs_mm": None if r.needs is None else r.needs.mm,
             "said": str(r)}
            for m in found for r in m.stretches]  # fmt: skip


def _line(item: Node) -> LineString:
    """The middle line of a track, straight or an arc."""
    points = []
    for key in ("start", "mid", "end"):
        if (at := find(item, key)) is not None:
            points.append((float(at[1]), float(at[2])))
    return LineString(_arc(*points) if len(points) == 3 else points)


def numbers(board: Node, report: dict) -> dict:
    """What is counted of any board, and fails nothing."""
    tracks = [_line(item) for item in (*find_all(board, "segment"), *find_all(board, "arc"))]
    pours = regions(board)
    return {
        "track_mm": round(sum(line.length for line in tracks), 1),
        "tracks": len(tracks),
        "vias": len(find_all(board, "via")),
        "poured_nets": sorted(pours),
        "split_pours": sorted(net for net, r in pours.items() if r.count > 1),
        "warnings": dict(Counter(v["type"] for v in report["violations"]
                                 if v["severity"] == "warning" and v["type"] not in NOT_LAYOUT)),
    }  # fmt: skip


def _poses(board: Node) -> dict[str, tuple[float, float, float, bool]]:
    """Where each part is, by reference: its point, its turn and whether it is on the back."""
    out = {}
    for fp in find_all(board, "footprint"):
        at, layer = find(fp, "at"), find(fp, "layer")
        assert at is not None and layer is not None
        turn = float(at[3]) if len(at) > 3 else 0.0
        out[_property(fp, "Reference")] = (float(at[1]), float(at[2]), turn, layer[1] == "B.Cu")
    return out


def _copper(board: Node, dx: float, dy: float) -> tuple[dict, dict[str, Counter]]:
    """The middle lines of each net's tracks, by layer and width, and its vias, all moved
    by (*dx*, *dy*)."""
    lines, vias = defaultdict(lambda: defaultdict(list)), defaultdict(Counter)
    for item in (*find_all(board, "segment"), *find_all(board, "arc"), *find_all(board, "via")):
        said = {str(n[0]): n[1:] for n in item if isinstance(n, list)}
        net = str(said["net"][-1])
        if item[0] == "via":
            x, y = (float(v) + by for v, by in zip(said["at"], (dx, dy), strict=False))
            vias[net][round(x, 3), round(y, 3), float(said["size"][0])] += 1
        else:
            on = str(said["layer"][0]), float(said["width"][0])
            lines[net][on].append(translate(_line(item), dx, dy))
    return {net: {on: unary_union(ls) for on, ls in by.items()} for net, by in lines.items()}, vias


def differences(was: Node, now: Node, refs: set[str], *, shifted: bool = True) -> dict:
    """What *now* has otherwise than *was*, of the parts *refs* and of all the copper but
    its pours. Where more than half those parts went the same way by the same amount, the
    board was *shifted*: that is said once, and everything is compared from there."""
    a, b = _poses(was), _poses(now)
    both = sorted(a.keys() & b.keys() & refs)
    went = Counter((round(b[r][0] - a[r][0], 2), round(b[r][1] - a[r][1], 2)) for r in both)
    shift, by = went.most_common(1)[0] if went and shifted else ((0.0, 0.0), 0)
    dx, dy = shift if by * 2 > len(both) else (0.0, 0.0)
    moved = []
    for ref in both:
        (x0, y0, turn0, back0), (x1, y1, turn1, back1) = a[ref], b[ref]
        far, turned = math.dist((x0 + dx, y0 + dy), (x1, y1)), (turn1 - turn0) % 360
        if far > 0.01 or min(turned, 360 - turned) > 0.01 or back0 != back1:
            moved.append({"ref": ref, "mm": round(far, 2), "turned": round(turned, 2),
                          "flipped": back0 != back1})  # fmt: skip
    (lines0, vias0), (lines1, vias1) = _copper(was, dx, dy), _copper(now, 0, 0)
    nets, sums = {}, Counter()
    for net in sorted(lines0.keys() | lines1.keys() | vias0.keys() | vias1.keys()):
        old, new, none = lines0.get(net, {}), lines1.get(net, {}), LineString()
        track = sum(g.length for g in (*old.values(), *new.values()))
        other = sum(one[on].difference(two.get(on, none).buffer(0.005)).length
                    for one, two in ((old, new), (new, old)) for on in one)  # fmt: skip
        v0, v1 = vias0.get(net, Counter()), vias1.get(net, Counter())
        vias, others = v0.total() + v1.total(), ((v0 - v1) + (v1 - v0)).total()
        sums.update(track=track, other=other, vias=vias, others=others)
        if round(other, 2) or others:
            nets[net] = {"track": round(other / (track or 1), 2),
                         "vias": round(others / (vias or 1), 2)}  # fmt: skip
    return {"shift_mm": [dx, dy], "compared": len(both), "moved": moved,
            "track": round(sums["other"] / (sums["track"] or 1), 3),
            "vias": round(sums["others"] / (sums["vias"] or 1), 3), "nets": nets}  # fmt: skip


def disturbed(task: str, was: Node, now: Node) -> dict:
    """What a finished revision has otherwise than the board it started from: of the parts
    its changes do not name and nothing fixes."""
    given, mech = (json.loads((source(task) / f).read_text()) for f in INPUTS[:2])
    refs = {p["ref"] for p in given["parts"]} - {h["ref"] for h in mech["holes"]}
    return differences(was, now, refs - TASKS[task]["parts"].keys())


def _zones(board: Node) -> Counter:
    """Each zone by its net, its layer and its corners, however it is filled."""
    out: Counter = Counter()
    for zone in find_all(board, "zone"):
        net, on, outline = (find(zone, k) for k in ("net", "layer", "polygon"))
        pts = find(outline or [], "pts") or []
        corners = tuple((round(float(x), 3), round(float(y), 3)) for _, x, y in find_all(pts, "xy"))
        out[str(net and net[-1]), str(on and on[-1]), corners] += 1
    return out


def rebuilt(submitted: Node, again: Node) -> dict:
    """Whether a finished board is the one its ``board.py`` builds: what is not the same of
    its parts, its tracks and vias, and its zones."""
    a, b = _poses(submitted), _poses(again)
    found = differences(submitted, again, a.keys() & b.keys(), shifted=False)
    za, zb = _zones(submitted), _zones(again)
    out = {"parts": sorted((a.keys() ^ b.keys()) | {m["ref"] for m in found["moved"]}),
           "track": found["track"], "vias": found["vias"],
           "zones": ((za - zb) + (zb - za)).total()}  # fmt: skip
    return {"same": not any(out.values()), **out}


def language(file: Path, *, run: Path | None = None, route: bool = True, limit: float = 900
             ) -> tuple[dict, Node | None]:  # fmt: skip
    """How *file* says its board, by ``points.py``, and the last board it builds. It is run
    in a copy of its directory, *run* or a temporary one, to its end, or without *route*
    only as far as its first build. Where it builds none, the first says why it is not
    counted."""
    if not file.is_file():
        return {"not_counted": f"there is no {file.name}"}, None
    with tempfile.TemporaryDirectory() as tmp:
        work, out, log = run or Path(tmp) / "work", Path(tmp) / "points.json", Path(tmp) / "log"
        shutil.copytree(file.parent, work, symlinks=True, dirs_exist_ok=True)
        why, board = "", None
        cmd = [sys.executable, BENCH / "points.py", work / file.name, out, *["--dry"][: not route]]
        with log.open("w") as said:
            # Into a file: a router it leaves running would hold a pipe open.
            try:
                done = subprocess.run(cmd, cwd=work, stdin=subprocess.DEVNULL, stdout=said,
                                      stderr=subprocess.STDOUT, timeout=limit)  # fmt: skip
                if done.returncode:
                    last = log.read_text(errors="replace").strip().splitlines()[-1:]
                    why = f"it ended with {done.returncode}: {''.join(last)}"
            except subprocess.TimeoutExpired:
                why = f"it was stopped after {limit:g} s"
        try:
            found = json.loads(out.read_text())
        except (OSError, ValueError):
            return {"not_counted": why or "it builds no board"}, None
        if (wrote := found.pop("wrote")) and (work / wrote).is_file():
            board = parse((work / wrote).read_text())
    return {**found, **({"then": why} if why else {})}, board


def not_language(counts: dict) -> list[str]:
    """Why a board file, by its *counts*, is no start for a revision: both arms would make
    the same change by hand."""
    if "not_counted" in counts:
        return [f"it is not counted: {counts['not_counted']}"]
    out = []
    if not counts["says"].get("route"):
        out.append("it does not say route()")
    if counts["tracks"]:
        out.append(f"it draws {counts['tracks']} tracks by coordinates")
    if counts["at_a_point"] > POINTS * counts["parts"]:
        out.append(f"it puts {counts['at_a_point']} of its {counts['parts']} parts at a point, "
                   f"and may {int(POINTS * counts['parts'])}")  # fmt: skip
    return out


def score(task: str, board: Node, report: dict, own: dict) -> dict:
    why = gates(task, board, report, own)
    has = power(task, board)
    thin = [r["stretch"] for r in has if (r["neck_mm"] or 0) < (r["needs_mm"] or 0)]
    return {"task": task, "passes": not why, "fails": why, "power": has, "thin": thin,
            **numbers(board, report)}  # fmt: skip


def drc(board: Path, *, refill: bool = True) -> dict:
    """KiCad's report on *board*, whose pours it fills and saves first."""
    cmd = kicad_command()
    if cmd is None:
        raise SystemExit("KiCad's command line is not found; set $KICAD_CLI")
    report = board.with_name(f"{board.stem}-drc.json")
    fill = ["--refill-zones", "--save-board"] if refill else []
    subprocess.run([*cmd, "pcb", "drc", *fill, "--severity-all", "--format", "json",
                    "-o", str(report), str(board)], check=True, timeout=1800)  # fmt: skip
    return json.loads(report.read_text())


def check(task: str, board: Path, out: Path, *, refill: bool = True,
          layout: Path | None = None, file: Path | None = None,
          run: Path | None = None) -> dict:  # fmt: skip
    """Score the finished *board* into *out*, as ``score.json``: a copy of it, under the
    task's rules and no others. A revision is compared with the *layout* it started from,
    and *file*, its board file, is run again, in *run*: how it says the board is counted,
    and what it builds is compared with the board."""
    out.mkdir(parents=True, exist_ok=True)
    start(task).write(out / "start.kicad_pcb")
    project(task, out / "start.kicad_pro")
    if board.is_file():
        shutil.copy(board, out / "finished.kicad_pcb")
        project(task, out / "finished.kicad_pro")
        own = drc(out / "start.kicad_pcb")
        report = drc(out / "finished.kicad_pcb", refill=refill)
        done = parse((out / "finished.kicad_pcb").read_text())
        found = score(task, done, report, own)
        if layout is not None:
            was = parse((layout / "start.kicad_pcb").read_text())
            found["disturbed"] = disturbed(task, was, done)
    else:
        found = {"task": task, "passes": False, "fails": ["no board was written"]}
    if file is not None:
        found["language"], again = language(file, run=run)
        if again is None:
            found["rebuilt"] = {"same": False, "why": "it built no board here"}
        elif board.is_file():
            found["rebuilt"] = rebuilt(parse(board.read_text()), again)
    (out / "score.json").write_text(json.dumps(found, indent=2, ensure_ascii=False) + "\n")
    return found


VIEWS = {
    "top.png": ["render", "--side", "top", "--width", "1600", "--height", "1200"],
    "bottom.png": ["render", "--side", "bottom", "--width", "1600", "--height", "1200"],
    "front-copper.svg": ["export", "svg", "--mode-single", "--page-size-mode", "2",
                         "--exclude-drawing-sheet", "--layers", "F.Cu,F.Mask,Edge.Cuts"],
    "back-copper.svg": ["export", "svg", "--mode-single", "--page-size-mode", "2",
                        "--exclude-drawing-sheet", "--layers", "B.Cu,B.Mask,Edge.Cuts"],
}  # fmt: skip


def pair(one: Path, other: Path, out: Path) -> None:
    """Render two finished boards as A and B, whose order nobody is told: it is in
    ``<out>.key.json``, to be opened once a choice is written down."""
    cmd = kicad_command()
    if cmd is None:
        raise SystemExit("KiCad's command line is not found; set $KICAD_CLI")
    boards = [one, other]
    if secrets.randbelow(2):
        boards.reverse()
    for name, board in zip("AB", boards, strict=True):
        (out / name).mkdir(parents=True)
        for view, how in VIEWS.items():
            subprocess.run([*cmd, "pcb", *how, "-o", str(out / name / view), str(board)],
                           check=True, capture_output=True)  # fmt: skip
    key = {name: str(board) for name, board in zip("AB", boards, strict=True)}
    out.with_name(out.name + ".key.json").write_text(json.dumps(key, indent=2) + "\n")


def usage(claude: Path) -> dict[str, int]:
    """The tokens of each kind an attempt used, from the transcripts Claude Code left in
    *claude*. A reply is written there in several lines, each with the usage of the whole
    reply so far, so the last line of each is the one counted."""
    replies: dict[str, dict] = {}
    for path in sorted(claude.rglob("*.jsonl")):
        for line in path.read_text().splitlines():
            message = json.loads(line).get("message")
            if isinstance(message, dict) and message.get("usage") and message.get("id"):
                replies[message["id"]] = message["usage"]
    kinds = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens",
             "output_tokens")  # fmt: skip
    total = {kind: sum(u.get(kind) or 0 for u in replies.values()) for kind in kinds}
    return {"replies": len(replies), **total}


def ended(events: Path) -> bool:
    """Whether an attempt came to an end of its own, by the events ``claude -p`` wrote:
    not where it was stopped, or ran out of usage."""
    for line in reversed(events.read_text().splitlines()):
        try:
            event = json.loads(line)
        except ValueError:  # cut off as it was written
            continue
        if event.get("type") == "result":
            return not event.get("is_error")
    return False


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    sub = parser.add_subparsers(dest="do", required=True)
    for do, names in (("prepare", ("arm", "out")), ("check", ("board", "out")),
                      ("build", ("out",)),
                      ("reference", ("out",)), ("pair", ("one", "other", "out"))):  # fmt: skip
        p = sub.add_parser(do)
        old = sorted(TASKS.keys() - set(REVISIONS))
        p.add_argument("task", choices={"build": REVISIONS, "reference": old}.get(do, TASKS))
        for name in names:
            if name == "arm":
                p.add_argument(name, choices=ARMS)
            else:
                p.add_argument(name, type=Path)
        if do in ("prepare", "check"):
            p.add_argument("--start", type=Path, help="what build made, for a revision")
        if do == "check":
            p.add_argument("--file", type=Path, help="the board file, to run again")
            p.add_argument("--run", type=Path, help="where to run it: a copy goes there")
    sub.add_parser("usage").add_argument("claude", type=Path)
    sub.add_parser("ended").add_argument("events", type=Path)
    a = parser.parse_args(argv)
    if a.do == "ended":
        return 0 if ended(a.events) else 1
    if a.do == "usage":
        print(json.dumps(usage(a.claude), indent=2))
        return 0
    if a.do == "build":
        build(a.task, a.out)
        return 0
    if a.do == "prepare":
        prepare(a.task, a.arm, a.out, a.start)
        return 0
    if a.do == "pair":
        pair(a.one, a.other, a.out)
        return 0
    if a.do == "reference":
        # KiCad does not finish filling some references: they are read as saved.
        found = check(a.task, source(a.task) / "reference.kicad_pcb", a.out,
                      refill=TASKS[a.task].get("refill", True))  # fmt: skip
    else:
        found = check(a.task, a.board, a.out, layout=a.start, file=a.file, run=a.run)
    print(json.dumps(found, indent=2, ensure_ascii=False))
    return 0  # it was scored: whether it passes is in the score


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
