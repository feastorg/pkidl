# Prior-art survey: layout generators and floorplans

Surveyed 2026-12-22 for level 2 of `docs/design/compiler.md`. A linked source is one I opened.
**[unverified]**: I did not open the source, or I inferred it. **[measured]**: my own run at
`24bf5dd`. Routing by topology is in [`topological-routing.md`](topological-routing.md).

## In short

- **Hold the floorplan as named relations between parts, one graph for left-right and one for
  up-down.** Each relation says who asked for it. A tree of blocks and rows sits on top.
- **Settle topology before coordinates, but not before the floorplan.** Positions and copper
  are then computed together. If parts are fixed first, the wires get whatever gaps are left.
- **No outside solver is needed.** A small one of our own is enough, except to find a tight
  placement from nothing.
- **Generators work for families of layouts, not for any layout**, and cost months to set up.

## A. Layout from code or constraints

| System | Between netlist and shapes | How intent is captured | Reuse |
|---|---|---|---|
| BAG, 2014 ([thesis](https://www2.eecs.berkeley.edu/Pubs/TechRpts/2014/EECS-2014-195.pdf)) | A Python procedure. In its standard styles, the order of a list is the order in the layout | The designer writes the procedure | Another process, if its layers and rules are similar |
| BAG2, BAG3 ([thesis, 2025](https://www2.eecs.berkeley.edu/Pubs/TechRpts/2025/EECS-2025-21.pdf)) | A floorplan in code, on a grid of tracks | As above, plus sizing scripts | The floorplan stays; sizes and rules change |
| LAYGO ([readme](https://github.com/ucb-art/laygo)), and [its successor's paper](https://arxiv.org/pdf/2207.11728) | Templates placed on grids. The grids carry the design rules | A script that names no process | New templates and grids per process |
| ALIGN ([paper](https://arxiv.org/pdf/2008.10682)) | A tree of recognised blocks, with constraints on each | Found from the netlist; a user may add more | Made again. Placement uses a sequence pair; routing is done at each level of the tree |
| MAGICAL ([tutorial](https://par.nsf.gov/servlets/purl/10356326)) | Symmetry constraints | Found from patterns, or given in files | Made again |
| gdsfactory ([docs, v7](https://gdsfactory.github.io/gdsfactory7/notebooks/10_yaml_component.html)) | Instances, placements and routes, in Python or YAML. A part may be placed off another's port | Mostly coordinates and offsets | Parameterised cells (functions from sizes to shapes); routes made again |
| CHAMS ([2016](https://hal.sorbonne-universite.fr/hal-01473702v1/document), [2017](https://hal.sorbonne-universite.fr/hal-01689918/document)) | A slicing tree **drawn up by the designer** | The tree, and tolerances on it | Many shapes from one tree |
| IPRAIL ([paper](https://labs.ece.uw.edu/ssrl/workspace/iprail/web_IPRAIL/JOURNAL_ELSEVIER.pdf)) | A constraint graph over the edges of every shape | Read out of a finished layout, symmetry included | New rules and sizes put on the same graph |

**Older systems.** ILAC (1988) laid out analog cells from a netlist and limits on the cell's
bounds and pins. KOAN/ANAGRAM II (1991) annealed device positions, then routed them
**[unverified, both]**. IPRAIL's authors say that a lack of designer input held such tools back.

**Sticks and compaction.** The designer drew the topology as sticks. A program gave the shapes
their widths and gaps. In a constraint graph, each edge says "at least this far apart", and the
longest path gives the positions. [Burns, 1990](https://www2.eecs.berkeley.edu/Pubs/TechRpts/1990/ERL-90-103.pdf)
gives the case for it: rules are factored out, so for "modest changes in the rules" a layout is
just compacted again. In 1990 it had been applied only to "a limited class of problems". This is
the nearest thing I found to levels 3 and 4.

**Migration.** IPRAIL moved two amplifiers from 0.25 to 0.18 µm in minutes, against days to weeks
by hand, by its authors' account. The new process must have every layer the old one used, and
sizes that disagree on a shared shape leave it over-constrained.

### What use has shown

- **Setting up costs more than the layout.** An independent
  [BAG2 case study](https://link.springer.com/content/pdf/10.1007/s00502-023-01203-8.pdf) took
  about 3 months to set up its first process, and 2 weeks for the second. The generators took
  about a month, and a few more days to iterate the floorplan.
- **Once there is a library, it pays.** [A 2019 report](https://www2.eecs.berkeley.edu/Pubs/TechRpts/2019/EECS-2019-23.pdf)
  spent three months on generators, then about two weeks part-time on a verified 25 Gb/s
  receiver.

### Why analog is still mostly drawn by hand

1. **Constraints are hard to say.** BAG's author gives this as designers' main complaint: they
   add constraint after constraint to make the tool do what they already had in mind.
2. **A layout nobody planned is hard to debug.** BAG's author would take a familiar layout
   over a slightly better strange one. CHAMS makes its users draw the tree for the same reason.
3. **The results are not as good.** [Lin and others, 2022](https://zhywhite.github.io/paper/ANALOG_ICSICT2022_Lin.pdf)
   name the performance gap, and propose editing by command: move, swap, reroute, set a topology.
4. **There is no standard method.** MAGICAL's authors say so, and name performance that depends
   on the layout.

Point 1 is the danger for pkidl: an author who knows the arrangement must be able to say it.

## B. Holding a floorplan

### The representations

[Yao and others, 2003](https://mathweb.ucsd.edu/~ronspubs/03_03_floorplan.pdf) compare most of
these. The last three columns are partly my reading **[unverified]**.

| Representation | What it holds | Says "beside", in order | Edge, fixed place | When one thing changes |
|---|---|---|---|---|
| **Constraint graphs** | Which is left of or above which, and by how much | Directly | An edge to the board's side, or two | Only what the change pushes on moves |
| Slicing tree | Cuts, one inside another | Directly, for rows and blocks | [Added by checks](https://cecs.uci.edu/~papers/compendium94-03/papers/1999/aspdac99/pdffiles/02b_2.pdf) | Local, but some arrangements cannot be said |
| Sequence pair | Two orderings of all parts | Only by reading both | Added | A swap can change relations nobody named |
| [B\*-tree](https://www.cs.york.ac.uk/rts/docs/SIGDA-Compendium-1994-2004/papers/2000/dac00/pdffiles/27_1.pdf), O-tree | A packing toward one corner. Relations also depend on sizes | No | By swapping parts | A new size can change who is beside whom |
| Corner block list | Rooms with no empty one | No | Added | As for the trees, and a board is mostly gaps |

The last three were made for annealers.
[Chan and others, 2005](https://web.eecs.umich.edu/~imarkov/pubs/conf/ispd05-fp.pdf) found that
much of the mathematics did not give better layouts even there. A person can read only the first
two.

**None holds everything a board needs.** Beside the graph go:

- **Face and rotation**, as a choice per part. Two parts on different faces need no relation,
  unless one has through holes.
- **Irregular outlines, holes and keep-outs**, as fixed things. "Clear of the hole" is a choice
  of four sides. Once chosen, it is an ordinary edge. A curved outline needs a check afterwards.
- **"Within 3 mm of that pad"**, which is round. A square goes in the graph; the exact distance
  is checked.

### Solving

| Method | Good for | Not for |
|---|---|---|
| Difference constraints (`a` at least `d` before `b`) | Order, gaps, edges, pitch. Fast, and a clash is a loop | Midpoints, even spacing, choices |
| Linear programming | The above, midpoints, least movement | Choices. A clash is harder to trace |
| [Cassowary](https://constraints.cs.washington.edu/solvers/cassowary-tochi.pdf) | Preferences by strength; weak "stay where you are" on everything | "Left or right of" |
| SMT, MILP, constraint programming | Choices too | Being small. The same answer twice needs care **[unverified]** |

SMT has placed real analog blocks. [Chen and others, 2022](https://par.nsf.gov/servlets/purl/10356335)
used Z3, and one block took 116 s with symmetry constraints and 799 s without. **Saying more
made it faster.**

### Stability

Only Cassowary builds stability in. [A 2000 thesis](https://trace.tennessee.edu/utk_gradthes/9538/)
(abstract only) makes it a cost for sequence pairs. With a constraint graph it is a rule: keep
every relation, then put each part as near its old place as its bounds allow.

### Saying why it cannot be done

This is a solved problem for difference constraints. Burns: a loop whose distances add up to more
than nothing cannot be met, and a practical compactor has to show the user what is on it. A
[1994 patent](https://patents.google.com/patent/US5581474A/en) shows such loops on screen, and
says that with linear programming the source is much harder to find.

General solvers return a *core*, a set of requirements that cannot all hold. It is not the
smallest by default ([Z3](https://theory.stanford.edu/~nikolaj/programmingz3.html)). Dropping one
requirement at a time and solving again gives a minimal one
([CPMpy](https://cpmpy.readthedocs.io/en/latest/unsat_core_extraction.html)).

So pkidl could say: *J1 on the left edge, U1 right of J1, C4 right of U1, C4 on the right edge:
41.2 mm needed, 40 mm there*, with four source lines. Where choices were searched, each
one fails with its own loop.

### What pkidl has now

| pkidl | In these terms |
|---|---|
| `against=`, `inset=`, `overhang=`, `at=`, `inside` | Edges to the board's sides, or a fixed place |
| `row`, `after=`, `before=`, `toward=` | Order: edges between parts. A row is a small slicing tree |
| `between=`, a row's even pitch | Linear, not a difference |
| `near=`/`within=`, `decouple` | A round limit, and in `decouple` a choice of pin |
| `side=`, `facing=`, a part's turn | A choice per part |
| `keepout`, `apart`, no two parts overlapping | A choice of side. **Never recorded** |

`placement.py` places parts one at a time, in order of what depends on what. A `near=` part takes
the nearest free point of a 0.1 mm grid. It repeats until nothing moves, but does not go back on
an earlier part. `keep.py` lets a few neighbours make way. Two things follow:

- **There is no level 2 in it.** The answer is coordinates. That C3 went left of U1 is not
  written anywhere, so nothing can keep it.
- **It explains one part at a time.** `conflicts` finds two statements that clash over one part.
  A chain of four that cannot fit shows up as the last part having no place.

### Would our own solver be enough?

I tried it: difference constraints on each axis, and a search over which side, taking the worst
overlap first. It is 69 lines of Python with no library. Parts are random rectangles, 10 to 60
units a side, on one face, unturned **[measured]**:

| Case | Result |
|---|---|
| Known layout, 23, 60 and 100 parts, 30 and 45% full. One side brought in by 6%, relations kept | 60 of 60 solved, 0.04 s at most, **no search**. 0 to 5 parts of 23 moved |
| From random places, 55% full, 23 and 60 parts | 20 of 20, 0.11 s at most |
| The same, 65% full | 18 of 20 in 10 s |
| The same, 75% full | 7 of 20 in 10 s |

The 17 corpus boards are 22 to 89% full on the front, by the boxes round their parts, and 14 are
at 73% or under **[measured]**. So the small solver was enough where the floorplan was
known. It does not reliably find a dense one from nothing. The trial had no turning, pads or odd
outlines.

## What can be reused

As ideas, written again by us. **I read no project's source tree**: only papers, documentation,
readmes and licence files. The OR-Tools reference page shows some of its Python source; nothing
here is taken from it. Sizes are my estimates.

| What to take | From | Write it from | Our size, lines | Licence of the code | State |
|---|---|---|---|---|---|
| Constraint graph per axis, longest path, loop as the explanation | Compaction | Burns, chapters 2 and 6 | 200 to 300 | No code seen | 1990 |
| Every wire's room as one more edge in that graph | Maley, in `topological-routing.md` | Its TR-372 | 200, once level 3 exists | No code seen | 1986 |
| Strengths, and weak "stay" on everything | Cassowary; kiwi (C++, Python) | The Cassowary paper | 100, as an order of trying, without its simplex | kiwi: BSD-3-Clause | 1.5.1, 2026-08 |
| Search over sides; what is tried is recorded | Z3 (C++), OR-Tools CP-SAT (C++) | *Programming Z3*; my trial | 150 to 250 | Z3: MIT; OR-Tools: Apache-2.0 | Both active, 2026-12 |
| Smallest set of clashing requirements | MARCO (Python), CPMpy | CPMpy's page: drop one and solve again | 50 | MARCO: MIT terms; CPMpy: not read | MARCO 3.3, 2026-06 |
| Author's tree of rows and blocks, also used to open channels for wires | CHAMS | Its two papers | 200 | Not looked for | 2017 |
| Order in the source is order on the board | BAG (Python) | The 2014 thesis, chapter 3 | In the row above | BSD-3-Clause | BAG2's last commit 2022-12 |
| A block with named ports, placed by a port | gdsfactory (Python, now Rust) | Its documentation | 200 to 400 | MIT, and Apache-2.0 | 10.0.0rc3, 2026-12 |
| Relations read out of a finished layout | IPRAIL | Its paper, section 4 | 200 | No code seen | About 2004 |
| Constraints found from the netlist, as suggestions | ALIGN (Python, C++); MAGICAL | ALIGN's paper | 200 per kind | BSD-3-Clause, both | ALIGN 0.9.8, 2026-06; MAGICAL 2022-01 |

**Should an existing solver replace the one in `placement.py`? No. But `placement.py`'s search
should be replaced, by our own.** Its shape checks (pads, outlines, holes, edges) stay as the
judge. Putting parts down one at a time goes.

- **CP-SAT** is the likeliest to do what mine fails at, packing from nothing **[unverified]**. It
  has [non-overlapping rectangles](https://or-tools.github.io/docs/pdoc/ortools/sat/python/cp_model.html)
  built in. It is a 30 MB wheel, and brings pandas and protobuf.
- **Z3** can cut its explanations down itself. It is a 40 MB wheel.
- **kiwi** is small, but cannot choose a side.

Writing one like the first two would be unreasonable, and we do not need one while an author
writes level 2. That changes if pkidl must invent placements more than about 65% full. The test
is the three corpus boards over 80%, by my solver and by CP-SAT.

### For me to decide

I made no patent search. These I came across; the status is as Google Patents gives it.

| Patent | About | Status |
|---|---|---|
| [US5581474](https://patents.google.com/patent/US5581474A/en) | Finding and showing over-constrained loops | Expired |
| [US6550046](https://patents.google.com/patent/US6550046B1/en) | Symmetry in sequence pairs | Expired, fee |
| [US8296708](https://patents.google.com/patent/US8296708B1/en) | Placement from a tree of constraints with priorities | Expired, fee |
| [US7877718](https://patents.google.com/patent/US7877718B2/en) | Annealing with each symmetry group as one unit | **Active to 2029-06-13** |
| [US11281828](https://patents.google.com/patent/US11281828B1/en) | Constraints made by matching patterns in a netlist, then placed and routed layouts | **Active to 2036-05-23** |

The solver I recommend is nearest the first. "Constraints found from the netlist" is nearest the
last, and I recommend that too.

## What I recommend for level 2

1. **A tree** of blocks, rows and groups, as the author thinks of the board.
2. **Two graphs**, made from the tree and the other statements. An edge is a relation and a
   *reason* for its gap (clearance, assembly, room for wires), so another manufacturer changes the
   numbers and not the graph.
3. **Face and turn** for each part.
4. **Who said it**: *said* by the author, with its line, or *chosen* by the compiler. What was
   chosen is written down and kept. It may be given up; what was said may not.
5. **Complete where it matters.** Any two things a track may pass between have a relation.

## How levels 2 and 3 depend on one another

Level 3 cannot come first: "between R4 and R5" means nothing until they are side by side. Level 2
cannot be finished alone either. Chen and others warn that placement which ignores routing can
be unroutable. CHAMS and ALIGN both answer by using one tree for placing and routing. CHAMS plans
the wires over it, then **widens the channels**, and only then draws.

So the order is right, with a loop back:

1. Floorplan: relations, no coordinates.
2. Topology: through gaps named by the parts on each side.
3. Each gap then needs a width: the tracks in it and their clearances. That becomes an edge in
   the level 2 graph, and **parts and copper are placed in one step**.
4. If it does not fit, no move within the relations will help. The loop names the parts, the
   tracks and the edge. Send a track another way, then change a *chosen* relation, then stop and
   say so.

So topology can be settled before geometry, as long as the gaps may still grow. Nothing
guarantees that the loop ends: it needs a limit, and a record of what it tried.

## Blocks that are made again, not copied

- **What is carried over is the arrangement and the reasons.**
- **"Proven" does not carry over by itself.** The 2025 thesis says even a proven circuit needs
  its sizing and layout worked on again in a similar process. A block has to carry its checks,
  and pass them at every use.
- **A block needs a stated range**: layers, currents, copper, the shapes it can take. IPRAIL and
  BAG both hold only for a similar process.
- **One arrangement will not do.** ALIGN can keep several per block.
- **The second use pays, not the first.** Read the first out of a finished board, as IPRAIL did.

## What this means for `compiler.md`

**Supported**

- Geometry made again when rules change a little.
- Failures told in a level's own words, and the author deciding the arrangement.

**Contradicted**

- **"Each says only what the one above leaves open."** The room that wires need goes back up as
  constraints. The one-way flow is wrong, not the levels.
- **"Level 4 is computed and is nobody's opinion."** Where there is slack, something decides who
  gets it. That is an opinion, and belongs above as a stated preference, "stay" first.
- **A block "on two boards, unchanged, and both pass"** (step 5) should allow parameters and a
  choice of arrangement.
- **Three shapes with one topology** (step 3) holds only while the relations hold. A long thin
  board may need another floorplan.

**Missing**

- *Said* against *chosen*, and keeping what was chosen.
- Distances in level 2. "Within 3 mm" is a requirement, though not a coordinate.
- What happens when a step below fails: what may be given up, in what order.
- Who writes level 2 when nobody has. A solver finds one that fits, not a good one.

## What I could not get

- ILAC and KOAN/ANAGRAM II: the pages refused automated reading. I have only search summaries.
- The BAG2 paper itself, and the MARCO paper. I used a thesis, a case study and CPMpy's page.
- Papers on placement constraints in sequence pairs, and on transitive closure graphs: refused.
- The first LAYGO paper (2021), and the sticks work before Burns.
- Any controlled count of hours by generator against by hand.
- Any account of such a floorplan used on circuit boards. Two faces, holes and turned parts in one
  graph are my inference, and have to be tested.
