# The topology experiment, part 0: controls

This is part 0 of [the experiment](../../docs/design/topology-experiment.md): the judge that every
later part is held to, and the two controls. Nothing in the library uses it. Boards and reports go
under `build/topology/`, which git ignores.

- `judge.py` compares an old and a new board and says pass or fail.
- `limits.toml` holds the limits. Those on parts and pours are from the rules below.
- `controls.py` writes the boards that are judged here.
- `fewest.py` finds the fewest other parts that have to move.
- `record.py` draws hand-made pours again from a record of what they join.
- `tests/test_topology_judge.py` tries the judge on a small board, with no KiCad.

## Commands

The start boards are `build/start/<name>-revised/before.kicad_pcb`, from `bench.py build`, with
their inputs and KiCad's report on the bare footprints, `own-drc.json`, beside them.

```sh
uv run python experiments/topology/controls.py slide    # slid-1.4mm, -2.5mm, -4mm, refilled
uv run python experiments/topology/controls.py pours    # poured, poured-moved, bare, bare-moved
uv run python experiments/topology/controls.py broken   # broken-track, -pour, -slit, -part, -ground
uv run python experiments/topology/controls.py check    # what of the source the moved parts break
uv run python experiments/topology/fewest.py solar-charger 1.4
uv run python experiments/topology/record.py            # record/<name>-none, -pads, -solid, -spokes, -novias
```

Then, for each board `B` written (`solar-charger/slid-1.4mm`, say), KiCad fills, saves and checks it, and
the judge is run:

```sh
kicad-cli pcb drc --refill-zones --save-board --severity-all --format json \
  -o build/topology/B-drc.json build/topology/B.kicad_pcb
uv run python experiments/topology/judge.py build/start/solar-charger-revised/before.kicad_pcb \
  build/topology/B.kicad_pcb --board solar-charger
```

It exits with 1 if anything fails. Condition 2 takes six minutes on `solar-charger`,
though each stretch has a process of its own: ground from `J104` to the lower transistors takes
nearly all of it. `--no-necks` leaves it out. `bare` and `bare-moved` are compared with each other, by `judge.pour_shares`.

## How each figure is worked out

**Condition 1.** The errors in KiCad's report, by kind, less the two kinds that are about a
footprint library. Each kind may have as many as in `own-drc.json`. No connection may be unmade.
The report has to be of that file and no older.

**Condition 2.** The neck (`src/pkidl/neck.py`) of each stretch of each current in
`bench/tasks.toml`, on KiCad's fill, against the width that current needs in 1 oz copper to warm by
20 °C. A stretch with no copper has a neck of 0.

**Condition 5.** For every net but ground, power nets too: the length of its tracks' middle lines
with no ground on the other layer. Ground is KiCad's fill and the ground tracks there. Left out is
what is over or under a via, a pad with copper on that other layer or an unplated hole, each grown
by the ground pour's clearance or thermal gap, the larger (0.2 mm on both boards), and 0.01 mm. The
change is new less old, for each net, and may be 1 mm.

**Condition 6, parts.** Parts on both boards whose place differs by more than 0.01 mm, or whose turn
by more than 0.01°, or whose side, with no shift forgiven (`bench.differences(shifted=False)`). The
parts the move is about and the fixed holes, `about` in `limits.toml`, are left out. A part that is
gone fails; a new one is only told.

**Condition 6, track.** From the same function: the length of middle line that only one board has,
for a net, layer and width, over the length of both together. The most is 0.22.

**Condition 6, pours.** For each net a stated current goes through and each layer it has a pour on:
all of KiCad's fill of that net there is one shape. The figure is the area that only one of the two
boards has, over the area that either has. A pour that is gone, or is new, is 1. A board with no
fill is refused. The two ground pours on the front of `solar-charger` count as one.

## The judge against itself

