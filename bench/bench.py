"""The agent benchmark: what an attempt starts from, and the score of what came back.
``bench/run.py`` runs it, these in the container with KiCad:

``check <task> <board.kicad_pcb> <dir>`` has KiCad check a finished board under the task's
own rules and writes ``score.json``.
``build <task> <dir>`` lays out the board a revision starts from, once for every arm.
``views <task> <dir> <board>...`` renders finished boards without saying whose they are.
``reference <task> <dir>`` scores the board's reference, by hand.

``bench/README.md`` says how an attempt is run and what the score means.
"""

from __future__ import annotations

import argparse
import importlib
import json
import math
import os
import runpy
import secrets
import shutil
import subprocess
import sys
import tempfile
import tomllib
from collections import Counter, defaultdict
from collections.abc import Collection
from functools import cache
from pathlib import Path

import compiler
import targets
import wanted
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
from pkidl.paths import measured, needed
from pkidl.placement import _shape as outline
from pkidl.project import NetClass, write_project
from pkidl.sexpr import Node, dumps, find, find_all, parse
from pkidl.units import degC, mm

BENCH = Path(__file__).resolve().parent
ROOT = BENCH.parent
ARMS = ("free", "advice", "pkidl")  # each has what the one before it has, and one thing more
WORDS = "words"  # an arm by itself, run only where it is named: a revision, by changes in words
SOURCE = "source"  # and a board for another target, by its source
NEEDS = "needs"  # or by a list of its needs and no source: the third arm there is "free"
NAMED = (*ARMS, WORDS, SOURCE, NEEDS)
COMPILED = {SOURCE: "board.py", NEEDS: targets.LIST}  # what each of the two hands in with its board
TOOL = ROOT / "experiments" / "topology" / "write.py"  # what that arm has, as ``words``
CHANGES = "changes.change"  # and the file it is to leave
INPUTS = ("circuit.json", "mechanical.json", "footprints")
TASKS: dict[str, dict] = tomllib.loads((BENCH / "tasks.toml").read_text())
REVISIONS = sorted(name for name, t in TASKS.items() if "revises" in t)


def _filled(task: dict) -> dict:
    """*task* with the figure of each of its ``currents`` where its name is."""
    named = task.get("currents", {})
    power = [{**w, "amps": named.get(w["amps"], w["amps"])} for w in task["power"]]
    words = {key: task[key] for key in ("brief", "changes") if key in task}
    for name, amps in named.items():
        words = {key: text.replace(f"{{{name}}}", f"{amps:g}") for key, text in words.items()}
    return {**task, **words, "power": power}


for _name in sorted(TASKS, key=lambda name: name in REVISIONS):
    # A revision has the rules, power and brief of the board it revises, which comes first.
    TASKS[_name] = _filled({**TASKS.get(TASKS[_name].get("revises", ""), {}), **TASKS[_name]})
# A board for another target, and the board that each was, whose name ends in -before.
RETARGETED = targets.tasks()
TASKS |= {name: _filled(t) for name, t in RETARGETED.items()}
RETARGETS = [name for name, t in RETARGETED.items() if "target" in t]
BEFORE = [name for name in RETARGETED if name not in RETARGETS]
BOARDS = sorted(TASKS.keys() - {*REVISIONS, *RETARGETED})
BUILT = {*REVISIONS, *(TASKS[name]["before"] for name in BEFORE)}  # start from a finished board
LAYOUTS = BENCH / "revisions"  # <task>/board.py: the board each revision starts from
POINTS = 0.2  # the share of its parts that board may put at a point
# Findings about a footprint library an attempt does not have, and not about its layout.
NOT_LAYOUT = {"lib_footprint_issues", "lib_footprint_mismatch"}
OUNCE, RISE = 0.035 * mm, 20 * degC  # what the width of a current is reckoned for
NEAR = 0.001  # millimetres: KiCad saves a position to the nanometre


