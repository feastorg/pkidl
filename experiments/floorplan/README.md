# A floorplan that is searched

[The second try](../../docs/design/one-source-many-boards.md) asks for places that are searched for, and a
source whose wishes may give way. This is that, beside the library: `src/` is as it was. pkidl's shape
checks judge every place, and its build, router and all, is given the result.

## What came of it, 2026-12-26

**28 of the 49 targets passed, 57 %. It was 13.** On a new outline it is 20 of 36, where it was 5. All ten
sources pass on their own boards, with every wish kept. No board that passed gave up a must. That is more than
half and less than four of five.

These 49 were built with. I had run them in part twice and in full once, and changed the solver after each. That
full run had 22, before pads were kept from holes, with six of its R and P not judged properly. This is the one
after. Seven that ran out of time in it were run again, once the program kept the best board so far.

A number is the wishes given up, of 12 to 128 that a source has. Four compiles ran side by side on 12 cores.

| Source | own | W | H | S | C | R | P |
|---|---|---|---|---|---|---|---|
| `esp12-breakout` | **pass** | **pass**, 1 | router, 4 | **pass**, 3 | **pass**, 0 | **pass**, 0 | **pass**, 0 |
| `nextbusclock` | **pass** | **pass**, 0 | **pass**, 0 | starved, 0 | **pass**, 1 | **pass**, 0 | – |
| `BB-PWR-8009` | **pass** | router, 2 | no place | router, 2 | router, 2 | router, 0 | – |
| `DualLM317BenchSupply` | **pass** | **pass**, 13 | **pass**, 11 | router, 10 | **pass**, 8 | router, 0 | – |
| `SparkFun` | **pass** | router, 2 | router, 3 | router, 1 | router | router, 0 | – |
| `fan` | **pass** | **pass**, 0 | **pass**, 4 | **pass**, 0 | **pass**, 0 | **pass**, 0 | – |
| `motor-driver` | **pass** | **pass**, 0 | **pass**, 2 | **pass**, 0 | router, 0 | router, 0 | **pass**, 0 |
| `solar-charger` | **pass** | copper, 2 | copper, 2 | **pass**, 2 | copper, 0 | – | **pass**, 0 |
| `usb-parallel` | **pass** | – | **pass**, 0 | **pass**, 1 | – | starved, 0 | **pass**, 0 |
| `usb-serial-card` | **pass** | **pass**, 7 | – | – | no place | **pass**, 0 | – |

- **Router, 14.** Each had a legal floorplan. `BB-PWR-8009` and `SparkFun` are nine of them: small, and full,
  with wide tracks. `SparkFun` C had no board after 900 s. On `esp12-breakout` H the floorplan is to blame: both
  headers are hard under the module, with 8 mm of bare board below them.
- **Copper for a current, 3.** `solar-charger`, where the way for 6 A is as narrow as 0.2 to 2.3 mm.
- **A pad with one spoke, 2.** KiCad asks two, and pkidl's model of the fill does not see it.
- **No place, 2**, and there is none. `BB-PWR-8009` H: two headers 7.62 mm apart, 1.8 mm wide and 0.5 mm from each
  edge take 10.42 mm of a board 9.14 mm wide. `usb-serial-card` C: 100.8 mm of pads on an edge of 97.5 mm. Both are
  told by the musts that clash.

Wishes given up on the 36 new outlines: one is typical, 13 the most (`DualLM317BenchSupply` W). Each is in
`results.jsonl` with its line, what it asked and what it got.

**22 of the 28 passed with the first floorplan given to the router.** `esp12-breakout` W, `fan` W, `motor-driver` W,
`solar-charger` S and `DualLM317BenchSupply` H and C took more. For `fan` and `motor-driver` the first was pkidl's own.

## How they look

I looked at a render of each board that passed. A person would accept 23 of the 28. Not these:

