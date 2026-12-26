"""Whether a repaired board has the topology of the plan that it was made from.

``python experiments/topology/against.py PLAN NEW`` holds the board NEW, which KiCad has filled, to
the folder of a plan of part B, by the comparison of part A. It exits with 0 if they are the same.
"""

from __future__ import annotations

import sys
from collections import defaultdict
from dataclasses import replace
from pathlib import Path

import numpy as np
from copper import NM, Copper, Joint, Pair, Piece, Strand, Via, aside, load
from repair import Plan, corners_at
from same import differences
from shapely.geometry import Point


def drawn(plan: Plan, new: Copper) -> Copper:
    """The plan as a board: each strand by a line through the sides that it goes over."""
    t, said = plan.topology, plan.said
    vias: list[Via] = []
    named: dict[str, Joint] = {n: ("pad", n) for n in new.corners}
    for n, c in said["corners"].items():
        off = aside(n)
        x, y = (int(v - o) for v, o in zip(c["at_nm"], off, strict=True))
        if len(c["layers"]) == len(new.layers):
            named[n] = ("via", len(vias))
            vias.append(Via(c["net"], (x, y), Point(x, y).buffer(c["size_nm"] / 2),
                            tuple(c["layers"])))  # fmt: skip
        else:
            named[n] = ("point", x, y, c["layers"][0])
    strands, at = [], corners_at(new, said)
    for layer in t.layers:
        named |= {n: ("point", *said["points"][n], layer.name) for n in layer.points}
        place = {}
        for (a, b), some in layer.sides.items():
            p, q = (np.array(at[n]) for n in (a, b))
            for k, mark in enumerate(some, 1):
                x, y = np.round(p + (q - p) * (k / (len(some) + 1))).astype(int)
                place[mark] = int(x), int(y)
        for s in layer.strands.values():
            ends = named[s.ends[0]], named[s.ends[1]]
            first, last = (j[1:3] if j[0] == "point" else tuple(map(int, at[n]))
                           for n, j in zip(s.ends, ends, strict=True))  # fmt: skip
            way = (first, *(place[s.name, k] for k in range(1, len(s.word) + 1)), last)
            strands.append(Strand(s.net, layer.name, ends, way, round(float(s.width) * NM),  # type: ignore[arg-type]
                                  t.rest.get(layer.name) == s.net))  # fmt: skip
    pieces, joins, runs = [], defaultdict(list), defaultdict(list)
    for k, (_, net, layer, pads, points) in enumerate(t.pours):
        pieces.append(Piece(net, layer, Point(0, 0), {p: h for p, h in pads if p in new.corners}))
        joins[net] += [(named[p], ("pour", k), layer) for p, _ in pads if named[p][0] != "point"]
        some = [*points, *(p for p, _ in pads if named[p][0] == "point")]
        runs[net] += [(named[p], ("pour", k), layer) for p in some]
    for net, a, b in t.joined:
        for layer in new.layers:
            pair: Pair = (named[a], named[b], layer)
            if all(j[0] != "pad" or layer in new.corners[j[1]].shapes for j in pair[:2]):
                joins[net].append(pair)
    return replace(new, vias=vias, pieces=pieces, strands=strands, rest=t.rest, touching=[],
                   joins=dict(joins), runs=dict(runs), leads=[])  # fmt: skip


def main(argv: list[str]) -> int:
    plan, new = Plan.of(Path(argv[0])), load(Path(argv[1]))
    # From a loose end in a pour every pad of that is reached, and the plan does not say how.
    said, _ = differences(drawn(plan, new), replace(new, leads=[]))
    print(*(said or ["the same topology as the plan"]), sep="\n")
    return 1 if said else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
