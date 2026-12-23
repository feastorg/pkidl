# The experiment: holding a board by its topology

Written 2026-12-22. It is step 2 of [`compiler.md`](compiler.md). **Status: agreed on 2026-12-22.
It has passed, all parts, on 2026-12-23.**

## The question

Can a real board's topology be held, pours included, and its copper be repaired from it when the
board changes, disturbing little? For plain tracks JITX suggests yes. The rest nobody has shown.

## The boards

| | `solar-charger-revised` | `usb-parallel-revised` |
|---|---|---|
| Parts | 41 | 23 |
| It is mostly | Pour: 98 % of the copper on the front, six nets, 5 and 6 A | Track: 191 of 192 segments on the front |
| The move | `J103`, `J104`, `D103`, `D104` and the left edge in by **1.4 mm** | `P1` and the left edge in by **4 mm** |
| Other parts that may move | 6 | 5 |
| Track that may differ | 0.325 | 0.22 |

The names are the benchmark's, for the finished boards it starts from.

**The moves and the parts were corrected in part 0,** before anything was judged by them. The
first figure for `solar-charger`, four parts at 2.5 mm, rested on parts laid over connectors whose
footprints have no courtyard. With bodies kept apart five have to move at 1.4 mm and six from 1.5
mm, where `D101` finds no place within 30 mm. `usb-parallel` needs four at 4 mm. Both are proven
least (`fewest.py`, at `880aa5f`), and the limit is one more.

**The limit on track for `solar-charger`** cannot be 0.22, which came from the other board. It is
worked out from B's placement, before any copper is drawn: the share that differs if only the
segments that end on a moved pad, or lie under a moved part, are drawn again at the same length,
and 0.04 more. B's placement gives 0.285, so the limit is **0.325**. The same rule would give
0.203 on `usb-parallel`, whose 0.22 stays.

Neither board has a part on the back, and every track on both is 0.2 mm wide. So the experiment
says nothing of those.

## Two ways to pass without the idea

Both were run first, as **controls** (`experiments/topology/README.md`).

1. **Slide the board**: move everything but what is on the right edge. KiCad finds no error, and
   the benchmark counts 0.01 to 0.07 of the track as disturbed, since it forgives a shift that
   most parts share. Here no shift is forgiven, which gives 0.76 and 0.83, and 37 and 19 parts.
   **It is shut out.**
2. **Today's pours**: `pour(around=)` draws an outline round named pads, and KiCad fills it. **It
   is not shut out.** On the moved boards every current that a pour carries keeps its copper. The
   start boards' own pours were made that way, so I tried it on boards laid out without pkidl as
   well, and it was enough there. By the rule agreed beforehand, the simpler thing is used: a pour
   is held by the pads and vias it joins (`compiler.md`).

The benchmark does not see pours at all: with every pour on `solar-charger` deleted it says that
nothing was disturbed. So pours are measured here by the share of each power pour's area that
differs.

## The parts

| | What | It has passed when |
|---|---|---|
| **0. Controls** | The two above, and the measure of pours | Their figures are written here, and the limit on pours in condition 6 is set from them |
| **A. Read** | Read the topology of both boards. Test every gap for room | See below |
| **B. Move, on paper** | Solve the two moves. No copper is drawn | Within the limits on parts moved, with bodies, pads, edges and holes kept apart as the source says. Each other distance given up is listed |
| **C. Make** | Unmoved, with the old copper withheld, make all of it from the topology | Conditions 1 to 5 |
| **D. Change** | The moves of B, with the old board given | Conditions 1 to 6 |
| **E. Add** | On `usb-parallel`, put in a protection chip and its capacitor, `U2` and `C6`, their topology written by hand in the readable form | Conditions 1 to 6, and the time it took to write is noted |

**A has passed when** all of these hold:

- The file reads back the same, and has no coordinates in it.
- No gap is found too full. KiCad passes both boards, so a complaint is a fault in the reading.
- It notices, in copies: two tracks swapped, a track sent round the other side of a part, a pour
  cut in two, and a via that a pour needs taken out. A pour that is only thinned is not another
  topology: `neck.py` finds that.
- It does not cry wolf: the same board filled again, or with a part nudged by 0.05 mm, reads as
  the same.

No code that draws is written before A and B have passed.

**What C has shown, and what not.** All the copper of both boards was made again, in under half a
minute each, from the parts and the topology file alone. That file has more in it than A's did:
signal vias are corners of the triangles. It has no coordinate, but it is close to a drawing. So
this shows that a finished board can be held as a topology, and not that a person or an AI can
write one that works: E is the first test of that. Of four other boards one came out with 150
errors, `usb-serial-card`, where strands jammed though there was room
(`experiments/topology/README.md`).

