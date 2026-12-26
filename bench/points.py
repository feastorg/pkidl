"""Run a pkidl board file and count what it says by coordinates.

``python bench/points.py <board.py> <out.json>`` runs the file as it is run by hand. As each
board is built or written, it writes how the file says it: each kind of statement, with each
thing said in it, and what the file has placed and drawn by coordinates. The last board's is
what is left, and where it was written. It reads the board and not the file's text. What the
library draws for a statement, a pour's zone say, is not the file's. With ``--dry`` it stops
at the first board, before it is built. With ``--said`` the file is a source that a compiler
builds, and its ``board`` is counted as the file leaves it.
"""

from __future__ import annotations

import json
import runpy
import sys
from collections import Counter
from collections.abc import Callable
from dataclasses import MISSING, fields
from pathlib import Path

from pkidl import Board
from pkidl.importer import _property
from pkidl.intent import Place, Statement
from pkidl.sexpr import find

DRAWN = {"segment": "track", "via": "via", "zone": "zone"}  # and the method that draws each


def _library() -> bool:
    """Whether what called a wrapped method is pkidl itself."""
    return sys._getframe(2).f_globals.get("__name__", "").partition(".")[0] == "pkidl"


def _drawing(kind: str, draw: Callable) -> Callable:
    def drawn(board: Board, *args, **kwargs):
        if _library():
            board.__dict__.setdefault("_by_library", Counter())[kind] += 1
        return draw(board, *args, **kwargs)

    return drawn


def _says(statement: Statement) -> list[str]:
    """``place`` and ``place.near``: a statement's kind, and each thing said in it that need
    not be."""
    kind = type(statement).__name__.lower()
    may = [f for f in fields(statement) if f.name != "source" and f.default is not MISSING]
    said = [f.name for f in may if getattr(statement, f.name) != f.default]
    if "on" in said:  # a part on a thing has at= filled in
        said.remove("at")
    return [kind, *(f"{kind}.{name}" for name in said)]


def _count(board: Board) -> dict:
    refs = {p.ref for p in board.circuit.parts()} - board.held.keys()
    says = {s: _says(s) for s in board.statements()}
    at = {s.part.ref for s, said in says.items() if isinstance(s, Place) and "place.at" in said}
    at |= {_property(n, "Reference") for n in board.items if n[0] == "footprint"}
    # Against an edge and said how far along it: a point of the board by another name.
    pinned = {s.part.ref for s, said in says.items() if isinstance(s, Place)
              and {"place.against", "place.along"} <= {*said}}  # fmt: skip
    has = Counter(str(n[0]) for n in board.items if n[0] != "zone" or find(n, "net"))
    has.subtract(board.__dict__.get("_by_library", {}))
    said_in_all = Counter(k for said in says.values() for k in said)
    if board.layout is not None:  # it starts from the layout of its last build
        said_in_all["layout"] = 1
    return {"parts": len(refs), "at_a_point": len(at & refs),
            "pinned_on_an_edge": len(pinned & refs - at),
            **{f"{name}s": has[kind] for kind, name in DRAWN.items()},
            "says": dict(sorted(said_in_all.items()))}  # fmt: skip


def main(file: Path, out: Path, dry: bool, said: bool) -> None:
    def writing(write: Callable) -> Callable:
        def written(board: Board, *args, **kwargs):
            if _library():
                return write(board, *args, **kwargs)
            counted = _count(board)
            out.write_text(json.dumps({**counted, "wrote": None}))
            if dry:
                raise SystemExit
            done = write(board, *args, **kwargs)
            wrote = Path(getattr(done, "board", done)).resolve()
            out.write_text(json.dumps({**counted, "wrote": str(wrote)}))
            return done

        return written

    for kind, name in DRAWN.items():
        setattr(Board, name, _drawing(kind, getattr(Board, name)))
    for name in ("build", "write"):
        setattr(Board, name, writing(getattr(Board, name)))
    sys.argv = [str(file)]
    sys.path[0] = str(file.parent)
    names = runpy.run_path(str(file), run_name="source" if said else "__main__")
    if said:
        out.write_text(json.dumps({**_count(names["board"]), "wrote": None}))


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]), "--dry" in sys.argv, "--said" in sys.argv)
