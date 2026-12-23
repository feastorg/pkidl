"""Put parts and connections into a finished board as they are written down.

``show BOARD`` has the board's strands in the readable form, and ``picture BOARD -o FILE.svg`` the
names on a drawing. ``around BOARD PLACE`` says which
gaps there are about a pad, a part or a via, what goes through each and how much room is left.
``check BOARD CHANGE`` holds a change to the board and names all that is wrong with it. ``put BOARD
CHANGE -o NEW`` makes the new board. ``writing.md`` has the form of a change. ``put`` and ``check``
exit with 1 if something is wrong, and name it in the words of the file.
"""

from __future__ import annotations

import argparse
import json
import math
import shutil
import sys
import time
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

from change import Change
from copper import NM, load
from given import pinned
from lay import Laid
from move import Answer, solve, told
from paper import OUT, Paper
from picture import drawn
from plan import write
from putin import Adder, Names, Told, begin, footprints, names_of
from readable import face, items, sheet_of
from readable import line as said_line
from repair import Plan, Repair
from sketch import Gap, Sheet
from topology import Thread, parse, show, topology

from pkidl.circuit import natural
from pkidl.importer import circuit
from pkidl.sexpr import dumps, find_all

WITHIN = 4.0  # millimetres: what ``around`` tells of
ANGLED = "is at another angle"  # it has its room, and is only not at a multiple of 45 degrees
SECONDS = 90  # after so many no other copper is tried
COPPERS = 3  # how many of the best placements have their copper made, until one is without fault
TRACK = 0.2  # millimetres: the track whose room is told


# What is there


def around(board: Path, place: str, within: float) -> list[str]:
    """The gaps about *place*, of each layer, the nearest first."""
    c = load(board)
    _, names = names_of(c)
    paper = Paper.of(c)
    called = {}
    for sheet in paper.sheets.values():
        for n, s in sheet.spots.items():
            if s.kind in ("via", "point"):
                called[n] = min(names, key=lambda m, s=s: math.dist(names[m][1], s.at), default=n)
    out, seen = [], False
    for layer, sheet in paper.sheets.items():
        mine = {n for n, s in sheet.spots.items()
                if place in (n, s.part, called.get(n)) and s.kind != "far"}  # fmt: skip
        if not mine:
            continue
        seen = True
        out.append(f"{place}, {face(layer)}:")
        for n in sorted(mine, key=natural):
            s = sheet.spots[n]
            on = sorted(f"{x.net} to {called.get(e, e)}" for x in sheet.lines if n in x.ends
                        for e in x.ends if e != n)  # fmt: skip
            out.append(f"  {called.get(n, n)} is on {s.net}" + (f": {'; '.join(on)}" if on else ""))
        gaps = [g if g.a.name in mine else _turned(g) for g in sheet.gaps(near=mine)
                if _tells(g) and g.has <= within * NM]  # fmt: skip
        out += ["  " + _gap(g, sheet, called) for g in sorted(gaps, key=lambda g: (g.has, str(g)))]
    if not seen:
        raise ValueError(f"there is nothing called {place} on the board")
    return out


def _turned(g: Gap) -> Gap:
    """The gap from its other end."""
    return replace(g, a=g.b, b=g.a, lines=g.lines[::-1], nets=g.nets[::-1], ends=g.ends[::-1])


def _tells(g: Gap) -> bool:
    return bool(g.lines) or g.has >= 3 * TRACK * NM


def _gap(g: Gap, sheet: Sheet, called: dict[str, str]) -> str:
    a, b = (called.get(t.name, t.name) for t in (g.a, g.b))
    through = [f"{x.net} ({' to '.join(called.get(e, e) for e in x.ends)})"
               for n in g.lines for x in [sheet.lines[n]]]  # fmt: skip
    clear = max(g.a.clearance, g.b.clearance, 1)
    more = max(int((g.has - max(g.needs, clear)) / (TRACK * NM + clear) + 1e-3), 0)
    left = f"room for {more} more" if more else "full"
    return (f"{a} to {b}: {g.has / NM:.2f} mm, {_side(g)}; "
            + (f"through it, from {a}: {', '.join(through)}; " if through else "nothing in it; ")
            + left)  # fmt: skip


