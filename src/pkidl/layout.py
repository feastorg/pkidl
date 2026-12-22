"""The layout a build settled, kept in a file beside the board file for the next build.

``Board.from_inputs(__file__, layout="layout.json")`` names the file. Where it is there,
``solve`` starts from it (``pkidl.keep``), and a build that succeeds writes it. It is an
input like the circuit, to be committed with the board file: the same file gives the same
board, and a diff of it is what moved. Deleting it lays the board out from nothing.

It is JSON in one form: the keys sorted, each part on a line of its own under its
reference, a position in whole nanometres as the statements' own data has lengths, and
a turn in degrees as KiCad counts them::

    {
    "parts": {
    "R1": {"at": [128500000, 91200000], "back": false, "footprint": "Device:R", "rot": 90}
    },
    "tracks": [
    {"layer": "F.Cu", "net": "VIN", "points": [[128500000, 91200000], [131000000, 91200000]],
     "width": 200000}
    ],
    "version": 2,
    "vias": [
    {"at": [131000000, 91200000], "drill": 400000, "net": "VIN", "size": 800000}
    ]
    }

(a track is one line there). A part of a row beside another part has that part's reference
as well, as ``beside``. It says nothing of the machine, the day or the place it was
written. Each kind of thing in it is a section, and one with nothing in it is left out.

The copper is what the router laid: each run of track as its corners, and each via, by net,
and what goes with it. ``off`` is the pads taken off their pours, ``solid`` those joined to
them with no relief, ``paths`` the nets whose
paths were laid first, each with its width (``pkidl.routing.path_first``), and ``whole``
the layers that were kept whole for their pours. Vias that stitch pours are worked out by each build
and are not in it. A file of version 1 has parts alone.
"""

from __future__ import annotations

import json
import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pkidl.circuit import Circuit, natural
from pkidl.dsn import Via, Wire, via_padstack, via_size
from pkidl.intent import Row, Statement
from pkidl.placement import Pose, Solution
from pkidl.units import Length

VERSION = 2
_SECTIONS = {"off", "parts", "paths", "solid", "tracks", "vias", "whole"}


@dataclass(frozen=True)
class Seat:
    """Where a part was: its pose, the footprint it had, and the part it was in a row
    beside, if it was."""

    pose: Pose
    footprint: str
    beside: str | None = None


@dataclass(frozen=True)
class Copper:
    """What the router laid, in the order of the file: *off* the pads taken off their
    pours, *paths* the nets whose paths were laid first, each with their width in
    millimetres, *whole* the layers kept whole for their pours, and *solid* the pads joined
    to their pours with no relief."""

    wires: tuple[Wire, ...] = ()
    vias: tuple[Via, ...] = ()
    off: tuple[str, ...] = ()
    paths: tuple[tuple[str, float], ...] = ()
    whole: tuple[str, ...] = ()
    solid: tuple[str, ...] = ()


def in_order(
    wires: Iterable[Wire], vias: Iterable[Via]
) -> tuple[tuple[Wire, ...], tuple[Via, ...]]:
    """*wires* and *vias* by net, and each wire from the end that comes first: the same
    whatever order they were laid in."""
    ways = [w if w.points <= w.points[::-1] else Wire(w.net, w.layer, w.width, w.points[::-1])
            for w in wires]  # fmt: skip
    return (tuple(sorted(ways, key=lambda w: (natural(w.net), w.layer, w.points, w.width))),
            tuple(sorted(vias, key=lambda v: (natural(v.net), v.at, v.padstack))))  # fmt: skip


@dataclass(frozen=True)
class Layout:
    """Where each part was, by its reference, and the copper the router laid."""

    parts: Mapping[str, Seat]
    copper: Copper = Copper()


def settled(circuit: Circuit, statements: Iterable[Statement], solution: Solution,
            copper: Copper = Copper()) -> Layout:  # fmt: skip
    """The layout a *solution* of *statements* about *circuit* is, with the *copper* laid."""
    beside = {part.ref: s.beside.ref for s in statements
              if isinstance(s, Row) and s.beside is not None for part in s.parts}  # fmt: skip
    return Layout({ref: Seat(pose, circuit.part(ref).footprint, beside.get(ref))
                   for ref, pose in solution.poses.items()}, copper)  # fmt: skip


