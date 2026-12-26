# Make a circuit board for another target

There is a board for the circuit in this directory, and now it is wanted for another target. Make
the board that is wanted, and leave it finished at `finished.kicad_pcb`. Make it one an experienced
engineer would send to fabrication.

## What the board is for

{brief}

## What is wanted now

{wanted}

## What must be so

{points}

A program checks each of these by the numbers in it, and a person who has only pictures of the
board answers what is marked "by eye".

A word in quotes is printed on the silkscreen, on either face and in any size that can be read,
capitals or not. It may have other words beside it. It is by a pin where it is nearer to that pin
than to any other of the part and no more than 5 mm from it, and by a part where it is no more than
5 mm from it and nearer to it than to any other part the list has a name for. Distances from pin to
pin are the gap between the two pads. A part's body is what its footprint draws of it, on the
fabrication layer or the silkscreen, with its pads. A row of pins is as far in from an edge as its
pins' middles are.

## What is here

- `circuit.json`: the circuit, which has not changed: each part with its value, its footprint and
  the net each pad is on.
- `mechanical.json`: the outline and the holes that are wanted now.
- `footprints/`: the footprints, as KiCad libraries.
{here}

## What it has to be

- Two copper layers. The outline, the holes, the circuit and the footprints as given.
- Every part on the board, on either side, and every connection made.
- No design rule errors in KiCad: {rules}.
  What a footprint has wrong by itself, an outline of it that is malformed or a hole with a ring too
  thin, is let be.
- Copper for each current above, at its narrowest place: {widths}. That is what
  warms by 20 °C over the board in 1 oz (0.035 mm) copper. All the copper between the two
  ends is counted, on both layers: tracks, pours, and each via by the length round its hole.

A board that fails any but the last scores nothing, and one with too little copper for a
current comes after one with enough. Of two that pass, the better is the one that misses fewer
points of the list above. Then they are compared as an engineer would: where the parts are, how
power and ground are carried, how signals run, and whether it can be assembled, read and used.
