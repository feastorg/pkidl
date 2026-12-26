"""Put parts and connections into a finished board as they are written down.

``show BOARD`` has the board's strands in the readable form, and ``picture BOARD -o FILE.svg`` the
names on a drawing. ``around BOARD PLACE`` says which
gaps there are about a pad, a part or a via, what goes through each and how much room is left.
``check BOARD CHANGE`` holds a change to the board, lays it on paper, and names all that is wrong
with it. ``put BOARD CHANGE -o NEW`` makes the new board. ``writing.md`` has the form of a change.
``put`` and ``check`` exit with 1 if something is wrong, and name it in the words of the file.
"""

from __future__ import annotations

import argparse
import json
import math
import shutil
import sys
import time
from dataclasses import replace
from pathlib import Path

from change import Area, Change, Way
from copper import NM, Copper, load, read
from edges import stood
from given import pinned
from letters import lettered
from move import MOST, Answer, solve, told
from paper import OUT, Paper
from picture import drawn
from plan import write
from putin import OTHERS, Adder, Names, Told, begin, footprints, names_of
from readable import face
from repair import Plan, Repair
from sketch import Gap, Sheet
from tell import ANGLED, Made, parted, spoked, whereabouts
from topology import dump, show, topology

from pkidl.circuit import natural
from pkidl.importer import circuit
from pkidl.sexpr import dumps, find_all

WITHIN = 4.0  # millimetres: what ``around`` tells of
EFFORT = 1500  # steps of work after which no other copper is tried: about a minute and a half
FIRST = 4  # how many placements ``check`` tries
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


def planned(board: Path, file: Path, where: list[Path], name: str, most: int, say: bool = False
            ) -> tuple[Change, Adder, Answer]:  # fmt: skip
    """The change with its places and strands on paper, of *most* placements; no copper yet. A
    current or a width that is asked for has a pour in place of a track that fits nowhere."""
    change, library, names = read_change(board, file, where)
    if change.wrong:
        raise Wrong(change.told())
    folder, old = OUT / "begun" / name, load(board)
    begin(board, change, library, folder)
    was = stood(read(board), old, {p.ref for p in change.parts.values() if p.instead})
    s = Adder(folder, name, change, names, old, was)
    for row, why in s.cannot():
        change.bad(row, why)
    if change.wrong:
        raise Wrong(change.told())
    answer = solve(s, say, most)
    laid = answer.laid or (answer.failed and answer.failed[1])
    assert laid is None or isinstance(laid, Told)
    rows = {*laid.lost, *laid.narrow} if laid else set()
    pours = [a for w in change.ways if w.row in rows and w.legs[0].width
             for a in [_as_pour(w, old)] if a]  # fmt: skip
    if not pours:
        return change, s, answer
    # A track so wide has no room. What is round the same pads may, by more ways than one.
    now, _, _ = read_change(board, file, where)
    now.ways = [w for w in now.ways if w.row not in {a.row for a in pours}]
    now.areas += pours
    now.touched |= {a.net for a in pours}
    now.gone |= {n for n, o in enumerate(old.strands) for w in change.ways
                 if w.row in {a.row for a in pours} for x in w.olds
                 if (o.net, o.layer, o.way) == (x.net, x.layer, x.way)}  # fmt: skip
    begin(board, now, library, folder)
    other = Adder(folder, name, now, names, old, was)
    found = solve(other, say, most)
    if found.laid is None:
        begin(board, change, library, folder)
        return change, s, answer
    now.poured = [a.row for a in pours]
    return now, other, found


def _as_pour(way: Way, c: Copper) -> Area | None:
    """A pour for a written connection between two pads that are on one layer."""
    ends = [*way.any_of] or [way.ends[1]]
    if way.olds and not all(j[0] == "pad" and j[1] in c.corners for o in way.olds for j in o.ends):
        return None
    pads = (way.ends[0], *ends)
    layer = way.legs[0].layer or (way.olds[0].layer if way.olds else c.layers[0])
    if len(way.legs) > 1 or any(":" in n or " " in n or "." not in n for n in pads):
        return None
    if c.rest.get(layer) == way.net or any(
        n in c.corners and layer not in c.corners[n].shapes for n in pads):  # fmt: skip
        return None
    return Area(way.net, layer, pads, (), (), way.row)


