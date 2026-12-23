"""The fewest other parts that have to move when the left edge and what is on it go in.

``python experiments/topology/fewest.py solar-charger 1.4`` tries one distance. Held to: no body
over another, the source's ``pads_apart`` and ``bodies_apart``, the clearance, the board's edge
and its holes, all by pkidl's outlines, so a connector with no courtyard has a body too. What
``place(...)`` and ``row(...)`` say is given up where it must be, and each is listed.

A part that is not clear of the parts the move is about has to move, whatever else does: their
number is the least there can be. A placement that moves those alone shows it to be enough.
"""

from __future__ import annotations

import sys
from itertools import islice, permutations

import numpy as np
from controls import keeper, laid_out
from judge import LIMITS

from pkidl.keep import _Keeper
from pkidl.placement import Pose, _moved, _turned
from pkidl.units import Length

STEP = 250_000  # nanometres: the grid a part looks for a place on
FAR = 15_000_000  # nanometres: how far off a place that keeps what is said is looked for
ORDERS = 24  # how many orders the parts are placed in


def clear(k: _Keeper, ref: str, pose: Pose, of: set[str]) -> bool:
    turned = _turned(k.shapes[ref], pose.rot, pose.back)
    x, y = pose.x.nm, pose.y.nm
    return k._clear(ref, _moved(turned.box, x, y), pose.back, turned.through, of, True,
                    (turned, x, y))  # fmt: skip


def units(k: _Keeper, refs: set[str]) -> list[tuple[str, ...]]:
    """*refs*, those of one row together: they move as one."""
    return sorted({tuple(r for r in k.units[ref] if r in refs) for ref in refs})


def places(k: _Keeper, unit: tuple[str, ...], done: set[str]):
    """Where *unit* is clear of the parts *done*, the nearest to where it was first."""
    x0, y0, x1, y1 = k.board
    n = max(x1 - x0, y1 - y0) // STEP
    steps = np.arange(-n, n + 1) * STEP
    dx, dy = (a.ravel() for a in np.meshgrid(steps, steps))
    turns = (0, 90, 180, 270) if len(unit) == 1 else (0,)
    found = []
    for turn in turns:
        ok = np.ones(dx.shape, dtype=bool)
        for ref in unit:
            was = k.poses[ref]
            a = _moved(_turned(k.shapes[ref], (was.rot + turn) % 360, was.back).box, was.x.nm,
                       was.y.nm)  # fmt: skip
            ok &= (a[0] + dx >= x0) & (a[1] + dy >= y0) & (a[2] + dx <= x1) & (a[3] + dy <= y1)
            for other in done:  # by the outlines alone, which is most of it
                b = k._box(other) if other not in k.held else k._outer_box(other)
                ok &= ((a[2] + dx <= b[0]) | (a[0] + dx >= b[2])
                       | (a[3] + dy <= b[1]) | (a[1] + dy >= b[3]))  # fmt: skip
        found += [(int(dx[i]) ** 2 + int(dy[i]) ** 2, turn, int(dx[i]), int(dy[i]))
                  for i in np.flatnonzero(ok)]  # fmt: skip
    for far, turn, x, y in sorted(found):
        poses = {}
        for ref in unit:
            was = k.poses[ref]
            poses[ref] = Pose(Length(was.x.nm + x), Length(was.y.nm + y), (was.rot + turn) % 360,
                              was.back)  # fmt: skip
        if all(clear(k, ref, pose, done) for ref, pose in poses.items()):
            yield far, poses


def place(k: _Keeper, order: tuple[tuple[str, ...], ...], stay: set[str]) -> dict[str, Pose] | None:
    """A place for each unit in turn: the nearest where all that is said of it holds, or else
    the nearest. Nothing where one has none."""
    was, done = dict(k.poses), set(stay)
    try:
        for unit in order:
            first = None
            for far, poses in places(k, unit, done):
                first = first or poses
                if far > FAR**2:
                    break
                before = {ref: k.poses[ref] for ref in unit}
                k.poses.update(poses)
                if not any(k._breaks(ref) for ref in unit):
                    first = poses
                    break
                k.poses.update(before)
            if first is None:
                return None
            k.poses.update(first)
            done |= set(unit)
        return {ref: k.poses[ref] for unit in order for ref in unit}
    finally:
        k.poses = was


def fewest(name: str, by: float) -> None:
    about = {ref for ref in LIMITS[name]["about"]}
    k = keeper(laid_out(name, by=by, moves={r: (by, 0, 0) for r in about if r[:2] != "MH"}))
    others = set(k.poses) - about
    must = {ref for ref in others if not clear(k, ref, k.poses[ref], about)}
    print(f"\n{name}, {by:g} mm: {len(must)} have to move: {', '.join(sorted(must))}")
    best = None
    for order in islice(permutations(units(k, must)), ORDERS):
        if (found := place(k, order, set(k.poses) - must)) is None:
            continue
        was, k.poses = k.poses, {**k.poses, **found}
        given_up = [f"{r}: {p}" for r in k.poses if r not in k.held and (p := k._breaks(r))]
        k.poses = was
        far = sum(abs(p.x.nm - was[r].x.nm) + abs(p.y.nm - was[r].y.nm) for r, p in found.items())
        if best is None or (len(given_up), far) < best[:2]:
            best = len(given_up), far, given_up, found
    if best is None:
        print("  no place found for these alone")
        return
    for ref, p in sorted(best[3].items()):
        q = k.poses[ref]
        print(f'  "{ref}": ({p.x.mm - q.x.mm:g}, {p.y.mm - q.y.mm:g}, {(p.rot - q.rot) % 360:g}),')
    print(*(f"  given up: {s}" for s in best[2]), sep="\n")


if __name__ == "__main__":
    fewest(sys.argv[1], float(sys.argv[2]))
