"""A board for another target: what ``retarget.toml`` asks for, as an attempt starts from it.

A target is made by the rules of ``experiments/floorplan/held_back.py``, by its own functions: a new
outline with the holes moved with it, or coarser rules. The circuit and the footprints are those of
the board it was. ``bench.py`` has the rest, for these tasks as for its others.
"""

from __future__ import annotations

import importlib
import json
import re
import shutil
import sys
import tempfile
import tomllib
from functools import cache
from pathlib import Path

BENCH = Path(__file__).resolve().parent
ROOT = BENCH.parent
SOLVER = ROOT / "experiments" / "floorplan"
GUIDE = "source-guide.md"
LIST, LIST_GUIDE = "needs.toml", "needs-guide.md"


@cache
def _rules():
    """``held_back.py``, which has the targets' rules and where each source's inputs are."""
    sys.path[:0] = [str(SOLVER)]
    try:
        return importlib.import_module("held_back")
    finally:
        sys.path.remove(str(SOLVER))


def was(source: str) -> Path:
    """The corpus directory with the inputs of the board that *source* was written for."""
    return _rules().retarget.SOURCES[source][1]


@cache
def _made(source: str, target: str) -> tempfile.TemporaryDirectory:
    held, made, old = _rules(), tempfile.TemporaryDirectory(), was(source)
    new = Path(made.name)
    mech, parts = (json.loads((old / f).read_text()) for f in ("mechanical.json", "circuit.json"))
    if target in held.retarget.SCALE:
        held.scaled(mech, *held.retarget.SCALE[target])
    elif target == "C2":  # a quarter of the shorter side, off the second corner of the four
        held.cornered(mech, 4, 1)
    elif target != "R":  # which changes the rules alone
        raise ValueError(f"no rule here for the target {target}")
    for name, what in (("mechanical.json", mech), ("circuit.json", parts)):
        (new / name).write_text(json.dumps(what, indent=1, sort_keys=True) + "\n")
    shutil.copytree(old / "footprints", new / "footprints")
    return made


def inputs(source: str, target: str) -> Path:
    """The directory with *target*'s ``circuit.json``, ``mechanical.json`` and ``footprints/``."""
    return Path(_made(source, target).name)


def board_file(source: str, target: str) -> str:
    """The source as it is committed. A maker's coarser rules are in no input but in the source:
    there the two numbers of its ``rules()`` are the target's, and nothing else is changed."""
    text = (SOLVER / "sources" / f"{source}.py").read_text()
    if target != "R":
        return text

    def coarser(found: re.Match) -> str:
        return f"{found[1]}{float(found[2]) * _rules().retarget.COARSER:g} * mm"

    text, n = re.subn(r"(?<=board\.rules\()(track=)([\d.]+) \* mm", coarser, text)
    text, m = re.subn(r"(?<=\* mm, )(clearance=)([\d.]+) \* mm", coarser, text)
    if (n, m) != (1, 1):
        raise ValueError(f"the rules of {source} are not where they were")
    return text


def tasks() -> dict[str, dict]:
    """Each task of ``retarget.toml``, and under ``<task>-before`` the board it was, whose gates a
    finished board has to pass before anybody is given it."""
    asked = tomllib.loads((BENCH / "retarget.toml").read_text())
    boards = tomllib.loads((BENCH / "tasks.toml").read_text())
    found = {}
    for name, t in asked.items():
        t = {**boards.get(t.get("like", ""), {}), **t}
        found[name] = t
        if not t.get("unplaced"):
            keep = ("rules", "power", "currents", "brief")
            found[f"{name}-before"] = {k: t[k] for k in keep if k in t} | {"before": name}
    return found


def listed(points: list[dict]) -> str:
    """The points as both arms are given them."""
    return "\n".join(f"{i}. {p['say']}{' (By eye.)' if p['by'] == 'eye' else ''}"
                     for i, p in enumerate(points, 1))  # fmt: skip
