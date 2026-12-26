# Writing a change to a board

You have a finished board and want it changed: parts in, out or elsewhere, connections, widths, pours.
You write what you want in a text file. You say where a part goes and which way a track runs by what
is next to it, and never by a coordinate. What you leave out is chosen for you, and you are told what was.

```sh
W="uv run python experiments/topology/write.py"
$W picture BOARD -o board.svg                  # the board with pad numbers and via names on it
$W show BOARD                                  # every track, a line for each
$W around BOARD U1.7                           # the gaps about a pad, a part or a via
$W check BOARD my.change --footprints FOLDER   # places and ways on paper: under half a minute
$W put BOARD my.change --footprints FOLDER -o NEW.kicad_pcb     # with the copper: one to three minutes
```

## The file

One statement to a line, in any order. `#` begins a comment.

| Line | It says |
|---|---|
| `part R20, 1k, Resistors_SMD:R_0805: 1 /TX, 2 /TX_OUT` | A new part: its name, value and footprint, and the net of every pad. A pad that stays open is `3 nothing` |
| `exchange D3, BAT54, SOT-23: 1 /IN, 2 nothing, 3 /OUT` | Another part in the place of one that is there. It stands as near to there as it can, unless `place` says more, at the same edge and as far over it if it was at one, and its tracks and pours are joined to its new pads |
| `remove R7, D2` | Parts go, with the ends of tracks that only they had. What they joined stays joined |
| `place R20: near P5.2 within 6 mm, must below P5` | Where a part goes, a new one or one that is there |
| `edge left: moved 4 mm right, with P1 MH1 MH2` | An edge moves, with that half of the outline and the parts and holes named. What is then in the way moves too |
| `pad P5.2: /TX_OUT` | A pad that is there goes over to another net |
| `take out /TX: U1.7 to P5.2` | A track goes. Write its ends as `show` does. `take out /TX` is all of the net's, and it is laid anew |
| `/TX: U1.7 to R20.1, front, past C3 on its left` | A connection. If there is a track between those ends, it is laid anew |
| `+5V: C6.1 to U1.4, 0.8 mm` | With only a width, a track that is there gets wider where it is. `+5V: all, 0.8 mm` is every track of the net |
| `flow P1, FB1, U1.4: 1.5 A` | All that the current goes through, by way of those parts or pads, gets the width that it needs in 35 µm copper for 20 degrees. `, 10 degrees` asks for less warmth |
| `pour +5V, front: C6.1 FB1.1 P1.1` | A pour round those pads, in place of one that had any of them. `pour +5V, front: with C6.1, without C2.1` changes the one there is; `take out pour +5V, front` |
| `label R20: right of R20` | Where a name goes: near, above, below, left of or right of something; or `nowhere`. A text of the board is `label "USB": above P1` |

**Places** are separated by commas: `near X`, `near X within 3 mm`, `near X at least 2 mm`; `between X
and Y`; `left of X`, `right of X`, `above X`, `below X`, for all of the part; `R20.2 facing up` (or `down`,
`left`, `right`) for a pad that is to be on that side, with others further back; `R20.2 facing P5.2`; `moved 2
mm left 1 mm up`; `turned 90`, anticlockwise; `where it was within 1 mm`. X is a part or a pad. **Distances are
from the middle of a pad to the middle of a pad**, of the same net if there is one, and to the middle of a via.
Up to five small parts may be moved to make way. Connectors never are.

**At an edge:** `place J4: against the left edge`, and then `, inset 2 mm` or `, over it by 1.5 mm`; `in the middle of it` or
`level with U1.7` for where along it. It is the body that is measured, by the footprint's drawing or else its courtyard. Copper
keeps the board's distance whatever is said. `J4 facing the left edge` is its front: a line that the footprint marks as the
board's edge, or the side where its body goes well past its pads. You are told by which. If neither says, turn it by a
pad: `J4.1 facing right`. With no way round said, a front that is known goes outward.

**`must`** before a place, a width or a `flow` means: so, or no board. Without it, it is wished for, and if it
cannot be you are told `GIVEN UP`.

**A connection** is `NET: A to B`, then in order:

- **Its ends.** A is a pad (`U1.7`). B is a pad, `any` (whatever of the net is nearest), `the track U1.7
  to P5.2` (it joins that), a via by its name, or `the pour`.
- **Its layer**, `front` or `back`, and its width, `0.3 mm`, which holds until another is said.
- **What it passes**, after `past`, in the order that it comes to them, separated by `;`.
- **A via**, where it changes its layer: `front, past ..., via, back, past ...`. It may have a place:
  `via left of U1`, `via near C3 within 2 mm`. To the ground on the back: `GND: C5.2 to the pour,
  front, via below C5`. A new pad on the ground gets such a via without being asked.

With no layer and no via said, both are chosen. A wide track gets narrower by itself at a pin too fine for it.
If it fits nowhere it becomes a pour, and else as wide as there is room for; you are told of each.

## Sides

**Left and right are the track's own, as you go from A to B**, on both layers as seen from the front.
Turn A and B round and they change. If you would rather think of the picture: `above C3`, `below C3`, `left of
C3`, `right of C3` is which side of C3 the track goes by, and `between C3 and U1.4` is through that gap.

Say only what matters, and of what is next to the track: something that has another thing in between is not
passed. A part's name stands for any of its pads. `the edge` is the edge of the board. Tracks and stitching
vias are not named: nothing may cross a track, and such vias make way.

## Reading `show` and `around`

`USB: J1.3 to U1.5, front, 0.2 mm, past C2.1 on its left; C2.2 on its right` goes between the pads of
C2. Such a line can be copied into your file. It is complete, and yours need not be. `NET:via:A+B` is the via
of NET that leads to the pads A and B, `NET:branch:A+B+C` is where three tracks meet, and `NET:neck:A+B` where one
changes its width. `~2` at the end is the second with that name. `far.1` is a point off the board.

`around` has a line for each gap: `C3.1 to U1.4: 1.39 mm, down; through it, from C3.1: /SCL (U1.8 to
R4.2); room for 1 more`. U1.4 is below C3.1, one track is between, and another of 0.2 mm fits.

## What you are told

All of it is measured on the board that was made. Each place and strand has `said`, `chosen` or `GIVEN UP`
before it. **Read the chosen ones, and each `LONG`**, which is much longer than it would be if the tracks named with
it were not in its way: what you do not like, say. It is also beside the new board, as `NEW-chosen.txt`. With `WRONG`
there is no board, only `NEW-wrong.kicad_pcb` to look at.

| It says | Do |
|---|---|
| `there is nothing called ...`, `has no strand from ...` | Take a name from what it offers, or from `show` |
| `that way it has to cross /SCL from ..., between A, B and C` | Go round the end of that track, or under it: `via, back` before it and `via, front` after |
| `there is too little room: A to B has 0.53 mm and needs 0.60, for ...` | Send one of those another way. A part that you place may be what makes the gap narrow |
| `'above C3' is so of no way from ...` | Something is in between, or the hand is wrong. Look with `around C3` |
| `there is no place for R20 ... Without 'must below C2' there is one` | Take that `must` off, or give it more distance |
| `there is no place for its via ...: the nearest is 1.15 mm off` | Ask for that, or say a side in place of a distance |
| `WRONG: ... between C6.1 and U2.5 there are 0.9 mm, and ... need 1.0` | Do as it says: place the part of that line further off, or send one of the tracks elsewhere |

## One that works

On `motor-driver`, a resistor goes into the line from the chip's pin 31 to the header P5. `around
IC1.31` shows that the front is full above the chip, so the track dives where the old one did, below the pin:

```
part R20, 1k, Resistors_SMD:R_0805_HandSoldering: 1 /USART_TX, 2 /TX_OUT
pad P5.2: /TX_OUT
place R20: near P5.2 within 6 mm, must below P5
/USART_TX: IC1.31 to R20.1, front, via below IC1.31, back, via, front
```

Nothing is said of `/TX_OUT`, nor of where the second via is. `put` tells of both.

Have KiCad fill and check the new board before you trust it: `kicad-cli pcb drc --refill-zones --save-board
--severity-all --format json -o NEW-drc.json NEW.kicad_pcb`.
