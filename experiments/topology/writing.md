# Writing a change to a board

You have a finished board and want parts and connections in it. You write what you want in a text
file. You say where a part goes and which way a track runs by what is next to it, and never by a
coordinate. What you leave out is chosen for you, and you are told what was.

```sh
W="uv run python experiments/topology/write.py"
$W picture BOARD -o board.svg                  # the board with pad numbers and via names on it
$W show BOARD                                  # every track, a line for each
$W around BOARD U1.7                           # the gaps about a pad, a part or a via
$W check BOARD my.change --footprints FOLDER   # what is wrong with the file, in seconds
$W put BOARD my.change --footprints FOLDER -o NEW.kicad_pcb     # a minute or three
```

## The file

One statement to a line, in any order. `#` begins a comment.

| Line | It says |
|---|---|
| `part R20, 1k, Resistors_SMD:R_0805: 1 /TX, 2 /TX_OUT` | A new part: its name, value and footprint, and the net of every pad. A pad that stays open is `3 nothing` |
| `pad P5.2: /TX_OUT` | A pad that is there goes over to another net. Tracks from it to pads that stay on the old net are taken out |
| `take out /TX: U1.7 to P5.2` | A track goes. Write its ends as `show` does |
| `place R20: near P5.2 within 6 mm, must below P5` | Where a new part goes |
| `/TX: U1.7 to R20.1, front, past C3 on its left` | A connection. If there is a track between those ends, it is laid anew |

**Places** are separated by commas: `near X`, `near X within 3 mm`, `near X at least 2 mm`; `between X
and Y`; `left of X`, `right of X`, `above X`, `below X`, for all of the part; `R20.2 facing up` (or `down`,
`left`, `right`) for the pad that is to be on that side; `R20.2 facing P5.2` for the pad that is to be
nearest to something. Distances are from pad to pad, of the same net if there is one. X is a part or a
pad. With `must` before it a place is never given up. Without, it is wished for, and may be. Up to
five of the parts that are there may be moved, if there is no other way.

**A connection** is `NET: A to B`, then in order:

- **Its ends.** A is a pad (`U1.7`). B is a pad, `any` (whatever of the net is nearest), `the track U1.7
  to P5.2` (it joins that), a via by its name, or `the pour`.
- **Its layer**, `front` or `back`, and its width, `0.3 mm`, if that matters.
- **What it passes**, after `past`, in the order that it comes to them, separated by `;`.
- **A via**, where it changes its layer: `front, past ..., via, back, past ...`. It may have a place:
  `via left of U1`, `via near C3 within 2 mm`. To the ground on the back: `GND: C5.2 to the pour,
  front, via below C5`. A new pad on the ground gets such a via without being asked.

With no layer and no via said, both are chosen. With a layer and no via, it stays on that layer.

## Sides

**Left and right are the track's own, as you go from A to B**, on both layers as seen from the front.
A track that goes up the picture with C3 to the left of it has `C3 on its left`. Turn A and B round
and it is on its right. If you would rather think of the picture:

- `above C3`, `below C3`, `left of C3`, `right of C3`: which side of C3 the track goes by.
- `between C3 and U1.4`: through that gap.

Say only what matters to you, and say it of what is next to the track: something that has another
thing in between is not passed. A part's name stands for any of its pads. `the edge` is the edge of
the board. Tracks are not named: nothing may cross them, and so the pads settle on which side of
them you are. Stitching vias are not named either. They make way.

## Reading `show` and `around`

`USB: J1.3 to U1.5, front, 0.2 mm, past C2.1 on its left; C2.2 on its right` goes between the pads of
C2. A line of `show` can be copied into your file. It is complete, and yours need not be. `NET:via:A+B`
is the via of NET that leads to the pads A and B, and `NET:branch:A+B+C` is where three tracks meet. A `~2`
at the end is the second with that name. `far.1` is a point off the board: nothing is on that side.

`around` has a line for each gap: `C3.1 to U1.4: 1.39 mm, down; through it, from C3.1: /SCL (U1.8 to
R4.2); room for 1 more`. U1.4 is below C3.1, one track is between, and another of 0.2 mm fits.

## What you are told

`put` prints each place and strand with `said`, `chosen` or `GIVEN UP` before it, and every track there
was that had to be drawn again. Read the chosen ones: what you do not like, say. It is also beside
the new board, as `NEW-chosen.txt`.

| It says | Do |
|---|---|
| `there is nothing called ...`, `has no strand from ...` | Take a name from what it offers, or from `show` |
| `that way it has to cross /SCL from ..., between A, B and C` | Go round the end of that track, or under it: `via, back` before it and `via, front` after |
| `there is too little room: A to B has 0.53 mm and needs 0.60, for ...` | Send one of those another way. A part that you place may be what makes the gap narrow |
| `'above C3' is so of no way from ...` | Something is in between, or the hand is wrong. Look with `around C3` |
| `... does not come in that order` | Take the order that it gives |
| `there is no place for R20` | Take a `must` off, or give it more distance |
| `WRONG` after a board was made | The board is not to be used. Most often it is too tight there |

## One that works

On `motor-driver`, a resistor goes into the line from the chip's pin 31 to the header P5. `around
IC1.31` shows that the front is full above the chip, so the track dives where the old one did, below the pin:

```
part R20, 1k, Resistors_SMD:R_0805_HandSoldering: 1 /USART_TX, 2 /TX_OUT
pad P5.2: /TX_OUT
place R20: near P5.2 within 6 mm, must below P5
/USART_TX: IC1.31 to R20.1, front, via below IC1.31, back, via, front
```

Nothing is said of `/TX_OUT`, nor of where the second via is. `put` tells of it so, among more:

```
said, and so: must below P5
said: /USART_TX: a new via to IC1.31, front, 0.2 mm
said: /USART_TX: a new via to a new via, back, 0.2 mm
chosen: /TX_OUT: a new via to P5.2, back, 0.2 mm
chosen: /RESET: /RESET:via:C10.1+IC1.29+R2.1 to C10.1, front, passes R20.2 on its right
```

Have KiCad fill and check the new board before you trust it: `kicad-cli pcb drc --refill-zones --save-board
--severity-all --format json -o NEW-drc.json NEW.kicad_pcb`.