def _nm(mm: float) -> int:
    return round(mm * 1_000_000)


def write(path: Path, layout: Layout) -> Path:
    """Write *layout* to *path*: the same bytes for the same layout."""
    parts = {}
    for ref, seat in layout.parts.items():
        pose = seat.pose
        parts[ref] = {"at": [pose.x.nm, pose.y.nm], "back": pose.back,
                      "footprint": seat.footprint, "rot": pose.rot}  # fmt: skip
        if seat.beside is not None:
            parts[ref]["beside"] = seat.beside

    def said(value: object) -> str:
        return json.dumps(value, sort_keys=True)

    laid = layout.copper
    wires, vias = in_order(laid.wires, laid.vias)
    sections: dict[str, list[str]] = {
        "off": [said(pad) for pad in sorted(laid.off, key=natural)],
        "parts": [f"{said(ref)}: {said(parts[ref])}" for ref in sorted(parts, key=natural)],
        "paths": [f"{said(net)}: {_nm(width)}" for net, width in sorted(laid.paths)],
        "solid": [said(pad) for pad in sorted(laid.solid, key=natural)],
        "tracks": [said({"layer": w.layer, "net": w.net, "width": _nm(w.width),
                         "points": [[_nm(x), _nm(y)] for x, y in w.points]}) for w in wires],
        "vias": [said({"at": [_nm(x) for x in v.at], "net": v.net,
                       **dict(zip(("size", "drill"), map(_nm, via_size(v.padstack)), strict=True))})
                 for v in vias],
        "whole": [said(layer) for layer in sorted(laid.whole)],
    }  # fmt: skip
    text = [("version", str(VERSION))]
    for key, lines in sections.items():
        if lines or key == "parts":
            a, b = "{}" if key in ("parts", "paths") else "[]"
            text.append((key, f"{a}\n" + ",\n".join(lines) + f"\n{b}"))
    path.write_text("{\n" + ",\n".join(f"{said(k)}: {v}" for k, v in sorted(text)) + "\n}\n",
                    encoding="utf-8", newline="\n")  # fmt: skip
    return path


