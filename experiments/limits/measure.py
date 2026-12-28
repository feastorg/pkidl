"""How much of a finished board follows from its circuit, its outline and a few rules.

The boards of ``corpus/`` are read to be measured and for nothing else; no place is written out.

``told`` says a finished placement in bits, one part after another, to a millimetre and a quarter
turn. The next part is always the one with most nets in common with those down, so the order needs
no telling. Without rules a part costs the logarithm of the free places it has. With rules the
places are put in order, best first, by the length of its nets to what is down, for a connector by
the edge, and with a supply's net counted a fifth. The place it really has is told by its rank, at
the logarithm of the rank and of the sum that makes such a code complete. That is what this rule
needs to give back this board: a better rule needs less, and another place may be as good.

    python experiments/limits/measure.py            # writes measure.json beside this
    python experiments/limits/measure.py tell       # the figures of the survey, from measure.json
    python experiments/limits/measure.py sources    # how small the board files pack
"""

from __future__ import annotations

import io
import json
import math
import random
import re
import sys
import tokenize
import zlib
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np
import shapely
from shapely.geometry import MultiPoint, Polygon, box

from pkidl.edge import shape
from pkidl.sexpr import find, find_all, parse

HERE = Path(__file__).resolve().parent
CORPUS = HERE.parents[1] / "corpus"
CONNECTOR = re.compile(r"(J|P|CON|BJ|BT)\d+$")
CRYSTAL = re.compile(r"(X|Y)\d+$")
CHIP = re.compile(r"(U|IC|M|ESP)\d+$")
SUPPLY = re.compile(r"(\+|/?\d+V|/?V(CC|DD|EE|IN|OUT|BUS|BAT|PP)$|/.*PWR$|/?3V3)", re.I)
STEP, SUPPLY_WEIGHT = 1.0, 0.2
PITCH = 0.4  # mm: a track and a gap of 0.2 each


@dataclass(frozen=True)
class Part:
    ref: str
    name: str
    at: tuple[float, float]
    turn: float
    back: bool
    pads: np.ndarray  # its pads' middles from its own, as it lies: turned and maybe mirrored
    nets: tuple[str, ...]
    body: tuple[float, float, float, float]  # the box of its body and pads, the same way
    through: bool


def turned(xy: np.ndarray, quarter: int) -> np.ndarray:
    for _ in range(quarter % 4):
        xy = np.stack([xy[:, 1], -xy[:, 0]], 1)
    return xy


def read(d: Path, pcb_file: Path | None = None) -> tuple[list[Part], Polygon, list, list, dict]:
    pcb = parse((pcb_file or d / "reference.kicad_pcb").read_text())
    mech = json.loads((d / "mechanical.json").read_text())
    circuit = json.loads((d / "circuit.json").read_text())
    known = {p["ref"] for p in circuit["parts"]} - {h["ref"] for h in mech["holes"]}
    parts, seen = [], set()
    for fp in find_all(pcb, "footprint"):
        ref = next((p[2] for p in find_all(fp, "property") if p[1] == "Reference"), "")
        at = find(fp, "at")
        if ref not in known or ref in seen or at is None:
            continue
        seen.add(ref)
        rot = float(at[3]) if len(at) > 3 else 0.0
        c, s = math.cos(math.radians(rot)), math.sin(math.radians(rot))

        def lie(x: float, y: float, c=c, s=s) -> tuple[float, float]:
            return x * c + y * s, -x * s + y * c

        pads, nets, points, court, through = [], [], [], [], False
        for pad in find_all(fp, "pad"):
            where, size, net = find(pad, "at"), find(pad, "size"), find(pad, "net")
            x, y = float(where[1]), float(where[2])
            w, h = float(size[1]) / 2, float(size[2]) / 2
            if len(where) > 3 and round((float(where[3]) - rot) / 90) % 2:
                w, h = h, w
            points += [lie(x + i * w, y + j * h) for i in (-1, 1) for j in (-1, 1)]
            through |= find(pad, "drill") is not None
            if net is not None and str(net[-1]):
                pads.append(lie(x, y))
                nets.append(str(net[-1]))
        for layers in (("F.CrtYd", "B.CrtYd"), ("F.Fab", "B.Fab"), ("F.SilkS", "B.SilkS")):
            for item in fp[2:]:
                on = find(item, "layer") if isinstance(item, list) else None
                if on is None or str(on[1]) not in layers or not str(item[0]).startswith("fp_"):
                    continue
                if str(item[0]) in ("fp_line", "fp_rect"):
                    ends = [find(item, k) for k in ("start", "end")]
                    court += [lie(float(e[1]), float(e[2])) for e in ends if e]
            if court:
                break
        if not pads:
            continue
        a = np.array(points + court)
        parts.append(Part(ref, str(fp[1]), (float(at[1]), float(at[2])), rot,
                          str(find(fp, "layer")[1]) == "B.Cu", np.array(pads), tuple(nets),
                          (*a.min(0), *a.max(0)), through))  # fmt: skip
    segments = [(str(find(s, "net")[-1]), str(find(s, "layer")[1]), float(find(s, "width")[1]),
                 [float(v) for v in (*find(s, "start")[1:3], *find(s, "end")[1:3])])
                for s in find_all(pcb, "segment") if find(s, "net")]  # fmt: skip
    vias = [str(find(v, "net")[-1]) for v in find_all(pcb, "via") if find(v, "net")]
    zones = {str(find(z, "net")[-1]) for z in find_all(pcb, "zone") if find(z, "net")}
    return parts, shape(mech["outline"]), segments, vias, {"zones": zones}


