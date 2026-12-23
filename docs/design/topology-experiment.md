# The experiment: holding a board by its topology

Written 2026-12-22. It is step 2 of [`compiler.md`](compiler.md). **Status: agreed on 2026-12-22, and begun with part 0.**

## The question

Can a real board's topology be held, pours included, and its copper be repaired from it when the
board changes, disturbing little? For plain tracks JITX suggests yes. The rest nobody has shown.

## The boards

| | `solar-charger-revised` | `usb-parallel-revised` |
|---|---|---|
| Parts | 41 | 23 |
| It is mostly | Pour: 98 % of the copper on the front, six nets, 5 and 6 A | Track: 191 of 192 segments on the front |
| The move | `J103`, `J104`, `D103`, `D104` and the left edge in by **2.5 mm** | `P1` and the left edge in by **4 mm** |
| Other parts that may move | 4 | 5 |

The names are the benchmark's, for the finished boards it starts from. The moves were tried on
paper beforehand. On `solar-charger` 4 mm needs six other parts, and a placement was found for
four at 2.5 mm. On `usb-parallel` `FB1`, `C1`, `C2` and `C5` have to move, and a fifth, `C4`, lets
`C5` stay 3.1 mm from `U1` and not 5.9.

Neither board has a part on the back, and every track on both is 0.2 mm wide. So the experiment
says nothing of those.

## Two ways to pass without the idea

Both have to be shut out, so both are run first, as **controls**.

1. **Slide the board.** Move everything by 4 mm but what is on the right edge. KiCad finds no
   error, and the benchmark counts 0.015 and 0.072 of the track as disturbed, since it forgives a
   shift that most parts share (`differences`, `bench/bench.py`). Here no shift is forgiven
   (`shifted=False`), which gives 0.871 and 0.831.
2. **Today's pours.** `pour(around=)` draws a hull round named pads and lets KiCad fill it. If
   that passes C and D as well as regions do, regions are not needed, and the simpler thing is
   used.

The benchmark does not see pours at all: with every pour on `solar-charger` deleted it says that
nothing was disturbed. So pours are measured here by the share of each power pour's area that
differs.

## The parts

| | What | It has passed when |
|---|---|---|
| **0. Controls** | The two above, and the measure of pours | Their figures are written here, and the limit on pours in condition 6 is set from them |
| **A. Read** | Read the topology of both boards. Test every gap for room and every region for its flow | See below |
| **B. Move, on paper** | Solve the two moves. No copper is drawn | Within the limits on parts moved, with every distance in the source kept |
| **C. Make** | Unmoved, with the old copper withheld, make all of it from the topology | Conditions 1 to 5 |
| **D. Change** | The moves of B, with the old board given | Conditions 1 to 6 |
| **E. Add** | On `usb-parallel`, put in a protection chip and its capacitor, `U2` and `C6`, their topology written by hand in the readable form | Conditions 1 to 6, and the time it took to write is noted |

**A has passed when** all of these hold:

- The file reads back the same, and has no coordinates in it.
- No gap is found too full and no region too thin. KiCad and `neck.py` pass both boards, so a
  complaint is a fault in the reading.
- It notices, in copies: two tracks swapped, a pour slit, and a via that carries current taken
  out.
- It does not cry wolf: the same board filled again, or with a part nudged by 0.05 mm, reads as
  the same.

**A on `solar-charger` is the test of the least certain idea**, which is how a pour is held. It
comes straight after the controls, and no code that draws is written before it and B have passed.

## The conditions

1. KiCad finds no error that the footprints do not have by themselves, and nothing unconnected.
2. Each current has the copper it needs, by `neck.py`. On `usb-parallel` this says little, since
   0.05 mm is enough there.
3. The topology read back is the one it was made from. Each change is listed, with the full gap or
   the loop that forced it.
4. The copper is made in under a minute, with no autorouter in it. KiCad and the checks are not
   counted.
5. Outside the clearances of pads and vias, no signal has 1 mm more of track without ground on the
   other layer than it had.
6. No more parts move than B allows. At most 0.22 of the track differs, with no shift forgiven,
   and at most the share of each power pour that part 0 sets.

0.22 is what the agent with only KiCad files did on `usb-parallel-revised`, in one run and on a
different change. It is a limit for the experiment, and says nothing yet of who would win.

**The limits are not moved after the part they judge has been run.**

## What follows

- **A or C fails:** the idea is wrong as it stands. I stop, and write down why.
- **B or D fails:** it may be only the limit that is wrong. I write down which, before anything is
  tried again.
- It has failed, whatever the figures, if copper had to be drawn by hand, the router called, or a
  case written for one board.
- **All pass:** two small boards of two layers can be repaired after one change. It does not show
  that this beats an agent, that it works with tracks of many widths, that a board stays tidy
  after ten changes, or that anyone wants it. The next steps are for those.
- **If part A outgrows 500 lines by much,** the estimates in `compiler.md` are wrong, and are made
  again before going on.

It is made beside the library and changes nothing in it.
