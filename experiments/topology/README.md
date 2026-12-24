# The topology experiment, part 0: controls

This is part 0 of [the experiment](../../docs/design/topology-experiment.md): the judge that every
later part is held to, and the two controls. Nothing in the library uses it. Boards and reports go
under `build/topology/`, which git ignores.

- `judge.py` compares an old and a new board and says pass or fail.
- `limits.toml` holds the limits. Those on parts and pours are from the rules below.
- `tests/test_topology_judge.py` tries the judge on a small board, with no KiCad.

The controls themselves, the count of parts that have to move and the record of hand-made pours were
made by `controls.py`, `fewest.py` and `record.py`, and the way back in part D by `back.py`. They have done
their work, and are in the history at `7566074`. So is what of part B worked out the share of the track.

## Commands

The start boards are `build/start/<name>-revised/before.kicad_pcb`, from `bench.py build`, with
their inputs and KiCad's report on the bare footprints, `own-drc.json`, beside them. For a board `B`,
KiCad fills, saves and checks it, and the judge is run:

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

`moves.toml` has the moves, which `asked.py` reads. `--by MM` tries another distance, `--parts N` another limit, `--say` tells of each
placement tried. `move.py` exits with 0 for an answer, and with 1 for none,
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

The first and the third have since been put right in part D.

- **`FB1` on `usb-parallel` is the wrong way round**, and `+5V` goes between the pins of `P1`. Turned the other way it
  costs a millimetre more of capacitor loop, and that comes first in the order.
- **`along=` is a fraction of an edge.** When the edge gets shorter each one breaks, and the order then moves a
  connector to mend it.
- **The limits on pours** rest on control 2 with `R113` and `C4` where they were. Control 2 is to be run again.
- A move with no answer can take minutes to be given up.

# Part C: making the copper

```sh
uv run python experiments/topology/make.py strip BOARD DIR     # DIR/bare.kicad_pcb, .kicad_pro, .topology
uv run python experiments/topology/make.py make DIR/bare.kicad_pcb DIR/bare.topology -o NEW.kicad_pcb
```

`strip` writes what the maker may have: the board with no track, via or pour, its rules, and its topology. `make`
takes nothing else; I ran it in an empty folder with those three files, and twice, and got the same bytes. With `--any`
the tracks are at any angle, and without it at multiples of 45 degrees. KiCad then fills and checks `NEW`, and
`judge.py` and `topology.py same` judge it, as above. It exits with 1 if anything is wrong, and names the strand, what
it is too near, and by how much. What can be drawn is drawn all the same.

## How it works

| File | |
|---|---|
| `given.py` | Finds a place for each via and loose end, where every triangle that it is of is the right way up, and lays each strand from side to side of the triangles |
| `grow.py` | Thickens everything together, from nothing to its full width and clearance. Nothing moves by half of its distance to what is next to it, so nothing is passed |
| `taut.py`, `pull.py` | Pulls each strand to its shortest path in what the others leave (a funnel through triangles), and each via and branch point to where its strands are shortest |
| `hold.py` | Works out how the pours will fill, and holds them to the pieces that the topology has |
| `eighths.py` | Draws each strand again at multiples of 45 degrees, in turn |
| `make.py` | The pours, the stitching, the file |

**It is not Gao's method, but the other one in the survey, growing, with the shortest paths after it.** Gao gives each
strand its path alone, from a count of the strands that have to go between. That needs the ends fixed, and here vias
and branch points have no place yet: where one can go depends on every strand near it.

**45 degrees is one search in place of SURF's two steps.** A strand takes the cheapest path over the level, upright and
diagonal lines that go by what stands beside it. A bend costs, and so does running along a track of the other layer.
As in SURF the strands are first set apart by the measure for such tracks, and so as a rule it fits. They are drawn
over and over, each freeing the next.

## What the documents left open, and what I chose

- **The file has each signal via, and each loose end in a pour, as a corner of the triangles**, by part B's
  `with_vias`. A file that has a via only in a triangle does not say on which side of it another strand ends, and the
  comparison asks. Without this, two vias by `U101` on `solar-charger` came out the other way round. There is still
  no coordinate in it, but it says more of where a via was than part A's file does.
- **The reader now writes every piece of pour that joins a pad**, also one that leads nowhere else. It left those out,
  so the file did not say how `C106.2` was joined. All answers of `cases.py` on both sets are as they were.
