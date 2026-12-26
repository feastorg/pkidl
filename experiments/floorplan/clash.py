"""Why no placement holds: the fewest musts that cannot all be met, in the words of the source.

A search that finds nothing proves nothing. So what is told is what a search of the same length
finds nothing for, with every wish let go and only a few parts on the board: parts and musts are
left out one at a time for as long as what is left still has no place.
"""

from __future__ import annotations

from dataclasses import dataclass

from floor import Floor
from search import Found, Search
from wishes import Wish

from pkidl.circuit import natural
from pkidl.intent import Statement

STEPS = 500  # places looked for each time something is left out


@dataclass(frozen=True)
class Clash:
    musts: tuple[Wish, ...]
    refs: tuple[str, ...]
    also: tuple[Statement, ...] = ()  # what is no wish and never given up

    def __str__(self) -> str:
        said = [f"{w.asked()}" + (f" ({w.said.source})" if w.said.source else "")
                for w in self.musts]  # fmt: skip
        said += [f"{s} ({s.source})" for s in self.also]
        parts = ", ".join(self.refs)
        if not said:
            return f"no place was found for all of {parts}, clear of each other, on the board"
        return (
            f"no place was found for {parts} with all of this holding: {'; '.join(said)}; "
            "and the parts on the board, clear of each other and of what is fixed on it"
        )


def fails(floor: Floor, refs: list[str], musts: list[Wish]) -> bool:
    """Whether a search has no place for *refs* alone that holds *musts*."""
    said, kept = (
        floor.said,
        (
            floor.refs,
            floor.said.wishes,
            floor.said.of,
            floor.said.rows,
            floor.nets_of,
            floor.nets,
            floor.pulls,
            floor.pulls_of,
            floor.steps,
        ),
    )
    try:
        floor.refs, said.wishes, said.rows = refs, musts, []
        said.of = {r: [w for w in musts if r in w.refs] for r in refs}
        floor.nets_of, floor.nets = {r: [] for r in floor.k.shapes}, []
        floor.pulls, floor.pulls_of, floor.steps = [], {r: [] for r in floor.k.shapes}, 0
        return Search(floor, STEPS).run().bad > 0
    finally:
        (floor.refs, said.wishes, said.of, said.rows, floor.nets_of, floor.nets, floor.pulls,
         floor.pulls_of, floor.steps) = kept  # fmt: skip


def least(floor: Floor, found: Found) -> Clash:
    """The fewest parts and musts, of those the search ended in trouble with, that have no place."""
    clashes = floor.clashes(found.spots)
    broken = [w for w, _ in floor.broken(found.spots) if w.must]
    core = {r for p in clashes for r in p if r in floor.refs} | {
        r for w in broken for r in w.refs if r in floor.refs}  # fmt: skip
    core |= {r for r in floor.refs if r not in found.spots}
    every = [w for w in floor.said.wishes if w.must]
    refs = sorted(core, key=natural)
    # The parts in trouble, then with those their musts name, then all of them.
    for _ in range(3):
        musts = [w for w in every if all(r in refs or r in floor.held for r in w.refs)]
        if fails(floor, refs, musts):
            break
        more = {r for w in every if any(q in refs for q in w.refs) for r in w.refs}
        refs = sorted({*refs, *(r for r in more if r in floor.refs)}, key=natural)
    else:
        refs = sorted(floor.refs, key=natural)
        return Clash(tuple(broken), tuple(sorted(core, key=natural)), tuple(floor.about(refs)))
    for r in sorted(refs, key=lambda r: (floor.size[r], natural(r))):
        less = [q for q in refs if q != r]
        some = [w for w in musts if r not in w.refs]
        if less and fails(floor, less, some):
            refs, musts = less, some
    for w in list(musts):
        some = [m for m in musts if m is not w]
        if fails(floor, refs, some):
            musts = some
    return Clash(tuple(musts), tuple(refs), tuple(floor.about(refs)))