### What "the same topology" means

Settled on 2026-12-23, when the first tests of A showed where it had been left open.

| | Is it a difference? |
|---|---|
| A track passes a pad, a hole or **another net's signal via** on its other side | Yes |
| It passes a via that only stitches on its other side | No |
| A track on the back passes differently under a part that is on the front alone | No. Nothing of that part is on its layer |
| A signal via slides along its track, past a pad or not | No. It is one end of a strand that is drawn in or let out, and nothing is passed on another side. The sides flipped on the way are told |
| A branch point slides along its net | No, unless the pins of the net are then joined in another order |
| A track winds round the pad it ends on | No |
| **A pour's pads fall into other pieces on one layer**, joined through the other layer or not | Yes. A cut in the ground under a track is less than 1 mm of bare track, so nothing else would find it. Pieces that hold no pad do not count |
| A ground track inside its own pour | No. It is part of the pour |
| A via is lost that carries, which is one whose loss parts two pads | Yes |
| Two nets cross on one layer, in either board | It is no topology. The answer is "different", and the crossing is named |

A board with a net left in two parts can be read, and its file says so. `check` refuses it as
unfinished, which is right.

**What D has shown, and what not.** Both boards pass, with 0.174 and 0.164 of the track disturbed,
and a move of nothing gives the board back byte for byte. Two things are to be known with it:

- The limits on the pours of `R113` were raised by the rule, from 0.04 to 0.09 and from 0.12 to
  0.14, when control 2 was run with `R113` moved. By the older 0.04 the SENSE pour, at 0.048,
  would have failed.
- On `usb-parallel` the ground on the front comes apart in two, joined through the back, and the
  front beside `P1` has none. No condition forbids it, and I would not have drawn it.

`usb-serial-card`, which decides nothing, fails again.

**How E is judged**, set down before anybody wrote anything. Three writers, each by themselves,
have the guide (`experiments/topology/writing.md`), the old board, its picture and its tracks in
words. None has seen the program's code. E has passed if at least two of the three end with a
board that meets the conditions. Every try is counted, and the time to the first board and to the
last.

**E has passed, by two of three.**

| Writer | Versions, boards | To the first board, to the last | Track, parts moved | Copper made in | Conditions |
|---|---|---|---|---|---|
| A | 8, 5 | 4 min, 17 min | 0.116, 1 | 32 s | All |
| B | 3, 2 | 4 min, 13 min | 0.084, 1 | 5 s | **Not 3**: the plan had the front ground part in two, and it stayed whole |
| C | 7, 3 | 3 min, about 20 min | 0.124, 1 | 18 s | All |

The same words gave the same board again, all three times. What was written is in
`experiments/topology/written/`.

What the writers ran into, two or all of them:

- **What is left out may be laid badly.** `+5V` went round the whole board, or round `FB1`, until
  it was said. The first boards passed the conditions and were ugly: the conditions do not see a
  detour.
- **`check` lets through what `put` then refuses**, minutes later.
- **`WRONG` names the clearance, and not the cause.**
- **It says things that are not so**: `C6.1 facing right` where it faces down, and 0.3 mm where a
  stretch is 0.2.
- **There are no words for lettering**, and it lands on pads.

## What the whole of it has shown

- A finished board of two layers can be held as a topology, pours included, in a file with no
  coordinates.
- Its copper can be made again from that, and changed with a sixth of the track disturbed.
- A change can be written in words by somebody who has not seen the program, in under half an
  hour.

What it has not:

- **That this beats an agent with only KiCad files.** The changes here were smaller than the
  benchmark's. Step 5 of `compiler.md` asks that.
- **Crowded boards.** `usb-serial-card` failed C and D, and a crowded addition of my own failed in
  E.
- **A board from nothing.** Every topology here was read from a finished board, and a few lines
  added to it.
- Mixed widths in one net, parts on the back, more than two layers, or many changes one after
  another.
- That the copper is the same every time. It was not, and that is mended (2026-12-23): `hold.py` joined shapes in the
  order of a set, and the repair stopped by the clock. The three written changes now give the same bytes with other hash
  seeds and under load. No second kind of processor has been tried.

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
6. No more parts move than B allows. No more track differs than the table allows, with no shift
   forgiven, and no more of each power pour than `limits.toml` has: what control 2 gave, and 0.04.

0.22 is what the agent with only KiCad files did on `usb-parallel-revised`, in one run and on a
different change. It is a limit for the experiment on that board, and says nothing yet of who
would win.

**The limits are not moved after the part they judge has been run.** On `solar-charger` the judge
takes about six minutes, nearly all of it one ground current in `neck.py`.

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
