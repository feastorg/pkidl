# pkidl as a compiler

Written 2026-12-22. **Status: for my review.** Nothing of it is built. Where it disagrees with
the charter or the roadmap, this is the newer thinking, and they are changed once it is agreed.

## The goal

What hardware description languages did for chips, done for circuit boards. Nobody places a
transistor by hand any more. I want nobody to have to place a track.

- An engineer or an AI says what the board is. A compiler makes copper that can be trusted
  without looking at each trace.
- Proven blocks are shared as software libraries are. A power supply is imported, and works.
- One source compiles to another shape of board, another manufacturer, another number of
  layers.
- It is open, and other tools build on its intermediate representation (IR).

It is not a tool for one family of boards, and not a nicer way to write KiCad files.

## How it was lost

I asked for a compiler and an IR at the start. `spike/_working/02-tool-landscape.md` turned
that down: the IR was "already done, and not by us", by which it meant `slice.yaml`, and "a
general EDA compiler" was "explicitly *not* the contribution". That was for a spike on three
boards. On 2026-11-11 the charter made pkidl a tool for every board, and the compiler was not
put back. What was built since goes from intent to an autorouter in one step.

## What was measured

The benchmark of 2026-12-22 (`bench/README.md`) tested what was built, and it lost. Four
finished boards had to be changed. An agent with only the KiCad files redid 0.10 to 0.41 of
the track. One with pkidl redid 0.59 to 0.96. On `solar-charger-revised` no other part moved,
and 0.72 of the track was laid again.

The reason is the missing levels. Between "this pin is near that one" and every coordinate of
every track, pkidl holds nothing. When the router cannot go round what was kept, there is
nothing to fall back on but starting again.

## What made it work for chips

Not a better way to draw. Designers gave up drawing shapes, and took limits under which a
compiler was possible:

| Chips | Boards | pkidl on 2026-12-22 |
|---|---|---|
| Standard cells, proven once and reused | Proven blocks, with their copper | None |
| Levels between the idea and the shapes | An IR in levels | One step |
| Sign-off that everyone trusts | Current, clearance, return paths, connections | A good start |

## The levels

Each level is data: written out, read back, compared, and checked by itself. Each says only
what the one above leaves open.

| | Level | It holds | It does not hold |
|---|---|---|---|
| 1 | **Design** | Parts, pins, nets, currents, rules, what is fixed from outside, and the reason for each requirement | Where anything goes |
| 2 | **Floorplan** | Blocks and parts: which face, which way round, what is beside what, in what order | Coordinates, but for what is fixed from outside |
| 3 | **Topology** | How each connection runs: its layer, which gaps between things it goes through, in what order beside the others there, where it changes layer. Which region each pour is | Coordinates, widths in millimetres |
| 4 | **Geometry** | Every position, track, via and pour | Anything not made from the levels above |
| 5 | **KiCad files** | Level 4, in KiCad's form | |

`SCL runs on the front, left of the crystal, between R4 and R5, nearer R4 than SDA` is level 3.
It is still true when the board's edge moves by 4 mm.

### What each step guarantees

- **1 to 2, floorplan.** Every requirement on placement holds, or is named as one that does not.
- **2 to 3, topology.** Every connection has a way. No two nets cross on one layer.
- **3 to 4, geometry.** Every gap has room for what goes through it, at its widths and
  clearances, or the gap is named with what it has and what it needs. The same topology gives
  the same copper. The copper made has the topology it was made from.
- **Sign-off.** KiCad finds no error, nothing is unconnected, and each current has its copper.

A step that cannot keep its guarantee stops and says why, in the words of its own level. It
never quietly does something else.

### What a change does

A change is made at one level. The levels above it stay as they are. A level below is made
again only where what it holds is no longer true.

| Change | What is made again |
|---|---|
| A track's width, a clearance, an edge moved a little | Geometry |
| A part turned, or put on another side of its neighbour | Topology near it, then geometry |
| A part added | The floorplan round it, then the levels below, there |
| Another manufacturer's rules | Geometry, and topology where a gap no longer has room |