def source(task: str) -> Path:
    """The directory with *task*'s inputs: its corpus board's, or those of what it asks for."""
    if task in REVISIONS:
        return Path(_revised(task).name)
    if task in RETARGETS:
        return targets.inputs(TASKS[task]["source"], TASKS[task]["target"])
    if task in BEFORE:
        return targets.was(TASKS[TASKS[task]["before"]]["source"])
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

    axis = 0 if "x" in t["moves"] else 1
    low, high = t["moves"]["xy"[axis]]

    def moved(at: list[float]) -> list[float]:
        by = t["moves"]["by"] if low <= at[axis] <= high else 0
        return [round(v + by * (i == axis), 6) for i, v in enumerate(at)]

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


def start(task: str, only: Collection[str] | None = None) -> Board:
    """The board an agent starts from: its outline and holes, and every other part, or
    those named in *only*, in rows to the right of it, on no copper."""
    board = Board.from_inputs(source(task))
    assert board.extent is not None
    _, top, right, bottom = board.extent
    x, y, column = right + 15.0, top, 0.0
    for part in board.circuit.parts():
        lib = board.library[part.footprint]
        nets = {pin.number: pin.net.name for pin in part.pins() if pin.net is not None}
        if (held := board.held.get(part.ref)) is not None:  # a hole on a net: it is fixed
            where = (held.x.mm, held.y.mm, held.rot, held.back)
        elif only is not None and part.ref not in only:
            continue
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


def updated(task: str, was: Node) -> Node:
    """The board *was* as KiCad's own update from a changed circuit leaves it, with the new
    outline drawn: each part that is as it was and all the copper in place, each part that
    changed at the place of the old one, and the new parts beside the board."""
    parts, stay = TASKS[task].get("parts", {}), []
    old = {_property(fp, "Reference"): fp for fp in find_all(was, "footprint")}
    new = start(task, only=parts.keys() - old.keys())
    holes = {f.footprint for f in new.fixed}
    for node in was:
        kind = str(node[0]) if isinstance(node, list) else ""
        if kind.startswith("gr_") and (find(node, "layer") or [0, ""])[1] == "Edge.Cuts":
            continue
        if kind == "footprint" and (node[1] in holes or _property(node, "Reference") in parts):
            continue
        stay.append(node)
    for ref in parts.keys() & old.keys():
        part, (x, y, rot, back) = new[ref], _pose(old[ref])
        nets = {pin.number: pin.net.name for pin in part.pins() if pin.net is not None}
        new.footprint(place(new.library[part.footprint],
                            Placement(part.footprint, ref, part.value, x, y, rot, back,
                                      nets=nets)))  # fmt: skip
    return [*stay, *new.items]