- **Which pads share a piece of a pour is kept by force.** Where the fill would part two that belong together, a
  *passage* as wide as the pour's least width is kept free, and other pours give way to it. Where it would join two
  that do not, a *bar* 0.1 mm wide, a rule area with no pour, is put across the narrowest place. `solar-charger` has
  four. No designer would ask for them: the old pieces were apart by chance, and the table above calls that topology.
- **Stitching is every 5 mm**, `Board.stitch`'s own figure, on every board. The two start boards had asked for 5 and
  10, which is why `usb-parallel` has more vias.
- **A via is as wide as the rules' default**, since the file does not say.

## Results, 2026-12-23

**Part C has passed on both boards, both ways.** KiCad 10.0.8.

| | `solar-charger`, any angle | 45 | `usb-parallel`, any angle | 45 |
|---|---|---|---|---|
| 1. Errors, unconnected | 0, 0 | 0, 0 | 0, 0 | 0, 0 |
| 2. Necks | 8 of 8 | 8 of 8 | 3 of 3 | 3 of 3 |
| The closest, has and needs, mm | 4.90, 3.42 | 4.89, 3.42 | 0.20, 0.05 | 0.20, 0.05 |
| 3. The same topology | yes | yes | yes | yes |
| 4. Time | 21 s | 25 s | 13 s | 17 s |
| 5. Most bare track added, mm | 0.46 | 0.65 | 0.00 | 0.00 |
| Track, old and new, mm | 401, 370 | 401, 386 | 446, 402 | 446, 424 |
| Vias, old and new | 147, 146 | 147, 146 | 43, 84 | 43, 90 |

On `usb-parallel` one strand, `R7.2` to `U1.2`, has 1 mm that is at no multiple of 45 degrees. All of `solar-charger` is.

**The first try, before pours were held and before the file was changed,** already passed KiCad on both boards. It
failed condition 3 on both, for the pieces of ground, and 5 on `solar-charger`, by up to 1.9 mm.

**Four boards that decide nothing:**

| | `motor-driver-revised` | `usb-parallel`, no pkidl | `motor-driver`, no pkidl | `usb-serial-card` start |
|---|---|---|---|---|
| Errors beyond the footprints', any angle and 45 | 0, 2 | 3, 3 | 4, 5 | 152, 151 |
| Unconnected | 0 | 0 | 0 | 0 |
| The same topology | yes | no: 1 difference | yes | no: 2 crossings |
| Necks | 5 of 5 | 3 of 3 | 5 of 5 | 2 of 2 |
| Most bare track added, mm | 0.06, 0.50 | 1.15, 1.00 | 0.00 | 5.8, 6.1 |
| Time, any angle and 45 | 65 s, 67 s | 32 s, 38 s | 65 s, 64 s | 245 s, 269 s |

- **`motor-driver-revised`** at 45 degrees has two pads with too few spokes.
- **`usb-parallel` without pkidl**: two pads with too few spokes, and two pours of one net that overlap, which join
  `C1.2` to `P1.5~2`. The rule that draws outlines cannot tell two pads of one number apart.
- **`motor-driver` without pkidl** has a strand that cannot be drawn, `L1.1` to `U1.4`. It was 0.7 mm wide, and 0.4 mm
  at the pin. The file has one width for a strand, the largest, and between `U1.3` and `U1.5` that is 0.11 mm too
  much. That is a gap in the file.
- **`usb-serial-card` fails.** Between `U1` and the row of pins at the bottom edge several strands and vias were pressed
  into each other and did not come free: `/TX`, `/RX`, `/S3`, `/S4`, `/~{BUSRQ}`, `/GP2` and the light `D3`'s. `/GP2` lies
  over `U1.12` and `/~{BUSRQ}` over `U1.10`. The old board shows that there is room, so growing got stuck, by 0.14 mm at
  the worst. With 45 degrees asked for, 60 % of its track is at another angle all the same.

## What is weak

- **The file is close to a drawing.** With the triangles of the parts and of the vias, few places are left for a via
  to be in. This shows that the copper can be made again from the file, and not that it can from what an author would
  write.
- **None of the six boards is unseen.** I mended faults that the four others showed. None has a case of its own in the
  code.
- **The parts had not moved.** The triangles are of the board as it was, so each via had a place. Part D has to carry
  them.
- **Growing can jam**, as it did on `usb-serial-card`, and then it says what is short and not why. Nothing proves that
  it ends well, and a jam is not told apart from a gap that is too full.
