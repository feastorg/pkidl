"""The targets of ``experiments/retarget`` once more, placed by the floorplan solver.

``make`` writes the inputs of every target under ``build/floorplan/``, by the rules of
``retarget.py`` and with the sources of ``sources/``, whose musts are marked. ``place`` only finds
places, and says what was given up; ``compile`` builds the boards as well, six at once. ``bare`` and
``judge`` are those of ``retarget.py``. ``judge`` writes ``results.jsonl``.
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time
import traceback
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "retarget"))

import retarget  # noqa: E402
from floorplan import Plan, Tried, solve, tell  # noqa: E402
from floorplan import build as floorplan_build  # noqa: E402

from pkidl import Board  # noqa: E402
from pkidl.build import BuildError, Built  # noqa: E402

OUT = HERE.parents[1] / "build" / "floorplan"
AT_ONCE, LIMIT = 4, 900
retarget.OUT = OUT
retarget.SOURCES = {name: (HERE / "sources" / f"{name}.py", given)
                    for name, (_, given) in retarget.SOURCES.items()}  # fmt: skip


def make(source: str, target: str) -> None:
    """The inputs of a target, or why it is left out, as ``retarget.make_all`` has them."""
    said = retarget.make(source, target)
    d = OUT / source / target
    file = d / "inputs" / f"{source}.py"
    if file.exists():
        file.rename(d / "inputs" / "board.py")
    why = [said[1:]] if said.startswith("-") else []
    if not why:
        keep = Board.add
        retarget.rules_of(target)
        try:
            why = retarget.impossible(retarget.load(d / "inputs"))
        finally:
            Board.add = keep
    if why:
        (d / "left-out").write_text("\n".join(why) + "\n")


def _told(plan: Plan) -> dict[str, Any]:
    return {"given": [asdict(g) for g in plan.given], "wishes": plan.held, "steps": plan.steps,
            "cost": round(plan.cost, 1)}  # fmt: skip


def _write(d: Path, said: dict[str, Any]) -> None:
    (d / "built.json").write_text(json.dumps(said, indent=1, ensure_ascii=False) + "\n")


def one(source: str, target: str, build: bool) -> None:
    """Place one target in this process, and build it."""
    d = OUT / source / target
    retarget.rules_of(target)
    began = time.monotonic()
    said: dict[str, Any] = {"built": False}

    def keep(built: Built, plan: Plan, tried: list[Tried]) -> None:
        """The best board so far: it counts if the time runs out on the next."""
        r = built.routed
        _write(
            d,
            _told(plan)
            | {
                "tried": [asdict(t) for t in tried],
                "built": True,
                "unmade": r.unmade if r else None,
                "judge": r.judge if r else "",
                "left": [str(c) for c in r.left] if r else [],
                "paths": [str(m) for m in r.paths] if r else [],
                "unprinted": list(built.unprinted),
            },
        )

    try:
        board = retarget.load(d / "inputs")
        if not build:
            plan = solve(board)
            print(
                source,
                target,
                "places" if plan.ok else "NO PLACE",
                f"{time.monotonic() - began:.1f} s",
            )
            print("  " + tell(plan).replace("\n", "\n  "))
            return
        keep(*floorplan_build(board, d, told=keep))
        return
    except BuildError as e:
        said["problems"] = list(e.problems)
    except Exception as e:
        said |= {"raised": f"{type(e).__name__}: {e}", "trace": traceback.format_exc()}
    _write(d, said)


def in_turn(job: tuple[str, str], do: str) -> None:
    source, target = job
    d = OUT / source / target
    if (d / "left-out").exists() or (do == "one" and (d / "built.json").exists()):
        return
    began = time.monotonic()
    with (d / f"{do}.log").open("w") as log:
        p = subprocess.Popen([sys.executable, __file__, do, source, target], stdout=log,
                             stderr=subprocess.STDOUT, start_new_session=True,
                             env={**os.environ, "OMP_NUM_THREADS": "1"})  # fmt: skip
        try:
            p.wait(LIMIT)
        except subprocess.TimeoutExpired:
            os.killpg(p.pid, signal.SIGKILL)
            p.wait()
    took = round(time.monotonic() - began, 1)
    if do != "one":
        print((d / f"{do}.log").read_text(), end="", flush=True)
        return
    file = d / "built.json"
    said = json.loads(file.read_text()) if file.exists() else {
        "built": False, "raised": f"it ended with {p.returncode} after {took} s"}  # fmt: skip
    file.write_text(json.dumps(said | {"seconds": took}, indent=1, ensure_ascii=False) + "\n")
    print(source, target, f"unmade {said.get('unmade')}" if said["built"] else "not built",
          f"{len(said.get('given', []))} given up", took, flush=True)  # fmt: skip


def judged(job: tuple[str, str]) -> dict:
    done = subprocess.run([sys.executable, __file__, "row", *job], capture_output=True, text=True)
    if done.returncode:
        raise SystemExit(done.stderr)
    return json.loads(done.stdout)


def row(source: str, target: str) -> dict:
    """What ``retarget.judge`` says, and that no must was given up."""
    said = retarget.judge(source, target)
    if "left_out" in said:
        return said
    built = json.loads((OUT / source / target / "built.json").read_text())
    said |= {k: built.get(k) for k in ("given", "wishes", "steps")}
    if musts := [g for g in built.get("given", []) if g["must"]]:
        said["passes"] = False
        said["fails"] = [*said["fails"], f"{len(musts)} musts given up"]
    return said


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("do", choices=("make", "place", "compile", "bare", "judge", "one", "row",
                                       "look"))  # fmt: skip
    parser.add_argument("source", nargs="?")
    parser.add_argument("target", nargs="?")
    a = parser.parse_args()
    if a.do in ("one", "look"):
        return one(a.source, a.target, a.do == "one")
    if a.do == "row":
        return print(json.dumps(row(a.source, a.target), ensure_ascii=False))
    if a.do == "bare":
        return retarget.bare(a.source, a.target)
    targets = a.target.split(",") if a.target else retarget.TARGETS
    sources = a.source.split(",") if a.source and a.source != "all" else retarget.SOURCES
    jobs = [(s, t) for t in targets for s in sources]
    if a.do == "make":
        for job in jobs:
            make(*job)
        return None
    todo: Callable = judged if a.do == "judge" else (
        lambda job: in_turn(job, "one" if a.do == "compile" else "look"))  # fmt: skip
    with ThreadPoolExecutor(AT_ONCE) as pool:
        rows = list(pool.map(todo, jobs))
    if a.do == "judge":
        text = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
        (HERE / "results.jsonl").write_text(text)
    return None


if __name__ == "__main__":
    main()