- **`esp12-breakout` S.** The headers are at right angles, so it does not go into a breadboard. Both are on the
  grid, which is all that the source says.
- **`usb-serial-card` W.** P2 is 0.78 mm off the pins of P1 it is meant to be in line with. The source has that in
  a comment, and `along=16.5 mm` gives it on one width only.
- **`DualLM317BenchSupply` W, H and C.** The banks of resistors are scattered, and on H one of the two jacks is far
  from the other. They work, and no one would lay them out so.

Of the rest, `solar-charger` S and P leave the lower right empty, and `nextbusclock` H its middle.

## The targets that were held back, 2026-12-26

**17 of 43 passed, 40 %.** That is fewer than half. This is the figure that counts: the targets were made when the
solver was finished, each was compiled once, and nothing was changed after.

| | Passed | With the first floorplan alone | If the nine that the musts rule out count as failed |
|---|---|---|---|
| All | **17 of 43, 40 %** | 12, 28 % | 17 of 52, 33 % |
| Without `qrp-swr-meter` | 17 of 38, 45 % | 12, 32 % | 17 of 47, 36 % |
| The ten old sources | 16 of 32, 50 % | 12, 38 % | 16 of 36, 44 % |
| The three new sources | 1 of 11, 9 % | 0 | 1 of 16, 6 % |
| The new ones without `qrp-swr-meter` | 1 of 6, 17 % | 0 | 1 of 11, 9 % |

W2 is 1.4 by 0.72, H2 is 0.72 by 1.4, S2 is 0.9 both ways, and C2 has a quarter of the shorter side off a corner. A
number is the wishes given up. A dash is a target left out, and `musts` one that the source's musts rule out.

| Source | W2 | H2 | S2 | C2 |
|---|---|---|---|---|
| `esp12-breakout` | no place | musts | **pass**, 3 | **pass**, 0 |
| `nextbusclock` | **pass**, 0 | **pass**, 0 | **pass**, 0 | **pass**, 0 |
| `BB-PWR-8009` | router, 2 | musts | musts | router, 3 |
| `DualLM317BenchSupply` | **pass**, 15 | **pass**, 8 | no place | **pass**, 8 |
| `SparkFun` | no place | **pass**, 5 | router, 6 | no place |
| `fan` | **pass**, 1 | **pass**, 4 | pkidl, 0 | **pass**, 0 |
| `motor-driver` | copper, 2 | **pass**, 2 | copper, 1 | **pass**, 0 |
| `solar-charger` | router | copper, 2 | router | router |
| `usb-parallel` | – | **pass**, 1 | – | no place |
| `usb-serial-card` | no place | – | – | musts |

| Source | W | H | S | C | R | P |
|---|---|---|---|---|---|---|
| `usb2serial` | pkidl, 1 | musts | no place | musts | **pass**, 0 | – |
| `qrp-swr-meter` | language | language | language | language | language | – |
| `rxadc` | musts | no place | musts | musts | router, 0 | router, 0 |

No board gave up a must. The 17 that passed gave up 47 wishes in all, 31 of them on `DualLM317BenchSupply`; eight
gave up none.

### Why they failed

`causes-held-back.json` has the first cause of each of the 26, with the evidence.

- **Placement found nothing, 8.** Two are impossible, and I had not seen it beforehand: on `SparkFun` W2 and C2 the
  standoffs leave 7.63 and 8.39 mm of an edge for a connector of 8.80. They count as failed. The other six are not
  shown to be impossible. Four of those are refused for a drawn outline or a body that has to be on the board or clear
  of a hole, where the pads have room: on `usb2serial` S the outline of the header is 0.34 mm too long for the round
  corners. On `usb-serial-card` W2 and `DualLM317BenchSupply` S2 the search found none, and the two parts it blames do
  fit together.
