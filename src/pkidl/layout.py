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
    "version": 1
    }

A part of a row beside another part has that part's reference as well, as ``beside``. It
says nothing of the machine, the day or the place it was written. Each kind of thing in
it is a section like ``parts``, one thing to a line.
"""

from __future__ import annotations

import json
import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pkidl.circuit import Circuit, natural
from pkidl.intent import Row, Statement
from pkidl.placement import Pose, Solution
from pkidl.units import Length

VERSION = 1


@dataclass(frozen=True)
class Seat:
    """Where a part was: its pose, the footprint it had, and the part it was in a row
    beside, if it was."""

    pose: Pose
    footprint: str
    beside: str | None = None


@dataclass(frozen=True)
class Layout:
    """Where each part was, by its reference."""

    parts: Mapping[str, Seat]


def settled(circuit: Circuit, statements: Iterable[Statement], solution: Solution) -> Layout:
    """The layout a *solution* of *statements* about *circuit* is."""
    beside = {part.ref: s.beside.ref for s in statements
              if isinstance(s, Row) and s.beside is not None for part in s.parts}  # fmt: skip
    return Layout({ref: Seat(pose, circuit.part(ref).footprint, beside.get(ref))
                   for ref, pose in solution.poses.items()})  # fmt: skip


def write(path: Path, layout: Layout) -> Path:
    """Write *layout* to *path*: the same bytes for the same layout."""
    parts = {}
    for ref, seat in layout.parts.items():
        pose = seat.pose
        parts[ref] = {"at": [pose.x.nm, pose.y.nm], "back": pose.back,
                      "footprint": seat.footprint, "rot": pose.rot}  # fmt: skip
        if seat.beside is not None:
            parts[ref]["beside"] = seat.beside

    def line(key: str, value: object) -> str:
        return f"{json.dumps(key)}: {json.dumps(value, sort_keys=True)}"

    lines = ",\n".join(line(ref, parts[ref]) for ref in sorted(parts, key=natural))
    path.write_text('{\n"parts": {\n' + lines + "\n},\n" + line("version", VERSION) + "\n}\n",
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
    if version < 1 or data.keys() != {"parts", "version"} or not isinstance(data["parts"], dict):
        raise refuse(f'version {VERSION} has "parts" and "version", and nothing else')
    return Layout({ref: _seat(ref, seat, refuse) for ref, seat in data["parts"].items()})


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
