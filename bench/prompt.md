# Lay out a circuit board

Place and route the board in this directory, and leave the finished board at
`finished.kicad_pcb`. Make it one an experienced engineer would send to fabrication.

{brief}

## What is here

- `start.kicad_pcb`, `start.kicad_pro`: a KiCad 10 board with its outline, its mounting
  holes, its design rules, and every part beside the outline, not placed.
- `circuit.json`: each part with its value, its footprint and the net each pad is on.
- `mechanical.json`: the outline and the holes.
- `footprints/`: the footprints, as KiCad libraries.

## What it has to be

- Two copper layers. The outline, the holes, the circuit and the footprints as given.
- Every part on the board, on either side, and every connection made.
- No design rule errors in KiCad: {rules}.

A board that fails any of these scores nothing. One that passes is compared with a layout
an engineer made of the same circuit: where the parts are, how power and ground are
carried, how signals run, and whether it can be assembled, read and used.

## What you can use

- `kicad-cli`, and KiCad's `pcbnew` module by `python3`.
- `python`, which is Python 3.13 with numpy and shapely.
- The autorouter Freerouting, which reads a Specctra DSN and writes a session:
  `freerouting -de board.dsn -do board.ses`.

There is no internet.

Nobody will answer questions. Decide, and finish.
