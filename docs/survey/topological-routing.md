# Prior-art survey: routing by topology

Surveyed 2026-12-22 for step 2 of `docs/design/compiler.md`. **[V]**: I opened the source.
**[unverified]**: I did not, or I inferred it. **[measured]**: read from
`build/start/usb-parallel-revised/before.kicad_pcb` at `24bf5dd`.

## In short

- The field solved most of step 2 by 1997, for one layer, thin wires and fixed terminals.
  Hold each layer as a triangulation of its fixed things, with the ordered list of wires
  crossing each edge. Test every straight cut between things that see each other. Then draw
  each wire as the shortest path that leaves room for the wires inside it.
- Nothing I found defines "the same topology" for a pour. I propose a definition below.
- **Condition 3 of the experiment cannot pass as written.** P1 moved 4 mm lands on FB1, C1
  and C2. Other parts have to move, and there is a method for that too.

## 1. Topology as data

| Who | How it is held |
|---|---|
| Maley 1986 [V, [TR-372](https://ftp.mirrorservice.org/sites/www.bitsavers.org/pdf/mit/lcs/tr/MIT-LCS-TR-0372.pdf)] | A *sketch*: rigid features and flexible wires. Two wires are the same if one deforms into the other without touching a feature |
| SURF, 1990-97 [V, [Staepelaere 1992](https://tr.soe.ucsc.edu/sites/default/files/technical-reports/UCSC-CRL-92-39.pdf), [Dayan and Dai 1993](https://tr.soe.ucsc.edu/sites/default/files/technical-reports/UCSC-CRL-93-04.pdf)] | The *rubber-band sketch*: each wire at its shortest, which is one shape per topology. Paths over a constrained Delaunay triangulation |
| Yu and Dai 1997 [V, [CRL-97-07](https://tr.soe.ucsc.edu/sites/default/files/technical-reports/UCSC-CRL-97-07.pdf)] | A triangulation of the obstacles alone, and **the number of wires over each edge**. Three numbers fix the wiring in a triangle. With mixed widths, the ordered list per edge |
| Cadence, Teig and Caldwell 2002 [V, [US6898773](https://patents.google.com/patent/US6898773B1/en)] | The same ordered list per edge. Vias and branch points are items inside a triangle, without coordinates |
| JITX [V, [docs](https://docs.jitx.com/en/latest/essentials/physical_design/autorouter.html)] | One representative point per object. A route is its two ends, and the objects it turns round, each clockwise or anticlockwise |
| gEDA toporouter, 2008 [V, [source](https://github.com/bert/pcb/blob/master/src/toporouter.c)] | A triangulation per layer, with routing lists on edges, after Dayan |
| Topola [V, [source](https://codeberg.org/topola/topola)] | A mesh with paths on its edges, "modulo homotopy equivalence with fixed vertex positions"; marked as in progress |

Leiserson and Maley 1985 and Cole and Siegel 1984 are the common root. I know them only
through the papers above. TopoR does not publish its data structure anywhere I found
[unverified].

## 2. Has a gap room?

A *cut* is a straight line between two things that see each other. Its *flow* is the width
and spacing of what has to cross it. Its *capacity* is its length.

- **Theorem:** a layer can be drawn if and only if no cut is over capacity. It is proved in
  Euclidean distance by Gao and others
  [V, [paper](https://people.mpi-inf.mpg.de/%7Emehlhorn/ftp/HomotopicOneLayerRouting.pdf)],
  who credit Maley with an independent proof.
- **Which cuts suffice:** the shortest straight one between each pair of features that see
  each other [V, Yu and Dai, Theorem 1]. **The triangulation's own edges are not enough.** The
  rest follow from them: the flow over a quadrilateral's diagonal comes from its other five
  cuts.
- **Limits of the proof:** wires with two fixed ends and one spacing. Yu and Dai allow convex
  obstacles, and say that mixed widths extend easily, without a proof. Maley in 1986 excluded
  nets of many pins and mixed widths.

## 3. From topology to copper

- **Exact, any angle.** Gao: for each wire, forbid round every feature the room that the wires
  between them need. The answer is the shortest path of the same topology outside that. If the
  cuts pass, these paths exist and do not collide. Each wire is solved alone, so order does not
  matter.
- **By growing.** Duncan and others [V, [paper](https://cs.arizona.edu/~kobourov/fatedges.pdf)]
  thicken all wires together into straights and arcs, with a width each. They leave obstacles
  that are not points as an open problem.
- **45 degrees.** SURF pushes wires off terminals, then replaces each straight piece by a
  45-degree one inside its parallelogram, then removes jogs. The first step guarantees that the
  second fits [V, Staepelaere]. He assumes one width along a wire, and leaves large pads and
  mixed spacing to later work.
- **Pads of any shape.** SURF used a pad's centre. A 1996 report proposes a vertex per corner
  [V, [CRL-96-12](https://tr.soe.ucsc.edu/sites/default/files/technical-reports/UCSC-CRL-96-12.pdf)].
  Yu and Dai split concave shapes into convex ones.
- JITX warns that drawing can fail after its room test has passed, since the two use different
  data [V]. Ours should share one distance function.

## 4. What is covered

| | In the literature |
|---|---|
| Vias | Fixed points to the theorem. SURF moves them, and wire junctions, to clear violations [V, CRL-96-12] |
| Layer changes | Each layer is solved alone, joined at vias [V, Dayan and Dai] |
| Nets of many pins | Split into two-pin branches with junction points. No proof covers a junction free to move |
| Pours | **No definition of sameness found** |

On pours, I searched the papers above, and the web for pours with homotopy or topology.
SPROUT [V, abstract, [DAC 2021](https://hajim.rochester.edu/ece/sites/friedman/papers/DAC_22.pdf)]
makes power shapes from scratch. JITX comes nearest: a route can be marked as a *pour*, and
the area is shared out by the closest such route
[V, [docs](https://docs.jitx.com/en/latest/essentials/physical_design/pours.html)]. The pour
then takes its topology from a wire.

**Proposal.** A pour is what is left over, so its outline is not topology. It is the same when:

1. on each layer the same pads and tracks are joined by the same piece, not counting pieces
   that hold no pad;
2. the net is in one piece over all layers;
3. each *passage* it relies on is still there. A passage is a **virtual wire** along the pour,
   as wide as its current or the pour's minimum needs. The set is a tree joining its pads.

Virtual wires count in the flow of every cut, so the room test keeps the pour's ways open.
They are not drawn: the fill makes the copper. Other gaps may open or close. Stitching vias are
not topology and are made again by rule. A via that joins a pad to a pour is.

## 5. How far can things move?

Three things end a topology:

1. **Order breaks.** One thing has to pass through another. The triangulation shows it: two
   vertices meet. A triangle that only turns over is harmless: flip its edge, and rewrite the
   crossings there.
2. **Room runs out.** A cut is over capacity. This gives the answer level 3 to 4 needs: which
   gap, what it has, what it needs.
3. **A requirement on placement fails.** That belongs to level 2.

JITX transforms the old route by a heuristic and reads it again; unless everything moved
together this is "best effort only" [V].

Maley's compaction [V, TR-372] turns it round. Every cut becomes a linear inequality on how far
parts shift along one axis. A longest-path computation gives positions at which all wires fit,
in the same topology. **This is the missing half of the experiment.**

## 6. Why it did not become normal

- **Interchange.** SURF converted its any-angle result to 45 degrees "for reasons of
  compatibility between tools" [V, Staepelaere].
- **Unfinished open work.** In 2010 a user wrote that the toporouter placed no vias and ignored
  power planes [V, [list](https://archives.seul.org/geda/user/Mar-2010/msg00537.html)]. In 2011
  one took an hour over 388 pads, then crashed
  [V, [list](https://archives.seul.org/geda/user/Sep-2011/msg00337.html)]. Its author had left
  [V, [list](https://archives.seul.org/geda/user/Mar-2011/msg00007.html)]. Another user recalled
  his estimate of a year's full-time work to finish
  [V, [list](https://archives.seul.org/geda/user/Sep-2011/msg00346.html)].
- **The hard part is finding a topology.** That is NP-hard [V, Yu and Dai]. We skip it: ours is
  read out, or written by an author.
- It lives on in products: JITX, and Altium's Situs, which plans a path by topology and hands it
  to other routers
  [V, [docs](https://www.altium.com/documentation/17.1/display/ADES/((Topological+Autorouting))_AD)].
  I found no study of why it stayed rare.

## The board [measured]

It is a kind case. Of 192 track segments, 191 are on the front, and all are at 0.2 mm and in
multiples of 45 degrees. Of 43 vias, 41 are GND, and 34 of those touch no track. The other two
are one net's. Two joints have three tracks. All pads are rectangles, circles or ovals. The
front pour is 17 pieces: two hold the 21 GND pads, and 15 hold a stitching via and no pad.

**P1 moved by 4 mm:** its courtyard overlaps those of FB1 and C1 after 1 mm, and of C2 and C5
too by 4 mm. Its pad 5 then touches FB1's +5V pad. In the row through C1, C5, U1, the resistors
and P2, courtyards leave 7.3 mm free, and 3.3 mm after the move, for all tracks that run up or
down there.

So "change nothing else" has to mean nothing else *at levels 1 to 3*. Coordinates of parts are
level 4, so that agrees with the table of levels.

## Recommended method

**Data structure.** Per layer, a triangulation whose vertices are one point per pad, hole and
outline corner, plus signal vias, pad-to-pour vias and junctions, marked as movable. Per edge,
the ordered list of strands over it. A strand is a two-ended piece of a net, with its width; a
pour's passages are virtual strands. Coordinates are kept beside it, never in it. KiCad's are
whole nanometres, so Python integers make every side-of-line test exact.

**Readout.**

1. Join segments into strands between pads, vias and junctions. Inside its own pad, run a
   strand to the pad's point.
2. List the edges each strand crosses. Delete a crossing that is at once undone, and any that
   only circles the strand's own end, until nothing changes.
3. Sort the strands on each edge by where they cross, then check that the order agrees on both
   sides of each triangle.
4. For each pour, find which pads each filled piece holds, and take a tree of passages through
   it, widest first.

**Canonical form.** The reduced crossing list is unique for a topology on a given
triangulation. A junction can slide along its net without changing anything real. So compare,
for each net on a layer, the reduced lists between pins that are neighbours going round it, and
not the branches. Add layers, via links, and the pour's groups. Compare two boards only on the
same triangulation, carried from one to the other by edge flips.

**Moving.** Raise a linear inequality for each overfull cut and each courtyard pair, keeping
left-right order. For a fixed height difference, each is a least distance in x. Solve for the smallest shifts by longest path (Bellman-Ford). Carry the
triangulation along in a straight line, flipping edges; if two vertices meet, stop. Find the cuts again, and repeat until
none is overfull. If the inequalities have no answer, stop and name the chain of gaps. Do x
first; add y only if x fails.

**Room test.** All cuts between things that see each other, not just edges. Measure with

`N(dx, dy) = max(|dx|, |dy|, (|dx| + |dy|) / sqrt 2)`

This is SURF's octilinear capacity in one line. It is never more than the true distance, and at
worst 7.6 % less, so clearance is safe. Need is the sum of the widths and of the clearances
between neighbours, ends included. Measure from pad shapes, not points.

**Geometry.** Gao's method in that distance. For each strand, grow each pad it sees by an
octagon as large as the wires between need. Take the shortest path of its topology through what
is left, by the funnel algorithm along its triangles. Octagons give straight tracks and no arcs.
Accept any angle at first, since none of the four conditions asks for 45 degrees; SURF's second
step can follow, as the capacity is already the octilinear one. Movable points stay where they
were carried to, and shift only if a cut at one is overfull. Then stitch by rule, let KiCad fill,
and read everything out again.

It needs only numpy and shapely, with a triangulation of our own, since it has to flip edges.

**Most likely point of failure:** room beside the chip after the move, with the front pour in
it. Shortest paths also hug pads, and can shut a pour out where the old copper did not. The proof
does not cover junctions, movable vias or virtual wires, so the final readout and KiCad judge
those.

**Cheapest check, before any geometry is written:**

1. Read out the board and run the room test on it unmoved. It passes KiCad, so an overfull cut
   is a fault in the readout or the model. Virtual wires are the ones to watch.
2. Solve the 4 mm move, and run the room test again. If there is no answer, the experiment has
   its result, with the gap named.
3. Swap two neighbouring tracks in a copy. The comparison has to notice.


## What can be reused

The aim is to rewrite, not to import. "Ours" is my guess at lines of Python.

| Thing | Worth taking | Rewrite it from | Ours | Licence | State |
|---|---|---|---|---|---|
| Yu and Dai's encoding | Data model, flow of every cut | CRL-97-07 | 500 | None stated in the report | 1997, paper |
| Gao and others | Drawing each wire alone | The paper, sections 2 and 3 | 400 | Not looked for | Paper |
| Maley's compaction | Moving parts with topology kept | TR-372, section 4 | 250 | Not looked for | 1986, thesis |
| SURF | 45-degree finish, jog removal | CRL-92-39, chapters 3 to 5 | 400, later | None stated in the report | 1992, thesis |
| JITX | Turn list as a readable form; pour as a route | Its public docs | 100 | Proprietary | Docs 4.6, sold |
| Cadence patents | Vias and junctions without coordinates | US6898773, US7089524 | In the data model | Patents, both shown as expired | 2002 |
| gEDA toporouter | Little beyond Dayan | Dayan 1997, not obtained | None | GPL-2.0-or-later | C, last change 2018-12 in the mirror I read |
| Topola | A second design to compare with | No paper found | None | MIT | Rust, last commit 2026-12-01, no release on Codeberg |

I read parts of two source trees: `toporouter.c`, `toporouter.h` and the head of `puller.c` in
`bert/pcb`; and the README, the `planar-incr-embed` crate and `src/` in Topola.

**For me to decide.** [US7937681](https://patents.google.com/patent/US7937681B2/en) (Cadence, now
Hon Hai) is on routing a PCB by finding a topology and turning it into geometry. Google Patents
shows it as active, to 2027-01-17. The method above does not depend on it, but the subject is
near. I made no full patent search.

## What I could not get

- Leiserson and Maley 1985, Cole and Siegel 1984, and Dai, Kong and Sato 1991 (routability of a
  rubber-band sketch): only their records.
- Maley's doctoral thesis: MIT's archive answers a script with a human check
  ([record](https://dspace.mit.edu/handle/1721.1/14657)). It may cover nets of many pins.
- Dayan's 1997 thesis: neither the CiteSeerX link nor the Internet Archive gave the file.
- The UCSC server's certificate chain is incomplete, so I read its reports from the Internet
  Archive's copies of the links above.
