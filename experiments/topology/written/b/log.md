# Log
Begun 10:50:32.

## mine-1 (board 1, put 229 s, made 10:55:01)
Wanted: U2 between P1 and U1, pair straight through 1-6 and 3-4; C6 above U2, 5 V to pin 5 by two vias under D-.
Said: `check` found nothing. `put`: WRONG twice, USB_D- too near U2.2 and P1.3; C5.1 to U1.17 let go. FB1 moved and turned.
Cause, read from the chosen lines: the old P1.1 to FB1.1 was redrawn as P1.1 to U2.5 on the front, which shut D- out of its
own way, so D- went back round the plug. C6 stands upright with C6.1 at the bottom although "said, and so: C6.1 facing right".
Did: said the whole 5 V tree (P1.1-C6.1-FB1.1-C2.1) and that D- passes U2.5, U2.4, U1.15 on its right.

## mine-2 (no board, about 7 min)
Said: no place for the via right of U2.5. My doing: if D- passes next to U2.5 there is no via between them.
`check` passed it. The best placement it reports had C6 below U2, against my (not must) wish.
Did: D- only past U1.15; C6 must above U2; vias only "near ... within 2 mm".

## mine-3 (board 2, put 43 s, made 11:03:23)
Said: no WRONG, nothing given up, nothing let go. FB1 moved (1.5, -2.5 mm, turned 90): accepted.
KiCad: 0 errors, 0 unconnected, 47 warnings (25 lib_footprint_issues as before; 22 of silkscreen, 2 before).
Judge: conditions 1, 2, 5, 6 pass. Nearest: USB_D- 0.62 mm without ground (limit 1).
Picture: pair straight through U2, C6 between plug and pin 5, two vias under D-, the second under the body of U2.
Left: "USB", "C1", "C5", "U2", "C6" are printed over pads or parts; the change file has no words for text.
The 0.3 mm asked of C6.1 to FB1.1 is drawn 0.2 mm past the branch to C2.1, though the report says 0.3 mm.
C6 is upright, C6.1 at the bottom, reported "said, and so: C6.1 facing right".
Stopped: electrically I would send it; the legend has to be moved by hand first.
Wed 23 Dec 2026 11:04:34 AM EST