def build(task: str, out: Path) -> None:
    """Lay out the board a revision starts from into *out*, by its ``board.py``, the
    ``layout.json`` beside it where it has one, and the inputs from before the revision:
    ``before.*``. ``start.*`` is that board ``updated``. ``board.py`` is copied there last,
    once the board passes every gate of the task it is a finished board of, with copper
    enough for each current: a fault it had would be every arm's to mend. The currents a
    revision does not change are among those. A board for another target starts from what its
    source compiles to for the board it was."""
    if task in RETARGETS:
        was, file = f"{task}-before", targets.SOLVER / "sources" / f"{TASKS[task]['source']}.py"
        _inputs(was, out / "inputs")
        shutil.copy(file, out / "inputs" / "board.py")
        # The clock is not to decide which board the arm without the source is given.
        limit = 4 * compiler.LIMIT
        said = compiler.run(out / "inputs" / "board.py", out / "inputs", out / "made", limit=limit)
        if not (out / "made" / "built.kicad_pcb").exists():
            raise SystemExit("\n".join([f"{file}:", *compiler.told(said, limit)]))
        for one in (out / "made").iterdir():
            text = one.read_text()
            if one.suffix != ".kicad_pcb":
                text = text.replace("built.kicad_", "before.kicad_")
            (out / f"before{one.suffix}").write_text(text)
    else:
        file, was = LAYOUTS / task / "board.py", TASKS[task]["revises"]
        _inputs(was, out / "inputs")
        for one in file.parent.iterdir():
            shutil.copy(one, out / "inputs")
        runpy.run_path(str(out / "inputs" / "board.py"))["board"].build(out, "before")
    drc(out / "before.kicad_pcb")  # fills its pours
    found = check(was, out / "before.kicad_pcb", out / "check")
    if not found["passes"]:
        raise SystemExit("\n".join([f"{file} is not a finished {was}:", *found["fails"]]))
    if found["thin"]:
        rows = [r for r in found["power"] if r["stretch"] in found["thin"]]
        thin = [f"{r['stretch']}: a neck of {r['neck_mm'] or 0:g} mm, where it needs "
                f"{r['needs_mm']:g} mm" for r in rows]  # fmt: skip
        raise SystemExit("\n".join([f"{file} has too little copper for its currents:", *thin]))
    (out / "start.kicad_pcb").write_text(
        dumps(updated(task, parse((out / "before.kicad_pcb").read_text()))) + "\n"
    )
    for kind in ("kicad_pro", "kicad_dru"):
        if (one := out / f"before.{kind}").exists():
            # A comment in the rules says whose build wrote them, which not every arm is told.
            lines = [line for line in one.read_text().splitlines() if "pkidl" not in line]
            one.write_text("\n".join(lines) + "\n")
            (out / f"start.{kind}").write_text(one.read_text().replace("before.", "start."))
    drc(out / "start.kicad_pcb")
    for one in (out / "inputs" / "layout.json", file) if task in REVISIONS else ():
        if one.exists():
            shutil.copy(one, out)


def _held_to(task: str) -> str:
    """The width of copper each current of the task needs, in words."""
    said = []
    for amps in sorted({w["amps"] for w in TASKS[task]["power"]}):
        width = needed(amps * A, RISE, OUNCE).mm
        enough = width <= TASKS[task]["rules"]["track"]
        said.append(("any track the rules allow" if enough else f"{width:.2f} mm")
                    + f" for {amps:g} A")  # fmt: skip
    return ", ".join(said)


def _starts(task: str, out: Path, layout: Path | None, more: Collection[str] = ()) -> None:
    """The board an arm starts from: with nothing placed, or what ``build`` made in *layout*,
    and what else of that is in *more*."""
    if layout is None:
        start(task).write(out / "start.kicad_pcb")
        project(task, out / "start.kicad_pro")
    else:
        given = [f"{name}.{kind}" for name in ("before", "start")
                 for kind in ("kicad_pcb", "kicad_pro", "kicad_dru")]  # fmt: skip
        for name in [*given, *more]:
            if (layout / name).exists():
                shutil.copy(layout / name, out)
    _unsigned(out)


def _unsigned(out: Path) -> None:
    """Only one arm is told of pkidl, and every file it wrote names it as the writer."""
    for path in out.rglob("*.kicad_*"):
        path.write_text(path.read_text().replace('(generator "pkidl")', '(generator "pcbnew")'))


def _page(task: str, head: str) -> str:
    """What every arm is told of *task*, in the words of *head*."""
    t, r = TASKS[task], TASKS[task]["rules"]
    text = (BENCH / head).read_text()
    for key in ("brief", "changes", "wanted"):
        text = text.replace(f"{{{key}}}", t.get(key, "").strip())
    text = text.replace("{points}", targets.listed(t.get("points", [])))
    text = text.replace("{widths}", _held_to(task))
    return text.replace("{rules}", f"tracks at least {r['track']} mm wide, {r['clearance']} mm "
                        f"between copper of two nets, copper {r['edge']} mm from the "
                        "board's edge")  # fmt: skip