def _side(g: Gap) -> str:
    dx, dy = (q - p for p, q in zip(*g.ends, strict=True))
    if abs(dx) > 2 * abs(dy):
        return "to its right" if dx > 0 else "to its left"
    up = "down" if dy > 0 else "up"
    return up if abs(dy) > 2 * abs(dx) else f"{up} to the {'right' if dx > 0 else 'left'}"


# What is put in


def read_change(board: Path, file: Path, where: list[Path]) -> tuple[Change, dict, Names]:
    change = Change.read(file.read_text())
    shown, names = names_of(load(board))
    library = footprints(where, change, board)
    change.against(shown, {name: {str(pad[1]) for pad in find_all(lib, "pad") if pad[1]}
                           for name, lib in library.items()})  # fmt: skip
    return change, library, names


def put(board: Path, file: Path, where: list[Path], new: Path, say: bool) -> int:
    start = time.monotonic()
    change, library, names = read_change(board, file, where)
    if change.wrong:
        return _refused(change.told())
    folder = OUT / "begun" / new.stem
    begin(board, change, library, folder)
    s = Adder(folder, new.stem, change, names)
    answer = solve(s, say)
    if answer.one is None or answer.laid is None:
        return _refused(refusal(s, change, answer))
    best: tuple | None = None
    begun = time.monotonic()
    for one, laid in s.fits[:COPPERS]:  # a place may do on paper, and its copper come out poorly
        now = Answer(one, laid, [], answer.tried)
        poses = {**s.start, **dict(one.poses)}
        said = told(s, now)
        for ref in change.parts:
            said["parts"][ref]["why"] = "it is new"
        plan = write(new.stem, said, laid, poses, s.move)
        fixed = Repair(folder / "before.kicad_pcb", Plan.of(plan))
        fixed.run(max(SECONDS - time.monotonic() + begun, 0))
        made = fixed.written()
        wrong = sum(not w.endswith(ANGLED) for w in fixed.report.wrong)
        if best is None or wrong < best[0]:
            names = called(s, said)
            rows = [_plain(w, names) for w in fixed.report.words()]
            rows = [*chosen(s, change, now, said, plan), *rows]
            rows = [w.replace("WRONG", "note") if w.endswith(ANGLED) else w for w in rows]
            best = wrong, made, rows
            shutil.copytree(plan, folder / "plan", dirs_exist_ok=True)
        if not wrong or time.monotonic() - begun > SECONDS:
            break
    assert best is not None
    wrong, made, rows = best
    shutil.copytree(folder / "plan", OUT / "plans" / new.stem, dirs_exist_ok=True)
    new.parent.mkdir(parents=True, exist_ok=True)
    new.write_text(dumps(made) + "\n")
    rules = board.with_suffix(".kicad_pro").read_text()
    new.with_suffix(".kicad_pro").write_text(rules.replace(f"{board.stem}.", f"{new.stem}."))
    new.with_name(f"{new.stem}-circuit.json").write_text(json.dumps(circuit(made), indent=1) + "\n")
    new.with_name(f"{new.stem}-drc.json").unlink(missing_ok=True)
    new.with_name(f"{new.stem}-chosen.txt").write_text("\n".join(rows) + "\n")
    print(*rows, sep="\n")
    print(f"{new}, in {time.monotonic() - start:.0f} s")
    return 1 if wrong else 0


def _refused(why: list[str]) -> int:
    print(*why, sep="\n")
    print("No board is made.")
    return 1


def refusal(s: Adder, change: Change, answer: Answer) -> list[str]:
    """Why there is no board: of the first placements the one that comes nearest, and all that is
    wrong with it."""
    begun, nowhere = s.all_begun(None)[0]  # type: ignore[arg-type]
    if not begun:
        row = next((n for n, line in enumerate(change.rows, 1)
                    if line.strip().startswith(f"place {nowhere}:")),
                   change.parts[nowhere].row)  # fmt: skip
        musts = [r.text for r in s.said(nowhere) if r.must]
        change.bad(row, f"there is no place for {nowhere} on the board, with 5 other parts moving "
                   "at the most" + (f", where all of this holds: {'; '.join(musts)}"
                                    if musts else ""))  # fmt: skip
        return change.told()
    best: tuple | None = None
    for one in begun[:8]:
        poses = {**s.start, **dict(one.poses)}
        laid = s.lay(poses, {})
        assert isinstance(laid, Told)
        key = len(laid.lost), len(laid.unjoined), len(laid.gaps)
        if best is None or key < best[0]:
            best = key, poses, laid
    assert best is not None
    _, poses, laid = best
    for row, why in laid.lost.items():
        change.bad(row, why)
    for net, why in laid.unjoined.items() if not laid.lost else ():
        change.bad(0, f"{net} is not joined, and no line says how it goes: {why}")
    for g in laid.gaps if not laid.lost else ():
        change.bad(0, f"too full: {g}")
    where = [f"{ref} was {'; '.join(whereabouts(s, ref, poses))}" for ref in change.parts]
    return [*change.told(), f"({answer.tried} placements were tried. That is of the best of them"
            + (f", in which {', and '.join(where)}" if where else "") + ")"]  # fmt: skip


