# pkidl as a compiler

Written 2026-12-22, and written again the same day after five surveys and two rounds of review.
**Status: agreed on 2026-12-22.** Only its experiment is built. Where it disagrees with the charter or
the roadmap, this is the newer thinking, and they are changed once it is agreed.

It goes with [`source-language.md`](source-language.md), what a board is written in, and
[`topology-experiment.md`](topology-experiment.md), the first thing to be tried.

Each choice names the survey it rests on: [T](../survey/topological-routing.md) routing by
topology, [F](../survey/layout-generators-and-floorplans.md) layout generators and floorplans,
[H](../survey/hdl-and-compiler-lessons.md) chips and compilers,
[P](../survey/pcb-as-code-architectures.md) board-as-code tools,
[S](../survey/automated-layout-and-signoff.md) automated layout and sign-off. **[mine]** is a
choice no source settles. **[measured]** is read from the finished boards that the benchmark
starts from, at `24bf5dd`.

## The goal

What hardware description languages did for chips, done for circuit boards. Nobody places a
transistor by hand any more. I want nobody to have to place a track.

- An engineer or an AI says what the board is. A compiler makes copper that can be trusted without
  looking at each trace.
- Blocks are shared as software libraries are. A power supply is imported, and checked where it is
  used.
- One source compiles to another shape of board, another manufacturer, another stack of layers.
- It is open, and other tools build on its intermediate representation (IR).

It is not a tool for one family of boards, and not a nicer way to write KiCad files.

## Why it is being done again

I asked for a compiler and an IR at the start. `spike/_working/02-tool-landscape.md` turned that
down for a spike on three boards, and it was not put back when the charter widened on 2026-11-11.
What was built goes from intent to an autorouter in one step.

The benchmark of 2026-12-22 (`bench/README.md`) tested that, and it lost. To change four finished
boards, an agent with only the KiCad files redid 0.10 to 0.41 of the track. With pkidl it was 0.59
to 0.96. Between "this pin is near that one" and every coordinate, pkidl holds nothing, so when
the router cannot go round what was kept, it starts again.

## What is new here, and what is not

A topology level is not new. JITX holds every route as a topology, computes the copper from it,
and walks the route again when a part moves. It is closed, and calls that last step "best effort
only" (P). The mathematics is from 1986 to 1997 (T).

I found no board-as-code tool with these (P), and they are the claim:

1. A topology in an **open file**, that is written, compared, and carried to another board.
2. One that covers **pours, vias and return paths**, and not only tracks.
3. A stated **current** followed from the circuit to the narrowest copper. Siemens' HyperLynx
   checks that on a finished board. I found nobody who makes the copper from it.
4. A **guarantee at each level**, checked by something that did not make it.

## The shape of it

```text
 design ───┐
 parts ────┤
 process ──┼─> 1 Design -> 2 Floorplan -> 3 Topology -> 4 Geometry -> 5 KiCad
 blocks ───┤                   ^              ^             |
 old board ┘                   └── no room ───┴─────────────┘
                                                            └─> Sign-off
```

**Five inputs, kept apart (H).** The *design* is the source. *Parts* and *blocks* are libraries.
The *process* is the manufacturer's rules and the stack of layers. The *old board* is what was
there before. One source can so go to two manufacturers.

| | Level | It holds | It does not hold |
|---|---|---|---|
| 1 | **Design** | Parts, pins, nets. Currents, voltages, return nets, pairs, loops, which capacitor serves which pin, which nets want much copper and which want little, and the reason for each. What is fixed from outside | Where anything goes. Any manufacturer's number |
| 2 | **Floorplan** | A tree of blocks and rows. Under it two graphs, left-right and up-down, whose edges are relations: "R4 is above R5". Each part's face and turn | Coordinates, but for what is fixed from outside |
| 3 | **Topology** | On each layer, what is next to what, and which strands go through each gap, in order. Where a strand changes layer. What each pour joins, and how. Which copper each signal returns by | Coordinates |
| 4 | **Geometry** | Every position, track, via and pour | |
| 5 | **KiCad files** | Level 4, in KiCad's form | |