- **Time grows fast**: about a minute for 780 mm of track, and four for 1,740.
- **It counts on `hold.py` filling as KiCad does.** Where the two differ, the maker is content and KiCad is not. It does
  not count a pad's spokes, either.
- **Nothing keeps a power pour wide.** The necks passed with room to spare and were not asked for.
- **2,376 lines, where 800 were put down** for drawing. Shortest paths and 45 degrees are 700 of them. The rest is
  finding places, growing and holding the pours, which the estimate did not have.

# Part D: changing the copper

```sh
uv run python experiments/topology/repair.py OLD.kicad_pcb build/topology/plans/NAME -o NEW.kicad_pcb
uv run python experiments/topology/against.py build/topology/plans/NAME NEW.kicad_pcb   # the plan's topology?
```

`repair.py` takes the old board, filled, with its rules beside it, and the folder that `move.py` wrote. KiCad then fills
and checks `NEW`, and `judge.py` judges it. It says what was kept, what was drawn again and why, and what was let go
and for which gap. It exits with 1 if something does not fit, and names it.

## The limits on pours, from control 2 run again

Before any copper was made by this part, control 2 was run on part B's places. The choice of places was then changed
(below), and it was run again on each that came of it, those in the results among them. For the last two the copper was
first tried some minutes before KiCad had filled the control. It gave the same limits every time.

| Pour | Today's pours | Limit | Was |
|---|---|---|---|
| `solar-charger` PANEL, front | 0.235 | **0.27** | 0.27 |
| VIN, front | 0.111 | **0.15** | 0.15 |
| SW, front | 0.000 | **0.04** | 0.04 |
| SENSE, front | 0.048 | **0.09** | 0.04 |
| VBAT, front | 0.102 | **0.14** | 0.12 |
| GND, front | 0.112 | **0.15** | 0.15 |
| GND, back | 0.038 | **0.08** | 0.08 |
| `usb-parallel` GND, front | 0.103 | **0.14** | 0.14 |
| GND, back | 0.054 | **0.09** | 0.09 |

SENSE and VBAT are the pours of `R113`, which the first control had left where it was.

## What changed in the choice of places

- **A capacitor's loop counts as harm only if it carries pulses**: if its net has a chip, a transistor, a crystal or a
  coil. One at a connector or on its shield is a filter, and a millimetre of its loop counts as one of track.
- **Millimetres are added up.** Once harm, preferences and parts are equal, how far the parts go and how much track there
  is count together. So a placement up to 2 mm further off is tried too, and 16 more once there is an answer.
- **A ground pour that comes apart is worse** than one that does not. The plan says which pads part, and why.
- **A gap that is opened gets 0.03 mm more** than it needs, since tracks at 45 degrees need more than the true distance.

Of the four boards only `usb-parallel` got other places: `FB1` is the right way round, `+5V` no longer goes between the
pins of `P1`, and no strand is sent another way. `C2`'s loop is 4.92 mm where it was 3.02, and `C4` goes 0.32 mm and not 0.28.

## How it works

| File | |
|---|---|
| `repair.py` | Each strand of the plan that the old board has, with its ends, topology and room, stays as it is. The others are free. It draws them, lets go what is in the way, and writes the old board with only that changed |
| `ways.py` | A first way for a free strand, amid what stays: the shortest that goes over the sides that the topology has |
| `eighths.py` | Part C's drawing, in which a millimetre of the net's own old track costs 0.85, and one along a strand that is there anyway next to nothing |
| `redraw.py` | The pours and the stitching |

- **The old track is a price, and not only a wall.** A strand that has to be drawn again lies on its old track wherever
  that is no detour, from any point of a segment on. So how much of it is kept is not decided beforehand.
- **It takes the strands one by one first**, and one that finds no room goes before the others. Only if that fails are
  they thickened together, by part C's growing, with what stays where it is.
- **Letting go goes outward.** If a strand has no room but for a kept one, that is let go, and only that. If something is
  still too near, so is what is kept within 0.5 mm, then 1 mm, and so on.
- **A pour's outline** is drawn by the rule for the old places and for the new. What the two differ by is changed, and the
  rest of the old outline stays, whoever drew it.
- **Stitching vias** stay where they are clear. New ones go in only where there is none as near as the old board had them.

## Results, 2026-12-23

**Part D has passed on both boards.** KiCad 10.0.8.

