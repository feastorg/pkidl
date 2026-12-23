"""The judge of the topology experiment: an old board, a new one, and the limits.

``python experiments/topology/judge.py OLD NEW --board solar-charger`` reports conditions 1, 2,
5 and 6 of ``docs/design/topology-experiment.md``. ``limits.toml`` has the limits, and the name
in ``bench/tasks.toml`` of the board whose currents are held to. KiCad has filled and checked
both boards beforehand; its report on the new one is ``NEW-drc.json``, beside it.
``README.md`` says how each figure is worked out.
"""

from __future__ import annotations

import argparse
import importlib
import json
import math
import sys
import tomllib
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from shapely.geometry import LineString, Point, Polygon
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union

from pkidl import Board
from pkidl.fill import _layers, _net, _pad_shape
from pkidl.measure import _pours, filled
from pkidl.neck import Necks
from pkidl.paths import needed
from pkidl.sexpr import Node, find, find_all, parse

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "bench"))
bench = importlib.import_module("bench")  # it is a script's directory, not a package

LIMITS: dict[str, dict] = tomllib.loads((HERE / "limits.toml").read_text())
FACES = ("F.Cu", "B.Cu")
PROCESSES = 6  # at the most, for the necks
EDGE = 0.01  # millimetres: KiCad draws a clearance's round corners this near, at the worst


@dataclass(frozen=True)
class Row:
    """One thing judged: the *condition* it is of, its figure, its limit, and whether it is
    within it: None where it is only told."""

    condition: int
    what: str
    figure: float | str
    limit: float | str | None = None
    ok: bool | None = None


def read(path: Path) -> Node:
    return parse(path.read_text())


def pours(board: Node) -> dict[tuple[str, str], BaseGeometry]:
    """KiCad's own fill of *board*, in one shape for each net and layer that has a pour. A
    pour with no fill is an empty one, and a board with no pour filled was never filled."""
    pieces: dict[tuple[str, str], list[BaseGeometry]] = defaultdict(list)
    zones = _pours(board)
    for zone in zones:
        for layer in _layers(zone):
            pieces[_net(zone), layer] += []
        for layer, ring in filled(zone):
            piece = ring.buffer(0)
            # KiCad writes a piece with holes as one ring that is slit to each: the area
            # inside that ring is the copper's, and mending the ring is not to lose any.
            if abs(piece.area - ring.area) > 1e-3 + 1e-4 * ring.area:
                raise ValueError(f"a fill of {_net(zone)} on {layer} cannot be read")
            pieces[_net(zone), layer].append(piece)
    if zones and not any(pieces.values()):
        raise ValueError("no pour of the board is filled: have KiCad fill and save it first")
    return {key: unary_union(ps) for key, ps in pieces.items()}


def pour_shares(old: Node, new: Node, nets: set[str]) -> dict[tuple[str, str], float]:
    """For each pour of *nets* on either board, by net and layer: the area only one of them
    has copper on, over the area either has."""
    was, now = pours(old), pours(new)
    none, out = Polygon(), {}
    for key in sorted(k for k in was.keys() | now.keys() if k[0] in nets):
        a, b = was.get(key, none), now.get(key, none)
        either = a.union(b).area
        out[key] = a.symmetric_difference(b).area / either if either else 0.0
    return out