- **The router, 8.** I looked at the boards, and at a drawing of the first floorplan of the three `solar-charger` that
  had no board after 900 s. The placement is to blame on `SparkFun` S2, `solar-charger` W2 and S2, and partly on
  `BB-PWR-8009` W2. On `SparkFun` S2 the transistor is 15 mm from the fuse it is to be within 8 mm of, and the 2 A
  between them cuts the ground to pieces. `rxadc` had one floorplan in its 900 s.
- **The language cannot say it, 5.** All of `qrp-swr-meter`: parts beneath a meter that stands on posts.
- **Copper for a current, 3.** On `motor-driver` W2 and S2 a phase leaves the driver 0.20 mm wide where 1.5 A needs
  0.308. On `solar-charger` H2 it is 0.2 mm for 6 A, with the coil 23 mm from where it was to be.
- **A fault in pkidl, 2.** Copper 0.20 mm from a hole where KiCad asks 0.25: a pad by the peg hole of another part
  (`fan` S2), and a track by a slot that is on no net (`usb2serial` W).
- Pads and fill come first nowhere. `solar-charger` H2 and `rxadc` P have a pad with one spoke as well.

### How the ones that passed look

I looked at a render of all 17, and would accept 9. Not these:

- **`esp12-breakout` S2.** The headers are at right angles again. The must that was added for this holds each header to
  its edge, and P2 is at its edge standing on end. That one lies down each long edge is still in a comment only.
- **`nextbusclock` W2.** The two digits of one number are 46 mm apart.
- **`DualLM317BenchSupply` W2, H2 and C2.** On W2 the twelve resistors are scattered. On H2 one jack is half way down the
  board from the other. On C2 the power switch is on the far side of the heatsink from the jacks, and a comment has it
  by them.
- **`fan` W2, H2 and C2.** Parts are under the heads of the mounting screws: pads of C9 and C3 are 1.94 mm from the middle of
  a hole, and on C2 a pin of the encoder is at 2.09. The source says nothing of screws. I did not look for this on the
  49 above.

Of the 9, `motor-driver` H2 has the battery's + 2.69 mm from the middle of a hole, `nextbusclock` H2 is bare in its
middle, and `usb2serial` R has none of its connectors' labels printed, for want of room.

### How it was done

- **Left out**, in `left-out-held-back.json`, written before the first compile. Six by the program, as before:
  `usb-parallel` W2 and S2, `usb-serial-card` H2 and S2, and P of `usb2serial` and `qrp-swr-meter`, which have no part of
  those sizes. **Nine more by the musts**, each with its sum: the headers of `rxadc` need 38.26 mm of an edge, say, and
  S has 37.16. In practice such a target counted as failed, so both figures are above. These nine were compiled all the
  same, and none was built.
- The program would have left out `usb-parallel` C2 too, by a sum that is no proof. It stayed in, and failed. The first
  set left out C of the same source by that sum.
- **The corner.** The four are put in order by the holes in the square, and equals in the order the first set used:
  lower right, lower left, upper right, upper left. The second is cut. That is the lower left for nine, and the
  upper right for `usb-parallel`, which has only the two on the right.
- `qrp-swr-meter` has hollow corners, which `retarget.py` had not met: it would have been 1.18 times as wide where 1.25
  is asked, and could not have been cut. `held_back.py` makes these as the document says, and makes W, H, S and C of the
  ten old sources just as `retarget.py` does.
- **Time.** 48 min 34 s for 52 compiles, four at once on 12 cores. Seven ran to 900 s. A container that is no part of this
  took 2 to 5 cores of the machine when I looked. Four boards of the first set compiled again just before took 36 to
  52 s, where they had taken 36 to 97.

## How it works

- **A wish is one thing one statement asks** (`wishes.py`): an edge and the inset from it, a place along it,
  a distance, a side, an order, a pitch, a turn. Each can say how far short of holding it is, for one place or
  for a whole grid of places at once, and where a part would have to be for it to hold.