def read(path: Path) -> Layout:
    """The layout in the file at *path*. One that is not a layout, or is of a later
    version, is a ``ValueError`` that says what is wrong with it."""

    def refuse(why: str) -> ValueError:
        return ValueError(f"{path.name} is not a layout pkidl can start from: {why}. Deleting "
                          "it lays the board out from nothing")  # fmt: skip

    def once(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        found = dict(pairs)
        if len(found) != len(pairs):
            keys = [key for key, _ in pairs]
            raise refuse(f"it has {next(k for k in keys if keys.count(k) > 1)!r} twice")
        return found

    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        raise refuse(f"it cannot be read ({getattr(e, 'strerror', None) or e})") from None
    try:
        data = json.loads(text, object_pairs_hook=once)
    except (json.JSONDecodeError, RecursionError) as e:
        raise refuse(f"it is not JSON ({e})") from None
    if not isinstance(data, dict) or type(version := data.get("version")) is not int:
        raise refuse("it has no version")
    if version > VERSION:
        raise refuse(f"it is version {version}, and this pkidl knows version {VERSION}: it was "
                     "written by a later one")  # fmt: skip
    known = {"parts", "version"} | (_SECTIONS if version > 1 else set())
    if version < 1 or not {"parts", "version"} <= data.keys() <= known:
        raise refuse(f'version {version} has "parts" and "version", and nothing else'
                     + (f" but {', '.join(sorted(known - {'parts', 'version'}))}"
                        if version > 1 else ""))  # fmt: skip
    for key in sorted(data.keys() & _SECTIONS):
        kind, what = (dict, "an object") if key in ("parts", "paths") else (list, "a list")
        if not isinstance(data[key], kind):
            raise refuse(f"its {key} is not {what}")
    paths = data.get("paths", {})
    if any(type(width) is not int or width <= 0 for width in paths.values()):
        raise refuse("a width in its paths is not a whole number of nanometres")
    if any(
        type(name) is not str for key in ("off", "solid", "whole") for name in data.get(key, ())
    ):
        raise refuse("its off, solid or whole has something that is not a name")
    copper = Copper(tuple(_wire(w, refuse) for w in data.get("tracks", ())),
                    tuple(_via(v, refuse) for v in data.get("vias", ())),
                    tuple(data.get("off", ())),
                    tuple((net, width / 1_000_000) for net, width in sorted(paths.items())),
                    tuple(data.get("whole", ())), tuple(data.get("solid", ())))  # fmt: skip
    return Layout({ref: _seat(ref, seat, refuse) for ref, seat in data["parts"].items()}, copper)


def _point(at: object) -> bool:
    return isinstance(at, list) and len(at) == 2 and all(type(v) is int for v in at)


def _wire(w: object, refuse: Any) -> Wire:
    """One run of track of a layout's file, or what is wrong with it."""
    if not isinstance(w, dict) or w.keys() != {"layer", "net", "points", "width"}:
        raise refuse("a track of it is to have layer, net, points and width, and no more")
    points = w["points"]
    if not (isinstance(points, list) and len(points) > 1 and all(map(_point, points))):
        raise refuse("a track's points are not two or more places in whole nanometres")
    if type(w["width"]) is not int or w["width"] <= 0:
        raise refuse("a track's width is not a whole number of nanometres")
    if w["layer"] not in ("F.Cu", "B.Cu") or type(w["net"]) is not str:
        raise refuse("a track's layer is not F.Cu or B.Cu, or its net is not a name")
    return Wire(w["net"], w["layer"], w["width"] / 1_000_000,
                [(x / 1_000_000, y / 1_000_000) for x, y in points])  # fmt: skip


def _via(v: object, refuse: Any) -> Via:
    """One via of a layout's file, or what is wrong with it."""
    if not isinstance(v, dict) or v.keys() != {"at", "drill", "net", "size"}:
        raise refuse("a via of it is to have at, drill, net and size, and no more")
    if not _point(v["at"]) or type(v["net"]) is not str:
        raise refuse("a via's at is not a place in whole nanometres, or its net is not a name")
    if any(type(v[k]) is not int for k in ("drill", "size")) or not 0 < v["drill"] < v["size"]:
        raise refuse("a via's drill and size are not whole nanometres, the drill the smaller")
    x, y = v["at"]
    return Via(v["net"], via_padstack(v["size"] / 1_000_000, v["drill"] / 1_000_000),
               (x / 1_000_000, y / 1_000_000))  # fmt: skip


def _seat(ref: str, seat: object, refuse: Any) -> Seat:
    """One part of a layout's file, or what is wrong with it."""
    if not isinstance(seat, dict):
        raise refuse(f"{ref} is not a part's place")
    if seat.keys() - {"beside"} != {"at", "back", "footprint", "rot"}:
        raise refuse(f"{ref} is to have at, back, footprint and rot, and no more but beside")
    at, rot, beside = seat["at"], seat["rot"], seat.get("beside")
    if not (isinstance(at, list) and len(at) == 2 and all(type(v) is int for v in at)):
        raise refuse(f"{ref}'s at is not two whole numbers of nanometres")
    if type(rot) not in (int, float) or not (math.isfinite(rot) and 0 <= rot < 360):
        raise refuse(f"{ref}'s rot is not a number of degrees from 0 to 360")
    if type(seat["back"]) is not bool:
        raise refuse(f"{ref}'s back is not true or false")
    if type(seat["footprint"]) is not str or not isinstance(beside, str | None):
        raise refuse(f"{ref}'s footprint or beside is not a name")
    return Seat(Pose(Length(at[0]), Length(at[1]), rot, seat["back"]), seat["footprint"], beside)
