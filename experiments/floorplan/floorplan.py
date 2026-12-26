"""A floorplan for a board: every part's place, and what the source's wishes had to give.

``solve(board)`` is what ``board.solve()`` is, with a search in place of putting parts down one at
a time. ``build(board, outdir, name)`` is what ``board.build`` is, with such places: pkidl's own
build, router and all, is given them. A floorplan that the router cannot finish has no room for its
wires, and no estimate here tells that well enough. So then the next floorplan is tried, a few in
all, and the router's first run on each says whether to go on with it.

    python experiments/floorplan/floorplan.py experiments/floorplan/sources/fan.py INPUTS
"""

from __future__ import annotations

import argparse
import contextlib
import runpy
import shutil
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from clash import least
from floor import Floor, Spots, prepared
from search import STEPS, Search

from pkidl import Board
from pkidl.build import BuildError, Built
from pkidl.intent import Pour, canonical, conflicts
from pkidl.keep import afresh
from pkidl.placement import Pose, Problem, Solution
from pkidl.route import Freerouting
from pkidl.routing import Job, Run
from pkidl.units import Length

MOST, LEAST, PADS = 16, 2, 500  # floorplans that are routed: so many, for a board of so many pads
OPENED = 3  # runs that are waited for on a board with a layer kept whole, and one on any other


@dataclass(frozen=True)
class Given:
    """A wish that was given up: the line that asked for it, what it asked, and what it got."""

    line: str
    refs: tuple[str, ...]
    asked: str
    got: str
    short: float  # millimetres, or how many parts for a turn or an order
    must: bool = False

    def __str__(self) -> str:
        return f"{self.asked} ({self.line}): {self.got}"


@dataclass(frozen=True)
class Plan:
    """What was found: pkidl's own ``Solution``, the wishes given up, and the points and steps."""

    solution: Solution
    given: tuple[Given, ...]
    cost: float = 0.0
    steps: int = 0
    held: int = 0  # how many wishes and musts there are in all

    @property
    def ok(self) -> bool:
        return self.solution.ok


class Planner:
    """The floorplans of a board, one after another, each from another start."""

    def __init__(self, board: Board, steps: int = STEPS) -> None:
        self.board, self.steps = board, steps
        self.said = canonical(board.statements())
        self.floor: Floor | None = None
        self.first: Spots | None = None  # what the first search found, which the next are like
        self.none: Plan | None = None  # why there is no floorplan, where that is known at once
        if found := conflicts(self.said):
            problems = tuple(Problem((c.part,), str(c)) for c in found)
            self.none = Plan(Solution({}, (), problems, ()), ())
            return
        k = prepared(board, self.said)
        self.own = afresh(board.circuit, board.library, board.extent, self.said, board.edge(),
                          tuple(board.fixed), board.held)  # fmt: skip
        if k.barred or k.unordered:  # what no place mends, in pkidl's words
            self.none = Plan(self.own, ())
            return
        self.floor = Floor(k, self.said)

    def holds(self) -> Plan | None:
        """pkidl's own floorplan, where everything said holds in it."""
        if self.floor is None or not self.own.ok:
            return None
        if not all(self.floor.alone(ref, (p.x.nm, p.y.nm, int(p.rot)))
                   for ref, p in self.own.poses.items() if ref not in self.board.held):  # fmt: skip
            return None  # a pad is nearer a hole than KiCad has it
        return Plan(self.own, (), held=len(self.floor.said.wishes))

    def like(self, plan: Plan) -> None:
        """Have the next floorplans be like *plan*."""
        self.first = {ref: (p.x.nm, p.y.nm, int(p.rot)) for ref, p in plan.solution.poses.items()
                      if ref not in self.board.held}  # fmt: skip

    def plan(self, seed: int = 1) -> Plan:
        """The best a search from *seed* on finds, and the wishes it gave up."""
        if self.floor is None:
            assert self.none is not None
            return self.none
        floor = self.floor
        floor.steps = 0
        search = Search(floor, self.steps, seed)
        search.given = self.own
        got = search.run() if self.first is None else search.another(self.first)
        spots = got.spots
        if self.first is None and not got.bad:
            self.first = spots

        def at(ref: str) -> Any:
            return floor.at(spots, ref)

        given = []
        for w, short in floor.broken(spots):
            what = w.got(at) if w.got is not None else ""
            line = str(w.said.source) if w.said.source else ""
            given.append(Given(line, w.refs, w.asked(), what, round(short, 3), w.must))
        whole = len(floor.said.wishes)
        if got.bad:
            clash = least(floor, got)
            refs = tuple(dict.fromkeys(r for w in clash.musts for r in w.refs)) or clash.refs
            problem = Problem(refs, str(clash), tuple(dict.fromkeys(w.said for w in clash.musts)))
            return Plan(Solution({}, (), (problem,), ()), tuple(given), got.cost, got.steps, whole)
        return Plan(_solution(floor, spots, given), tuple(given), got.cost, got.steps, whole)


def solve(board: Board, steps: int = STEPS) -> Plan:
    """Places for all of *board*'s parts."""
    planner = Planner(board, steps)
    return planner.holds() or planner.plan()


class NoRoom(Exception):
    """The router's first runs left too much unmade for the floorplan to be worth going on with."""


class Glance:
    """pkidl's router, given up where none of its first *runs* makes every connection."""

    def __init__(self, runs: int | None) -> None:
        self.router, self.runs, self.left = Freerouting(), runs, []

    def route(self, job: Job, outdir: Path, name: str, stage: str = "") -> Run:
        run = self.router.route(job, outdir, name, stage)
        self.left.append(run.unrouted or 0)
        if self.runs is not None and len(self.left) >= self.runs and min(self.left) > 0:
            raise NoRoom
        return run


