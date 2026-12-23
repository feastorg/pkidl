"""A board on paper: its things and strands as sheets, with parts put elsewhere."""

from __future__ import annotations

import json
import runpy
import shutil
import tomllib
from collections import defaultdict
from dataclasses import dataclass, replace
from pathlib import Path
from tempfile import TemporaryDirectory

from copper import NM, XY, Copper, Groups, Joint, aside, frame, turned
from judge import LIMITS, ROOT
from nets import nets
from shapely import affinity
from shapely.geometry import Polygon
from sketch import Line, Sheet, Spot, spot_of

from pkidl import Board, layout
from pkidl.circuit import natural
from pkidl.intent import canonical
from pkidl.keep import _Keeper
from pkidl.placement import Pose
from pkidl.units import Length

HERE = Path(__file__).resolve().parent
OUT = ROOT / "build" / "topology"
MOVES: dict[str, dict] = tomllib.loads((HERE / "moves.toml").read_text())


@dataclass(frozen=True)
class Move:
    """Which parts go how far, and which corners of the outline go with them: those in *box*."""

    name: str
    start: Path
    by: XY  # nanometres
    about: tuple[str, ...]  # the parts and holes that the move is about
    box: tuple[float, float, float, float]
    limit: int | None  # the most other parts that may move; None for the least and one
    ground: str = "GND"

    @classmethod
    def of(cls, name: str, far: float | None = None) -> Move:
        said = MOVES[name]
        far = said["by"] if far is None else far
        limits = LIMITS.get(said.get("limits", ""), {})
        x, y = said["toward"]
        return cls(name, ROOT / said["start"], (round(far * x * NM), round(far * y * NM)),
                   tuple(said.get("about") or limits["about"]), tuple(said["edge"]),
                   limits.get("parts"), limits.get("ground", "GND"))  # fmt: skip

    def moved(self, at: XY) -> XY:
        x0, y0, x1, y1 = self.box
        inside = x0 * NM <= at[0] <= x1 * NM and y0 * NM <= at[1] <= y1 * NM
        return (at[0] + self.by[0], at[1] + self.by[1]) if inside else at


def keeper(move: Move) -> _Keeper:
    """pkidl's own checks of a placement, with the outline, the holes and the parts of the
    *move* gone, and every other part where it was."""
    with TemporaryDirectory() as tmp:
        board = _source(move, Path(tmp) / "inputs")
        assert board.layout is not None
        was = layout.read(board.layout)
    k = _Keeper(was, board.circuit, board.library, board.extent, canonical(board.statements()),
                board.edge(), tuple(board.fixed), board.held, follow=False)  # fmt: skip
    k.poses = {ref: seat.pose for ref, seat in was.parts.items()}
    for ref in move.about:
        if ref in k.poses and ref not in k.held:
            p = k.poses[ref]
            k.poses[ref] = replace(p, x=Length(p.x.nm + move.by[0]), y=Length(p.y.nm + move.by[1]))
    return k


def _source(move: Move, there: Path) -> Board:
    """The board of the source, with the outline and the holes of the *move* gone."""
    shutil.copytree(move.start / "inputs", there)
    dx, dy = (v / NM for v in move.by)

    def at(p: list[float]) -> XY:
        return round(p[0] * NM), round(p[1] * NM)

    def gone(p: list[float]) -> list[float]:
        return [round(p[0] + dx, 6), round(p[1] + dy, 6), *p[2:]]

    mech = json.loads((there / "mechanical.json").read_text())
    for item in mech["outline"]:
        for end in item.keys() - {"type"}:
            if move.moved(at(item[end])) != at(item[end]):
                item[end] = gone(item[end])
    for hole in mech["holes"]:
        if hole["ref"] in move.about and move.moved(at(hole["at"])) != at(hole["at"]):
            hole["at"], hole["drills"] = gone(hole["at"]), [gone(d) for d in hole["drills"]]
    (there / "mechanical.json").write_text(json.dumps(mech))
    return runpy.run_path(str(there / "board.py"))["board"]