A board against itself is zero throughout. Filled again by KiCad 10.0.8, both boards are zero
too. Two separate builds of the same start board differ by at most **0.00002** of a pour (0 mm of
bare track). That is the noise.

One thing broken at a time, on `solar-charger`:

| Broken | What moved |
|---|---|
| The longest track, 17.6 mm, down by 0.5 mm | Track 0 to 0.044; 2 clearance errors, 1 connection unmade |
| The VIN pour deleted | Its share 0 to 1; 7 connections unmade |
| A slit of 0.3 mm in the VIN pour | Its share 0 to 0.014; the neck from `D101` to `Q101` and `Q103` 7.42 to 0.32 mm, where 2.49 is needed |
| `R115` moved by 0.1 mm | Parts moved 0 to 1; 1 clearance error |
| Ground cut on the back under that longest track | Its bare track 1.48 to 20.51 mm |

## The fewest parts that have to move

Held to: no body over another by pkidl's outlines, connectors too; `pads_apart` and `bodies_apart`
where the source says them; clearance, edge and holes. What `place(...)` and `row(...)` say may be
given up. A part that is not clear of the connectors and lights in their new places has to move,
whatever else does, so their number is a proven least; a placement that moves only those shows that
it is enough. All seven are such. The placements are the best found, not proven.

| Board, move | Least | Which | Given up, in the placement found |
|---|---|---|---|
| `solar-charger` 1, **1.4** mm | 5 | `C111`, `C114`, `C116`, `R108`, `R109` | `R113` at the middle of its edge |
| 1.5, 2, 2.5 mm | 6 | and `D101` | that, `D101` at the top edge before `Q101`, `C108` near `D101` |
| `usb-parallel` 2 mm | 2 | `FB1`, `C1` | `U1` 8 mm from `P1` (6.07), `C2` 3 mm from `FB1` (2.20) |
| 3 mm | 3 | and `C2` | `U1` (5.13) |
| **4** mm | 4 | and `C5` | `U1` (4.21) |

From 1.45 mm on, `D101` has no room between `J103` and `Q101`. With six it goes 34 mm away, over by
`L101`, which no one would build; to keep it where the current wants it, the transistors have to move
as well. So I would take **1.4 mm** on `solar-charger`, the most that five allow, and 4 mm on
`usb-parallel`. By the least and one more, the limits on parts are **6 and 5**.

## Control 1: the slide

| | `solar-charger` 1.4 mm | 2.5 mm | 4 mm | `usb-parallel` 4 mm |
|---|---|---|---|---|
| KiCad errors, unconnected | 0, 0 | 0, 0 | 0, 0 | 0, 0 |
| Necks | pass | pass | not measured | pass |
| Most change in bare track | 0 mm | 0 mm | 0 mm | 0 mm |
| Track, shift forgiven | 0.012 | 0.013 | 0.015 | 0.072 |
| **Track, no shift forgiven** | **0.763** | 0.822 | 0.871 | **0.831** |
| **Other parts moved** | **37** | 37 | 37 | **19** |

It is shut out by condition 6, on track and on parts. The document's 0.871 is for 4 mm on both boards.

## Control 2: today's pours

**On the unmoved boards it says nothing.** They were made with `pour(around=)`, so the pours come out
the same, corner for corner.

**On the moved boards**, with the parts as in `MOVES` in `controls.py`, pours are drawn again round the
parts where they now are. Old tracks and vias stay where they clear the pads and the edge, and a
strand that then ends on nothing is taken out. KiCad finds no error.

| Pour | Today's pours | With no signal's track | Slide | Limit |
|---|---|---|---|---|
| `solar-charger` PANEL, front | 0.235 | 0.235 | 0.419 | **0.27** |
| VIN, front | 0.111 | 0.110 | 0.199 | **0.15** |
| SW, front | 0.000 | 0.000 | 0.207 | **0.04** |
| SENSE, front | 0.000 | 0.000 | 0.349 | **0.04** |
| VBAT, front | 0.083 | 0.083 | 0.212 | **0.12** |
| GND, front | 0.105 | 0.073 | 0.206 | **0.15** |
| GND, back | 0.039 | 0.038 | 0.055 | **0.08** |
| `usb-parallel` GND, front | 0.100 | 0.076 | 0.319 | **0.14** |
| GND, back | 0.054 | 0.054 | 0.108 | **0.09** |