@dataclass(frozen=True)
class Tried:
    """One floorplan that was given to the router: what each run left unmade, what was unmade or
    too thin at the end (None where it did not get so far), and how many wishes it gave up."""

    runs: tuple[int, ...]
    last: int | None
    given: int


def thin(built: Built) -> list[str]:
    """Each stretch of a current's way whose copper is narrower than the current asks."""
    return [str(r.stretch) for m in (built.routed.paths if built.routed else ())
            for r in m.stretches if r.failed or r.neck_failed
            or (r.neck is not None and r.needs is not None and r.neck < r.needs)]  # fmt: skip


Told = Callable[[Built, Plan, list[Tried]], None]


def build(board: Board, outdir: Path, name: str = "built", steps: int = STEPS,
          told: Told = lambda *_: None) -> tuple[Built, Plan, list[Tried]]:  # fmt: skip
    """*board* built by pkidl with a floorplan of these. ``BuildError`` where there is none.
    *told* is given each board that is the best so far, once its files are in *outdir*."""
    planner = Planner(board, steps)
    pads = sum(len(net.pins()) for net in board.nets())
    tries = min(max(PADS // max(pads, 1), LEAST), MOST)  # fewer where the router takes longer
    # A layer kept whole for its pour is only opened to what the first run could not do.
    whole = any(isinstance(s, Pour) and s.whole for s in planner.said)
    runs = OPENED if whole else 1
    tried: list[Tried] = []
    plans: list[tuple[int, int, Plan]] = []
    best: tuple[int, Built, Plan] | None = None
    refused: list[BuildError] = []

    def go(plan: Plan, runs: int | None, at: int) -> bool:
        nonlocal best
        glance, d = Glance(runs), outdir / f"try-{at}"
        places = replace(plan.solution, problems=(*plan.solution.problems, *board._unpoured()))
        object.__setattr__(board, "solve", lambda: places)
        try:
            built = board.build(d, name, router=glance)
        except BuildError as e:  # a pour that cannot be drawn round these places, say
            refused.append(e)
            return False
        except NoRoom:
            tried.append(Tried(tuple(glance.left), None, len(plan.given)))
            plans.append((min(glance.left), at, plan))
            return False
        left = built.routed.unmade + len(thin(built)) if built.routed is not None else 0
        tried.append(Tried(tuple(glance.left), left, len(plan.given)))
        if best is None or left < best[0]:
            best = left, built, plan
            for f in d.glob(f"{name}.kicad_*"):
                shutil.copy(f, outdir)
            told(*best[1:], tried)
        return left == 0

    outdir.mkdir(parents=True, exist_ok=True)
    first = planner.holds()
    if first is not None and go(first, None, 0):
        assert best is not None
        return best[1], best[2], tried
    fewest: int | None = None if first is None else 0
    for n in range(1, tries + 1):
        plan = planner.plan(n)
        if not plan.ok:
            if n == 1 and first is None:
                raise BuildError(name, [str(p) for p in plan.solution.problems])
            continue
        # One that gives up much more than another did is no answer to it.
        if fewest is not None and len(plan.given) > fewest + 1:
            continue
        fewest = len(plan.given) if fewest is None else min(fewest, len(plan.given))
        if go(plan, runs, n):
            break
        if plans and min(p[:2] for p in plans)[1] == n:  # the nearest to being routed yet
            planner.like(plan)
    if best is None or best[0] > 0:
        for left, _, plan in sorted(plans, key=lambda p: p[:2])[:1]:
            if best is None or left < min(tried[0].runs):
                go(plan, None, tries + 1)
    if best is None:
        raise refused[0]
    return best[1], best[2], tried


def _solution(floor: Floor, spots: dict, given: list[Given]) -> Solution:
    """The places as pkidl has a solution, with its own check of them as the judge."""
    k = floor.k
    k.poses = {ref: k.poses[ref] for ref in k.held}
    for ref, (x, y, rot) in spots.items():
        k.poses[ref] = Pose(Length(x), Length(y), rot, floor.said.back[ref])
    k.problems, k.chosen, k.free = {}, {}, ()
    # An area that was a wish and is given up is no problem of the place.
    out = {w.refs[0] for w, _ in floor.broken(spots) if w.kind == "inside"}
    k.areas = {ref: areas for ref, areas in k.areas.items() if ref not in out}
    for g in given:
        k._chose(f"given up: {g}")
    return k._solved()


def load(source: Path, inputs: Path) -> Board:
    """The board of a source, with the circuit, outline and footprints of *inputs*."""
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp) / "inputs"
        shutil.copytree(inputs, d)
        shutil.copy(source, d / "board.py")
        return runpy.run_path(str(d / "board.py"))["board"]


def tell(plan: Plan) -> str:
    out = [str(p) for p in plan.solution.problems]
    out += [f"{'MUST ' if g.must else ''}given up: {g}" for g in plan.given]
    out.append(f"{len(plan.solution.poses)} parts placed, {len(plan.given)} of {plan.held} "
               f"wishes given up, {plan.cost:.0f} points, {plan.steps} steps")  # fmt: skip
    return "\n".join(out)


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("source", type=Path)
    parser.add_argument("inputs", type=Path, help="circuit.json, mechanical.json, footprints/")
    parser.add_argument("--steps", type=int, default=STEPS)
    a = parser.parse_args()
    plan = solve(load(a.source, a.inputs), a.steps)
    with contextlib.suppress(BrokenPipeError):
        print(tell(plan))
    return 0 if plan.ok else 1


if __name__ == "__main__":
    sys.exit(main())