def tree(points: np.ndarray, square: bool = False) -> float:
    """The length of the shortest tree that joins *points* by straight lines, or by lines along
    the board's two ways."""
    left, near, total = np.ones(len(points), bool), np.full(len(points), np.inf), 0.0
    i = 0
    for _ in range(len(points) - 1):
        left[i] = False
        away = np.abs(points - points[i]).T
        near = np.minimum(near, away.sum(0) if square else np.hypot(*away))
        i = int(np.argmin(np.where(left, near, np.inf)))
        total += float(near[i])
    return total


class Places:
    """Every place a part might have on a board, to ``STEP`` and a quarter turn."""

    def __init__(self, board: Polygon, parts: list[Part]) -> None:
        self.board, self.parts = board, parts
        self.gnd = max(sorted({n for p in parts for n in p.nets if "GND" in n.upper()}),
                       key=lambda n: sum(p.nets.count(n) for p in parts), default="")  # fmt: skip

    def grid(self, p: Part) -> tuple[np.ndarray, np.ndarray]:
        x0, y0, x1, y1 = self.board.bounds
        return tuple(at + STEP * np.arange(math.ceil((lo - at) / STEP), (hi - at) // STEP + 1)
                     for lo, hi, at in ((x0, x1, p.at[0]), (y0, y1, p.at[1])))  # fmt: skip

    def free(
        self, p: Part, down: list[Part], inside: bool = False
    ) -> tuple[np.ndarray, np.ndarray]:
        """The places *p* can have beside *down*, as (quarter, x, y), and what each costs. The
        first is the place it has. A connector may hang over the edge, unless *inside*."""
        xs, ys = self.grid(p)
        gx, gy = (g.ravel() for g in np.meshgrid(xs, ys))
        spots, costs = [np.array([[0, *p.at]])], [self.cost(p, down, 0, np.array([p.at]))]
        for q in range(4):
            b = turned(np.array(p.body).reshape(2, 2), q)
            lo, hi = b.min(0) + 0.1, b.max(0) - 0.1
            ok = np.ones(len(gx), bool)
            if inside or not CONNECTOR.match(p.ref):
                for cx in (lo[0], hi[0]):
                    for cy in (lo[1], hi[1]):
                        ok &= shapely.contains_xy(self.board, gx + cx, gy + cy)
            for o in down:
                if o.back != p.back and not (o.through or p.through):
                    continue
                ox0, oy0, ox1, oy1 = np.array(o.body) + np.array([*o.at, *o.at])
                ok &= ~((gx + lo[0] < ox1) & (gx + hi[0] > ox0)
                        & (gy + lo[1] < oy1) & (gy + hi[1] > oy0))  # fmt: skip
            if q == 0:
                ok &= ~((gx == p.at[0]) & (gy == p.at[1]))
            at = np.stack([gx[ok], gy[ok]], 1)
            spots.append(np.column_stack([np.full(len(at), q), at]))
            costs.append(self.cost(p, down, q, at))
        return np.concatenate(spots), np.concatenate(costs)

    def cost(self, p: Part, down: list[Part], q: int, at: np.ndarray) -> np.ndarray:
        out = np.zeros(len(at))
        pads = turned(p.pads, q)
        for net in dict.fromkeys(p.nets):
            to = [o.pads[[n == net for n in o.nets]] + o.at for o in down if net in o.nets]
            if not to or not len(at):
                continue
            to = np.concatenate(to)
            mine = pads[[n == net for n in p.nets]]
            gap = np.min([np.hypot(at[:, :1] + m[0] - to[:, 0], at[:, 1:] + m[1] - to[:, 1]).min(1)
                          for m in mine], axis=0)  # fmt: skip
            supply = net == self.gnd or SUPPLY.match(net)
            two = p.ref[0] == "C" and net != self.gnd  # what a capacitor is for is this pin
            out += gap * (SUPPLY_WEIGHT if supply and not two else 1)
        if CONNECTOR.match(p.ref) and len(at):
            out += 3 * shapely.distance(self.board.exterior, shapely.points(at))
        return out


def order(parts: list[Part]) -> list[Part]:
    left = sorted(parts, key=lambda p: (-len(p.nets), p.ref))
    out = [left.pop(0)]
    while left:
        nets = {n for p in out for n in p.nets}
        left.sort(key=lambda p: (-len(set(p.nets) & nets) / len(set(p.nets)), -len(p.nets), p.ref))
        out.append(left.pop(0))
    return out


def told(board: Polygon, parts: list[Part], all_down: bool = False) -> dict:
    """The bits of a placement, plain and by rule, and where the rule's best place is. With
    *all_down* each part is asked for with every other in place."""
    places, seq = Places(board, parts), order(parts)
    plain, ruled, off, better = [], [], [], []
    for i, p in enumerate(seq):
        down = [o for o in seq if o is not p] if all_down else seq[:i]
        spots, costs = places.free(p, down)
        n = len(costs)
        rank = 1 + int((costs[1:] < costs[0] - 1e-9).sum()) + int(
            (np.abs(costs[1:] - costs[0]) <= 1e-9).sum()) // 2  # fmt: skip
        plain.append(round(math.log2(n), 3))
        ruled.append(round(math.log2(rank * (math.log(n) + 0.5772 if n > 1 else 1)), 3))
        best = spots[int(np.argmin(costs))]
        off.append(round(math.dist(best[1:], p.at), 2))
        better.append(round((rank - 1) / max(n - 1, 1), 5))
    return {"plain": plain, "ruled": ruled, "off": off, "better": better,
            "refs": [p.ref for p in seq]}  # fmt: skip


def swapped(parts: list[Part], seed: int) -> list[Part]:
    """The same board with parts of one footprint given each other's nets: nothing of the circuit
    is then in where they are, and only what the outline and the bodies say is left."""
    rng, out = random.Random(seed), {p.ref: p for p in parts}
    for name in sorted({p.name for p in parts}):
        like = [p for p in parts if p.name == name]
        nets = [p.nets for p in like]
        rng.shuffle(nets)
        for p, n in zip(like, nets, strict=True):
            if len(n) == len(p.nets):
                out[p.ref] = replace(p, nets=n)
    return list(out.values())


def rules(board: Polygon, parts: list[Part]) -> list[tuple[str, float, float]]:
    """How far each part is from where a simple rule has it, by kind, and how far a place taken
    by chance would be: the middle of all its free places."""
    places, out = Places(board, parts), []
    for p in parts:
        nets, others = set(p.nets), [o for o in parts if o is not p]
        chips = [o for o in others if CHIP.match(o.ref)]
        kind, to, mine = "", None, None
        if p.ref[0] == "C" and len(nets) == 2 and places.gnd in nets:
            (net,) = nets - {places.gnd}
            pins = [o.pads[[n == net for n in o.nets]] + o.at for o in chips if net in o.nets]
            kind = "capacitor, chip's pin to ground"
        elif CRYSTAL.match(p.ref):
            net = next(n for n in p.nets if n != places.gnd)
            pins = [o.pads[[n == net for n in o.nets]] + o.at for o in chips if net in o.nets]
            kind = "crystal"
        elif (
            p.ref[0] == "R"
            and len(nets) == 2
            and not any(n == places.gnd or SUPPLY.match(n) for n in nets)
        ):
            net, pins = "", [o.pads[[n in nets for n in o.nets]] + o.at
                             for o in others if nets & set(o.nets)]  # fmt: skip
            kind = "resistor in series"
        elif CONNECTOR.match(p.ref):
            net, pins, kind = "", [np.zeros((1, 2))], "connector, body to the edge"
        if not kind or not pins:
            continue
        spots, _ = places.free(p, others, inside=True)
        if kind.startswith("connector"):
            gaps = []
            for q, x, y in spots:
                b = turned(np.array(p.body).reshape(2, 2), int(q)) + [x, y]
                gaps.append(box(*b.min(0), *b.max(0)).distance(board.exterior))
        else:
            to = np.concatenate(pins)
            mine = p.pads if not net else p.pads[[n == net for n in p.nets]]
            gaps = [np.hypot(*(turned(mine, int(q))[:, None] + [x, y] - to).transpose(2, 0, 1)
                             ).min() for q, x, y in spots]  # fmt: skip
        out.append((kind, round(float(gaps[0]), 2), round(float(np.median(gaps)), 2)))
    return out


def routing(parts: list[Part], segments: list, vias: list, zones: set) -> dict:
    """What of the tracks follows from the places: each net's length over that of its shortest
    tree, for nets with no pour; and the room all the wiring asks of the two outer faces."""
    pads: dict[str, list] = {}
    for p in parts:
        for xy, n in zip(p.pads + p.at, p.nets, strict=True):
            pads.setdefault(n, []).append(xy)
    laid: dict[str, float] = {}
    for net, _, _, (x0, y0, x1, y1) in segments:
        laid[net] = laid.get(net, 0) + math.hypot(x1 - x0, y1 - y0)
    trees = {n: tree(np.array(a)) for n, a in pads.items() if len(a) > 1}
    ratio = [laid[n] / t for n, t in trees.items() if n in laid and n not in zones and t > 1]
    demand = sum(tree(np.array(a), square=True) for a in pads.values() if len(a) > 1)
    return {
        "ratio": ratio,
        "demand": demand,
        "vias": sum(v not in zones for v in vias),
    }


def tell() -> None:
    rows = json.loads((HERE / "measure.json").read_text())
    n = sum(r["parts"] for r in rows)
    print(f"{len(rows)} boards, {n} parts, {sum(r['square'] for r in rows)} at a quarter turn")
    kinds: dict[str, list] = {}
    for r in rows:
        for kind, has, chance in r["rules"]:
            kinds.setdefault(kind, []).append((has, chance, r["board"]))
    for kind, those in kinds.items():
        has, chance = sorted(t[0] for t in those), sorted(t[1] for t in those)
        near = [sum(h <= mm for h in has) for mm in (1, 3, 5, 10)]
        print(f"{kind}: {len(has)} on {len({t[2] for t in those})} boards, median "
              f"{np.median(has):.1f} mm, by chance {np.median(chance):.1f}; within 1, 3, 5, 10 mm "
              f"{near}")  # fmt: skip
    for how in ("told", "last"):
        bits = [sum(sum(r[how][k]) for r in rows) / n for k in ("plain", "ruled")]
        off = [o for r in rows for o in r[how]["off"]]
        near = [f"{100 * sum(o <= mm for o in off) / len(off):.0f} %" for mm in (1, 2, 5, 10)]
        print(f"{how}: {bits[0]:.1f} bits a part, by rule {bits[1]:.1f}; the rule's first place "
              f"is within 1, 2, 5, 10 mm for {near}; share of free places it likes better, median "
              f"{np.median([b for r in rows for b in r[how]['better']]):.3f}")  # fmt: skip
    print(f"nets swapped: {sum(np.mean(r['swapped']) for r in rows) / n:.1f} bits a part")
    ratio = [x for r in rows for x in r["routing"]["ratio"]]
    print(f"{len(ratio)} nets with no pour: laid over shortest tree, median {np.median(ratio):.2f},"
          f" under 1.25 {np.mean([x < 1.25 for x in ratio]):.2f}, over 2 "
          f"{np.mean([x > 2 for x in ratio]):.3f}")  # fmt: skip
    for r in rows:
        demand = 100 * r["routing"]["demand"] * PITCH / (2 * r["area"])
        print(f"{r['board'][:26]:26} {r['parts']:3} parts {r['pads']:3} pads {r['area']:5} mm2, "
              f"filled {r['filled']:.2f}, pads/cm2 {100 * r['pads'] / r['area']:.1f}, wiring "
              f"{demand:.1f} % of two faces at {PITCH} mm, places "
              f"{sum(r['told']['ruled']) / 8:.0f} bytes")  # fmt: skip


def sources() -> None:
    """The bytes each board file packs to, by zlib at level 9, without comments and blank lines."""
    for file in sorted((HERE.parent / "floorplan" / "sources").glob("*.py")):
        text = file.read_text()
        lines = text.splitlines()
        for t in tokenize.generate_tokens(io.StringIO(text).readline):
            if t.type == tokenize.COMMENT:
                lines[t.start[0] - 1] = lines[t.start[0] - 1][: t.start[1]].rstrip()
        kept = "".join(line + "\n" for line in lines if line.strip())
        print(f"{file.stem:22} {len(zlib.compress(kept.encode(), 9)):5} bytes")


def main() -> None:
    if sys.argv[1:] == ["tell"]:
        return tell()
    if sys.argv[1:] == ["sources"]:
        return sources()
    rows = []
    for d in sorted(CORPUS.glob("t*/*")):
        parts, board, segments, vias, more = read(d)
        faces = {False: 0.0, True: 0.0}
        for p in parts:
            faces[p.back] += (p.body[2] - p.body[0]) * (p.body[3] - p.body[1])
        t, last = told(board, parts), told(board, parts, all_down=True)
        nets = {n for p in parts for n in p.nets}
        row = {
            "board": d.name, "parts": len(parts), "pads": sum(len(p.nets) for p in parts),
            "nets": len(nets), "area": round(board.area),
            "filled": round(sum(faces.values()) / board.area, 3),
            "back": sum(p.back for p in parts),
            "square": sum(abs((p.turn + 45) % 90 - 45) < 0.5 for p in parts),
            "hull": round(MultiPoint(np.concatenate([p.pads + p.at for p in parts])
                                     ).convex_hull.area / board.area, 3),
            "told": t, "last": last,
            "swapped": [sum(told(board, swapped(parts, s))["ruled"]) for s in range(3)],
            "rules": rules(board, parts),
            "routing": routing(parts, segments, vias, more["zones"]),
        }  # fmt: skip
        rows.append(row)
        n = len(parts)
        print(f"{d.name[:26]:26} {n:3} parts, {row['filled']:.2f} filled, bits a part: plain "
              f"{sum(t['plain']) / n:.1f}, rule {sum(t['ruled']) / n:.1f}, swapped "
              f"{np.mean(row['swapped']) / n:.1f}, last {sum(last['ruled']) / n:.1f} of "
              f"{sum(last['plain']) / n:.1f}", flush=True)  # fmt: skip
    (HERE / "measure.json").write_text(json.dumps(rows) + "\n")
    return tell()


if __name__ == "__main__":
    main()