def _retarget(task: str, arm: str, out: Path, layout: Path | None) -> None:
    """What an arm starts from that is to make a board for another target: ``free`` from the
    finished board, where there is one, ``source`` from the board's source and its guide, and
    ``needs`` from its own guide alone."""
    _inputs(task, out)
    text = _page(task, "prompt-retarget.md")
    if arm == SOURCE:
        here = "source"
        t = TASKS[task]
        (out / "board.py").write_text(targets.board_file(t["source"], t["target"]))
        shutil.copy(BENCH / targets.GUIDE, out)
        _unsigned(out)
    elif arm == NEEDS:
        here = "needs"
        shutil.copy(BENCH / targets.LIST_GUIDE, out)
        _unsigned(out)
    else:
        here = "unplaced" if layout is None else "finished"
        _starts(task, out, layout)
    text = text.replace("{here}", (BENCH / f"prompt-retarget-{here}.md").read_text().strip())
    text += "\n" + (BENCH / "prompt-tools.md").read_text()
    if arm in COMPILED:
        text += "\n" + (BENCH / f"prompt-{arm}.md").read_text()
    (out / "TASK.md").write_text(text)


def prepare(task: str, arm: str, out: Path, layout: Path | None = None) -> None:
    """Write what an agent of *arm* starts from into *out*, which must not be there. An
    arm's prompt is the one before's with more at its end: ``advice.md``, and then what
    names pkidl. The last has the guide too, and in a revision, which starts from the
    *layout* that ``build`` made, its ``board.py`` and ``layout.json``. ``words`` has what
    ``free`` has, and its own prompt and guide. For another target there are three arms, and one
    page that all have (``_retarget``)."""
    if arm not in NAMED:
        raise ValueError(f"arm {arm!r} is not one of {', '.join(NAMED)}")
    if (arm in COMPILED and task not in RETARGETS) or (
            task in RETARGETS and arm not in ("free", *COMPILED)):  # fmt: skip
        raise ValueError(f"{arm} does not do {task}: another target is for free, {SOURCE} and "
                         f"{NEEDS}")  # fmt: skip
    if (task in BUILT) != (layout is not None):
        raise ValueError(f"{task} starts from a layout: {task in BUILT}")
    if arm == WORDS and layout is None:
        raise ValueError(f"{arm} changes a finished board, and {task} is none")
    out.mkdir(parents=True)
    if task in RETARGETS:
        return _retarget(task, arm, out, layout)
    _inputs(task, out)
    _starts(task, out, layout, ["board.py", "layout.json"] if arm == "pkidl" else [])
    text = _page(task, "prompt.md" if layout is None else "prompt-revision.md")
    text += "\n" + (BENCH / "prompt-tools.md").read_text()
    if arm in ("advice", "pkidl"):
        text += "\n" + (BENCH / "advice.md").read_text()
    if arm == "pkidl":
        text += "\n" + (BENCH / "prompt-pkidl.md").read_text()
        shutil.copy(BENCH / "pkidl-guide.md", out / "pkidl-guide.md")
    if arm == WORDS:
        text += "\n" + (BENCH / "prompt-words.md").read_text()
        guide = TOOL.with_name("writing.md").read_text()
        (out / "writing.md").write_text(guide.replace(f'"uv run python {TOOL.relative_to(ROOT)}"',
                                                      WORDS))  # fmt: skip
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

    def stop(s):  # a net, a part, or parts side by side
        return [board[r] for r in s] if isinstance(s, list) else board[s] if s in refs else s

    return [way(*map(stop, w["stops"]), current=w["amps"] * A) for w in TASKS[task]["power"]]


def power(task: str, board: Node) -> list[dict]:
    """The copper each current of the task has on a finished *board*: the neck of each
    stretch, the least width to cut to part its ends, and the width of track the current
    needs in 1 oz copper to warm by 20 °C. It fails nothing."""
    given = Board.from_inputs(source(task))
    items = [node for node in board if isinstance(node, list)]
    found = measured(items, _ways(task, given), given.circuit, OUNCE, RISE)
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


def _pose(fp: Node) -> tuple[float, float, float, bool]:
    """Where a footprint is: its point, its turn and whether it is on the back."""
    at, layer = find(fp, "at"), find(fp, "layer")
    assert at is not None and layer is not None
    return float(at[1]), float(at[2]), float(at[3]) if len(at) > 3 else 0.0, layer[1] == "B.Cu"


