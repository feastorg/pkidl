"""What joins each net together: which vias carry, and which pieces of its pours matter.

**The rule for a via.** Vias that join the same pieces of pour, on two layers or more, are one
group, and any other via is a group of its own. A group *carries* if, were it cut through
between the layers, two of the net's pads that are joined would not be. Any other via only
stitches, and is not topology: on one layer it is a point on its strand.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from copper import Copper, Groups, Joint, Pair


@dataclass
class Net:
    """One net's joints. *groups* has the vias by group, *carry* those that carry, and *near*
    what each via or piece of pour joins."""

    name: str
    pads: list[Joint]
    strands: list[Pair]
    joins: list[Pair]
    runs: list[Pair]  # an end of a strand, and a piece of pour that it is on
    groups: list[frozenset[Joint]]
    near: dict[Joint, set[Joint]]
    ended: set[Joint]  # what a strand ends at
    carry: set[Joint]
    kept: set[Joint]  # the pieces and vias that two or more things are joined through

    def every(self) -> list[Pair]:
        return self.joins + self.runs + self.strands

    def told(self) -> list[Joint]:
        """The vias that are told of one by one: each that a strand ends at, and of a group that
        has none of those one for them all, if anything is joined through it."""
        out: list[Joint] = []
        for group in self.groups:
            out += sorted(group & self.ended) or [v for v in [min(group)] if v in self.kept]
        return out

    def signal(self) -> set[Joint]:
        """The vias that other nets' tracks go by on one side or the other: each that carries
        by itself, and in a net with no pour each that joins tracks on two layers."""
        alone = {j for group in self.groups if len(group) == 1 for j in group}
        out = alone & self.carry
        if not any(j[0] == "pour" for j in self.near):
            on = {(j, layer) for a, b, layer in self.strands for j in (a, b)}
            out |= {j for j in alone if sum(k == j for k, _ in on) > 1}
        return out

    def split(self, cut: frozenset[Joint] = frozenset()) -> frozenset[frozenset]:
        """The net's pads in the groups that are joined by all its copper, with the vias in
        *cut* cut through between the layers."""
        return Groups(((a, layer) if a in cut else a, (b, layer) if b in cut else b)
                      for a, b, layer in self.every()).split(self.pads)  # fmt: skip


def nets(copper: Copper) -> dict[str, Net]:
    pads: dict[str, list[Joint]] = defaultdict(list)
    for c in copper.corners.values():
        if c.part and not c.hole:
            pads[c.net].append(("pad", c.name))
    strands: dict[str, list[Pair]] = defaultdict(list)
    for s in copper.strands:
        strands[s.net].append((*s.ends, s.layer))
    return {n: _net(n, pads.get(n, []), strands.get(n, []), copper.joins.get(n, []),
                    copper.runs.get(n, []), copper)
            for n in sorted(pads.keys() | strands.keys() | copper.joins.keys())}  # fmt: skip


def _net(name: str, pads: list[Joint], strands: list[Pair], joins: list[Pair], runs: list[Pair],
         copper: Copper) -> Net:  # fmt: skip
    near: dict[Joint, set[Joint]] = defaultdict(set)
    for a, b, _ in joins + runs:
        near[a].add(b)
        near[b].add(a)
    ended = {j for a, b, _ in strands for j in (a, b)}
    alike: dict[object, set[Joint]] = defaultdict(set)
    for via in (j for j in near.keys() | ended if j[0] == "via"):
        pours = frozenset(j for j in near[via] if j[0] == "pour")
        many = len({copper.pieces[j[1]].layer for j in pours}) > 1
        alike[pours if many else via].add(via)
    groups = sorted(map(frozenset, alike.values()), key=min)
    net = Net(name, pads, strands, joins, runs, groups, near, ended, set(), set())
    whole = net.split()
    for group in groups:
        if net.split(group) != whole:
            net.carry |= group
    # A piece or a group of vias that leads to one thing only leads nowhere.
    links: dict[Joint, set[Joint]] = defaultdict(set)
    first = {via: min(group) for group in groups for via in group}
    held = {first.get(j, j) for j in ended}
    for a, b, _ in joins + runs:
        a, b = first.get(a, a), first.get(b, b)
        links[a].add(b)
        links[b].add(a)
    while ends := [j for j, to in links.items()
                   if j[0] in ("via", "pour") and j not in held and len(to) < 2]:  # fmt: skip
        for j in ends:
            for other in links.pop(j):
                links[other].discard(j)
    net.kept = {j for j in links if j[0] in ("via", "pour")}
    return net