class Wrong(Exception):
    """What is wrong with a change, in the words of its file."""

    def __init__(self, why: list[str]) -> None:
        super().__init__("; ".join(why))
        self.why = why


def check(board: Path, file: Path, where: list[Path]) -> int:
    """All that can be known of a change before there is copper."""
    change, s, answer = planned(board, file, where, f"check-{file.stem}", FIRST)
    if answer.one is None or answer.laid is None:
        return _refused(refusal(s, change, answer))
    poses = {**s.start, **dict(answer.one.poses)}
    given = [f"  {ref} ({x})" for ref, x in s.given_up(poses)]
    print("It has places, and every strand has its room on paper. put can still find too little "
          "for the copper.")  # fmt: skip
    print(*(f"  {ref}: {'; '.join(whereabouts(s, ref, poses))}" for ref in change.placed), sep="\n")
    moved = [r for r in s.moved(poses) if r not in change.placed]
    print(*([f"These would make way: {', '.join(moved)}"] if moved else []), sep="\n")
    print(*(["What would be given up:", *given] if given else ["Nothing is given up."]), sep="\n")
    return 0


def put(board: Path, file: Path, where: list[Path], new: Path, say: bool) -> int:
    start = time.monotonic()
    change, s, answer = planned(board, file, where, new.stem, MOST, say)
    if answer.one is None or answer.laid is None:
        return _refused(refusal(s, change, answer))
    folder, best, spent = s.move.start, None, 0.0
    for one, laid in s.fits[:COPPERS]:  # a place may do on paper, and its copper come out poorly
        now = Answer(one, laid, [], answer.tried)
        poses = {**s.start, **dict(one.poses)}
        said = told(s, now)
        said["areas"] = {str(k): sorted({p.partition("~")[0] for p in a.pads})
                         for k, a in enumerate(change.areas)}  # fmt: skip
        plan = write(new.stem, said, laid, poses, s.move)
        fixed = Repair(folder / "before.kicad_pcb", Plan.of(plan), bars=False)
        fixed.run(max(EFFORT - spent, 0))
        spent += fixed.scene.spent
        nodes, solid = spoked(fixed.written(), fixed.nodes, fixed.scene)
        (plan / "plan.topology").write_text(dump(fixed.agreed(solid)))
        made = Made(nodes, s, change, laid, said, plan, fixed, poses)
        wrong = [f"WRONG: {w}" for w in made.wrong()]
        ways, flows = [*made.ways()], [*made.flows()]
        wrong += [f"WRONG, for it must be so: {w}" for must, w in (*ways, *flows) if must]
        if best is None or len(wrong) < len(best[0]):
            moved = {*change.placed, *said["parts"], *s.move.about}
            names = lettered(
                nodes,
                change,
                moved,
                fixed.nodes,
                fixed.scene.inside,
                fixed.scene.copper.rules.edge / NM,
            )  # type: ignore[union-attr]
            rows = ["Places:", *made.places(), "Strands:", *made.strands(), *made.long()]
            rows += [*made.pours(), *parted(fixed.holder, s.paper.copper)]
            rows += [f"  chosen: {n} joins its pour with no relief: there is no room for two spokes"
                     for n in solid]  # fmt: skip
            rows += [f"  chosen: a pour, for line {row}: a track so wide has no room"
                     for row in change.poured]  # fmt: skip
            rows += [f"  GIVEN UP: {w}" for must, w in ways if not must]
            if flows:
                rows += ["Currents:", *(f"  {'so' if must is None else 'GIVEN UP'}: {w}"
                                        for must, w in flows if not must)]  # fmt: skip
            rows += ["Lettering:", *(f"  {w}" for w in names)] if names else []
            if s.sourceless:
                rows.append("The board's own source does not fit the change, and was not held to.")
            rows += map(made.plain, fixed.report.words()[: -len(fixed.report.wrong) or None])
            rows += [f"note: {made.plain(w)}" for w in fixed.report.wrong if w.endswith(ANGLED)]
            best = wrong, nodes, rows
            shutil.copytree(plan, folder / "plan", dirs_exist_ok=True)
        if not wrong or spent > EFFORT:
            break
    assert best is not None
    wrong, nodes, rows = best
    shutil.copytree(folder / "plan", OUT / "plans" / new.stem, dirs_exist_ok=True)
    new.parent.mkdir(parents=True, exist_ok=True)
    to = new.with_name(f"{new.stem}-wrong.kicad_pcb") if wrong else new
    for old in (new, new.with_name(f"{new.stem}-wrong.kicad_pcb"),
                new.with_name(f"{new.stem}-drc.json")):  # fmt: skip
        old.unlink(missing_ok=True)
    to.write_text(dumps(nodes) + "\n")
    rules = board.with_suffix(".kicad_pro").read_text()
    to.with_suffix(".kicad_pro").write_text(rules.replace(f"{board.stem}.", f"{to.stem}."))
    new.with_name(f"{new.stem}-circuit.json").write_text(
        json.dumps(circuit(nodes), indent=1) + "\n")  # fmt: skip
    rows += wrong
    rows += [f"No board is made. What there is of it is {to}, to look at."] if wrong else []
    new.with_name(f"{new.stem}-chosen.txt").write_text("\n".join(rows) + "\n")
    print(*rows, sep="\n")
    print(f"{to}, in {time.monotonic() - start:.0f} s")
    return 1 if wrong else 0


