# pkidl as a compiler

Written 2026-12-22, and written again the same day after five surveys. **Status: for my review.**
Nothing of it is built. Where it disagrees with the charter or the roadmap, this is the newer
thinking, and they are changed once it is agreed.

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

I found nobody with these (P), and they are the claim:

1. A topology in an **open file**, that is written, compared, and carried to another board.
2. One that covers **pours, vias and return paths**, and not only tracks.
3. A stated **current** followed from the circuit to the narrowest copper.
4. A **guarantee at each level**, checked by something that did not make it.

## The shape of it

```text
 design ───┐
 process ──┼─> 1 Design -> 2 Floorplan -> 3 Topology -> 4 Geometry -> 5 KiCad
 blocks ───┤                   ^              ^             |
 old board ┘                   └── no room ───┴─────────────┘
                                                            └─> Sign-off
```

**Four inputs, kept apart (H).** The *design* is the source. The *process* is the manufacturer's
rules and the stack of layers. *Blocks* are the library. The *old board* is what was there before.
Only the first belongs to one board, so one source can go to two manufacturers.

| | Level | It holds | It does not hold |
|---|---|---|---|
| 1 | **Design** | Parts, pins, nets. Currents, voltages, return nets, pairs, loops, which capacitor serves which pin, which nets want much copper and which want little, and the reason for each. What is fixed from outside | Where anything goes. Any manufacturer's number |
| 2 | **Floorplan** | A tree of blocks and rows. Under it two graphs, left-right and up-down, whose edges are relations: "R4 is above R5". Each part's face and turn | Coordinates, but for what is fixed from outside |
| 3 | **Topology** | On each layer, what is next to what, and which strands go through each gap, in order. Where a strand changes layer. Which net owns each region, and what it borders. Which copper each signal returns by | Coordinates |
| 4 | **Geometry** | Every position, track, via and pour | |
| 5 | **KiCad files** | Level 4, in KiCad's form | |

"Beside" and "within 3 mm" are requirements, so they belong to levels 1 and 2 though they have
numbers in them (F).

### What every object carries

| | Why |
|---|---|
| **A name** that comes from the design: `supply.C4`, never a number or an order. A rename is declared | Without it nothing can be kept (H, P) |
| **Who decided it**: *said* by an author, or *chosen* by the compiler | What was chosen may be given up. What was said may not (F) |
| **A status**: free, keep, fixed by me, fixed from outside | Chip layouts have had this for decades (H) |
| **What it is for**: the statement and the source line | So that a failure can be told in the words of the source (H) |

Each level has a text form that reads back the same, and a verifier that runs after every step
(H). It is our own typed Python data. MLIR and its kin are for values passed between operations,
and have nothing for gaps in a plane (H).

## Level 3

A layer is cut into triangles whose corners are the pads, holes and corners of the outline. The
file holds **the triangles, by the names of their corners**, and **for each side of a triangle the
ordered list of strands over it** (T: Yu and Dai, 1997). It holds no coordinates.

- **The triangles are part of the file.** They are not worked out again from positions: on
  `usb-parallel` a 4 mm move would change 24 of 300 sides, though none of the old triangles turns
  over [measured]. When parts pass each other a side is flipped, and the flip is recorded.
- **Two boards have the same topology** when one's triangles are carried to the other, and the
  reduced lists agree between neighbouring pins of each net. Branch points are left out of the
  comparison, since they can slide (T).
- **A readable form** goes with it: an ordered list of what a strand passes, and on which side.
  `SCL: U1.4 to J2.3, front, past Y1 on its left, then R5 above it`. Where it leaves something
  open, the compiler chooses and says so.
- **Adding a part to a gap** splits the gap, and each strand in it goes to one side or the other.
  That is a choice too, and is written down as one **[mine]**.
- **Branch points and signal vias** are things in a triangle, without coordinates (T).
- **A signal names the copper it returns by**, along each stretch (H, S).
- **A pair** is two strands that are kept next to each other, and may part at pads.

### Pours

On `solar-charger` the front is 98 % pour by area, of six nets [measured]. There, pours
are the layout. Nothing I found says what a pour's topology is (T). This is a proposal **[mine]**:

- **A region belongs to a net.** Level 3 holds which pads and vias are in it, which regions it
  borders, and which of two gives way. One net, ground as a rule, owns what nobody else does.