def _poses(board: Node) -> dict[str, tuple[float, float, float, bool]]:
    """Where each part is, by its reference. Of those that share one, as mounting holes do that
    are all ``REF**``, the later are numbered, by where they are and not by their order in the
    file, which KiCad changes as it saves."""
    named = defaultdict(list)
    for fp in find_all(board, "footprint"):
        named[_property(fp, "Reference")].append(_pose(fp))
    return {f"{ref}~{i}" if i else ref: pose
            for ref, poses in named.items() for i, pose in enumerate(sorted(poses))}  # fmt: skip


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


def language(file: Path, *, run: Path | None = None, route: bool = True, limit: float = 3600,
             said: bool = False) -> tuple[dict, Node | None]:  # fmt: skip
    """How *file* says its board, by ``points.py``, and the last board it builds. It is run
    in a copy of its directory, *run* or a temporary one, to its end, or without *route*
    only as far as its first build. Where it builds none, the first says why it is not
    counted. With *said* it is a source that a compiler builds, and none is built here."""
    if not file.is_file():
        return {"not_counted": f"there is no {file.name}"}, None
    with tempfile.TemporaryDirectory() as tmp:
        work, out, log = run or Path(tmp) / "work", Path(tmp) / "points.json", Path(tmp) / "log"
        shutil.copytree(file.parent, work, symlinks=True, dirs_exist_ok=True)
        why, board = "", None
        cmd = [sys.executable, BENCH / "points.py", work / file.name, out, *["--dry"][: not route],
               *["--said"][:said]]  # fmt: skip
        env = {**os.environ, "PYTHONPATH": str(targets.SOLVER)} if said else None
        with log.open("w") as words:
            # Into a file: a router it leaves running would hold a pipe open.
            try:
                done = subprocess.run(cmd, cwd=work, env=env, stdin=subprocess.DEVNULL,
                                      stdout=words, stderr=subprocess.STDOUT,
                                      timeout=limit)  # fmt: skip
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


def reworded(task: str, change: Path, layout: Path, limit: float = 3600) -> tuple[Node | None, str]:
    """The board that the tool makes of *change* and of the board in *layout* that the
    revision starts from, with beside it what an attempt has beside it and no more: that, or
    why there is none."""
    if not change.is_file():
        return None, f"there is no {change.name}"
    with tempfile.TemporaryDirectory() as tmp:
        at, log = Path(tmp), Path(tmp) / "log"
        for kind in ("kicad_pcb", "kicad_pro", "kicad_dru"):
            if (one := layout / f"before.{kind}").exists():
                shutil.copy(one, at)
        new = at / "finished.kicad_pcb"
        cmd = [sys.executable, TOOL, "put", at / "before.kicad_pcb", change.resolve(),
               "--footprints", source(task) / "footprints", "-o", new]  # fmt: skip
        env = {**os.environ, "TOPOLOGY_OUT": str(at / "out")}
        with log.open("w") as said:  # into a file, as in ``language``
            try:
                done = subprocess.run(cmd, cwd=at, env=env, stdin=subprocess.DEVNULL, stdout=said,
                                      stderr=subprocess.STDOUT, timeout=limit)  # fmt: skip
            except subprocess.TimeoutExpired:
                return None, f"it was stopped after {limit:g} s"
        if done.returncode or not new.is_file():
            lines = log.read_text(errors="replace").strip().splitlines() or [""]
            broke = any(line.startswith("Traceback") for line in lines)
            why = next((x for x in lines if x.startswith("WRONG")), lines[-1 if broke else 0])
            return None, f"it ended with {done.returncode}: {why}"
        return parse(new.read_text()), ""


