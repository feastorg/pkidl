"""Measures of a filled board: what its pours actually came out as.

Run on a board whose zones KiCad has filled (``kicad-cli pcb drc --refill-zones
--save-board``): the fill is KiCad's, not pkidl's model of it.

``python -m pkidl.measure BOARD [NET ...]`` prints each net's regions.
"""

from __future__ import annotations

import math
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from shapely.geometry import Point, Polygon
from shapely.ops import unary_union

from pkidl.fill import _layers, fills
from pkidl.footprint import pad_at
from pkidl.sexpr import Node, find, find_all, parse


@dataclass(frozen=True)
class Regions:
    """A net's filled copper: *pieces* per layer, and *count*, the pieces left once those
    on different layers that share a via or through-hole pad of the net are joined."""

    pieces: dict[str, int]
    count: int


@dataclass(frozen=True)
class Kept:
    """What is left of a pour whose layer was to be kept for it: the *share* of its
    outline that is copper, by pkidl's model of the fill, and how many millimetres of
    track each other net has on the layer (*tracks*), the most first."""

    net: str
    layer: str
    share: float
    tracks: tuple[tuple[str, float], ...]

    def __str__(self) -> str:
        left = f"{self.net} is copper over {self.share:.1%} of its pour on {self.layer}, kept whole"
        if not self.tracks:
            return f"{left}: no other net has a track there"
        each = ", ".join(f"{net} {mm:g} mm" for net, mm in self.tracks)
        return f"{left} but for {sum(mm for _, mm in self.tracks):g} mm of track: {each}"


def left_of(items: Sequence[Node], net: str, layer: str, inside: Polygon, edge: float,
         clearances: dict[str, float] | None = None) -> Kept:  # fmt: skip
    """What a board's *items* leave of *net*'s pour over the whole of *layer*, where the
    board is the area *inside*. Other arguments as for ``pkidl.fill.fills``."""
    pieces = [piece for of, on, piece in fills(list(items), inside, edge, clearances)
              if (of, on) == (net, layer)]  # fmt: skip
    tracks: dict[str, float] = {}
    for item in items:
        if str(item[0]) != "segment":
            continue
        of, on, a, b = (find(item, key) for key in ("net", "layer", "start", "end"))
        assert of is not None and on is not None and a is not None and b is not None
        if str(on[1]) == layer and str(of[-1]) != net:
            long = math.dist((float(a[1]), float(a[2])), (float(b[1]), float(b[2])))
            tracks[str(of[-1])] = tracks.get(str(of[-1]), 0.0) + long
    most = sorted(((of, round(mm, 1)) for of, mm in tracks.items()), key=lambda t: (-t[1], t[0]))
    return Kept(net, layer, unary_union(pieces).area / inside.area, tuple(most))


def shares(board: Node, inside: Polygon | None = None) -> dict[tuple[str, str], float]:
    """For each net and layer *board* (filled) has a pour on, the share of the pour's
    outline that is copper, of the part of the outline that is *inside* the board where
    that is given. A teardrop is not a pour."""
    outlines: dict[tuple[str, str], list[Polygon]] = {}
    copper: dict[tuple[str, str], float] = {}
    for zone in _pours(board):
        net = str((find(zone, "net_name") or find(zone, "net") or [""])[-1])
        for pts in (find(polygon, "pts") for polygon in find_all(zone, "polygon")):
            assert pts is not None
            ring = Polygon([(float(p[1]), float(p[2])) for p in find_all(pts, "xy")]).buffer(0)
            for layer in _layers(zone):
                outlines.setdefault((net, layer), []).append(ring)
        for layer, piece in filled(zone):
            copper[net, layer] = copper.get((net, layer), 0.0) + piece.area
    found = {}
    for key, rings in sorted(outlines.items()):
        outline = unary_union(rings)
        area = (outline if inside is None else outline.intersection(inside)).area
        if area > 0:
            found[key] = copper.get(key, 0.0) / area
    return found


def _pours(board: Node) -> list[Node]:
    """The zones of *board* that are pours of a net: no keepout, and no teardrop, which
    KiCad saves as a zone."""
    found = []
    for z in find_all(board, "zone"):
        n, attr = find(z, "net_name") or find(z, "net"), find(z, "attr")
        if find(z, "keepout") is not None or n is None or not str(n[-1]):
            continue
        if attr is None or find(attr, "teardrop") is None:
            found.append(z)
    return found


def filled(zone: Node) -> list[tuple[str, Polygon]]:
    """KiCad's fill of *zone* as the board has it: each piece with its layer, as the
    one outline it is written as, which reaches each of its holes by a slit. Nothing
    for a zone the board has no fill of."""
    found = []
    for f in find_all(zone, "filled_polygon"):
        layer, pts = find(f, "layer"), find(f, "pts")
        assert layer is not None and pts is not None
        ring = [(float(p[1]), float(p[2])) for p in find_all(pts, "xy")]
        found.append((str(layer[1]), Polygon(ring)))
    return found


def regions(board: Node, nets: set[str] | None = None) -> dict[str, Regions]:
    """Each net's pour regions on *board* (filled), or only *nets*'. A teardrop is not a
    pour."""
    pieces: dict[str, list[tuple[str, Polygon]]] = {}
    for z in _pours(board):
        net = str((find(z, "net_name") or find(z, "net") or [""])[-1])
        if nets is not None and net not in nets:
            continue
        pieces.setdefault(net, []).extend(filled(z))
    joints: dict[str, list[tuple[float, float]]] = {}
    for v in find_all(board, "via"):
        n, at = find(v, "net"), find(v, "at")
        if n is not None and at is not None:
            joints.setdefault(str(n[-1]), []).append((float(at[1]), float(at[2])))
    for fp in find_all(board, "footprint"):
        for pad in find_all(fp, "pad"):
            n = find(pad, "net")
            if n is not None and str(pad[2]) == "thru_hole":
                joints.setdefault(str(n[-1]), []).append(pad_at(fp, pad))
    out = {}
    for net, ps in sorted(pieces.items()):
        parent = list(range(len(ps)))

        def root(i: int, parent: list[int] = parent) -> int:
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i

        for q in joints.get(net, []):
            hit = [i for i, (_, poly) in enumerate(ps) if poly.covers(Point(q))]
            for i in hit[1:]:
                parent[root(i)] = root(hit[0])
        per: dict[str, int] = {}
        for layer, _ in ps:
            per[layer] = per.get(layer, 0) + 1
        out[net] = Regions(per, len({root(i) for i in range(len(ps))}))
    return out


def main(argv: list[str]) -> int:
    """``BOARD [NET ...] [NET=REGIONS ...]``: print the nets' regions; exit 1 if a net
    named with ``=`` has another count."""
    board = parse(Path(argv[1]).read_text())
    want = dict(a.rsplit("=", 1) for a in argv[2:] if "=" in a)
    nets = {a for a in argv[2:] if "=" not in a} | set(want)
    got = regions(board, nets or None)
    bad = 0
    for net, r in got.items():
        print(f"{net}: {r.count} region(s); pieces {r.pieces}")
    for net, n in want.items():
        count = got[net].count if net in got else 0
        if count != int(n):
            print(f"{net}: want {n} region(s), got {count}", file=sys.stderr)
            bad = 1
    return bad


if __name__ == "__main__":
    sys.exit(main(sys.argv))