- **What a place costs** (`floor.py`), in points: two parts in one place and a must that does not hold, 2,000
  and up; a wish given up, 200 and 12 more for each millimetre; then length, crossings and the room missing
  between parts for tracks, which come to a few hundred for a whole board. So a wish is not sold for shorter
  tracks. A distance that a current goes over weighs more: one and the root of the amperes.
- **The best place for a part or a group** is looked for over a grid drawn for that one question. It has the
  places the wishes aim at and those where the group just clears each thing by it, so it is exact where it
  has to be. What is in the way costs and is not forbidden: a part may take a place from another.
- **The search** (`search.py`) takes out what is in trouble and a few parts by it, and puts them back one after
  another. A row goes back whole, at its pitch or closer, turned any way or in two ranks. A part goes with
  those that are by it, or with one of them on another side. Three searches from other starts, one of them
  pkidl's own floorplan, and then the best is carried on. 8,000 places looked for, in all, and a fixed seed.
- **Where pkidl's own floorplan holds everything said, that is taken.**
- **When the router does not finish**, or a current has too little copper, the next floorplan is tried, like
  the one that came nearest (`floorplan.py`). This is the arrow from "no room" back to the floorplan in
  `compiler.md`. From 2 to 16 are tried, fewer the more pads there are. No estimate I tried told which
  floorplan Freerouting would finish: neither a rough router of my own nor crossings and gaps.
- **When there is no place**, parts and musts are left out one at a time for as long as what is left still finds
  none (`clash.py`). That is a search that failed, and not a proof.

## Musts

Must with nothing marked (`strength.py`): `decouple`; `near=/within=` for a part with two nets, on the net of
the pin it is near; the edge of a part with `outward=` or `overhang=`, and that side; the turn of a part that
is read one way up; `align`; `on=` a thing that is fixed; `keepout`, `apart`, `side=` and all rules.

`must(statement, "against")` marks more. It says "never further in than asked" of an edge. `to=` holds a point
to another part and not to the board. The ten sources are in `sources/`, and `sources/marks.diff` is all that
differs. `solar-charger`, `usb-parallel` and `SparkFun` needed none, and are not in the table.

| Source | Marked | Why |
|---|---|---|
| `esp12-breakout` | U1 on the top edge, facing it | Its antenna has to be at the edge |
| `nextbusclock` | The order of the digits | They are read as a number |
| `BB-PWR-8009` | P2 0.3 inch from P1, and both their turns | They straddle a breadboard |
| `DualLM317BenchSupply` | The posts on the front edge, 0.75 inch apart | A double banana plug |
| `fan` | The edge of the fans' row, and of P1 and P2's | Cables come to those edges |
| `motor-driver` | The edge of each header with a cable | The same |
| `usb-serial-card` | All of P1; P2's edge, inset and turn; CON1's edge and turn | A card's bus, and USB |

The headers of `esp12-breakout` are not held to their edges, since they plug down and not out. That is a
choice of mine that S turns on.

## Kinds of need, and a list of them

`kinds.py` has kinds of need that pkidl's statements have no word for: a part opens over an edge, or its row of pins lies along one,
whichever edge there is room at; parts mate with one thing, so are parallel or in line, at a distance, on a grid; two pads are within a
gap; parts are clear of each other; room is kept before a side; screws have room; vias take heat through a pad; names have room.
A source says them with `board.add(...)`, the first few marked with `must()`, and none of the committed sources does.

`needs.py` reads a list of such needs, `needs.toml`, and says it to the same solver as musts, with general rules that are the same for
every board as wishes. It is for the third arm of the trial in `docs/design/is-it-possible.md`, and `bench/needs-guide.md` tells of the
form. The lists of `lists/` are of boards that are no task of that trial.

Each on its own outline on 2026-12-26, beside its committed source. KiCad was not there while they were routed, and checked them after. No
footprint has an error by itself. "Plans" are the floorplans that were given to the router.

