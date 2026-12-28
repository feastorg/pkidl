# Revise a circuit board

The board in this directory is finished and has been reviewed. Now it has to change. Make
the changes, and leave the finished board at `finished.kicad_pcb`. Make it one an
experienced engineer would send to fabrication.

## The board as it is

{brief}

## The changes

{changes}

Where these and the board as it is differ, the changes hold. What they do not touch was
right: leave it as it is, but where it has to make room.

## What is here

- `before.kicad_pcb`, with its project: the finished board as it was before the changes, in
  KiCad 10, placed and routed.
- `start.kicad_pcb`, with its project: the same board updated to the new circuit, as KiCad
  does it, with the new outline drawn. What did not change is where it was, tracks too. A
  part that changed is at the place of the old one, and the new parts are beside the board.
- `circuit.json`: the circuit after the changes: each part with its value, its footprint
  and the net each pad is on.
- `mechanical.json`: the outline and the holes after the changes.
- `footprints/`: the footprints after the changes, as KiCad libraries.

## What it has to be

- Two copper layers. The outline, the holes, the circuit and the footprints as given.
- Every part on the board, on either side, and every connection made.
- No design rule errors in KiCad: {rules}.
- Copper for each current above, at its narrowest place: {widths}. That is what
  warms by 20 °C over the board in 1 oz (0.035 mm) copper. All the copper between the two
  ends is counted, on both layers: tracks, pours, and each via by the length round its hole.

A board that fails any but the last scores nothing, and one with too little copper for a
current comes after one with enough. Then it is reviewed as a new revision is: how much was
moved or drawn again without need, whether each change was made well, and whether the board
is as good as it was where it did not have to change.