**The rule:** each power pour may differ by what today's pours made it differ on the moved board, and
0.04 more, which is the most that the tracks through a pour changed any of these figures (0.032,
rounded up). It rests on control 2 alone. The slide is over it on every pour but one, GND on the back
of `solar-charger`. If B moves other parts than these, control 2 is to be run again first.

**Every current that a pour carries still has its copper.** All eight necks of `solar-charger` pass on
the moved board, the closest being PANEL, 3.26 mm where 2.49 is needed (3.70 before). On
`usb-parallel` ground passes, at 3.50 mm. So on what can be judged here today's pours pass, and
control 2 is not shut out.

**What this leaves undetermined.** The strands to the parts that moved are not laid: 8 connections are
unmade on `solar-charger` and 9 on `usb-parallel`. So it is not known what laying them cuts out of the
pours, whether they can all be made, or conditions 1 and 5 on the finished board, and the track share
is only a lower bound (0.190 and 0.126). On `usb-parallel` the 5 V goes by track alone, so its
necks are not known either.

## What a pour's record needs

The start boards cannot test this, since their pours are today's. Two boards laid out from nothing with
no pkidl can: the `free` attempts at `motor-driver` (seven pours and two whole ones; 0.31 mm needed) and
`usb-parallel` (four and two; 0.05 mm). Their outlines are drawn by hand, 5 to 23 corners, and are not hulls of
pads. Two `free` revisions are weaker evidence: on `motor-driver-revised` the power pours were redrawn
by hand, and on `solar-charger-revised` only VIN was, the rest being today's.

The record is each pour's **net, layer, pads and vias**, and which net has the rest of a layer. From
that, with parts and tracks as they are, today's rule and KiCad's fill give:

| Board | Necks | Neck, new over old | Share of area that differs | Errors, unconnected |
|---|---|---|---|---|
| `motor-driver` | 5 of 5 | 0.82 to 1.14 | 0.13 to 0.33 | 2 pads with too few spokes, 0 |
| `usb-parallel` | 3 of 3 | 0.64 to 1.00 | 0.13 to 0.48 | 0, 0 |
| `motor-driver-revised` | 5 of 5 | 0.82 to 1.62 | 0.12 to 0.22 | 1 pad with too few spokes, 0 |
| `solar-charger-revised` | 8 of 8 | 0.52 to 1.02 | 0.00 to 0.06 | 0, 0 |

With the power pours taken out, all four of `motor-driver`'s that are not ground, and both of
`usb-parallel`'s, have no neck at all, so it is the pours that carry them. The share leaves out
ground, and the pours that carry no stated current.

- **Nothing had to be added for a neck to pass**: not which net gives way, and not a gap.
- **To clear the errors**, `U1.8` and `U1.16` on `motor-driver` and `P2.2` on the revision join ground
  without a relief. KiCad names them, so that is found and not recorded.
- **The vias are needed.** Without them `usb-parallel` has no VBUS: its pour on the back joins no pad,
  and the one on the front no longer reaches the vias. On the other two boards with vias in a pour,
  leaving them out changed no neck's verdict.

**So the smallest record that is enough here is net, layer, pads and vias, with a drawing rule.** The
gaps a pour goes through are not needed on any of the four. How wide the spokes are should be recorded
too: the tightest neck, `J104` to the lower transistors, is 3.50 mm where 3.42 is needed with the
rule's own 0.5 mm, and 5.33 with the 1.2 mm that the source asks for (`-spokes`).

