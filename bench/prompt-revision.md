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

- `start.kicad_pcb`, `start.kicad_pro`: the finished board as it was before the changes, in
  KiCad 10, placed and routed.
- `circuit.json`: the circuit after the changes: each part with its value, its footprint
  and the net each pad is on.
- `mechanical.json`: the outline and the holes after the changes.
- `footprints/`: the footprints after the changes, as KiCad libraries.

## What it has to be

- Two copper layers. The outline, the holes, the circuit and the footprints as given.
- Every part on the board, on either side, and every connection made.
- No design rule errors in KiCad: {rules}.

A board that fails any of these scores nothing. One that passes is reviewed as a new
revision is: whether each change was made well, whether the board is as good as it was
where it did not have to change, and how much was moved or drawn again without need.