"Beside" and "within 3 mm" are requirements, so they belong to levels 1 and 2 though they have
numbers in them (F).

### What every object carries

| | Why |
|---|---|
| **A name** that comes from the design: `supply.C4`, never a number or an order. A rename is declared | Without it nothing can be kept (H, P) |
| **Who decided it, and how firmly**: *must* or *prefer* by an author, or *chosen* by the compiler | A *must* is never given up. The others may be, and that is reported (F; `source-language.md`) |
| **A status**: free, keep, drawn by hand, fixed from outside | Chip layouts have had this for decades (H) |
| **What it is for**: the statement and the source line | So that a failure can be told in the words of the source (H) |

Each level has a text form that reads back the same, and a verifier that runs after every step
(H). It is our own typed Python data. MLIR and its kin are for values passed between operations,
and have nothing for gaps in a plane (H).

## Level 3

A layer is cut into triangles whose corners are the pads, holes and corners of the outline. For
each side of a triangle there is **an ordered list of the strands of track that go over it** (T:
Yu and Dai, 1997). Pours are held beside that, more simply. It holds no coordinates.

It has two forms.

- **The readable form is what people and AI write and review**: a line for each connection, with
  what it passes in order and on which side. `SCL: U1.4 to J2.3, front, past Y1 on its left, then
  R5 above it`. For the front of `usb-parallel` that is 54 lines [measured]. Where it leaves
  something open, the compiler chooses and says so.
- **The triangles are for the machine**: 327 lines for the same layer [measured]. They are made
  from the old board, or from the readable form and the floorplan where there is none, and carried
  along as parts move.

What it says of each thing:

- **Signal vias are corners too**, once there are any, and branch points are things in a triangle.
  Without that a file does not say on which side of a via another strand ends, and the copper came
  out otherwise [measured].
- **A strand's width is held for each stretch of it.** One width for the whole is not enough: a
  track of 0.7 mm that narrows to 0.4 at a fine pin could not be made again [measured].
- **Corners have names.** Pads of one number that touch are one corner, and others get a suffix
  from the footprint: 44 of the 151 pads on `solar-charger` share a name [measured]. Vias and
  branch points are named by their net and what they do.
- **When parts pass each other a side is flipped**, and the flip is recorded.
- **"The same topology" is said of a board and the motion that led to it.** The triangles are
  carried along that motion, and the lists compared between neighbouring pins of each net. Without
  the motion the question has no answer: a part turned half round to the left and to the right
  ends in one place, and with different lists. A motion is a straight line and the shorter turn,
  to the right at a half turn. A part that is taken out and put back has its strands decided
  afresh, and that is reported **[mine]**.
- **Adding a part to a gap** splits the gap, and each strand in it goes to one side or the other.
  That is *chosen*, and written down **[mine]**.
- **A signal names the copper it returns by**, along each stretch (H, S).
- **A pair** is two strands that are kept next to each other, and may part at pads.

### Pours

On `solar-charger` the front is 98 % pour by area, of six nets [measured]. There, pours are the
layout. Nothing I found says what a pour's topology is (T). What follows is **[mine]**, from part
0 of the experiment.

**A pour is held by its net, its layer, the pads and vias it joins, and how it joins them**:
solid, or by spokes of a stated width. One net on each layer, ground as a rule, has what nobody
else does. Its outline is level 4, and a rule draws it.

- **That was enough on four boards out of four** [measured]. Two had been laid out from nothing
  without pkidl, with outlines of their own. From that record alone every current still had its
  copper, and nothing came unconnected (`experiments/topology/README.md`).
- **The gaps a pour goes through are not held.** An earlier draft held them, since a cruder rule,
  nearest pad wins, had parted some pours. Today's rule does not. If a board turns up that needs
  it, a gap can be named that has to stay open, and only that gap.
- **A track that cuts across a pour has not been tested.** It is the likeliest thing to break
  this. What it does is found in level 4, by the current that no longer fits, and the remedy is to
  send the track another way.
