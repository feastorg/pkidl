"""The targets that were held back, made when the solver was finished, and tried once each.

They are those of "The second try" in ``docs/design/one-source-many-boards.md``: four other outlines
for each of the ten sources, and the six targets of ``retarget.py`` for three sources that were
written without sight of the solver. Everything but this list is ``trial.py`` and ``retarget.py``
as they are: how a target is made, compiled and judged. ``make`` writes the inputs under
``build/floorplan-held/``, and ``left-out-held-back.json``; ``compile`` builds the boards, four at
once; ``bare`` writes every source's footprints on no copper; ``judge`` writes
``results-held-back.jsonl``.
"""

from __future__ import annotations

import argparse
import json
import math
import shutil
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import trial
from shapely.geometry import LineString, Point

from pkidl.edge import shape

retarget = trial.retarget
HERE = Path(__file__).resolve().parent
WAS, OUT = trial.OUT, HERE.parents[1] / "build" / "floorplan-held"
NEW = {
    "usb2serial": "t3/usb2serial-CH340G_USB2TTL-CH340G",
    "qrp-swr-meter": "t0/qrp_swr_meter_swr_meter_rev_a",
    "rxadc": "t4/rxadc_14_rxadc_14",
}
OLD = tuple(retarget.SOURCES)
# By the ten sources: much wider, much higher, smaller, and a quarter off another corner.
SCALE = {"W2": (1.4, 0.72), "H2": (0.72, 1.4), "S2": (0.9, 0.9)}
JOBS = [(s, t) for t in (*SCALE, "C2") for s in OLD]
JOBS += [(s, t) for t in retarget.TARGETS if t != "own" for s in NEW]

# No layout can keep these and what the source must have, by arithmetic. ``retarget.impossible``
# does not see it, since it does not read which edge or which way round a part has to be. They are
# left out as well, and are compiled last all the same: one that passed would show a sum wrong.
# Pads are to be 0.5 mm from the edge, by the rule of each of these boards.
APART = "its headers must be 7.62 mm apart across the board, each 1.80 mm wide over its pads, and "
ROW = ("its two headers must be 22.86 mm apart along the right edge, each 14.40 mm long over its "
       "pads: 22.86 + 14.40 + 2 x 0.5 = 38.26 mm, and ")  # fmt: skip
SERIAL = ("P3 must be along the bottom edge, no more than 2.3 mm in to its pins' middles, and is "
          "14.43 mm long over its pads: 14.43 + 2 x 0.5 = 15.43 mm, and ")  # fmt: skip
BY_MUSTS = {
    ("BB-PWR-8009", "H2"): APART + "7.62 + 1.80 + 2 x 0.5 = 10.42 mm: the board is 8.23 mm wide",
    ("BB-PWR-8009", "S2"): APART + "7.62 + 1.80 + 2 x 0.5 = 10.42 mm: the board is 10.29 mm wide",
    ("esp12-breakout", "H2"): "U1 must face the top edge, and is 18.40 mm across its pads so: "
    "18.40 + 2 x 0.5 = 19.40 mm, and the board is 19.20 mm wide",
    ("usb-serial-card", "C2"): "P1 must hang 6.84 mm over the bottom edge, so its pads are 2.79 to "
    "4.83 mm in from it. They are 100.79 mm long, and the corner that is cut off is 8.25 mm high: "
    "there the board is 95.89 mm wide",
    ("rxadc", "W"): ROW + "that edge is 31.29 mm",
    ("rxadc", "S"): ROW + "that edge is 37.16 mm",
    ("rxadc", "C"): ROW + "that edge is 39.12 - 6.55 = 32.56 mm. Their pads are no more than "
    "4.99 mm in from it, and the corner cut off is 6.55 mm wide",
    ("usb2serial", "H"): SERIAL + "the board is 14.40 mm wide",
    ("usb2serial", "C"): SERIAL + "the board is 18.00 - 3.60 = 14.40 mm wide there: the corner "
    "cut off is 3.60 mm high, and the pads are no more than 3.32 mm in",
}  # fmt: skip
# ``retarget.impossible`` has J1's pads, 50.80 mm, along the right edge, 43.75 mm. They are not at
# the edge but 15.24 mm in from J1's mouth, and the corner cut off is 12.25 mm wide: with its mouth
# up to 2.49 mm over the edge there is a place for it. So this one stays in.
STAYS = ("usb-parallel", "C2")