def whereabouts(s: Adder, ref: str, poses: dict) -> Iterator[str]:
    """Where a part is, by its neighbours."""
    x0, y0, x1, y1 = s._box(ref, poses)[0]
    near: dict[str, tuple[float, str]] = {}
    for o in poses:
        if o == ref:
            continue
        a0, b0, a1, b1 = s._box(o, poses)[0]
        off = {"right of": x0 - a1, "left of": a0 - x1, "below": y0 - b1, "above": b0 - y1}
        how = max(off, key=lambda k: off[k])
        across = (min(y1, b1) - max(y0, b0)) if how in ("right of", "left of") else (
            min(x1, a1) - max(x0, a0))  # fmt: skip
        if across > 0:
            near[how] = min(near.get(how, (math.inf, "")), (off[how], o))
    yield ", ".join(f"{how} {o} ({far / NM:.1f} mm)" for how, (far, o) in sorted(near.items()))
    pads = [f"{ref}.{n}" for n in s.k.nets[ref]]
    yield f"turned {poses[ref].rot}, with {_first(s, pads, poses)}"


def _first(s: Adder, pads: list[str], poses: dict) -> str:
    pad = min(pads, key=natural)
    (x, y), every = s._at(pad, poses)[0], s._at(pad.split(".")[0], poses)
    xs, ys = zip(*every, strict=True)
    tall = "at the top" if y < (min(ys) + max(ys)) / 2 - 1000 else (
        "at the bottom" if y > (min(ys) + max(ys)) / 2 + 1000 else "")  # fmt: skip
    wide = "left" if x < (min(xs) + max(xs)) / 2 - 1000 else (
        "right" if x > (min(xs) + max(xs)) / 2 + 1000 else "")  # fmt: skip
    return f"{pad} {' '.join(w for w in (tall, wide) if w)}".strip()


def chosen(s: Adder, change: Change, answer: Answer, said: dict, plan: Path) -> list[str]:
    """What came of the change: each place and strand, and whether it was said or chosen."""
    assert answer.one is not None and answer.laid is not None
    poses = {**s.start, **dict(answer.one.poses)}
    out = ["Places:"]
    for ref in change.parts:
        out.append(f"  {ref}: {'; '.join(whereabouts(s, ref, poses))}")
        for r in s.said(ref):
            held = s.off(ref, r, poses) < 1e-6
            out.append(f"    said, and so: {r.text}" if held else f"    GIVEN UP: {r.text}")
        out += [] if s.said(ref) else ["    chosen: nothing was said of it"]
    for ref, p in said["parts"].items():
        if ref not in change.parts:
            turn = f", turned {p['turned']:g} degrees" if p["turned"] else ""
            out.append(f"  chosen: {ref} moves by {p['by_mm'][0]:g}, {p['by_mm'][1]:g} mm{turn}: "
                       f"{p['why']}")  # fmt: skip
    out += [f"  GIVEN UP: {x}" for x in said["given_up"] if x.split(":")[0] not in change.parts]
    out.append("Strands:")
    out += _strands(s, change, answer.laid, said, plan)
    out += [f"  chosen: sent another way: {x}" for x in said["sent"]]
    out += [f"  chosen: the pour comes apart: {x}" for x in said["parted"]]
    return out


