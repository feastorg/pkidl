"""The moves of ``moves.toml``, under the limits of ``limits.toml``: what part B is tried on."""

from __future__ import annotations

import tomllib
from pathlib import Path

from copper import NM
from paper import Move, Shift

HERE = Path(__file__).resolve().parent
MOVES: dict[str, dict] = tomllib.loads((HERE / "moves.toml").read_text())
LIMITS: dict[str, dict] = tomllib.loads((HERE / "limits.toml").read_text())


def asked(name: str, far: float | None = None) -> Move:
    said = MOVES[name]
    far = said["by"] if far is None else far
    limits = LIMITS.get(said.get("limits", ""), {})
    x, y = said["toward"]
    one = Shift((round(far * x * NM), round(far * y * NM)),
                tuple(said.get("about") or limits["about"]), tuple(said["edge"]))  # fmt: skip
    return Move(name, HERE.parents[1] / said["start"], (one,), limits.get("parts"),
                limits.get("ground", "GND"))  # fmt: skip