trial.OUT = retarget.OUT = OUT
trial.__file__ = __file__  # what it starts a process of, for each target
retarget.SOURCES |= {s: (HERE / "sources" / f"{s}.py", retarget.CORPUS / at)
                     for s, at in NEW.items()}  # fmt: skip
retarget.SCALE |= SCALE


first_make, first_sharp, first_scaled = retarget.make, retarget._sharp, retarget.scaled


def scaled(mech: dict, kx: float, ky: float) -> None:
    """``retarget.scaled``, for a corner that is hollowed out as well as for one that is rounded.
    ``retarget.py`` had met none: where the edges beside a hollow meet is inside the board, and
    the board would be 1.18 times as wide where 1.25 is asked. Such a corner is where the middle
    of its arc is. Of all the sources only ``qrp-swr-meter`` has them."""
    board = shape(mech["outline"])

    def sharp(arc: dict) -> tuple[float, float]:
        at = first_sharp(arc)
        if not board.contains(Point(at)):
            return at
        (ax, ay), (mx, my), (bx, by) = (retarget._xy(arc[k]) for k in ("start", "mid", "end"))
        cx, cy = (ax + bx) / 2, (ay + by) / 2
        half, rise = math.dist((ax, ay), (bx, by)) / 2, math.dist((mx, my), (cx, cy))
        r = (half**2 + rise**2) / (2 * rise)
        return round(mx + (cx - mx) / rise * r, 3), round(my + (cy - my) / rise * r, 3)

    retarget._sharp = sharp
    try:
        first_scaled(mech, kx, ky)
    finally:
        retarget._sharp = first_sharp


def cornered(mech: dict, share: int, nth: int) -> str:
    """``retarget.cornered`` for any *share* of the shorter side, its fifth or a quarter, and any
    of the corners, its first or the second: in the order of the holes in the square, and of
    equals in the order it goes by, lower right, lower left, upper right, upper left. A board
    with no corner where its two sides would meet, as ``qrp-swr-meter`` is, has the square cut
    from there all the same."""
    items, corners = retarget._lines(mech["outline"]), retarget._corners(mech["outline"])
    xs, ys = [x for x, _ in corners], [y for _, y in corners]
    side = min(max(xs) - min(xs), max(ys) - min(ys)) / share
    found, cut = [], retarget._box((min(xs), min(ys), max(xs), max(ys)))
    ends_at = [c for c in corners if min(math.dist(c, b) for b in cut.exterior.coords) < 0.02]
    for name, x, y in (("lower right", max(xs), max(ys)), ("lower left", min(xs), max(ys)),
                       ("upper right", max(xs), min(ys)), ("upper left", min(xs), min(ys)),
                       ):  # fmt: skip
        if not ends_at or min(math.dist((x, y), c) for c in ends_at) < 0.02:
            inner = (x + math.copysign(side, sum(xs) / len(xs) - x),
                     y + math.copysign(side, sum(ys) / len(ys) - y))  # fmt: skip
            square = retarget._box(LineString([(x, y), inner]).bounds)
            held = sum(square.intersects(Point(h["at"])) for h in mech["holes"])
            found.append((held, name, (x, y), inner, square))
    held, name, (x, y), (ix, iy), square = sorted(found, key=lambda f: f[0])[nth]
    grown, new, xy = square.buffer(0.01), [], retarget._xy
    for item in items:
        if all(grown.covers(Point(item[k])) for k in ("start", "end")):
            continue
        ends = {k: xy(item[k]) for k in ("start", "end")}
        if item["type"] == "gr_line":
            for k, p in ends.items():
                if grown.covers(Point(p)):
                    ends[k] = xy((ix, y) if abs(p[1] - ends["end" if k == "start" else "start"][1])
                                 < 0.02 else (x, iy))  # fmt: skip
        new.append({**item, **ends})
    new += [{"type": "gr_line", "start": xy((ix, y)), "end": xy((ix, iy))},
            {"type": "gr_line", "start": xy((ix, iy)), "end": xy((x, iy))}]  # fmt: skip
    was, now = shape(mech["outline"]), shape(new)
    if was.difference(square).symmetric_difference(now).area > 0.05:
        raise ValueError("the corner is not cut as it was meant to be")
    mech["outline"] = new
    retarget._move_holes(
        mech, lambda at: (ix - x, iy - y) if square.intersects(Point(at)) else (0.0, 0.0)
    )
    corners_held = ", ".join(f"{n} {h}" for h, n, *_ in found)
    return f"{side:.2f} mm off the {name} corner, with {held} holes in it ({corners_held})"