| Board | | KiCad's errors | Not connected | Track, mm | Vias | Plans |
|---|---|---|---|---|---|---|
| `nextbusclock` | source | 0 | 0 | 1,110 | 2 | 1 |
| | list | 0 | 0 | 832 | 89 | 1 |
| `BB-PWR-8009` | source | 0 | 0 | 54 | 6 | 1 |
| | list | 1, a pad with one spoke | 0 | 65 | 6 | 17 |
| `usb-parallel` | source | 0 | 0 | 446 | 43 | 1 |
| | list | 0 | 0 | 476 | 53 | 1 |
| `usb-serial-card` | source | 0 | 0 | 1,739 | 114 | 1 |
| | list | 0 | 0 | 1,640 | 105 | 2 |
| `rxadc` | source | 2 | 13, stopped after 1,000 s | 558 | 76 | 1 |
| | list | 0 | 7 | 674 | 40 | 4 |

- So the lists come out about level on whether the board works: three clean of five, where the sources have four. I wrote them after reading the
  sources, once each, and changed none for what came of it. That is no trial.
- Most of the vias of `nextbusclock` stitch ground, which its source pours on one face alone.
- They do not look as tidy. The list of `nextbusclock` lets the digits be 25 mm apart, and a chip stands between them: it did not say what it meant.
- `DualLM317BenchSupply` has no list. Its regulators are screwed to a heatsink that is fixed on the board, each at a point of it, and a list has
  no word for a point.
- Room for names makes a search about twice as long where there are many.
## What is weak

- **It does not know what the router can do.** That is most of what fails. Room between parts is an estimate from
  their pins, and too little of it: parts are put by each other where there is bare board.
- **The result is luck to some extent.** Another seed gives another floorplan, and on a full board of 45 parts from 1
  to 13 wishes given up. The search does not find the fewest.
- **A must that is only in a comment is not held.** Two of the boards above are clean, and of no use.
- A row that has to break falls apart. Two ranks are tried, and nothing else that is tidy.
- `side=` is never given up, so a part does not go to the other face to make room. That is my choice, too.
- The room for labels is kept only in pkidl's own floorplan.
- Placing takes 60 s alone for the 45 parts of `DualLM317BenchSupply`, and less for the others. With several
  floorplans to route a compile goes to its 900 s, and there the clock decides how many are tried. `motor-driver` R
  passed once with 4 s to spare, and did not this time.
- pkidl's build calls the copper of `solar-charger` thin where KiCad's fill then has enough, so its floorplans are
  tried for longer than they need be.

## Commands

```sh
uv run python experiments/floorplan/floorplan.py experiments/floorplan/sources/fan.py INPUTS
uv run python experiments/floorplan/trial.py make              # the targets of retarget.py
uv run python experiments/floorplan/trial.py place all W,H     # places only, and what was given up
uv run python experiments/floorplan/trial.py compile           # four at once, 900 s each
kicad-cli pcb drc --refill-zones --save-board --severity-all --format json \
  -o D/drc.json D/built.kicad_pcb                              # D is build/floorplan/SOURCE/TARGET
uv run python experiments/floorplan/trial.py judge             # results.jsonl, some 20 minutes
```

`INPUTS` is a directory with `circuit.json`, `mechanical.json` and `footprints/`. What the footprints have wrong
by themselves is `bare-drc.json` in `own`, `R` and `P`, made as `experiments/retarget/README.md` says, after
`make`, which deletes what was built. `make`, `compile` and `judge` take a source and targets as well.

The held-back targets are the same with `held_back.py`, which keeps its boards in `build/floorplan-held/`:

```sh
uv run python experiments/floorplan/held_back.py make          # and left-out-held-back.json
uv run python experiments/floorplan/held_back.py compile       # 50 minutes
uv run python experiments/floorplan/held_back.py bare          # then KiCad on each bare.kicad_pcb
uv run python experiments/floorplan/held_back.py judge         # results-held-back.jsonl, 4 minutes
```