This is no proof for every board. The necks have much to spare on the two made from nothing, and the
signals had been laid round the old pours, so no strand cuts a new one in two. Where one does cross, a
gap might matter, and nothing here tests it.

# Part A: reading a topology

```sh
uv run python experiments/topology/topology.py read BOARD -o FILE   # also: check, show, room, same
uv run python experiments/topology/cases.py make                    # 160 boards, one thing changed in each
uv run python experiments/topology/cases.py run
```

`cases.py` was written from the documents alone, without sight of the reader, and the reader without
sight of it. The answer for each case is worked out by other means than the reader's.

**First run, 2026-12-23, on the reader as first written.** Each pair of boards is compared both ways.

| Asked | Right | Misses | False alarms |
|---|---|---|---|
| The same? | 153 | 7 | 0 |
| The same, old and new exchanged? | 147 | 13 | 0 |
| Room in every gap? | 150 | 0 | 0 |
| Does the file read back? | 129 | 0 | 24 |

- **Five misses** are a ground pour cut in two on one layer, and joined through the other.
- **Two** are a track that goes round the other side of another signal's via.
- **Six more, with the boards exchanged**: five where the first board has two nets that cross, and one where a cut
  pour is seen one way and not the other.
- **The 24 are not faults.** Those boards have a net left in two parts, and `check` says so. What was asked
  of it was contradictory.

What counts as a difference has since been settled in the experiment's document.

**Second run, 2026-12-23, on the mended reader.** The first set is right throughout, both ways. The second
set, `--set 2`, is 243 fresh cases on six boards, made before the mended reader was tried on any.

| Asked | Right | Misses | False alarms |
|---|---|---|---|
| The same? | 240 | 3 | 0 |
| The same, old and new exchanged? | 240 | 3 | 0 |
| Room in every gap? | 232 | 0 | 0 |
| Does the file read back? | 236 | 0 | 1 |

- **The three misses** are all of the cases where a signal via slides along its track past a pad. The document's table said
  that this differs, and its own definition says that it does not. After this run I changed the table to agree with
  the definition, so the figures above are by the table as it was.
- **The one false alarm is a fault.** On `motor-driver` `round-part-by-vias-1` the file has two strands crossing, whose
  copper is 0.6 mm apart.

**Third run, 2026-12-23.** The file did not say in which of two triangles a strand lies that goes
straight from one pad to its neighbour. Now it does, and 893 more boards with random detours give no false crossing. By
the table as it now stands, both sets are right throughout: every question on all 403 cases, both ways.
**Part A has passed.** Neither set is unseen any longer.

# Part B: moving parts, on paper

```sh
uv run python experiments/topology/move.py solar-charger          # also: usb-parallel, motor-driver, usb-serial-card
uv run python experiments/topology/check.py build/topology/plans/solar-charger
```

`moves.toml` has the moves. `--by MM` tries another distance, `--parts N` another limit, `--say` tells of each
placement tried, and `--most` finds how far a move can go. `move.py` exits with 0 for an answer, and with 1 for none,
and then says what stands in the way. For an answer it writes, under `build/topology/plans/`:

- `plan.json`: where each part goes and why it has to, what is given up, what is sent another way and for which gap;
- `plan.topology`: the strands, in the file of part A, with each via that is kept as a corner;
- `paper.kicad_pcb`: for looking at only. The old tracks that are clear stay, there is no new track and no pour, and
  the way of each strand is a thin line on a layer of notes.

## How it works

| File | |
|---|---|
| `paper.py`, `sketch.py` | The board as sheets: triangles, and the strands over them in order. A part that moves pushes the strands along; a new strand looks for the shortest way through gaps that have room |
| `compact.py` | Least distances along one axis by the longest path, or the loop that has no answer |
| `lay.py` | One placement: carry the strands, join what came apart, test the cuts, and send strands another way |
| `move.py` | Which placements to try, in the order of `compiler.md`, and the plan |
| `check.py` | The verifier. It takes the room from the topology by comparing words, and shares none of the solver's code for that |