| | `solar-charger` 1.4 mm | `usb-parallel` 4 mm |
|---|---|---|
| 1. Errors beyond the footprints', unconnected | 0, 0 | 0, 0 |
| 2. Necks; the closest, has and needs, mm | 8 of 8; 3.26, 2.49 | 3 of 3; 0.20, 0.05 |
| 3. The topology of the plan | yes | yes |
| That of the old board | yes | but for the parts put back, and one pour |
| 4. Time | 38 s | 21 s |
| 5. Most bare track added, mm | 0.00 | 0.00 |
| 6. Other parts moved, and the limit | 6, 6 | 5, 5 |
| **Track that differs, and the limit** | **0.174**, 0.325 | **0.164**, 0.22 |
| The pour nearest its limit | PANEL 0.235, 0.27 | GND, front 0.115, 0.14 |

| | `solar-charger` | `usb-parallel` |
|---|---|---|
| Old segments that stay whole, taken out, drawn new, mm | 285.0, 116.4, 114.6 | 344.2, 101.8, 94.5 |
| Vias kept, taken out, put in | 132, 15, 10 | 37, 6, 3 |
| Strands drawn again, let go | 12, 0 | 16, 0 |
| Track, old and new, mm | 401.4, 399.5 | 446.0, 438.7 |

Of the vias put in, nine and none are stitching.

Nothing had to be let go on either. What the topology of `usb-parallel` differs by from the old board:

- the strands to `C1`, `C2`, `C5` and `FB1`, which are turned, and so taken out and put back, and those that go by them;
- **the front pour of the ground is in two pieces.** `C1.1`, `P1.4` and `U1.18` are parted from the rest, since VBUS now
  goes between `FB1` and the edge, and `+5V` from there to `U1.20`. They are joined by the back. None of the nine
  placements that fit kept it whole.

**A move of zero** gives both boards back, byte for byte.

**There and back again**, with every part put exactly where it was:

| | `solar-charger` | `usb-parallel` |
|---|---|---|
| Errors, unconnected | 0, 0 | 0, 0 |
| Track: at first, there, and back, mm | 401.4, 399.5, 398.1 | 446.0, 438.7, 440.6 |
| Share that differs from the first board | 0.138 | 0.088 |
| Drawn afresh by part C, mm | 386 | 424 |
| The same topology as the first | yes | no: `+5V` passes `C2.2` on its other side |
| Let go | nothing | `R2.2` to `U1.12` |

So the copper is no longer than at first, and 3 to 4 % longer than if it were drawn afresh.

**Two boards that decide nothing:**

| | `motor-driver-revised` 3 mm | `usb-serial-card` start 0.9 mm |
|---|---|---|
| Errors beyond the footprints', unconnected | 0, 0 | 1, 0 |
| The topology of the plan | yes | no: two pieces of ground come together, and `U2.23` joins one |
| Track that differs | 0.004 | 0.180 |
| Most bare track added, mm | 0.00 | 21.4 |
| Strands drawn again, let go | 2, 0 | 19, 1 |
| Time | 19 s | 520 s |

- **`motor-driver-revised`** is as it should be. Its pours between `U1` and `P3` differ by half, since `P3` is 3 mm nearer.
- **`usb-serial-card` fails.** Every strand has its room, but eight are at other angles than multiples of 45 degrees, one
  pad of `Q1` has too few spokes, and the strand from `U1.11` to `U2.24` runs for 21 mm along what cuts the ground.

## What the documents left open, and what I chose

- **What old track is worth**: 0.85 of new. At 0.5 the shares were 0.138 and 0.161, with short jogs to reach short pieces
  of old track. I gave up that much for a tidier board.
- **A pour that comes apart** is written into the plan as two, with its cause, so that the copper is made from what is
  meant. Two pieces that come together are only told.
- **Part C's bars stay**: `solar-charger` gets one, 0.1 mm wide, where two pieces of pour would have run together.

## What is weak

- **Letting go is little tried.** Neither board that decides needed it. It is tried by one strand on the way back, by one
  on `usb-serial-card`, and by the small boards of `tests/test_topology_repair.py`.
- **Time.** `solar-charger` takes two thirds of its minute. Where many strands go through one place, as on
  `usb-serial-card`, it takes minutes, most of it for finding first ways one by one, over and over.
- **It does not go back for a better place.** A placement whose copper turns out poor is not told to part B.
- **The ground's loose pieces go.** To the left of `P1` on `usb-parallel` the front has no ground now: the piece there has
  no pad, and KiCad takes such pieces out. No rule asked for a via in it.