def called(s: Adder, said: dict) -> dict[str, str]:
    """What the writer knows the vias and branch points of the plan by."""
    where = {name: c["at_nm"] for name, c in said["corners"].items()} | said["points"]
    names: dict[str, str] = {}
    for name, at in where.items():
        old = [n for n, (_, p) in s.names.items() if math.dist(p, at) < 5000]
        names[name] = (
            old[0] if old else f"a%20{'branch' if name in said['points'] else 'new%20via'}"
        )
    return names


def _strands(s: Adder, change: Change, laid: Laid, said: dict, plan: Path) -> Iterator[str]:
    """The strands that are new, each as it is now, and which side of the new parts the others
    pass."""
    where = {name: c["at_nm"] for name, c in said["corners"].items()} | said["points"]
    t = parse((plan / "plan.topology").read_text())
    names = called(s, said)
    layers = {layer.name: sheet_of(layer) for layer in t.layers}
    new: dict[str, set[str]] = {}
    for name, sheet in laid.paper.sheets.items():
        at = {n: spot.at for n, spot in sheet.spots.items()}
        for x in sheet.lines:
            ends = [e if e not in where and e in layers[name].layer.corners else min(
                where, key=lambda n, e=e: math.dist(where[n], at[e]))
                for e in x.ends]  # fmt: skip
            mark = "said" if x.said else "chosen"
            fresh = x.said or any(e.split(".")[0] in change.parts for e in ends) or any(
                names.get(e, "").startswith("a%20new") for e in ends)  # fmt: skip
            for thread in layers[name].layer.strands.values() if fresh else ():
                if thread.net == x.net and {*thread.ends} == {*ends}:
                    new.setdefault(name, set()).add(thread.name)
                    yield f"  {mark}: {_plain(said_line(layers[name], thread), names)}"
    for name, sheet in layers.items():
        for thread in sheet.layer.strands.values():
            if thread.name in new.get(name, ()) or not _by(sheet, thread, change):
                continue
            by = "; ".join(f"{n} on its {hand}" for n, hand in _by(sheet, thread, change))
            yield _plain(f"  chosen: {thread.net}: {thread.ends[0]} to {thread.ends[1]}, "
                         f"{face(name)}, passes {by}", names)  # fmt: skip


def _by(sheet, thread: Thread, change: Change) -> list[tuple[str, str]]:
    return [i for i in items(sheet, thread) if i[0].split(".")[0] in change.parts
            and i[0] not in thread.ends]  # fmt: skip


def _plain(text: str, names: dict[str, str]) -> str:
    for name in sorted(names, key=len, reverse=True):
        text = text.replace(name, names[name])
    return text.replace("%20", " ")


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    does = parser.add_subparsers(dest="does", required=True)
    one = does.add_parser("show", help="the board's strands, a line for each")
    one.add_argument("board", type=Path)
    three = does.add_parser("picture", help="the board with the names on it, as an SVG drawing")
    three.add_argument("board", type=Path)
    three.add_argument("-o", dest="out", type=Path, required=True)
    two = does.add_parser("around", help="the gaps about a pad, a part or a via")
    two.add_argument("board", type=Path)
    two.add_argument("place")
    two.add_argument("--within", type=float, default=WITHIN, help="millimetres")
    for name, what in (("check", "say what is wrong with a change"), ("put", "make the board")):
        some = does.add_parser(name, help=what)
        some.add_argument("board", type=Path)
        some.add_argument("change", type=Path)
        some.add_argument("--footprints", type=Path, action="append", default=[],
                          help="a folder with the footprints of the new parts")  # fmt: skip
        if name == "put":
            some.add_argument("-o", dest="out", type=Path, required=True)
            some.add_argument("--say", action="store_true", help="tell of each placement tried")
    a = parser.parse_args(argv)
    try:
        if a.does == "show":
            print(show(topology(pinned(load(a.board)))), end="")
            return 0
        if a.does == "picture":
            c = load(a.board)
            a.out.write_text(drawn(c, names_of(c)[1]))
            return 0
        if a.does == "around":
            print(*around(a.board, a.place, a.within), sep="\n")
            return 0
        if a.does == "check":
            change, _, _ = read_change(a.board, a.change, a.footprints)
            return (
                _refused(change.told()) if change.wrong else print("nothing is wrong with it") or 0
            )
        return put(a.board, a.change, a.footprints, a.out, a.say)
    except (ValueError, OSError) as wrong:
        print(f"error: {wrong}")
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