def recompiled(task: str, file: Path) -> tuple[Node | None, str]:
    """The board that the compiler makes again of *file*, a source or a list of needs, with the
    inputs of *task* as
    they were given: that, or why there is none. Which of its boards was handed in is in the file
    that the compiler wrote beside it."""
    if not file.is_file():
        return None, f"there is no {file.name}"
    try:
        kept = json.loads(file.with_name("finished.compiled.json").read_text())
        again = max(int(kept["best"]), 1)
    except (OSError, ValueError, KeyError, TypeError):
        again = None  # the best it comes to in its own time
    limit = 4 * compiler.LIMIT if again else compiler.LIMIT
    with tempfile.TemporaryDirectory() as tmp:
        said = compiler.run(file, source(task), Path(tmp), again=again, limit=limit)
        made = Path(tmp) / "built.kicad_pcb"
        if not made.is_file():
            return None, " ".join(line.strip() for line in compiler.told(said, limit))[:2000]
        return parse(made.read_text()), ""


def counted(file: Path, inputs: Path) -> dict:
    """How many needs of each kind the list *file* has, by *inputs*, or why that is not known."""
    if not file.is_file():
        return {"not_counted": f"there is no {file.name}"}
    sys.path.insert(0, str(targets.SOLVER))
    try:
        needs = importlib.import_module("needs")
    finally:
        sys.path.remove(str(targets.SOLVER))
    with tempfile.TemporaryDirectory() as tmp:
        shutil.copytree(inputs, tmp, dirs_exist_ok=True)
        return needs.counted(Path(shutil.copy(file, tmp)))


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
          run: Path | None = None, words: Path | None = None, by: Path | None = None,
          scorer: str = "") -> dict:  # fmt: skip
    """Score the finished *board* into *out*, as ``score.json``: a copy of it, under the
    task's rules and no others. A revision is compared with the *layout* it started from,
    and *file*, its board file, is run again, in *run*: how it says the board is counted,
    and what it builds is compared with the board. So is what the tool makes again of the
    change file *words* and the board in *layout*, and what the compiler makes again of the source
    *by*. A board for another target has the points of its list looked at, whether it passes or
    not. *scorer* is kept with the score: the fingerprint of what scored it."""
    out.mkdir(parents=True, exist_ok=True)
    start(task).write(out / "start.kicad_pcb")
    project(task, out / "start.kicad_pro")
    if board.is_file():
        shutil.copy(board, out / "finished.kicad_pcb")
        project(task, out / "finished.kicad_pro")
        own = drc(out / "start.kicad_pcb")  # KiCad works here, if it does on this one
        try:
            report = drc(out / "finished.kicad_pcb", refill=refill)
        except subprocess.CalledProcessError:
            report = None
        if report is None:
            found = {"task": task, "passes": False, "fails": ["KiCad cannot read the board"]}
        else:
            done = parse((out / "finished.kicad_pcb").read_text())
            found = score(task, done, report, own)
            if layout is not None:
                was = parse((layout / "before.kicad_pcb").read_text())
                found["disturbed"] = disturbed(task, was, done)
            if task in RETARGETS:
                t = TASKS[task]
                given, parts = (json.loads((source(task) / f).read_text())
                                   for f in ("mechanical.json", "circuit.json"))  # fmt: skip
                refs = {p["ref"] for p in parts["parts"]}
                found["list"] = wanted.checked(t["source"], t["points"], done, given, refs)
    else:
        found = {"task": task, "passes": False, "fails": ["no board was written"]}
    if file is not None:
        found["language"], again = language(file, run=run)
        why = "it built no board here"
    elif words is not None:
        assert layout is not None
        again, why = reworded(task, words, layout)
    elif by is not None:
        if by.suffix == ".toml":
            found["needs"] = counted(by, source(task))
        else:
            found["language"], _ = language(by, said=True)
        again, why = recompiled(task, by)
    if file is not None or words is not None or by is not None:
        if again is None:
            found["rebuilt"] = {"same": False, "why": why}
        elif "power" in found:  # a board was handed in that KiCad could read
            found["rebuilt"] = rebuilt(parse(board.read_text()), again)
    if scorer:
        found["scorer"] = scorer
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
# With another target there is a list, some of which is for an eye: what is printed, and the parts.
PRINTED = {
    f"{side}-parts.svg": ["export", "svg", "--mode-single", "--page-size-mode", "2",
                          "--exclude-drawing-sheet", "--layers",
                          ",".join(f"{side[0].upper()}.{kind}" for kind in
                                   ("SilkS", "Mask", "Fab", "CrtYd")) + ",Edge.Cuts"]
    for side in ("front", "back")
}  # fmt: skip


