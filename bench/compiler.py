"""``compile``: a finished board made of a board file, and what became of what the file says.

A board file is a source, ``board.py``, or a list of needs, ``needs.toml``, which
``experiments/floorplan/needs.py`` says to the same solver. A container has one of the two.

    compile board.py -o finished.kicad_pcb             places, routes, fills and checks the board
    compile board.py --places                          only finds the places, in a minute or so
    compile board.py --places -o places.kicad_pcb      and draws them, with no track

It is ``experiments/floorplan`` as it is run there: the floorplan solver, pkidl's build with
Freerouting, and the next floorplan where the router cannot finish one, for 15 minutes at the most.
Every run begins from nothing: a ``layout.json`` is not read. The board file is taken with the
``circuit.json``, ``mechanical.json`` and ``footprints/`` beside it.

The search and the router give the same each time, and only the clock does not: it decides how many
floorplans are tried. So the board that was kept is counted among those that were the best so far,
and ``finished.compiled.json`` says which it is. With ``--again`` that file the same board is made
again, however long it takes.
"""

from __future__ import annotations

import argparse
import json
import os
import runpy
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import traceback
from collections import Counter
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
SOLVER = HERE if (HERE / "floorplan.py").is_file() else HERE.parent / "experiments" / "floorplan"
# In a container what is beside this file says which of the two it takes.
TAKES = (".py", ".toml") if SOLVER != HERE else (
    ".toml",) if (HERE / "needs.py").is_file() else (".py",)  # fmt: skip
LIMIT = 900  # seconds
INPUTS = ("circuit.json", "mechanical.json", "footprints")
SHOWN = 12  # of KiCad's findings of one kind
NONE = 9999  # connections left by a floorplan no run of the router came to an end on


class Enough(Exception):
    """The board that is made again is there."""


class Unread(Exception):
    """The list of needs cannot be read, and why."""


# In a process of its own, which can be stopped with the router it runs


def work(file: Path, out: Path, again: int | None, places: bool) -> None:
    """Make the board of *file* into *out*, ``built.*``, and say what came of it in
    ``said.json`` as it goes. With *again* it ends at the best board of that number."""
    sys.path.insert(0, str(SOLVER))
    sys.path.append(str(file.parent))  # what else of its own the board file imports
    from floorplan import Plan, Tried, build, solve, thin

    from pkidl.build import BuildError, Built
    from pkidl.intent import Route

    said: dict[str, Any] = {"best": 0}

    def write() -> None:
        now = out / "said.json.new"
        now.write_text(json.dumps(said, ensure_ascii=False))
        now.replace(out / "said.json")

    def planned(plan: Plan) -> dict[str, Any]:
        return {"parts": len(plan.solution.poses), "wishes": plan.held,
                "given": [{"must": g.must, "said": str(g)} for g in plan.given],
                "problems": [str(p) for p in plan.solution.problems]}  # fmt: skip

    def keep(built: Built, plan: Plan, tried: list[Tried]) -> None:
        r = built.routed
        said.update(planned(plan), best=said["best"] + 1, tried=len(tried), built=True,
                    unmade=r.unmade if r else None, left=[str(c) for c in r.left] if r else [],
                    paths=[str(m) for m in r.paths] if r else [], thin=thin(built),
                    unprinted=list(built.unprinted))  # fmt: skip
        write()
        if said["best"] == again:
            raise Enough

    def read() -> Any:
        if file.suffix != ".toml":
            return runpy.run_path(str(file)).get("board")
        import needs

        try:
            return needs.board(file)
        except needs.Wrong as e:
            raise Unread(str(e)) from None

    try:
        board = read()
        if board is None:
            said["raised"] = f"{file.name} has no `board`: that is the name it is looked for by"
        elif places:
            plan = solve(board)
            said.update(planned(plan))
            if plan.ok:
                for statement in [s for s in board.statements() if isinstance(s, Route)]:
                    del board._statements[statement]
                object.__setattr__(board, "solve", lambda: plan.solution)
                board.layout = None
                board.build(out, "built")
        else:
            build(board, out, told=keep)
    except Enough:
        pass
    except Unread as e:
        said["unread"] = str(e)
    except BuildError as e:
        said["problems"] = list(e.problems)
    except Exception as e:
        # From the board file on: what ran it is of no use to who wrote it.
        at = e.__traceback__
        while at is not None and at.tb_frame.f_code.co_filename != str(file):
            at = at.tb_next
        said["raised"] = "".join(traceback.format_exception(type(e), e, at or e.__traceback__))
    said["done"] = True
    write()