def bare_track(board: Node, ground: str) -> dict[str, float]:
    """For each net but *ground*, the millimetres of its tracks' middle lines with no copper
    of *ground* on the other layer, outside the clearances there of pads and vias."""
    fills = pours(board)
    around = 0.0  # as far as the ground's pours keep from anything, or from their own pads
    for zone in (z for z in _pours(board) if _net(z) == ground):
        for holder, key in (("connect_pads", "clearance"), ("fill", "thermal_gap")):
            said = find(find(zone, holder) or [], key)
            around = max(around, float(said[1]) if said else 0.0)
    out: dict[str, float] = {}
    tracks = [*find_all(board, "segment"), *find_all(board, "arc")]
    for face, other in (FACES, FACES[::-1]):
        parts: list[BaseGeometry] = [fills.get((ground, other), Polygon())]
        for t in tracks:
            if _net(t) == ground and other in _layers(t):
                width = find(t, "width")
                assert width is not None
                parts.append(bench._line(t).buffer(float(width[1]) / 2))
        for via in find_all(board, "via"):
            at, size = find(via, "at"), find(via, "size")
            assert at is not None and size is not None
            r = float(size[1]) / 2 + around + EDGE
            parts.append(Point(float(at[1]), float(at[2])).buffer(r))
        for fp in find_all(board, "footprint"):
            for pad in find_all(fp, "pad"):
                if other in _layers(pad) or str(pad[2]) == "np_thru_hole":
                    parts.append(_pad_shape(fp, pad).buffer(around + EDGE))
        covered = unary_union(parts)
        lines: dict[str, list[LineString]] = defaultdict(list)
        for t in tracks:
            if _net(t) != ground and face in _layers(t):
                lines[_net(t)].append(bench._line(t))
        for net, ls in lines.items():
            out[net] = out.get(net, 0.0) + unary_union(ls).difference(covered).length
    return out


def power_nets(task: str) -> set[str]:
    """The nets the stated currents of *task* go through."""
    given = Board.from_inputs(bench.source(task))
    return {s.net.name for way in bench._ways(task, given)
            for s in way.stretches(given.circuit)[0]}  # fmt: skip


def _neck(task: str, items: list[Node], n: int) -> tuple[str, float, float]:
    """The *n*th stretch of the stated currents of *task*: its neck, and what it needs."""
    given = Board.from_inputs(bench.source(task))
    way, stretch = [(way, s) for way in bench._ways(task, given)
                    for s in way.stretches(given.circuit)[0]][n]  # fmt: skip
    neck = Necks(items).between(
        stretch.net.name, *([str(pin) for pin in end] for end in stretch.ends)
    )
    needs = needed(way.current, bench.RISE, bench.OUNCE).mm
    return str(stretch), 0.0 if neck is None else neck.width.mm, needs


def necks(task: str, board: Node) -> list[tuple[str, float, float]]:
    """As ``bench.power`` has them, each stretch in a process of its own."""
    given = Board.from_inputs(bench.source(task))
    count = sum(len(way.stretches(given.circuit)[0]) for way in bench._ways(task, given))
    items = [node for node in board if isinstance(node, list)]
    with ProcessPoolExecutor(min(count, PROCESSES)) as pool:
        return list(pool.map(_neck, [task] * count, [items] * count, range(count)))


def kicad(report: dict, own: dict) -> list[Row]:
    """Condition 1, by KiCad's *report* and its report on the footprints by themselves."""
    rows = []
    let, has = bench.errors(own), bench.errors(report)
    for kind in sorted(has.keys() | let.keys()):
        rows.append(Row(1, f"errors of {kind}", has[kind], let[kind], has[kind] <= let[kind]))
    rows.append(Row(1, "errors beyond the footprints' own", (has - let).total(), 0, has <= let))
    open_ = len(report.get("unconnected_items", []))
    rows.append(Row(1, "connections not made", open_, 0, open_ == 0))
    return rows