def make_all() -> None:
    """Every target's inputs, and those that no layout could meet."""
    made = []
    retarget.scaled = scaled
    retarget.cornered = lambda mech: cornered(mech, 5, 0)

    def make(source: str, target: str) -> str:
        said = first_make(source, target)
        if target == "C2":
            file = OUT / source / target / "inputs" / "mechanical.json"
            mech = json.loads(file.read_text())
            said = cornered(mech, 4, 1)
            file.write_text(json.dumps(mech, indent=1, sort_keys=True) + "\n")
        if said and not said.startswith("-"):
            made.append({"source": source, "target": target, "what": said})
        return said

    retarget.make = make
    left = []
    for source, target in JOBS:
        trial.make(source, target)
        why = OUT / source / target / "left-out"
        if (source, target) == STAYS:
            why.unlink()
        if why.exists():
            left.append({"source": source, "target": target, "why": why.read_text().splitlines()})
    left += [{"source": s, "target": t, "by": "musts", "why": [why]}
             for (s, t), why in BY_MUSTS.items()]  # fmt: skip
    said = json.dumps({"left_out": left, "made": made}, indent=1, ensure_ascii=False)
    (HERE / "left-out-held-back.json").write_text(said + "\n")


def bare_all() -> None:
    """Each source's footprints on no copper, for its own board, and for each R and P."""
    for source in retarget.SOURCES:
        own = OUT / source / "own"
        if not own.exists():
            trial.make(source, "own")
        for d in (own, OUT / source / "R", OUT / source / "P"):
            if d == own and not (d / "built.kicad_pro").exists():
                rules = [f for f in (WAS / source / "own" / "built.kicad_pro",
                                     *sorted((OUT / source).glob("*/built.kicad_pro")))
                         if f.exists() and f.parent.name not in "RP"]  # fmt: skip
                if rules:
                    shutil.copy(rules[0], d / "built.kicad_pro")
            if (d / "built.kicad_pro").exists():
                retarget.bare(source, d.name)
                print(d / "bare.kicad_pcb")


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("do", choices=("make", "compile", "bare", "judge", "one", "row"))
    parser.add_argument("source", nargs="?")
    parser.add_argument("target", nargs="?")
    a = parser.parse_args()
    if a.do == "make":
        return make_all()
    if a.do == "bare":
        return bare_all()
    if a.do == "one":
        return trial.one(a.source, a.target, True)
    if a.do == "row":
        return print(json.dumps(trial.row(a.source, a.target), ensure_ascii=False))
    with ThreadPoolExecutor(trial.AT_ONCE) as pool:
        if a.do == "compile":
            jobs = sorted(JOBS, key=lambda job: job in BY_MUSTS)
            list(pool.map(lambda job: trial.in_turn(job, "one"), jobs))
            return None
        rows = list(pool.map(trial.judged, JOBS))
    for row in rows:
        file = OUT / row["source"] / row["target"] / "built.json"
        if file.exists():
            row["tried"] = json.loads(file.read_text()).get("tried")
        if (why := BY_MUSTS.get((row["source"], row["target"]))) is not None:
            row["left_out"] = [why]
    return write_rows(rows)


def write_rows(rows: list[dict]) -> None:
    """``results-held-back.jsonl``: each failure with its first cause, and of each board that
    passed whether I would accept it. Both are put down by hand in ``causes-held-back.json``."""
    causes = json.loads((HERE / "causes-held-back.json").read_text())
    for row in rows:
        row |= causes.get(f"{row['source']} {row['target']}", {})
    text = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
    (HERE / "results-held-back.jsonl").write_text(text)


if __name__ == "__main__":
    sys.exit(main())