def _refused(why: list[str]) -> int:
    print(*why, sep="\n")
    print("No board is made.")
    return 1


def refusal(s: Adder, change: Change, answer: Answer) -> list[str]:
    """Why there is no board: of the placements the one that comes nearest, and all that is wrong
    with it."""
    if len(s.must) > s.limit:
        gone = sorted(s.pushed, key=natural)
        return [f"{len(gone)} parts would have to make way for what moves, and {OTHERS} may: "
                f"{', '.join(gone)}. Place some of them yourself"]  # fmt: skip
    if answer.failed is None:
        if s.nowhere not in change.placed:
            return [f"there is no place for {s.nowhere or 'what has to make way'}: place it"]
        row = change._at.get(s.nowhere) or change.parts[s.nowhere].row
        change.bad(row, f"there is no place for {s.nowhere} on the board, with {OTHERS} other "
                   "parts moving at the most" + why_nowhere(s, s.nowhere))  # fmt: skip
        return change.told()
    one, laid = answer.failed
    assert isinstance(laid, Told)
    poses = {**s.start, **dict(one.poses)}
    for row, why in laid.lost.items():
        change.bad(row, why)
    for net, why in laid.unjoined.items() if not laid.lost else ():
        change.bad(0, f"{net} is not joined, and no line says how it goes: {why}")
    for g in laid.gaps if not laid.lost else ():
        change.bad(0, f"too full: {g}")
    where = [f"{ref} was {'; '.join(whereabouts(s, ref, poses))}" for ref in change.placed]
    return [*change.told(), f"({answer.tried} placements were tried. That is of the best of them"
            + (f", in which {', and '.join(where)}" if where else "") + ")"]  # fmt: skip


def why_nowhere(s: Adder, ref: str) -> str:
    """Which of what must hold of *ref* it is that leaves it no place."""
    musts = [r for r in s.said(ref) if r.must]
    if not musts:
        return ": it is too large for what is left free near there"
    for r in musts:
        one = r.how == "moved" or (r.how == "where" and not r.within)
        if one and (way := s.in_the_way(ref, r)):
            return f": '{r.text}' puts it on {' and '.join(way)}"
    some = s.change.places[ref]
    out = f", where all of this holds: {'; '.join(r.text for r in musts)}"
    for r in (r for r in musts if r.how == "against"):
        there = s.beside(ref, r)
        out += bool(there) * f". At the {r.what[0]} edge there are {', '.join(there)}"
    for r in musts if len(musts) > 1 else ():
        s.change.places[ref] = [x for x in some if x is not r]
        found = any(begun for begun, _ in s.all_begun(None))
        s.change.places[ref] = some
        if found:
            out += f". Without '{r.text}' there is one"
    return out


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
            return check(a.board, a.change, a.footprints)
        return put(a.board, a.change, a.footprints, a.out, a.say)
    except Wrong as wrong:
        return _refused(wrong.why)
    except (ValueError, OSError) as wrong:
        print(f"error: {wrong}")
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
