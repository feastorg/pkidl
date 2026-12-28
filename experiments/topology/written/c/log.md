# Log
Began 10:50:33. First board made 10:53:42 (put took 150 s).

## mine-1
Wanted: U2 in the pair, 1/2/3 to the plug and 6/5/4 to the chip, D- above and D+ below; ground via
at pin 2; C6 above U2, its 5 V diving under D- to pin 5.
Said: check clean; every place and strand "said, and so"; chose to move C2 up by 3.25 mm; every judge
condition passes; KiCad 0 errors, 0 unconnected.
Did: looked at the picture. The pair is right. C2.1 now reaches the 5 V by a loop all round FB1.2,
because +5V leaves FB1.2 between C2 and C6. Next: send +5V over C2.

## mine-2
Wanted: +5V from FB1.2 to its branch above C2; C2.1 straight down between FB1.2 and C6.2.
Said: check clean, then put after 3 minutes and 6 placements: the branch "is gone with what is taken
out". No board.
Did: a branch cannot be an end of its own relaid track. Take that strand out and go to the pad R2.1.

## mine-3 (second board)
Wanted: the same as mine-2, with the pad R2.1 as the end.
Said: all "said"; C2 moved up as before; "the pour comes apart" on the front about C4.1 and the edge
(the pieces hold together by vias to the back). KiCad 0 errors, 0 unconnected. The judge: condition 5
FAILS by a hair, Net-(C2-Pad1) 1.006 mm without ground, limit 1. All else passes.
Did: C2 is now straight to the plug's 5 V. The dive under D- is longer than it need be (2.1 mm between
its vias): name a tight place for both vias.

## mine-4
Wanted: both vias within 0.3 mm of their pins. In board 3 the one at U2.5 is 0.2 mm off, edge to edge.
Said: "there is no place for its via near U2.5 within 0.3 mm". No board. It does not say how near would do,
nor whether the figure is to the via's edge or its middle.
Did: 0.8 mm for both.

## mine-5
Said: the same message at 0.8 mm. No board. "near a pad" seems not to work for a via at pin 5, where
"right of U2.5" does, on the same spot.
Did: "right of U2.5" again for that one; only the other via gets a "near".

## mine-6
Said: "after its via: there is no place for its via near U2.6 within 0.8 mm". No board. By the picture of
board 3 both vias are about 1.2 mm from the middle of their pads, so I take "within" to be from middle
to middle for a via, though the guide says pad to pad. It cannot tell a tight pair from a loose one.
Did: say sides, not distances: the second via right of U2.6, so level with the pin and not above it.

## mine-7 (third board)
Said: all "said"; made in 82 s. KiCad 0 errors, 0 unconnected, 50 warnings. The judge passes every
condition (Net-(C2-Pad1) 0.878 mm, USB_D- 0.666 mm without ground, limit 1).
Left as it is: part names print over pads (C1 and C5 on U2, FB1 on C2, USB on C6) and U2's name lies on U2: the
form has no word for lettering. The front pour is in two pieces, joined through the back.
Kept.
Wed 23 Dec 2026 11:10:29 AM EST