- **Its room is a flow, and not a width.** Current goes several ways at once. On the finished
  `solar-charger`, ground from `J104` to the lower transistors needs 3.4 mm. No single way is
  wider than 1.3 mm, and together five ways give 5.1 [measured]. So a region passes if no cut
  through it, over all its gaps, spokes and vias, is less than its current needs. `neck.py`
  already measures that on finished copper.
- **A via that carries current is topology.** One that only stitches is put in by rule.
- **What is over goes where level 1 asked.** A supply wants much copper, and a switching node
  little.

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

With no old board, everything is drawn fresh. The promise is: **the same inputs, the old board
among them, give the same copper**.

### When something does not fit

There are four remedies: shift copper and parts with the topology kept; send a strand another way;
change a *chosen* relation of the floorplan; stop.

**They are compared by how much they disturb, and not tried in a fixed order.** Keeping every
relation sounds careful and is not. For the 4 mm move on `usb-parallel` it pushes twelve parts,
`U1` by 2.9 mm [measured]. The agent with only KiCad files, on a like change, turned two parts,
moved four in all, and left `U1` where it was. So each remedy is tried near the trouble, and the
one that moves the fewest parts and the least copper is taken.

What was *said* is never changed. Each change to a level is reported. There is a limit on tries,
and a record of them, since nothing proves that it ends (F). One route that fails does not lose
the others (P). To stop is to name the loop or the full gap, what it has and what it needs, and
who said what is in it.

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

**Copper drawn by hand is legal (H).** An edit in KiCad is read back. If only the shape changed,
it is level 4, *fixed by me*. If it goes another way, level 3 is changed and marked *said*. If it
breaks a statement in the source, that is an error that names both. Nothing is overwritten without
a word **[mine]**.

## Sign-off

"KiCad finds no error and each current has its copper" is not enough. It passes a USB pair that is
split, and a signal over a hole in its ground (S).

| | It says |
|---|---|
| **First** | Connected. The process's rules hold. Each declared path is wide enough by a named rule. Declared distances hold. The copper has the topology it was made from |
| **Later, each with its own test** | Voltage drop through pours. No declared signal crosses a gap in its return, and a layer change has a return via near. Loops, pairs, impedance over a plane. Then temperature |
| **Never** | That it passes EMC tests, that it is safe, that the circuit is right |

- **It reports what was not declared**, net by net. The promise is *these properties hold, by
  these methods, within these errors; these nets have nothing declared* (S).
- **It shares no code with the compiler.** It reads the finished file (H).
- **It is tested itself.** Take good boards and break one thing: slit a plane, thin a pour, split
  a pair. Count what it misses, and its false alarms (S).

## Blocks

A block is levels 1 and 2 of a part of a board, with one topology or more for each stack it is
meant for. It states what can be seen from outside: ports, currents, heat, room, and the range it
is good for (F, H).

Its copper is made for each board, so **"proven" does not carry over**. A block carries its checks
and has to pass them at every use. A block whose copper is frozen is also allowed, and is trusted
as a standard cell is (H).

## Ours, or somebody's

pkidl stays on numpy and shapely. What is good elsewhere is learnt from its papers and documents
and written again. Sizes are guesses, in lines. The surveys have the sources.

| Piece | Learnt from | Size |
|---|---|---|
| Levels, names, status, text form, verifiers | MLIR, DEF, rustc | 1,000 |
| Floorplan graphs, longest path, loops as explanations | Burns 1990, Cassowary | 500 |
| Triangulation, crossing lists, room test | Yu and Dai 1997 | 500 |
| Moving parts with the topology kept | Maley 1986 | 250 |
| Drawing the copper | Gao and others; SURF for 45 degrees | 800 |
| Keeping old copper, and letting go outward | Chip change orders. **The way it is done is ours** | 500 |
| Pours as regions with a flow, return paths | **Ours**, on the cuts in `neck.py` | 700 |
| Supply currents added up from the parts | Berkeley's EDG | 400 |
| What a designer's edit owns | Diode's `pcb` | 400 |
| Voltage in pours | Laplace's equation | 400 |

KiCad stays the format, and the judge of its own rules. Freerouting stays as the bar to be
measured against.

**What becomes of the 15,290 lines** in `src/pkidl` at `088a83f`:

| Part | Lines | |
|---|---|---|
| Language, circuit, importer, model | 3,900 | Kept as the way in. Names, currents and returns are added |
| Placement, and keeping it | 3,400 | The shape checks are kept. The search goes |
| Copper, necks, fill | 2,700 | `neck.py` is kept, nobody else has it. `copper.py` and most of `fill.py` go |
| KiCad files, labels, stitching | 1,900 | Kept |
| Round the autorouter | 2,700 | Goes, if level 3 works |
| The build | 700 | Becomes the steps |

Nothing goes until what replaces it has passed.

## The steps

Geometry comes before language, as it did for chips: place and route worked before anything was
compiled onto it (H). Each step has to pass before the next is begun.

| | What | It has passed when |
|---|---|---|
| 1 | This document | I have read it and it is what I mean |
| 2 | **The experiment**, below | All of its parts pass |
| 3 | The levels as files, with names, status and verifiers | Boards of the corpus go to files and back unchanged, and the seeded faults are found |
| 4 | The benchmark's changes, parts added to them included | It wins by the rule in `bench/README.md`, over repeated runs: gates first, then parts moved, then track. That rule already finds `solar-charger-revised` too easy to tell two apart, so it needs a harder one in its place |
| 5 | An AI writes levels 2 and 3 of a board that has none | It passes sign-off, and nobody drew a track |
| 6 | One source, two manufacturers, and shapes where its floorplan still holds | All pass sign-off |
| 7 | A block, a power supply say | It is on two different boards, and its checks pass on both |

Step 4 is early because that is where pkidl lost. If it cannot win there, the reason for the rest
is gone.

### The experiment

The question: **can a real board's topology be held, pours included, and its copper be repaired
from it when the board changes, disturbing little?** For plain tracks JITX suggests yes. The rest
nobody has shown.

Two finished boards. `solar-charger` has 41 parts, and is nearly all pour, at 5 and 6 A.
`usb-parallel` has 23, and is nearly all track. Neither has a part on the back, and every track on
both is 0.2 mm wide, so the experiment says nothing of those.

| Part | What | It has passed when |
|---|---|---|
| **A. Read** | Read the topology of `solar-charger`, then of `usb-parallel`. Test every gap, and every region's flow | Both files read back the same. No gap is too full and no region too thin, since KiCad and `neck.py` pass both boards. In copies, two tracks swapped, a pour slit and a carrying via removed are all noticed |
| **B. Move, on paper** | `usb-parallel`: left edge and `P1` in by 4 mm. `solar-charger`: left edge and the four parts on it, `J103`, `J104`, `D103` and `D104`, in by 4 mm. No copper is drawn | An answer for each, with at most four parts moved besides those on the edge |
| **C. Make** | Unmoved, **with the old copper withheld**, make all the copper from the topology | Conditions 1 to 5 |
| **D. Change** | The two moves of B, with the old copper given | Conditions 1 to 6 |
| **E. Add** | `usb-parallel` again: put in `U2` and `C6`, as its revision in the benchmark does, with their topology written by hand | Conditions 1 to 6 |

1. KiCad finds no error that the footprints do not have by themselves, and nothing unconnected.
2. Each current has the copper it needs, by `neck.py`.
3. The topology read back is the one it was made from, but for changes it reported.
4. It takes under a minute, with no autorouter in it.
5. For each signal, the length of track with no ground beneath it is no more than before.
6. At most 0.22 of the track is disturbed, as the benchmark counts it, and at most four parts
   moved besides those the change is about. That is what the agent with only KiCad files did on
   `usb-parallel-revised`.

The limits are set now and are not moved afterwards. On `usb-parallel` the connector lands on
`FB1`, `C1`, `C2` and `C5`, by their courtyards, so four parts is tight, and keeping every
relation cannot meet it.

It has failed if a condition does not hold, or if copper has to be drawn by hand, the router
called, or a case written for one board. Then I stop and write down why. **Part A on
`solar-charger` comes first**: it is the cheapest test of the least certain idea, which is how a
pour is held. C and D need code that draws, and A and B do not.

It is made beside the library and changes nothing in it.

## What is not known

- **Whether regions with a flow are enough to hold a pour.** This is the likeliest thing to fail.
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
- **Whether the source is worth having for people.** The benchmark has not asked.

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
