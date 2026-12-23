# The topology experiment, part 0: controls

This is part 0 of [the experiment](../../docs/design/topology-experiment.md): the judge that every
later part is held to, and the two controls. Nothing in the library uses it. Boards and reports go
under `build/topology/`, which git ignores.

- `judge.py` compares an old and a new board and says pass or fail.
- `limits.toml` holds the limits. Those on pours are **proposed**, by the rule at the end.
- `controls.py` writes the boards that are judged here.
- `tests/test_topology_judge.py` tries the judge on a small board, with no KiCad.

## Commands

The start boards are `build/start/<name>-revised/before.kicad_pcb`, from `bench.py build`, with
their inputs and KiCad's report on the bare footprints, `own-drc.json`, beside them.

```sh
uv run python experiments/topology/controls.py slide    # slid, slid-4mm, refilled
uv run python experiments/topology/controls.py pours    # poured, poured-moved, bare, bare-moved
uv run python experiments/topology/controls.py broken   # broken-track, -pour, -slit, -part, -ground
uv run python experiments/topology/controls.py check    # what of the source the moved parts break
```

Then, for each board `B` written (`solar-charger/slid`, say), KiCad fills, saves and checks it, and
the judge is run:

```sh
kicad-cli pcb drc --refill-zones --save-board --severity-all --format json \
  -o build/topology/B-drc.json build/topology/B.kicad_pcb
uv run python experiments/topology/judge.py build/start/solar-charger-revised/before.kicad_pcb \
  build/topology/B.kicad_pcb --board solar-charger
```

It exits with 1 if anything fails. Condition 2 takes some minutes on `solar-charger`; `--no-necks`
leaves it out. `bare` and `bare-moved` are compared with each other, by `judge.pour_shares`.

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

## Control 1: the slide

| | `solar-charger`, 2.5 mm | `solar-charger`, 4 mm | `usb-parallel`, 4 mm |
|---|---|---|---|
| KiCad errors, unconnected | 0, 0 | 0, 0 | 0, 0 |
| Necks | pass, as before | not measured | pass |
| Most change in bare track | 0 mm | 0 mm | 0 mm |
| Track, shift forgiven | 0.013 | 0.015 | 0.072 |
| **Track, no shift forgiven** | **0.822** | 0.871 | **0.831** |
| **Other parts moved** | **37** | 37 | **19** |
| Power pours that differ | 0.08 to 0.64 | 0.10 to 0.85 | 0.11, 0.32 |

It is shut out by condition 6, on track and on parts. The document's 0.015 and 0.871 are right for
4 mm; at the 2.5 mm that was agreed for `solar-charger` they are 0.013 and 0.822.

## Control 2: today's pours

**On the unmoved board the control says nothing.** The start boards were made with
`pour(around=)`, so drawing the pours that way again gives the same zones, corner for corner, and a
difference of 0. Every condition holds. Part C can so not tell regions from today's pours.

**On the moved board** the parts are as in `MOVES` in `controls.py`. Four others move on each board:
`R108`, `R109`, `C116` and `D101`; `FB1`, `C1`, `C2` and `C5`. Pours are drawn again by pkidl round
the parts where they now are. Old tracks and vias stay where they clear the pads and the edge, and
a strand that then ends on nothing is taken out. KiCad finds no error.

| Pour | Today's pours | With no signal's track | Slide | Proposed limit |
|---|---|---|---|---|
| `solar-charger` PANEL, front | 0.459 | 0.459 | 0.639 | **0.49** |
| VIN, front | 0.024 | 0.023 | 0.312 | **0.05** |
| SW, front | 0.000 | 0.000 | 0.332 | **0.03** |
| SENSE, front | 0.000 | 0.000 | 0.543 | **0.03** |
| VBAT, front | 0.134 | 0.134 | 0.333 | **0.16** |
| GND, front | 0.120 | 0.093 | 0.288 | **0.15** |
| GND, back | 0.059 | 0.058 | 0.076 | **0.09** |
| `usb-parallel` GND, front | 0.100 | 0.076 | 0.319 | **0.13** |
| GND, back | 0.054 | 0.054 | 0.108 | **0.08** |

**Every current that a pour carries still has its copper.** On `solar-charger` all eight necks pass
on the moved board: the closest are PANEL, 3.02 mm where 2.49 is needed (3.70 before), and VBAT,
4.71 where 3.42 is needed (5.06 before). On `usb-parallel` ground passes, at 3.50 mm. So on what can
be judged here, today's pours pass, and control 2 is not shut out. If regions are to be shown to be
needed, something other than these conditions has to show it.

**What this leaves undetermined.** The strands to the parts that moved are not laid: 7 connections
are unmade on `solar-charger` and 9 on `usb-parallel`. So it is not known what laying them cuts out
of the pours, whether they can all be made, what the vias would be, or conditions 1 and 5 on the
finished board, and the track share is only a lower bound (0.165 and 0.126). On `usb-parallel` the
5 V goes by track alone, so its necks are not known either.

**The placements do not keep all that the source says,** and with the parts allowed none can.
`controls.py check` lists it, by pkidl's own checks:

- `solar-charger`: `board.py` asks for 1 mm between pads and 0.6 mm between bodies. By pkidl's
  outlines the connectors, 2.5 mm in, come over `C114`, `C111`, `C116` and `D101`, and the lights over
  `R108` and `R109`. `D101` is already at 0.6 mm from `Q101`, which is in a row with `Q103`. So at
  least eight others have to move, not four. The four used here clear in KiCad only because the
  connectors have no courtyard: `C116` is 0.4 mm from `J104`, `D101` 0.445 mm from `J103` and
  0.1 mm from `Q101`, and `C111` and `C114` are over the connectors' outlines.
- `usb-parallel`: `U1` is to be at least 8 mm from `P1`, and is 4.2 mm from it once `P1` has moved.
  `U1` is not among the parts that may move. All else that the source says holds with these four, so
  `C4` can stay.

## The limit on pours that I propose

**Each power pour may differ by what today's pours made it differ on the moved board, and 0.03
more, which is the most that the tracks through a pour changed any of these figures (0.028).**

It rests on control 2 alone, so no later part can move it. The slide is over it on every pour but
one, GND on the back of `solar-charger`. It is right only for these placements: if B is allowed
other parts, control 2 has to be run again with them before B is.