def run(file: Path, inputs: Path, out: Path, *, again: int | None = None, places: bool = False,
        limit: float = LIMIT) -> dict[str, Any]:  # fmt: skip
    """The board of *file*, with *inputs*, in *out*: ``built.kicad_pcb`` and what goes with it.
    What came of it is given back; ``done`` is not in it where the time ran out."""
    with tempfile.TemporaryDirectory() as tmp:
        d, made = Path(tmp) / "board", Path(tmp) / "out"
        made.mkdir()
        shutil.copytree(inputs / "footprints", d / "footprints")
        for name in INPUTS[:2]:
            shutil.copy(inputs / name, d)
        for one in {file} if file.suffix == ".toml" else file.parent.glob("*.py"):
            shutil.copy(one, d)
        cmd = [sys.executable, __file__, "--work", d / file.name, made, str(again or 0),
               str(int(places))]  # fmt: skip
        # One thread, and one order of what has none: the same each time.
        env = {**os.environ, "OMP_NUM_THREADS": "1", "PYTHONHASHSEED": "0"}
        began = time.monotonic()
        with (made / "log").open("w") as log:
            p = subprocess.Popen(cmd, cwd=made, stdin=subprocess.DEVNULL, stdout=log,
                                 stderr=subprocess.STDOUT, env=env,
                                 start_new_session=True)  # fmt: skip
            timed_out = False
            try:
                p.wait(limit)
            except subprocess.TimeoutExpired:
                timed_out = True
            finally:  # and the router with it, whatever ends this
                if p.poll() is None:
                    os.killpg(p.pid, signal.SIGKILL)
                    p.wait()
        there = made / "said.json"
        said = json.loads(there.read_text()) if there.exists() else {"best": 0}
        said["seconds"] = round(time.monotonic() - began)
        if "done" not in said and not timed_out:
            said["raised"] = f"it ended with {p.returncode}:\n{(made / 'log').read_text()[-2000:]}"
        said["floorplans"] = sorted(_left(d) for d in made.glob("try-*"))
        out.mkdir(parents=True, exist_ok=True)
        for one in made.glob("built.kicad_*"):
            shutil.copy(one, out)
    return said


def _left(d: Path) -> int:
    """How many connections the router's best run on one floorplan left unmade."""
    from pkidl.route import unrouted

    said = [unrouted(log.read_text(errors="replace")) for log in d.glob("freerouting*.log")]
    return min((n for n in said if n is not None), default=NONE)


# What is told


def checked(board: Path) -> dict | None:
    """KiCad's report on *board*, whose pours it fills and saves; None where there is no KiCad."""
    from pkidl.kicad import kicad_command

    if (cmd := kicad_command()) is None:
        return None
    report = board.with_name(f"{board.stem}-drc.json")
    subprocess.run([*cmd, "pcb", "drc", "--refill-zones", "--save-board", "--severity-all",
                    "--format", "json", "-o", str(report), str(board)],
                   check=True, capture_output=True, timeout=1800)  # fmt: skip
    return json.loads(report.read_text())


def told(said: dict[str, Any], limit: float) -> list[str]:
    """What came of it, but for what KiCad says, a line each."""
    if "unread" in said:
        return ["NO BOARD: the list of needs cannot be read.", f"  {said['unread']}"]
    if "raised" in said:
        return ["NO BOARD: the board file did not run to its end.", said["raised"].rstrip()]
    if said.get("problems"):
        return ["NO BOARD: there is no place for every part.",
                *(f"  {p}" for p in said["problems"])]  # fmt: skip
    timed_out = "" if "done" in said else f" The time ran out, {limit / 60:g} minutes."
    if "parts" not in said:
        out, tried = [f"NO BOARD.{timed_out}"], said["floorplans"]
        if not tried:
            return [*out, "  No floorplan was found by then."]
        nearest = f" The nearest left {tried[0]} connections unmade." if tried[0] != NONE else ""
        return [*out, f"  The router was given {len(tried)} floorplans and finished none.{nearest}",
                "  --places draws where the parts go."]  # fmt: skip
    given = [g["said"] for g in said["given"] if not g["must"]]
    out = [f"Places for {said['parts']} parts. Of {said['wishes']} things asked, {len(given)} "
           f"wishes were given up{':' if given else '.'}"]  # fmt: skip
    out += [f"  {g}" for g in given]
    out += [f"  A MUST DOES NOT HOLD: {g['said']}" for g in said["given"] if g["must"]]
    if not said.get("built"):
        return out
    out.append(f"Routed: the best of {said['tried']} floorplans.{timed_out}")
    if said["unmade"]:
        out.append(f"  {said['unmade']} connections are NOT MADE")
    out += [f"  cut off from its pour: {c}" for c in said["left"]]
    out += [f"  {p}" for p in said["paths"]]
    out += [f"  TOO LITTLE COPPER for its current: {t}" for t in said["thin"]]
    labels = [u for u in said["unprinted"] if "'s label " in u]
    out += [f"  NOT PRINTED: {u}" for u in labels]
    if other := len(said["unprinted"]) - len(labels):
        out.append(f"  {other} references had no clear place, and are on the fab layer")
    return out


