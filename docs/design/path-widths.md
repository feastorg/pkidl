# A path's width on the path alone

Proposed 2026-12-12 for #104, and built as proposed (`pkidl.routing.path_first`), with
the first of each choice under "Decided". The figures are of a prototype made before it,
a router handed to `build(router=)`, with Freerouting 2.5.0.

## The problem

A `path(..., current=)` makes every track of each net it goes through as wide as its
current needs, the branches that carry little of it among them. Where a branch goes to a
fine-pitch part it does not fit. SparkFun's Soft Power Switch Mk2 has 2 A on its supply,
and a flip-flop on the same net with pins 0.65 mm apart: a 0.926 mm track on one leaves
0.04 mm to the next, where the rules ask 0.2 mm.

One draft placement of that board, 28 parts, with nothing changed but the paths:

| Tracks | Connections unmade |
|---|---|
| no path said, all 0.2 mm | 3 |
| 2 A at 20 °C, 0.507 mm | 17 |
| 2 A at 10 °C, 0.926 mm | 25 |

None of the three says the ground return. The 3 are the draft's own.

## What was tried

**A. The path first.** A run lays each stretch of a path between its own ends alone, at
its width, the net's other pads being obstacles. The rest of the board is then routed at
`rules(track=)` round that copper, the branches joining it where they reach it.

**B. All at once.** One run with the path's ends as one net, wide, and the other pads of
the same net as a second, narrow; a second run joins the two.

| Board | Now | A | B |
|---|---|---|---|
| Mk2, 20 °C | 23 unmade, path not whole | 12, path whole at 0.507 mm | 8, path not whole |
| Mk2, 10 °C | 22 unmade, path not whole | 16, path whole at 0.926 mm | 4, path not whole |
| BB-PWR-8009 | **0** | 2 | 1, path not whole |

"Now" says the ground return as well, as the board files do. A and B leave it to the pour.

- A always makes the path, at its width. B makes more of the board by giving the path up,
  which is the wrong one to give up.
- A is worse than now on BB-PWR-8009. Its wide tracks take their room before any other net
  has asked for it, and its placement was picked because it routes as things are.
- Nothing here shows the Mk2 routed whole. A takes away the part of the failure that is the
  widths'; the rest is its placement's.

## Proposal

1. **Try as now, and then A.** A board is routed as it is today. Only where that leaves a
   connection unmade is it routed again by A, and A is kept if it leaves fewer unmade. A
   board that routes today is the same bytes.
2. **A net with a pour has its path laid as well.** This was first built the other way,
   with a poured net left to its pour. The Mk2 then routed whole with KiCad finding
   nothing, and its 2 A return went by copper 0.15 to 0.3 mm wide at its narrowest, where
   0.507 mm is needed: one battery lead was on no piece of the pour on its face. How much
   of a pour is between two pads is not measured (#105), so it is not relied on.
3. **A net on several paths** has the ends of all of them laid together, at the largest of
   their currents, as now.
4. **KiCad holds the path's tracks and not the net.** Under A the net's class is Default.
   The wide tracks are a KiCad group named for the path, and the `.kicad_dru` rule is of
   the group: `A.memberOfGroup('path 2 A')`. Tried in KiCad 10.0.8 on a board with 26
   tracks in the group and 47 narrower ones of other widths out of it: the one narrowed by
   hand is an error, and no other is named. A track redrawn by hand is out of the group
   and is not held.
5. **The result says which way it was routed**, in `Routed.runs` by a stage named `path`,
   and as a sentence in `Routed.again`, which also says where A was tried and not kept.
6. **A path that cannot be laid whole by itself** ends the try: the rest is not routed.

No statement of a board file changes.

## What it does not do

- Size a via, or count one in a reading (#104).
- Let a track neck into a pad narrower than it.
- Share a current between parts side by side, or add two that share copper.
- Make a placement routable, or say sooner that it is not.

## Cost

A board that does not route today takes A's runs as well: the Mk2 took 227 s and 310 s by
A, after 259 s and 207 s as now. One that does takes no longer.

## Decided

1. **Whether A is a second try or the only way.** As a second try no board that routes is
   changed, and there are two ways a board can have been routed. As the only way there is
   one, the branches are always narrow, and BB-PWR-8009 has to be placed again.
   Recommended: a second try.
2. **What makes A the one kept.** Recommended: fewer connections unmade, and on a tie what
   is done now. The other is a path made whole over any number of other connections.
