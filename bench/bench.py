"""The agent benchmark: make an attempt's starting files, and score what came back.

``python bench/bench.py prepare <task> <arm> <dir>`` writes what an agent starts from.
``python bench/bench.py check <task> <board.kicad_pcb> <dir>`` has KiCad check a
finished board under the task's own rules and writes ``score.json``.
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
import secrets
import shutil
import subprocess
import sys
import tomllib
from collections import Counter
from pathlib import Path

from shapely.geometry import LineString, Point

from pkidl import A, Board
from pkidl.edge import _arc, shape
from pkidl.footprint import Placement, footprint_path, pad_at, pads, place
from pkidl.importer import _pad_form, circuit, footprints, mechanical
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
# Findings about a footprint library an attempt does not have, and not about its layout.
NOT_LAYOUT = {"lib_footprint_issues", "lib_footprint_mismatch"}
NEAR = 0.001  # millimetres: KiCad saves a position to the nanometre


def source(task: str) -> Path:
    """The corpus board *task* is made from."""
    return ROOT / "corpus" / TASKS[task]["board"]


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


def prepare(task: str, arm: str, out: Path) -> None:
    """Write what an agent of *arm* starts from into *out*, which must not be there. The
    two arms differ in the guide and the lines of the prompt that name it alone."""
    if arm not in ARMS:
        raise ValueError(f"arm {arm!r} is not one of {', '.join(ARMS)}")
    out.mkdir(parents=True)
    for name in INPUTS:
        there = source(task) / name
        if there.is_dir():
            shutil.copytree(there, out / name)
        else:
            shutil.copy(there, out / name)
    start(task).write(out / "start.kicad_pcb")
    project(task, out / "start.kicad_pro")
    # The free agent is not told of pkidl, and every file it wrote names it as the writer.
    for path in [out / "start.kicad_pcb", *(out / "footprints").rglob("*.kicad_mod")]:
        path.write_text(path.read_text().replace('(generator "pkidl")', '(generator "pcbnew")'))
    r = TASKS[task]["rules"]
    text = (BENCH / "prompt.md").read_text()
    text = text.replace("{brief}", TASKS[task]["brief"].strip())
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
        "vias": len(find_all(board, "via")),
        "poured_nets": sorted(pours),
        "split_pours": sorted(net for net, r in pours.items() if r.count > 1),
        "warnings": dict(Counter(v["type"] for v in report["violations"]
                                 if v["severity"] == "warning" and v["type"] not in NOT_LAYOUT)),
    }  # fmt: skip


def score(task: str, board: Node, report: dict, own: dict) -> dict:
    why = gates(task, board, report, own)
    return {"task": task, "passes": not why, "fails": why, "power": power(task, board),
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


def check(task: str, board: Path, out: Path, *, refill: bool = True) -> dict:
    """Score the finished *board* into *out*, as ``score.json``: a copy of it, under the
    task's rules and no others."""
    out.mkdir(parents=True, exist_ok=True)
    start(task).write(out / "start.kicad_pcb")
    project(task, out / "start.kicad_pro")
    if board.is_file():
        shutil.copy(board, out / "finished.kicad_pcb")
        project(task, out / "finished.kicad_pro")
        own = drc(out / "start.kicad_pcb")
        report = drc(out / "finished.kicad_pcb", refill=refill)
        found = score(task, parse((out / "finished.kicad_pcb").read_text()), report, own)
    else:
        found = {"task": task, "passes": False, "fails": ["no board was written"]}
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
                      ("reference", ("out",)), ("pair", ("one", "other", "out"))):  # fmt: skip
        p = sub.add_parser(do)
        p.add_argument("task", choices=sorted(TASKS))
        for name in names:
            if name == "arm":
                p.add_argument(name, choices=ARMS)
            else:
                p.add_argument(name, type=Path)
    sub.add_parser("usage").add_argument("claude", type=Path)
    sub.add_parser("ended").add_argument("events", type=Path)
    a = parser.parse_args(argv)
    if a.do == "ended":
        return 0 if ended(a.events) else 1
    if a.do == "usage":
        print(json.dumps(usage(a.claude), indent=2))
        return 0
    if a.do == "prepare":
        prepare(a.task, a.arm, a.out)
        return 0
    if a.do == "pair":
        pair(a.one, a.other, a.out)
        return 0
    if a.do == "reference":
        # KiCad does not finish filling some references: they are read as saved.
        found = check(a.task, source(a.task) / "reference.kicad_pcb", a.out,
                      refill=TASKS[a.task].get("refill", True))  # fmt: skip
    else:
        found = check(a.task, a.board, a.out)
    print(json.dumps(found, indent=2, ensure_ascii=False))
    return 0 if found["passes"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
