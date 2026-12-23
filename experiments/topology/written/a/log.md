# Log

Begun 10:50:33, 23 Dec 2026.

## mine-1 (board 1, made 10:54:23, kept in v1/)

- Wanted: U2 standing in the two USB lines, pins 1 2 3 to the plug, D- in at 1 and out at 6, D+ in
  at 3 and out at 4. C6 above it. Pin 5 is shut in between the two lines, so it leaves by a via.
- Said by the program: check found nothing wrong; every place "said, and so"; C2 moved 1.75 mm up.
  Judge: all pass. KiCad: no errors, 0 unconnected, warnings only.
- Seen in the picture, not in any figure: the track C2.1 to C6.1 goes all the way round FB1, because
  the filtered +5V was chosen to go between C2 and C6. D- makes a hump between pins 1 and 6, round
  the via of pin 5.
- Did: said where +5V goes (over C2, down between the pads of both capacitors), C6.1 to C2.1 to the
  right of FB1, the via of pin 5 to the right of U2. Supply 0.3 mm and ground 0.4 mm wide.

## mine-2 (no board)

- `right of FB1` without `past` before it: refused by check, with the line and the words. Put `past`.

## mine-3 (board 2)

- Said: every place and strand "said, and so", then 19 lines of WRONG, all about +5V being too near.
  The cause is not in them: C6 was turned round (C6.1 to the right), which I had left open, so +5V
  between the capacitors' pads could only be had by a tour round the whole board (its list of what it
  passes names J1 and R10). check, in its half second, saw nothing. The via right of U2 did fit.
- Did: `must C6.1 facing left`, as FB1.1 is on that side. Nothing else changed.

## mine-4 (board 3)

- Said: no WRONG. But C6 was stood on end (`turned 90, with C6.1 at the bottom`) and `must C6.1 facing
  left` is still told as "said, and so", which I hold to be untrue. `below C2` was GIVEN UP, C2 was
  turned too, and the 5 V of the plug was chosen to go from P1.1 to C6 by a via on the back. +5V winds
  between it all. No judge run: I would not send it.
- Did: `must below C2`, `must C6.2 facing right`, and FB1.1 to C6.1 said to be on the front.

## mine-5 (board 4)

- Said, after 6 s: `there is no place for C6 on the board ... where all of this holds`. But board 1 has
  C6 so: turned 0, C6.1 left, below C2, above U2, near U2.5. With mine-4 it looks as if `facing left`
  for C6 is judged a quarter turn off. The message names all five musts, not the one that kills it.
- Did: `must C6.1 facing FB1.1` instead, which is what I mean anyway.

## mine-6 (board 4)

- Said: the same, no place. So what killed it is `must below C2`, not the facing: as a wish it was met
  on board 1, where C2 made way, and as a must it cannot be. The message does not say so.
- Did: `below C2` a wish again; the turn is pinned by both ends: C6.1 facing FB1.1, C6.2 facing U1.14.

## mine-7 (board 4)

- Said: no WRONG, all "said, and so"; places are now as I want them. But +5V to U1.20 passes C6.2,
  C6.1 and U1.14 twice in its list, with P1 and FB1 in between: it makes a whole turn round FB1.
- Why: C2 moved up, and the branch of +5V, whose place I cannot say, now lies below C2, not above it.
  So my "between the pads of C2" starts from the wrong side. My fault, and nothing warned of the loop.
- Did: left the C2 clause out of that track; only between C6.2 and C6.1.

## mine-8 (board 5)

- Said: all "said, and so", no WRONG, nothing let go, 78 s. Judge: conditions 1, 2, 5, 6 pass. KiCad:
  0 errors, 0 unconnected, 47 warnings (25 of the footprint library, 22 of the silkscreen).
- Seen: D- and D+ run straight through U2, no hump; C2, C6, FB1.1 joined in one short piece; ground
  via beside pin 2; pin 5 to C6 by two vias under D-. D- has 0.85 mm without ground (limit 1).
- Left: names C1, C5, U2, C6 and the text USB lie on pads or on each other. No word for that.
- `0.3 mm` on U2.5 to C6.1 held only before the first via; after the second it is 0.2 mm.
- I stop here: this is the board I would send, once the names are moved by hand.
Wed 23 Dec 2026 11:08:09 AM EST