- **A via that carries current is topology.** One that only stitches is put in by rule.
- **Current is a demand here, and is tested in level 4.** Before there are positions, room is an
  estimate. After, two tests: the narrowest cut, with all the currents that run at the same time
  added up; then a calculation of how the current really divides. The first is needed and is not
  enough. On `solar-charger` the cut for 6 A of ground passes, and by a simple model one via in it
  carries 2.4 A, over its share [measured].

## From topology to copper

### Parts and copper move together

The floorplan's relations and the wires' room go into one set of inequalities. "R4 above R5" says
that they are at least so far apart. So does "three tracks go between them". The positions are the
longest path through that graph (T: Maley, 1986; F).

Across and down are solved in turn, over and over, since some gaps open only if both give a
little. When it cannot be done there is a loop in the graph, and the loop is the explanation: *J1
on the left edge, U1 right of J1, three tracks between U1 and R4, R4 on the right edge: 41.2 mm
needed, 40 there*. It means "not this way, with these relations", and not that no board exists.
"Midway between" is not such an inequality, and is put right after each turn (F).

Pushing alone is not enough. With every part's order kept, a push goes on from part to part across
the board. So a part that has to move may be taken out and put back elsewhere, turned or not, and
its strands decided afresh. The inequalities then open the gaps that are still too full. That is
how the experiment's part B solved its moves (`experiments/topology/README.md`).

### The old board is an input

**The surveys disagree here, and it matters most.** The method with a proof draws each wire as the
shortest path, and drawing every wire afresh would move them all when an edge moves (T). Every
method for small late changes in chips starts from the old layout (H). So the old copper, with the
topology read from it, is the working state, and the compiler repairs it **[mine]**.

1. Carry the old board over, and find what no longer holds.
2. What is kept is the *segment* and not the whole track. Where a pad moved, only the end of its
   track is drawn again. On `usb-parallel` that is 20 % of the track in place of 67 % [measured].
3. A strand that has to be drawn takes the shortest path of its topology, with the kept copper in
   the way.
4. If it does not fit, let go of the copper that stands in its path, and draw that again as well.
5. If all of it has been let go and it still does not fit, stop and say so.

It can end with no board. The proof is for wires with fixed ends and one spacing, and these boards
have branch points, vias and pours. So nothing is promised by proof: **what comes out is read back
and checked, every time**.

Where there is a tie, order settles it: by name. So the promise is: **the same inputs, the old
board among them, give the same copper**. With no old board, everything is drawn fresh.

Repairs leave a mess. An edge moved in and out again leaves the detour, since nothing is wrong
with it. So the compiler reports how much longer the copper is than if it were drawn afresh, and
`tidy` is something an author asks for, and is never done unasked **[mine]**.

### When something does not fit

There are four remedies: shift copper and parts with the topology kept; send a strand another way;
give up a *preferred* or *chosen* relation of the floorplan; stop. They are not tried in a fixed
order. Keeping every relation sounds careful and is not: for the 4 mm move on `usb-parallel` it
pushes twelve parts [measured], where the agent with only KiCad files moved four on a like change.
Each is tried near the trouble, and they are compared, in this order **[mine]**:

1. No *must* is broken.
2. No loop, narrowest cut or return is worse than before by more than a stated margin.
3. Fewest *preferences* given up.
4. Fewest parts moved, then the least distance, then the least track **and pour** changed.
5. By name.

Harm comes before disturbance for a reason. A slit cut in one pour of `solar-charger` took a
capacitor's way to its transistor from 3.2 mm wide to 0.3, broke no statement, and counted as no
disturbance at all [measured].

Each change to a level is reported. There is a limit on tries, and a record of them, since nothing
proves that it ends (F). One route that fails does not lose the others (P). To stop is to name the
loop or the full gap, what it has and what it needs, and who said what is in it.

Each level also estimates the one below: a topology is not accepted if a gap is plainly too full
(H, P).

## Who does what

A person or an AI decides at levels 1 to 3, where judgement is. An author who has an arrangement
in mind must be able to say it, and not have to coax it out. The author of a well-known generator
for analog chips gives that as designers' main complaint (F). What the author leaves out, the
compiler chooses.