- **Names on the silkscreen stay with their parts**, and now lie over each other by `D103` and by `C2`.
- **The way back is not the way there.** Nothing brings a detour back: that is for `tidy`, as the design has it.
- **1,200 lines for `repair.py`, `ways.py`, `redraw.py`, `against.py` and `back.py`**, and 270 more in the files of parts B
  and C, where 1,200 were put down for keeping old copper.

# Part E: the tool

```sh
uv run python experiments/topology/write.py show|picture|around BOARD ...              # what is there
uv run python experiments/topology/write.py check|put BOARD CHANGE --footprints DIR    # and what is to come
uv run python experiments/topology/readable.py BOARD ...                               # does the form read back?
```

[`writing.md`](writing.md) is the guide for whoever writes a change. `put` takes the old board, which KiCad has filled, the
change and the footprints of the new parts. It writes the board, its circuit as `NEW-circuit.json`, and what was said
and what chosen as `NEW-chosen.txt`. It runs on pkidl, numpy and shapely, with nothing of the judge or the benchmark.
It needs no source beside the board: without one, distances are those of the board's project. What it writes on the way goes under
`build/topology/`, or where `TOPOLOGY_OUT` says. This is only the tool: that somebody can write with it is the other half of the part.

## Can the readable form be read back?

`readable.py` prints every strand of a board as `show` does, and works out the sides that each goes over and their order from
those lines and the places of the pads alone. Then it compares.

| Six boards, 518 strands | Open in the form as it was | Not the same, with what was added |
|---|---|---|
| Vias in triangles, as in part A's file | 156 | 0 |
| Vias as corners, as in part C's, and as `show` now has them | 57 | 0 |

Two things were added, and they are only printed where they are needed:

- **Where a branch point is, or a via that is none of the corners**, if no strand of it goes over a side: `NET: NAME lies between A, B
  and C`. That is 119 of the 156 strands, and 49 of the 57.
- **On which hand of a strand such a point is**, or on which side of it a strand goes that is straight between two neighbours. It
  is told among what the strand passes. That is the rest.

The 393 boards of `cases.py` on which no nets touch read back too, both ways. With all hands turned round in one line of each, all 786 were
noticed.

## How it works

| File | |
|---|---|
| `readable.py` | The lines, both ways. In which order two strands go over a side follows from where they part |
| `change.py` | Reads a change, and holds every name to the board. It goes on after what is wrong |
| `lead.py` | The shortest way that passes what is said, in order; and what stands in the way if there is none |
| `putin.py` | The old board with what is new beside it, the places, and the strands of one placement |
| `edges.py` | Which box is a part's body, how far that is over an edge, and which side is its front, if anything says so |
| `write.py`, `picture.py` | The commands, and a drawing with the names on it |
| `tell.py` | What is told, measured on the board that was made |
| `letters.py` | Names and texts, by the rule of `src/pkidl/silk.py` |

- **A new part is one that part B has to move**, from beside the board, and one that is there is moved from where it is. An
  edge that moves is a move of part B, with others for what is in its way. So places, the shifting of parts and vias, and
  the test for room are part B's, and the copper is part D's.
- **To pass a thing is to go over a line from it to another that it sees.** A thing said to be on one hand is never passed on the other.
  What is written is laid first, goes over nothing and is never sent another way.
- **Then all that is chosen is laid, and what has a long way is laid again before the rest**, if all of it is the better for
  that. Long is more than half as much again as it would be without the others, and 3 mm. A via counts as 3 mm. What is
  still long is told, with what stands in its way.
- **A strand has one width, and a track may be of several.** Where its width changes there is a point, a *neck*, as there is
  where tracks branch. A wide strand is narrower at a pin whose neighbours leave it no room, and pulling makes that
  piece short. If it fits nowhere the pads get a pour, and else it is as wide as goes.
- **Places are tried by** relations given up, parts that have to make way (at most five, none with pins through the board), and track.
- **Work is counted and not timed**: ways looked for, and points moved. At the same count every machine stops.
- **What was made is what is told.** Widths are read from the segments, currents by `neck.py`, places from the parts, and
  what the pours join from `pkidl.fill`. A wish that is not so is `GIVEN UP`. If a `must` is not, or something is wrong,
  there is no board, but only `NEW-wrong.kicad_pcb` to look at.

## The faults that writing showed, and what became of them, 2026-12-23

