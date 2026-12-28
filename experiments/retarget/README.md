# One source, many boards: what came of it

[The question, the targets and what counts](../../docs/design/one-source-many-boards.md) were fixed
before any of this was run, on 2026-12-26. **13 of 49 targets passed, 27 %.** That is fewer than half:
these sources describe one board each. On a new outline (W, H, S, C) it is 5 of 36, 14 %. With
coarser rules or smaller parts on the source's own outline it is 8 of 13.

| Source | own | W | H | S | C | R | P |
|---|---|---|---|---|---|---|---|
| `esp12-breakout` | **pass**, 6 s | number, 0 s | no place, 0 s | no place, 0 s | **pass**, 14 s | **pass**, 6 s | **pass**, 6 s |
| `nextbusclock` | **pass**, 49 s | **pass**, 39 s | no place, 6 s | no place, 4 s | no place, 16 s | **pass**, 41 s | – |
| `BB-PWR-8009` | **pass**, 6 s | number, 0 s | number, 0 s | number, 0 s | number, 0 s | router, 24 s | – |
| `DualLM317BenchSupply` | **pass**, 41 s | number, 8 s | number, 7 s | number, 6 s | number, 4 s | router, 78 s | – |
| `SparkFun` | **pass**, 593 s | number, 1 s | number, 1 s | number, 1 s | number, 1 s | router, 211 s | – |
| `fan` | **pass**, 49 s | **pass**, 60 s | no place, 0 s | no place, 1 s | no place, 1 s | **pass**, 44 s | – |
| `motor-driver` | **pass**, 124 s | router, 352 s | number, 2 s | **pass**, 143 s | router, 472 s | router, 599 s | **pass**, 165 s |
| `solar-charger` | **pass**, 155 s | number, 3 s | no place, 1 s | no place, 1 s | copper, 158 s | – | **pass**, 135 s |
| `usb-parallel` | **pass**, 59 s | – | **pass**, 28 s | pkidl, 1 s | – | pkidl, 45 s | **pass**, 41 s |
| `usb-serial-card` | **pass**, 265 s | no place, 5 s | – | – | no place, 4 s | **pass**, 402 s | – |

`own` is the source's own board with no kept layout: all ten compile and pass, and it is not counted.
A dash is a target left out beforehand. The times are of one compile with up to four others beside it,
on 12 cores. None ran out of its 15 minutes.

## Why they failed

| Cause | Targets | In the table |
|---|---|---|
| The source has a number for its own outline | 15 | number |
| Placement found nothing | 12 | no place |
| The router could not finish | 6 | router |
| A fault in pkidl | 2 | pkidl |
| The copper for a current | 1 | copper |
| Placement found something poor | 0 | |

28 of the 36 failures are refused by pkidl before a track is laid, in 16 s or less, each with the
lines at fault. `causes.json` has the evidence for each. Which cause comes first is my judgement:
many a target that was stopped by a number has other statements that do not hold on it either.

- **Number.** `at=` is the commonest: all eight of `BB-PWR-8009` and `DualLM317BenchSupply`, and three of
  `SparkFun`'s four. The rest are `inset=` and `along=` that suit one width or height.
- **No place.** Some have none: a row of 41.2 mm on an edge of 36.7. In others there is one, and the
  solver does not find it. `fan` C holds with SW1 at `along=` 0.38 to 0.42, and `nextbusclock` S with IC1 at
  0.44 or 0.48. A part that is only `against=` an edge was not slid along it.
- **Router.** Four of the six are coarser rules. `motor-driver` C also has three tracks 0.20 to 0.21 mm from
  a hole where KiCad asks 0.25.
- **pkidl.** On `usb-parallel` S, `overhang=True` puts P1 further out than its copper may go by a rounded
  corner, and it is then refused; 8.38 mm holds. On R, a ground pad has one spoke where KiCad asks two.
- **Copper.** On `solar-charger` C, ground from J104 to the lower transistors has a neck of 2.34 mm where
  6 A needs 3.42. The build said it was thin.

## How they look

I looked at renders of the eight boards that were built and failed, at a drawing of where the parts
were for each of the 28 that were refused, and at renders of 10 of the 13 that passed: all but R of
`esp12-breakout`, `nextbusclock` and `fan`.

The ones that pass are boards a person would mostly accept. Connectors face out, capacitors are by
their pins and rows are straight. Most look so because they are nearly the source's own layout: only
`nextbusclock` W, `fan` W and `usb-parallel` H had to spread over a really different shape. What I
would send back:

- `solar-charger` P: the right third is empty but for one connector, whose tracks cross it.
- `esp12-breakout` P: the track of VCC cuts the ground pour across the back.
- `nextbusclock` W: the two digits are some 42 mm apart, for the row spreads over the width there is.
- `usb-parallel` H: the parts are in the middle, with bare board above and below them.

## Left out beforehand

11 of 60, written to `left-out.json` before the first compile:

- **P**, six sources: `nextbusclock`, `BB-PWR-8009`, `DualLM317BenchSupply`, `SparkFun`, `fan` and
  `usb-serial-card` have no resistor or capacitor in 0805 or 1206, so it would be the board it is. No
  size was missing for the other four: the footprints are from other corpus boards.
- **`solar-charger` R**: no track 0.25 mm wide leaves six pins of U101 with 0.25 mm to the pads beside them.
- **`usb-serial-card` H and S**: P1's pads are 100.8 mm long, and the board is 83.3 and 98.9 mm.
- **`usb-parallel` W and C**: J1 hangs over an edge, its pads take 50.8 mm along it, and no edge is so long.

## What could not be done as written

- **The build had no KiCad.** Where `kicad-cli` is there, pkidl asks it about the pours while it
  routes, and mends what it finds. A build could not reach it here, and pkidl's own model answered.
  KiCad judged every finished board. With it in the build `usb-parallel` R might have passed.
- **A hole in the corner that is cut off (C).** The document does not say where it goes. I had it go with
  its corner, to where the cut comes in to; the other holes stay. That puts a hole among the parts,
  which is at least part of why `SparkFun`, `fan` and `motor-driver` fail C.
- **A rounded corner** keeps its radius when the outline is scaled.
- **1206.** A tantalum capacitor in a 3216 case is not taken for a 1206 chip.

A pad off the board would have failed a target as well, which the document does not ask. None had one.

**R** changes no source. The board file is run as it is. As a statement of `rules()` is added to its
board, `rules_of` replaces its `track` and its `clearance` with 1.25 times each, and nothing else of it.

## Commands

```sh
uv run python experiments/retarget/retarget.py make     # the inputs, and left-out.json
uv run python experiments/retarget/retarget.py compile  # five at once; one that was tried is not again
```

Then for each target that was built, `D` being `build/retarget/<source>/<target>`:

```sh
kicad-cli pcb drc --refill-zones --save-board --severity-all --format json \
  -o D/drc.json D/built.kicad_pcb
```

What the footprints have wrong by themselves is KiCad's report on the same parts on no copper. It is
wanted for R, for P, and for `own`, whose W, H, S and C have the same parts and rules:

```sh
uv run python experiments/retarget/retarget.py bare <source> <target>
kicad-cli pcb drc --severity-all --format json -o D/bare-drc.json D/bare.kicad_pcb
```

`retarget.py judge` then writes `results.jsonl`, a row for each target, in about seven minutes, with the
cause from `causes.json`, which is put down by hand. A target with no `bare-drc.json` is let no error at
all. `make` starts again from nothing: it deletes the boards that were built.