**It is not quite the method as designed.** With every part free to be pushed and its order kept, a move goes on
from part to part, and passes the limits. So a part that has to move may be taken out and put back, turned or not, and
its strands are decided afresh. What the least distances do is the last step: they shift those parts, the vias, and one
more part if the limit has room for it, until each gap that is too full has what it needs.

- **Placements are tried in order**: millimetres by which the loop of a capacitor grows past 1 mm, preferences given
  up, parts, distance; then strands sent another way, and track. The first whose cuts all have room is the answer, and
  the others that are as good are compared with it. 48 at most are tried.
- **A pour is held open.** Its pads have to be joined by a way that no strand of another net goes over. This was not
  in the design. Without it, `C114` on `solar-charger` lost its supply to a strand.
- **A ground pad that goes elsewhere is given a via of its own.** Vias that only stitch are left out of the plan, and
  put in again by rule.
- **It does not test** how wide a pour's narrowest place is, or the return under a track. Those need copper.

## The room test, from the topology alone

For each of the four boards as it stands, `check.py` reads the topology with every via as a corner, throws the tracks
away, and works out what each cut needs. It is what `room.py` has from the tracks, for all of 26 036 cuts but one
place on `usb-serial-card`, where two lines are equally short, and three cuts on `solar-charger` that only one of the
two sees at all.

## Results, 2026-12-23

`check.py` passes all four plans. Each move was solved twice, and all three files came out the same.

| | `solar-charger` 1.4 mm | `usb-parallel` 4 mm | `motor-driver` 3 mm | `usb-serial-card` 0.9 mm |
|---|---|---|---|---|
| Other parts moved, and the limit | 6 of 6 | 5 of 5 | 2 of 3 | 3 of 3 |
| Have to move | 5, and `R113` for its `along=` | 4, and `C4` by 0.28 mm for a gap | 2 | 2, and `CON1` for its `along=` |
| Given up | Nothing | `U1` 8 mm from `P1` (4.21) | 5, four of them `along=` | On 5 parts |
| Topology changed, but for parts put back | None. A via of `/STAT2` slides 0.47 mm | None by the comparison, but `+5V` is laid afresh | None | 4 strands sent another way |
| Fullest gap at what moved, has and needs | 1.00, 1.00 | 0.90, 0.90 | 1.38, 0.60 | 0.77, 0.60 |
| Time | 19 s | 22 s | 5 s | 67 s |

| Track | `solar-charger` | `usb-parallel` |
|---|---|---|
| Share by the rule, and with 0.04 | 0.285, **0.325** | 0.163, 0.203 |
| Expected: whole old segments stay where they are clear, new strands taut | 0.332 | 0.221 |
| The least there can be, lying on old track wherever it is clear | 0.027 | 0.061 |

So neither limit, 0.325 nor 0.22, is shown to be out of reach, and by the second line both are just missed.

**No answer:** `usb-parallel` 8 mm has six parts that have to move, and five may. `usb-serial-card` 1.5 mm leaves
no room for `U2`; the furthest found is 1.35 mm. It has answers at 0.9 and 1.1 mm. At 1 mm, where only three
parts may move, I stopped it after 100 s with none: `U2` is 0.85 mm from the edge, and a strand there needs 0.90.

## What is weak

- **`FB1` on `usb-parallel` is the wrong way round**, and `+5V` goes between the pins of `P1`. Turned the other way it
  costs a millimetre more of capacitor loop, and that comes first in the order.
- **`along=` is a fraction of an edge.** When the edge gets shorter each one breaks, and the order then moves a
  connector to mend it.
- **The limits on pours** rest on control 2 with `R113` and `C4` where they were. Control 2 is to be run again.
- A move with no answer can take minutes to be given up.