def by_kicad(report: dict | None) -> tuple[list[str], int]:
    """What KiCad says of the board, and how many errors and connections not made it has."""
    if report is None:
        return ["KiCad is not here: the pours are not filled, and nothing was checked."], 0
    kinds: dict[str, list[dict]] = {}
    warnings: Counter[str] = Counter()
    for v in report["violations"]:
        if v["type"].startswith("lib_footprint"):
            continue
        if v["severity"] == "error":
            kinds.setdefault(v["type"], []).append(v)
        else:
            warnings[v["type"]] += 1
    if open_ends := report.get("unconnected_items"):
        kinds["unconnected_items"] = open_ends
    n = sum(map(len, kinds.values()))
    out = [f"KiCad finds {n} errors:" if n else "KiCad finds no error, and all connected."]
    for kind, items in sorted(kinds.items()):
        for item in items[:SHOWN]:
            of = " and ".join(str(i.get("description", "")) for i in item.get("items", []))
            out.append(f"  {kind}: {item.get('description', '')}: {of}")
        if len(items) > SHOWN:
            out.append(f"  {kind}: and {len(items) - SHOWN} more")
    if warnings:
        out.append("Its warnings: " + ", ".join(f"{n} {k}" for k, n in sorted(warnings.items())))
    return out, n


def main(argv: list[str]) -> int:
    if argv[:1] == ["--work"]:
        work(Path(argv[1]), Path(argv[2]), int(argv[3]) or None, argv[4] == "1")
        return 0
    parser = argparse.ArgumentParser(prog="compile", description="A finished board of a board file")
    parser.add_argument("file", type=Path, metavar="board.py" if ".py" in TAKES else "needs.toml")
    parser.add_argument("-o", dest="out", type=Path, metavar="finished.kicad_pcb")
    parser.add_argument("--places", action="store_true", help="only find the places")
    parser.add_argument("--again", type=Path, metavar="finished.compiled.json",
                        help="make the board again that this file was written with")  # fmt: skip
    a = parser.parse_args(argv)
    if a.out is None and not a.places:
        parser.error("say where the board goes: -o finished.kicad_pcb")
    if a.out is not None and a.out.suffix != ".kicad_pcb":
        parser.error(f"-o {a.out}: a board's name ends in .kicad_pcb")
    file = a.file.resolve()
    if file.suffix not in TAKES:
        parser.error(f"{file.name}: what is compiled here ends in {' or '.join(TAKES)}")
    if missing := [n for n in (file.name, *INPUTS) if not (file.parent / n).exists()]:
        parser.error(f"not in {file.parent}: {', '.join(missing)}")
    again = json.loads(a.again.read_text())["best"] if a.again else None
    limit = 4 * LIMIT if again else LIMIT
    with tempfile.TemporaryDirectory() as tmp:
        made = Path(tmp)
        said = run(file, file.parent, made, again=again, places=a.places, limit=limit)
        print(f"After {said['seconds']} s:", *told(said, limit), sep="\n")
        if a.out is None:
            return 0 if "parts" in said and not said["problems"] else 1
        # What an earlier run left is not taken for this one's.
        for suffix in (".kicad_pcb", ".kicad_pro", ".kicad_dru", ".compiled.json"):
            a.out.with_suffix(suffix).unlink(missing_ok=True)
        if not (made / "built.kicad_pcb").exists():
            return 1
        for one in sorted(made.glob("built.kicad_*")):
            text = one.read_text()
            if one.suffix != ".kicad_pcb":
                text = text.replace("built.kicad_", f"{a.out.stem}.kicad_")
            a.out.with_suffix(one.suffix).write_text(text)
    if a.places:
        print(f"{a.out} has the parts where they go, and no track.")
        return 0
    a.out.with_suffix(".compiled.json").write_text(json.dumps({"best": said["best"]}) + "\n")
    lines, wrong = by_kicad(checked(a.out))
    print(*lines, sep="\n")
    short = said["unmade"] or said["thin"] or any(g["must"] for g in said["given"])
    end = "NOT FINISHED: see above" if short else "with the errors above" if wrong else "finished"
    print(f"{a.out} is written, {end}.")
    return 1 if short or wrong else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