def conditions(old: Node, new: Node, report: dict, own: dict, limits: dict, measure: bool = True
               ) -> list[Row]:  # fmt: skip
    """Every figure of the *new* board against the *old* one's, and against *limits*.
    *report* is KiCad's of the new board, *own* KiCad's of the footprints by themselves."""
    rows = kicad(report, own)
    task = limits["currents"]
    if measure:
        for stretch, neck, needs in necks(task, new):
            rows.append(Row(2, f"neck of {stretch}, mm", neck, needs, neck >= needs))
    else:
        rows.append(Row(2, "necks", "not measured"))

    a, b = bare_track(old, limits["ground"]), bare_track(new, limits["ground"])
    for net in sorted(a.keys() | b.keys()):
        was, now = a.get(net, 0.0), b.get(net, 0.0)
        said = f"{net}, mm without ground: {was:.2f} before, {now:.2f} now, change"
        most = limits["bare_track"]
        rows.append(Row(5, said, round(now - was, 3), most, now - was <= most + 1e-6))

    poses0, poses1 = bench._poses(old), bench._poses(new)
    about = set(limits["about"])
    found = bench.differences(old, new, (poses0.keys() | poses1.keys()) - about, shifted=False)
    gone = sorted(poses0.keys() - poses1.keys())
    came = sorted(poses1.keys() - poses0.keys())
    rows.append(Row(6, f"parts gone {gone}", len(gone), 0, not gone))
    rows.append(Row(6, f"parts new {came}", len(came)))
    refs = [m["ref"] for m in found["moved"]]
    rows.append(Row(6, f"other parts moved {refs}", len(refs), limits["parts"],
                    len(refs) <= limits["parts"]))  # fmt: skip
    rows.append(Row(6, "share of the track that differs", found["track"], limits["track"],
                    found["track"] <= limits["track"]))  # fmt: skip
    rows.append(Row(6, "share of the vias that differ", found["vias"]))
    held = limits.get("pours", {})
    for (net, layer), share in pour_shares(old, new, power_nets(task)).items():
        most = held.get(f"{net} {layer}")
        rows.append(Row(6, f"share of the pour {net} {layer} that differs", round(share, 4), most,
                        None if most is None else share <= most))  # fmt: skip
    return rows


def table(rows: list[Row]) -> str:
    said = {True: "pass", False: "FAIL", None: "-"}

    def shown(v: float | str | None) -> str:
        return "" if v is None else f"{v:.4g}" if isinstance(v, float) else str(v)

    lines = ["| Condition | What | Figure | Limit | |", "|---|---|---|---|---|"]
    lines += [f"| {r.condition} | {r.what} | {shown(r.figure)} | {shown(r.limit)} | {said[r.ok]} |"
              for r in rows]  # fmt: skip
    for n in sorted({r.condition for r in rows}):
        judged = [r.ok for r in rows if r.condition == n]
        verdict = "FAIL" if False in judged else "not wholly judged" if (
            n == 2 and None in judged) else "pass"  # fmt: skip
        lines.append(f"\ncondition {n}: {verdict}")
    return "\n".join(lines)


def report_on(board: Path) -> dict:
    """KiCad's report on *board*, ``<stem>-drc.json`` beside it, which is to be of that board
    as it is now: KiCad writes it after it has filled and saved it."""
    path = board.with_name(f"{board.stem}-drc.json")
    if not path.is_file():
        raise SystemExit(f"{path} is not there: have KiCad fill, save and check {board}")
    if math.floor(path.stat().st_mtime) < math.floor(board.stat().st_mtime):
        raise SystemExit(f"{path} is older than {board}: have KiCad check it again")
    report = json.loads(path.read_text())
    if report["source"] != board.name:
        raise SystemExit(f"{path} is of {report['source']}, not of {board.name}")
    return report


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("old", type=Path)
    parser.add_argument("new", type=Path)
    parser.add_argument("--board", choices=sorted(LIMITS), required=True,
                        help="whose stated currents and limits, by limits.toml")  # fmt: skip
    parser.add_argument("--own", type=Path, help="KiCad's report on the footprints by themselves "
                        "(default: own-drc.json beside the old board)")  # fmt: skip
    parser.add_argument("--no-necks", action="store_true",
                        help="leave out condition 2: it takes minutes")  # fmt: skip
    a = parser.parse_args(argv)
    own = json.loads((a.own or a.old.with_name("own-drc.json")).read_text())
    rows = conditions(read(a.old), read(a.new), report_on(a.new), own, LIMITS[a.board],
                      measure=not a.no_necks)  # fmt: skip
    print(table(rows))
    return 1 if any(r.ok is False for r in rows) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
