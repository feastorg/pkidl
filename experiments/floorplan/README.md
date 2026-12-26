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
