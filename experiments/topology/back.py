"""The way back: a plan that puts every part of a repaired board where it was before the move.

``python experiments/topology/back.py NAME NEW INPUTS`` takes a move of ``moves.toml``, the board
that was made of it, which KiCad has filled, and that board's source with its layout, as
``controls.py planned`` writes it. The plan is ``plans/NAME-back`` and the board it is of
``plans/NAME-back/before.kicad_pcb``. Places are not looked for: they are the old ones.
"""

from __future__ import annotations

import shutil
import sys
from dataclasses import replace
from pathlib import Path

from copper import NM, load
from lay import lay
from paper import OUT, Move, Paper, keeper
from plan import write


def main(argv: list[str]) -> int:
    there = Move.of(argv[0])
    new, inputs = Path(argv[1]), Path(argv[2])
    start = OUT / "plans" / f"{there.name}-back"
    shutil.rmtree(start, ignore_errors=True)
    shutil.copytree(inputs, start / "inputs")
    shutil.copy(new, start / "before.kicad_pcb")
    project = new.with_suffix(".kicad_pro").read_text().replace(f"{new.stem}.", "before.")
    (start / "before.kicad_pro").write_text(project)
    x0, y0, x1, y1 = there.box
    dx, dy = there.by
    move = replace(
        there,
        name=start.name,
        start=start,
        by=(-dx, -dy),
        box=(
            x0 + min(dx, 0) / NM,
            y0 + min(dy, 0) / NM,
            x1 + max(dx, 0) / NM,
            y1 + max(dy, 0) / NM,
        ),
    )
    was = keeper(replace(there, by=(0, 0))).poses
    laid = lay(Paper.of(load(start / "before.kicad_pcb")), move, was)
    print(*map(str, laid.gaps), *laid.unjoined.values(), *laid.sent.values(), sep="\n")
    said = {"move": {"name": move.name, "by_mm": [v / NM for v in move.by],
                     "about": [*move.about], "edge": [*move.box]},
            "parts": {r: {"at_nm": [p.x.nm, p.y.nm], "rot": p.rot} for r, p in was.items()
                      if r not in move.about}}  # fmt: skip
    print(write(start.name, said, laid, was, move))
    return 0 if laid.ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
