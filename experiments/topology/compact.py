"""Least distances along one axis, solved by the longest path, as in compaction.

Each demand is *b* at least so far past *a*. A thing that may not move is at 0, and so is the
one called ``FIXED``. The answer is how far each of the others has to go, the least there is, or
the loop of demands that cannot all hold, which is the reason to give.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass

FIXED = ""


@dataclass(frozen=True)
class Demand:
    """*b* has to go at least *least* further along the axis than *a* does: what the two still
    need, less than nothing where they have room to spare. *why* says it in words."""

    a: str
    b: str
    least: float
    why: str = ""


class Loop(Exception):
    """Demands that cannot all hold, in the order in which each leads to the next."""

    def __init__(self, demands: list[Demand]) -> None:
        super().__init__("; ".join(d.why for d in demands))
        self.demands = demands


def _furthest(start: str, demands: list[Demand], names: set[str]) -> dict[str, float]:
    """How far each has to be past *start* at the least."""
    far = dict.fromkeys(names, -math.inf)
    far[start], by = 0.0, {}
    last = None
    for _ in range(len(names) + 1):
        last = None
        for d in demands:
            if far[d.a] + d.least > far[d.b] + 1:  # a nanometre
                far[d.b], by[d.b], last = far[d.a] + d.least, d, d.b
        if last is None:
            return far
    assert last is not None
    for _ in names:  # back into the loop, and once round it
        last = by[last].a
    loop, at = [], last
    while not loop or at != last:
        loop.append(by[at])
        at = by[at].a
    raise Loop(loop[::-1])


def least(demands: Iterable[Demand]) -> dict[str, float]:
    """How far each thing goes: nowhere if it can stay, and else no further than it has to."""
    some = sorted({d for d in demands if d.a != d.b or d.least > 0},
                  key=lambda d: (d.a, d.b, d.least, d.why))  # fmt: skip
    if bad := [d for d in some if d.a == d.b]:
        raise Loop(bad[:1])
    names = {FIXED} | {n for d in some for n in (d.a, d.b)}
    out = dict.fromkeys(names, 0.0)
    back = [Demand(d.b, d.a, d.least, d.why) for d in some]
    for n in sorted(names - {FIXED}):
        lo = _furthest(FIXED, some, names)[n]
        hi = -_furthest(FIXED, back, names)[n]
        out[n] = min(max(0.0, lo), hi)
        held = [Demand(FIXED, n, out[n], "it is put there"), Demand(n, FIXED, -out[n], "")]
        some += held
        back += [Demand(d.b, d.a, d.least, d.why) for d in held]
    return out