### Who does what

A person or an AI decides at levels 1 to 3, where judgement is. Level 4 is computed and is
nobody's opinion. In the benchmark the agents were good at just those decisions, and drew the
coordinates themselves only since there was nothing to do it for them.

### Blocks

A block is levels 1 to 3 of a part of a board, with what it needs from the board round it: the
current it brings, the ground it wants, the room it takes. Its geometry is made for each board
it is on, so it is not a drawing that is copied.

## What is there already

Of 15,290 lines in `src/pkidl` at `088a83f`:

| Part | Lines | What becomes of it |
|---|---|---|
| Language, circuit, importer, model | 3,900 | Levels 1 and 2 are written with it |
| Placement, and keeping it | 3,400 | Makes level 4 from level 2 |
| Copper, necks, fill | 2,700 | Sign-off |
| KiCad files, labels, stitching | 1,900 | Level 5 |
| Round the autorouter | 2,700 | Replaced, if level 3 works |
| The build | 700 | Becomes the passes |

The corpus, the tests and the benchmark stay.

## The steps

One at a time. Each has to pass before the next is begun.

| | What | It has passed when |
|---|---|---|
| 1 | This document | I have read it and it is what I mean |
| 2 | **The experiment**, below | Its four conditions hold |
| 3 | `solar-charger` from one source in three shapes of board | All three pass sign-off with one topology |
| 4 | An AI writes the topology of a board that has none | It passes sign-off, and nobody drew a track |
| 5 | A block, a power supply say | It is on two boards, unchanged, and both pass |
| 6 | Against an agent with only KiCad files, by the benchmark | It wins, or it is known why not |

### The experiment

Step 2 asks the one question the rest hangs on: can the copper of a real board be made again
from its topology alone?

The board is the finished `usb-parallel` adapter: 23 parts, two layers, built by
`bench/revisions/usb-parallel-revised/board.py`.

1. Read its topology out of the finished board.
2. Make the copper again from that, with nothing changed.
3. Move its left edge in by 4 mm, and what is fixed to that edge with it. Change nothing else.
   Make the copper again from the same topology.

It has passed when all four hold:

- KiCad finds no error that the footprints do not have by themselves, and nothing unconnected.
- Each current has the copper it needs.
- The topology read back out of the new board is the one it was made from.
- Making the copper takes seconds, with no autorouter in it.

It has failed if the copper can be made only by drawing some of it by hand, by calling the
router, or by a case written for this board. Then I stop, and write down why, before anything
else is built.

It is made beside the library and changes nothing in it.

## What is not known

- **Whether level 3 can be read out of a finished board** at all cleanly, pours and vias
  included.
- **Pours.** Ground is a region and not a way. What it means for its topology to stay the same
  has to be settled: which pads it joins, and that it stays in one piece.
- **How far a floorplan can move before its topology is wrong,** and how that is told.
- **Whether an AI writes a good topology** when that is what it is asked for. Step 4 is for that.
- **Whether the source is worth having for people**: easier to read, review and change. The
  benchmark has not asked.
- **High speed and many layers.** The levels leave room for them. Nothing here is tested on them.

## To read before step 2

Routing by topology is an old field, and the experiment should not invent what is there.
Recalled, **[unverified]**: Leiserson and Maley on routing and testing the routability of planar
layouts (1985); Dai and others on SURF and rubber-band sketches (about 1991); the router TopoR.
JITX describes its router as topological (`docs/survey/pcb-tools.md`). What to find out: how they
hold a topology, how they test whether a gap has room, and what stopped them.

## How I work on it

- One piece at a time. Nothing is done side by side before step 2 has passed.
- No feature is added to the autorouter side.
- Anything new is set against an agent without pkidl early, and not once it is finished.
- Where a decision written down is not what I asked for, work stops until it is settled.
- A step that fails is written down as plainly as one that passes.