The nearest evidence for AI is a published router. With a scripted plan it finished none of ten
medium boards. When a language model revised the plan after each failure it finished all ten (S).
Nobody tried a plain program as the reviser, so this shows that revising helps, and not that it
takes an AI. Either way, failures have to be told in a way that can be acted on.

**Copper drawn by hand is legal (H).** It is read back, marked *drawn*, kept, checked and counted.
If it breaks a statement in the source, that is an error that names both. It is not turned into
source.

## Sign-off

"KiCad finds no error and each current has its copper" is not enough. It passes a USB pair that is
split, and a signal over a hole in its ground (S).

| | It says |
|---|---|
| **First** | Connected. The process's rules hold. Each declared path is wide enough at its narrowest cut, and no via or neck carries more than its share, by calculation. Declared distances hold. The copper has the topology it was made from |
| **Later, each with its own test** | No declared signal crosses a gap in its return, and a layer change has a return via near. Loops, pairs, impedance over a plane. Then temperature |
| **Never** | That it passes EMC tests, that it is safe, that the circuit is right |

- **It works on any KiCad board, drawn by hand or not**: `pkidl check design.py board.kicad_pcb`.
  Verilog had simulation, a use for the source before anything could compile it (H). This is ours.
  It is worth having even if level 3 fails.
- **It reports what was not declared**, net by net. The promise is *these properties hold, by
  these methods, within these errors; these nets have nothing declared* (S).
- **It shares no code with the compiler.** It reads the finished file (H).
- **It is tested itself.** Take good boards and break one thing: slit a plane, thin a pour, split
  a pair. Count what it misses, and its false alarms (S).

## An open standard

"Open" has to mean something that can be checked:

- a **written format** for the levels, with a version, that says what changes may break;
- **files with known answers**, good and bad, that any tool can be tried against;
- a **second reader**, small, and not in Python, to show that the format does not lean on ours.

Level 1 and the sign-off report come first. Another router or checker can use those without our
topology.

## Blocks

A block is levels 1 and 2 of a part of a board, with one topology or more for each stack it is
meant for. It states what can be seen from outside: ports, currents, heat, room, and the range it
is good for (F, H).

Its copper is made for each board, so **"proven" does not carry over**. A block carries its checks
and has to pass them at every use. Blocks with frozen copper can come later.

## Ours, or somebody's

pkidl stays on numpy and shapely. What is good elsewhere is learnt from its papers and documents
and written again. Sizes are guesses, in lines. The surveys have the sources.

| Piece | Learnt from | Size |
|---|---|---|
| Levels, names, status, text form, verifiers | MLIR, DEF, rustc | 1,000 |
| Floorplan graphs, longest path, loops as explanations | Burns 1990, Cassowary | 500 |
| Triangulation, crossing lists, room test | Yu and Dai 1997 | 500 |
| Moving parts with the topology kept | Maley 1986 | 250 |
| Reading a board into its topology | **Ours** | 500 |
| Drawing the copper | Growing (Duncan and others), then shortest paths; tangent lines for 45 degrees | 800 |
| Keeping old copper, and comparing remedies | Chip change orders. **The way it is done is ours** | 1,200 |
| Pours, their outlines, return paths | **Ours**. `around.py` draws the outlines today | 600 |
| How current divides | Laplace's equation | 400 |
| Supply currents added up from the parts | Berkeley's EDG | 400 |
| What is kept of a hand's edit | Diode's `pcb` | 400 |

That is about 6,500 lines. **It is much too low.** Reading a topology, moving parts and drawing
the copper were put at 2,550 lines, and took 7,500 (2026-12-23). At that rate the whole is nearer
19,000, and with tests, at today's 1.4 lines for each, 45,000. Some of it is the experiment's own
and would be written tighter a second time. Keeping old copper is still the least certain.

KiCad stays the format, and the judge of its own rules. Freerouting stays as the bar to be
measured against.

**What becomes of the 15,290 lines** in `src/pkidl` at `088a83f`:

| Part | Lines | |
|---|---|---|
| Language, circuit, importer, model | 3,900 | Kept as the way in. Names, currents and returns are added |
| Placement, and keeping it | 3,400 | The shape checks are kept. The search goes |
| Copper, necks, fill | 2,700 | `neck.py` is kept, nobody else has it. `copper.py` goes, and most of `fill.py`, once `neck.py` no longer leans on it |
| KiCad files, labels, stitching | 1,900 | Kept |
| Round the autorouter | 2,700 | Goes, if level 3 works |
| The build | 700 | Becomes the steps |

Nothing goes until what replaces it has passed.

## The steps

Geometry comes before language, as it did for chips: place and route worked before anything was
compiled onto it (H). Each step has to pass before the next is begun.

| | What | It has passed when |
|---|---|---|
| 1 | These three documents | I have read them and they are what I mean |
| 2 | **The experiment** ([`topology-experiment.md`](topology-experiment.md)) | Its parts pass |
| 3 | **`pkidl check`**: level 1 in the source language, and sign-off on any KiCad board | It finds the seeded faults on the corpus with few false alarms, and somebody else has used it on a board of their own |
| 4 | **The levels as an open format**, with names, strengths and verifiers; tracks of mixed width | Corpus boards go to files and back. The second reader agrees on every file with a known answer |
| 5 | **The benchmark again**: an agent with pkidl writes the source and the readable topology, against one with only KiCad files | It wins by the rule in `bench/README.md`, my blind judgement included, with a harder revision in place of `solar-charger-revised`. A person who did not write the source makes a change from it as well |
| 6 | **An AI writes levels 2 and 3** of a board that has none | It passes sign-off, and nobody drew a track |
| 7 | **One source, two manufacturers, and two layers and four** | All pass sign-off, with no change to the source |
| 8 | **A block**, a power supply say | It is on two different boards, and its checks pass on both |

Step 5 is where pkidl lost. By that rule a tie is not a win, and passing the experiment only makes
a tie likely. If it cannot win there, the reason for the rest is gone, but for `check`.

What would sink it even if it works, and the first sign of each:

| | First sign |
|---|---|
| Agents that edit KiCad files stay good enough | Step 5 is a tie |
| Writing a topology is harder than drawing | Part E of the experiment is slow |
| It is too much work | Part A outgrows its 500 lines |
| Nobody wants to write the source | Nobody uses `check` |

## What is not known

- **Whether a pour holds when tracks have to cross it.** Its pads, vias and a drawing rule are
  enough where they do not.
- **Whether the least disturbing remedy can be found** without trying very many.
- **Whether kept copper stays tidy** after many small changes. One change will not show it.
- **Who gets the slack.** "Stay where you are" comes first. What comes second is not settled.
- **Two faces and through holes in the floorplan's graphs.** No source has them (F).
- **Finding a floorplan or a topology from nothing.** It is hard in general. A small solver packed
  parts well to 55 % full and badly at 75 % (F). Until step 5, an author or an old board supplies
  it.
- **Which limits designers will accept.** For chips, limits were the bargain. Which ones are the
  bargain for boards is not known (H).
- **High speed, many layers, parts on the back, tracks of mixed width.** The levels leave room for
  them. Nothing here is tested on them. A track lengthened on purpose has to be marked so, or a
  shortest path would undo it.
- **Labels and the rest of the silkscreen.** They have no level yet.
- **Whether the source is worth having for people.** The benchmark has not asked. Steps 3 and 5
  do.

## For me to decide

None of these changes the design above.

- **Learning from JITX's public documents.** It is a closed product, and its design is the
  nearest.
- **Patents that came up.** Nobody has searched a register. Active, as Google Patents shows them:
  US7937681, routing a board by topology, to 2027-01-17. US11281828, constraints found from a
  netlist, to 2036-05-23. US7877718, annealing with symmetry, to 2029-06-13. US12717990, board
  shapes made from a chip package's networks.
- **Running padne and openEMS** (both GPL-3.0) in tests, as a second opinion on ours.
- **Putting boards from PCBench in this repository.** 612 of its 1,194 records state no licence.

## How I work on it

- One step at a time, and each part of the experiment before the next.
- No feature is added to the autorouter side.
- Where a decision written down is not what I asked for, work stops until it is settled.
- A step that fails is written down as plainly as one that passes.