@dataclass
class Paper:
    """The sheets of a board. *vias* are those that are corners on every layer they are on, and
    *loose* those that only stitch, which a rule puts in again. *held* joins pads by pours."""

    copper: Copper
    sheets: dict[str, Sheet]
    vias: dict[str, tuple[str, XY, int, tuple[str, ...]]]  # net, place, size and layers
    loose: list[tuple[str, XY, int, tuple[str, ...]]]
    held: list[tuple[str, str]]
    runs: list[tuple[str, int]]  # an end of a strand that is on a piece of its net's pour
    leads: list[tuple[str, str]]  # such an end, and a pad that it is straight on to
    points: int = 0

    @classmethod
    def of(cls, c: Copper) -> Paper:
        named: dict[Joint, str] = {("pad", n): n for n in c.corners}
        vias, loose, keep = {}, [], set()
        found = nets(c)
        for net in found.values():
            keep |= net.signal() | {v for v in net.ended if v[0] == "via"}
            keep |= {v for g in net.groups if len(g) == 1 for v in g & net.carry}
        for n, v in enumerate(c.vias):
            one = (v.net, v.at, round(v.shape.bounds[2] - v.shape.bounds[0]), v.layers)
            if ("via", n) in keep:
                named["via", n] = f"via {n}"
                vias[f"via {n}"] = one
            else:
                loose.append(one)
        points: dict[str, dict[str, Spot]] = defaultdict(dict)
        lines: dict[str, list[Line]] = defaultdict(list)
        for s in c.strands:
            for j in s.ends:
                if j[0] == "point":
                    name = named.setdefault(j, f"point {len(named)}")
                    off = aside(name)
                    points[s.layer][name] = Spot(name, s.net, (j[1] + off[0], j[2] + off[1]),
                                                 kind="point")  # fmt: skip
            a, b = (named[j] for j in s.ends)
            lines[s.layer].append(Line(s.net, s.width, (a, b), s.way, s.poured))
        rim = {n: Spot(n, "", at, kind="far")
               for n, at in frame([k.at for k in c.corners.values()]).items()}  # fmt: skip
        sheets = {}
        for layer in c.layers:
            spots = {n: Spot(n, k.net, k.at, k.shapes[layer], _own(c, n), k.part,
                             "pad" if k.part else "edge")
                     for n, k in c.corners.items() if layer in k.shapes}  # fmt: skip
            for n, (net, at, _, on) in vias.items():
                if layer in on:
                    spots[n] = spot_of(n, net, at, c.vias[int(n.split()[1])].shape, c)
            spots |= points[layer] | rim
            for n, x in enumerate(lines[layer]):
                a, b = (spots[e].at for e in x.ends)
                lines[layer][n] = replace(x, way=(a, *x.way[1:-1], b))
            walls = _walls(spots)
            sheets[layer] = Sheet(c, layer, spots, lines[layer], walls, _inside(spots, walls))
        held = [(named[a], named[b]) for net in found.values() for a, b, _ in net.joins
                if a in named and b in named]  # fmt: skip
        for net in found.values():
            on = Groups((a, b) for a, b, _ in net.joins + net.runs)
            some: dict[object, str] = {}
            for j in sorted((j for pair in on.up.items() for j in pair if j in named), key=str):
                held.append((some.setdefault(on.of(j), named[j]), named[j]))
        runs = [(named[a], b[1]) for some in c.runs.values() for a, b, _ in some if a in named]
        leads = [(named[s.ends[0]], s.ends[1][1]) for s in c.leads if s.ends[0] in named]
        return cls(c, sheets, vias, loose, held, runs, leads, len(named))

    def moved(self, poses: dict[str, Pose], move: Move) -> dict[str, dict[str, Spot]]:
        """The pads and corners that are elsewhere with the parts at *poses*, by layer."""
        out: dict[str, dict[str, Spot]] = {}
        for layer, sheet in self.sheets.items():
            some = out[layer] = {}
            for n, s in sheet.spots.items():
                if s.kind == "edge":
                    if (to := move.moved(s.at)) != s.at:
                        some[n] = replace(s, at=to)
                elif s.kind == "pad" and s.shape is not None:
                    x, y, angle, _ = self.copper.poses[s.part]
                    if s.part not in poses:  # a hole of the board's own
                        gone = s.part in move.about and move.moved((x, y)) != (x, y)
                        dx, dy = move.by if gone else (0, 0)
                        p = Pose(Length(x + dx), Length(y + dy), int(angle), False)
                    else:
                        p = poses[s.part]
                    by = (p.rot - angle) % 360
                    if (p.x.nm, p.y.nm, by) != (x, y, 0):
                        dx, dy = turned((s.at[0] - x, s.at[1] - y), by)
                        shape = affinity.rotate(s.shape, -by, origin=(x, y))
                        shape = affinity.translate(shape, p.x.nm - x, p.y.nm - y)
                        some[n] = replace(s, at=(round(p.x.nm + dx), round(p.y.nm + dy)),
                                          shape=shape)  # fmt: skip
        return out


def _own(c: Copper, name: str) -> float:
    k = c.corners[name]
    assert c.rules is not None
    return c.rules.hole if k.hole else max(k.clearance, c.rules.clearance(k.net))


def _walls(spots: dict[str, Spot]) -> list[tuple[str, str]]:
    rings: dict[str, list[str]] = defaultdict(list)
    for n in sorted((n for n, s in spots.items() if s.kind == "edge"), key=natural):
        rings[n.split(".")[0]].append(n)
    return [pair for ring in rings.values()
            for pair in zip(ring, ring[1:] + ring[:1], strict=True)]  # fmt: skip


def _inside(spots: dict[str, Spot], walls: list[tuple[str, str]]) -> Polygon:
    rings: dict[str, list[XY]] = defaultdict(list)
    for a, _ in walls:
        rings[a.split(".")[0]].append(spots[a].at)
    return Polygon(rings.pop("edge"), list(rings.values()))