def views(task: str, boards: list[Path], out: Path, layout: Path | None = None) -> None:
    """Render finished boards of *task* as A, B and on, whose order nobody is told: it is in
    ``<out>.key.json``, to be opened once a choice is written down. With them is what the
    board is for, and for a revision its changes and, as ``before``, the board it was. For
    another target it is what is wanted, and in ``look.md`` each point that is for an eye, to be
    answered board by board. The board it was is not shown there: only one arm had it, and a board
    that is like it would say whose it is."""
    cmd = kicad_command()
    if cmd is None:
        raise SystemExit("KiCad's command line is not found; set $KICAD_CLI")
    key = dict(zip("ABCDEF", secrets.SystemRandom().sample(boards, len(boards)), strict=False))
    before = {} if layout is None else {"before": layout / "before.kicad_pcb"}
    for name, board in {**key, **before}.items():
        (out / name).mkdir(parents=True, exist_ok=True)
        for view, how in {**VIEWS, **(PRINTED if task in RETARGETS else {})}.items():
            subprocess.run([*cmd, "pcb", *how, "-o", str(out / name / view), str(board)],
                           check=True, capture_output=True)  # fmt: skip
    said = TASKS[task]["brief"].strip() + "\n"
    for what, head in (("changes", "The changes"), ("wanted", "What is wanted now")):
        if text := TASKS[task].get(what):
            said += f"\n## {head}\n\n{text.strip()}\n"
    (out / "brief.md").write_text(said)
    if task in RETARGETS:
        rows = [f"| {p['say']} |{' |' * len(key)}" for p in TASKS[task]["points"]
                if p["by"] == "eye"]  # fmt: skip
        (out / "look.md").write_text("\n".join([
            "Yes or no, for each board by itself, before the key or the results are opened.", "",
            f"| | {' | '.join(key)} |", f"|---|{'---|' * len(key)}", *rows]) + "\n")  # fmt: skip
    kept = {name: str(board) for name, board in key.items()}
    out.with_name(out.name + ".key.json").write_text(json.dumps(kept, indent=2) + "\n")


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    sub = parser.add_subparsers(dest="do", required=True)
    asked = [name for name in TASKS if name not in BEFORE]
    for do, tasks in (("check", asked), ("build", sorted(BUILT)), ("reference", BOARDS),
                      ("views", asked)):  # fmt: skip
        p = sub.add_parser(do)
        p.add_argument("task", choices=tasks)
        if do == "check":
            p.add_argument("board", type=Path)
            p.add_argument("--file", type=Path, help="the board file, to run again")
            p.add_argument("--run", type=Path, help="where to run it: a copy goes there")
            p.add_argument("--words", type=Path, help="the change file, to make the board again")
            p.add_argument("--by", type=Path, help="the source or list, to compile again")
            p.add_argument("--scorer", default="", help="what scores, to keep with the score")
        p.add_argument("out", type=Path)
        if do == "views":
            p.add_argument("boards", type=Path, nargs="+")
        if do in ("check", "views"):
            p.add_argument("--start", type=Path, help="what build made, for a revision")
    a = parser.parse_args(argv)
    if a.do == "build":
        build(a.task, a.out)
    elif a.do == "views":
        views(a.task, a.boards, a.out, a.start)
    elif a.do == "check":
        if a.words and not a.start:
            parser.error("--words is a change to the board of --start")
        check(a.task, a.board, a.out, layout=a.start, file=a.file, run=a.run, words=a.words,
              by=a.by, scorer=a.scorer)  # fmt: skip
    else:
        # KiCad does not finish filling some references: they are read as saved.
        found = check(a.task, source(a.task) / "reference.kicad_pcb", a.out,
                      refill=TASKS[a.task].get("refill", True))  # fmt: skip
        print(json.dumps(found, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