**The differing board.** `make.py` gave two boards for `usb-parallel`, by Python's hash seed: 2 of 8 seeds gave the other.
`hold.py` joined the shapes of a pour's pads in the order of a set of names, and shapely's union begins its
corners elsewhere for another order. It goes by name now.

Parts C and D and ten changes were then made many times over, in processes with other hash seeds, beside a full
machine, and with the matrix library told that it was another processor. Every file came out the same, byte for byte:

| | Times each |
|---|---|
| Part C, both boards, at 45 degrees and any angle | 4 |
| Part B's plans, both boards | 2 |
| Part D, both boards | 4 |
| The changes below, and the three of `written/` | 2 |

**Parts A to D again.** `cases.py` is right on both sets. C passes on both boards both ways, and D on both, with the figures
that they had, 0.174 and 0.164 of the track.

**The three changes of `written/`** give boards that pass, 0.100, 0.118 and 0.123 of the track, and each has the
topology of its plan, B's too. `C6.1 facing right` is told as `GIVEN UP` where the part stands upright. `check` refuses
what `put` took minutes to: C's second, fourth, fifth and sixth in 1 to 27 s, with how near a via could be, and A's sixth
in 10 s, with the two of its `must` that leave no place. A `put` takes from half a minute to two, on a machine with nothing else to do.

## What it did

KiCad 10.0.8. The changes are in `added/`. I wrote them, and I knew the program, so they say nothing of how hard it is.
Condition 6 has no limits for them, but for the parts that move.

| `added/` | What it asks | Time | 1, 2, 5 | Track |
|---|---|---|---|---|
| `motor-driver-wide` | 3 A from the coil by the jumper to the header: 1.03 mm, where there was 0.2 | 41 s | pass | 0.039 |
| `motor-driver-tidy` | A light and its resistor go, a button moves 2 mm, a light turns round, `/SDA` is laid anew | 51 s | pass | 0.082 |
| `solar-charger-exchange` | A light with its pads numbered the other way, and a flat capacitor in the input's pour in place of a tall one | 54 s | pass | 0.027 |
| `solar-charger-edge` | The right edge in by 3 mm, with the connector on it | 32 s | pass | 0.011 |
| `made-pour` | A pour for the 3.3 V with a new capacitor on it, and lines of 0.5 and 0.8 mm | 2 s | 1 passes; the rest not judged | |
| `solar-charger` | A capacitor and a test pad | 42 s | pass | 0.025 |
| `motor-driver` | A resistor into a line, by way of the back | 47 s | **5 fails**, `+3V3` by 1.44 mm | 0.017 |

No part had to make way in any, and KiCad finds nothing in the lettering that the old board had not.

**`usb-serial-card`, which is crowded and has no source beside it.** A capacitor put in by `U1` takes about a minute, and the top edge moved by 0.9 mm with
its three lights nine to ten minutes, most of it copper. KiCad finds no error in either. Part D failed the second before. `R5` goes 14 mm in it,
and four tracks are told as `LONG`. **Part C still fails there:** 20 places are too near in what growing makes, by 0.3 mm at the worst.
Growing three times slower gave 34.

## The judge on a board with new parts

It can judge one as it is: a new part is told and not counted, and new track counts as track that differs. `--own` takes KiCad's
report on the bare footprints with those of the new parts among them. A part that is taken out on purpose fails condition 6. A
net that is new, or was parted by a new part, should have the bare track of the net that it came from to compare with.

## What the form cannot say

- Which side of another track a track keeps to. Nothing may cross, so the pads settle that, but not for a track that ends on another.
- A name for a new via, and so nothing can be said to pass one. A connection of which nothing is said gets two vias at the most.
- A part at an edge that looks along it, a pin and not the body level with something, or a new hole with no pad.
- A part on the back, a pair, a way that returns beside a signal, or a zone with nothing in it.
- An outline of another shape: an edge moves as a whole, with half of the board's outline.
- How a pour's outline runs, or how it joins its pads.

## What is weak

- **A passed thing has to be next to the track.** If another is between, the line is refused, and the writer has to find out which.
- **A line that lays an old track anew keeps none of its old sides**, unless it has only a width.
- **If the change takes away what the board's own source speaks of, none of that source is held to.** It is told.
- **What makes way goes to the first place that does**, which may be far.
- **The widest that fits is looked for in four steps** and not found exactly.
- **Two parts moved by one change** are tried in a few places each, and not together as well as they could be.
- **Whether copper fits is known only once it is made.** `check` has the paper alone.
