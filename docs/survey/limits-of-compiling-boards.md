# Survey: can a board be compiled at all?

Surveyed 2026-12-26 for `docs/design/is-it-possible.md`. A linked source was opened, unless it is marked.
**[unverified]** is a claim whose source I did not open. **[inference]** is my own step. **[measured]** is my own
count, by the scripts in `experiments/limits/`.

## In short

- **I found no reason in principle.** The problems are hard in the worst case, and boards of this size are far from it.
- **Getting a small board connected needs very little said.** One program, with five rules and no word about any
  board, connected 9 of 17 corpus boards on their own outlines, and 13 of 17 on twice the area. One of the 9 and two of
  the 13 had run out of time while being tidied, and left no finished board. The rules go by reference letters and net names.
- **What comes out is mostly not a board I would make**: one of the eight I looked at. What was wrong is in no circuit file:
  which way a plug faces, how far apart two posts are, what current flows.
- **The finished layout does not follow from the circuit, and does not need to.** Many others do as well by any
  measure I have.
- Area buys completion, and layers may. Neither buys the missing facts.

## A. How hard it is

### In principle

- Placement, layering and most routing problems are NP-hard ([Sahni and others][sahni], a review with proofs). So is
  finding [the fewest layers for a set of wires][manhat].
- For boards in particular, [a 2007 overview][zib] says that even showing that a routing exists is NP-complete. A router that
  fails has therefore not shown that there is none.
- It also says that a *feasible* placement is generally easy to find, and that simple methods often work well.

That is the worst case as size grows, and says nothing against 50 parts **[inference]**. A chip is as hard in theory, and is compiled daily.

### In practice, at the size of real boards

| Step | State | Evidence |
|---|---|---|
| The best placement, proved | Not solved beyond a few tens of blocks | 27 rectangles, by [Funke and others, 2016][funke] **[unverified]**. For 33 and 49 blocks "far beyond the realms of possibility", as [a later paper][ami] reports them |
| A good placement by wire length | Solved for groups of parts | [Cypress][cypress]: ten groups of 41 to 476 parts, all then fully routed on two layers, with 54 % less estimated wire than the human layouts. They are parts of boards, with no word on heat, plugs or current |
| Routing, given places | Usual, not sure | [DeepPCB][deep] on its own customers' 32,000 jobs: median 100 % connected, mean 95.6 %. Of four-layer jobs with 201 to 500 connections, 72 % were 95 % done or better. A seller's figures, for connection only |
| Copper, once its topology is given | Mostly solved | `topological-routing.md`. In `docs/design/topology-experiment.md` two boards were made again, and a crowded one jammed |
| Everything a designer would check | Not solved | `automated-layout-and-signoff.md` |

## B. What I measured here

The 17 boards of `corpus/`: 641 parts, 8 to 100 on a board, 14 of two layers and three of four. The finished
layouts were read to be measured only.

### Simple rules hold loosely

`measure.py`. "By chance" is the middle of all the free places the part could have had.

| Part | How many | Middle distance | By chance | Within 3 mm | Within 5 mm |
|---|---|---|---|---|---|
| Capacitor from a chip's pin to ground, to the nearest such pin | 134 | 4.3 mm | 19.6 mm | 33 % | 55 % |
| Crystal, to its chip's pin | 6 | 4.8 mm | 23.3 mm | 1 | 3 |
| Resistor in series, to the nearest pad on its nets | 88 | 2.5 mm | 17.0 mm | 67 % | 91 % |
| Connector, its body to the edge | 71 | 1.1 mm | 2.6 mm | 76 % | 89 % |

All 641 parts lie at a quarter turn. So the rules are real, and are habits and not laws. A quarter of the capacitors are over 10 mm
away: some are bulk capacitors, which the circuit file does not tell from the rest.

### How much of a placement is choice

I told each finished placement part by part, to 1 mm and a quarter turn, and counted the bits.

| What is known | Bits a part |
|---|---|
| Outline and the bodies already down | 12.0 |
| And a rule: short wires to what is down, connectors by the edge | 9.5 |
| The same rule, with each part's nets swapped for those of a like part | 12.0 |
| The rule, with *every other* part in its final place | 6.7, of 10.4 |

- **The circuit, by this rule, gives a fifth of the placement.** The third row is the check: with the wrong nets the
  gain is gone.
- The rule's first choice is within 2 mm of the designer's for 28 % of parts.
- The designer's place is among the good ones: in the middle case the rule likes only 2.7 % of the free places better.
- **What is left is small.** All 641 places come to 762 bytes by the rule, and 37 for the middle board: to 1 mm and a
  quarter turn, with the circuit and outline known, and without which face a part is on. Without the rule it is 959. The files in
  `experiments/floorplan/sources/` pack to between 451 and 1,774 bytes by zlib at level 9, with comments and blank lines out.
  LZMA gives 540 to 1,792. `fan` takes 863, and its places 59.

So a readable source is not shorter than the coordinates, though it also has currents, pours and labels in it. Its worth has to be in
saying what holds and why **[inference]**.

**What this cannot show.** It is the cost of *this* rule: a better one would need fewer bits. Other weights for supply nets gave 9.5 to
9.8, and steps of 4 mm gave 5.8 of 8.0. And it counts what gives back one designer's board, which nobody asks of a
compiler. A bit may be a decision, or a toss of a coin.

### Tracks follow from places, mostly

On 583 nets with no pour the copper laid is 1.11 times the shortest tree of straight lines, in the middle case. Three in
four are under 1.25, and 1.5 % are over 2. Which side of a pad a track passes is not in this figure.

### One source for every board

`generic.py` is a source with no board in it. Connectors go on edges. A capacitor to ground goes by a chip's supply pin,
and a crystal by its chip. Every other part goes by one that shares its smallest net. Ground is poured on both faces. Track and gap are
0.15 mm. The solver of `experiments/floorplan` places, Freerouting routes, and there are ten minutes for each.

| Connected, of 17 | Own outline | Each side by 1.4, area by 1.96 |
|---|---|---|
| Two layers | 9 | 13 |
| As though ground and supplies had planes | 10 | 13 |

The second row takes those nets out of the netlist. That is kind to four layers, for the vias down to the planes are not
drawn. "Connected" is the router's word. Three of the 45 that count were still being tidied up when time ran out.

I had KiCad check the eight finished two-layer boards on their own outlines. **None has anything unconnected.** Seven have no error but those their
footprints or holes bring with them. The eighth, `fan`, has a pad 0.15 mm from a hole where 0.25 is asked.

Then I looked at pictures of the eight. **I would make one as it is**, `usb2serial`. In the others:

- `nextbusclock`: the power jack opens into the board, and the two digits stand at right angles.
- `DualLM317BenchSupply`: the two output posts are 89 mm apart. A double plug needs 0.75 inch.
- `BB-PWR-8009` and `esp12-breakout`: the headers miss the grid of a breadboard. On the second it is by 0.31 mm. In the picture it
  looked right, and I had passed it until I measured.
- `SparkFun`: both of its sockets face along the edge and not out of it.
- `fan`: its cables come to all four edges.
- `SparkFun` and `bldc-gimbal`: amperes go through 0.15 mm tracks.

**Many layouts will do.** On those eight, parts are between 3 and 34 mm from the designer's places in the middle case, and the
shortest wiring is 0.48 to 1.04 times the designer's.

**What this cannot show.** The solver was built with ten of these boards, though not with these rules. The track was 0.2 mm in a trial
of three boards. I stopped a first run that kept running out of time, and gave each board longer and a shorter search. Three boards never
came through: `free-of-charge`, with 100 parts, and `icehat` and `rxadc`, each with a chip of 0.5 mm pitch.

In `one-source-many-boards.md` 17 of 43 passed a harder test, with currents and musts, and with new outlines for 39 of
the 43 (16 passed). The other four had coarser rules or smaller parts. The two agree on what
matters: 8 of those 17 were of no use, and 7 of the 8 here.

## C. What making it easy would cost

### How chips do it

A chip's cells have one height, stand in rows, and are wired above themselves on many layers. And they are given room: the
[OpenROAD tutorial][openroad] starts one design with 20 % of the area used, and raises it to 40 %. The corpus
boards have bodies over 47 % of their area in the middle case, 22 to 91 %.

### A board made so: the Titan, 1988

[Dion's report][dion] is the best evidence I found. A router did all 13 board types of a computer with no failure and no
hand work. After a change of logic the whole board was routed again. That is compiling, of the copper.

| Board | Routing layers | Connections | Wire asked, of the room there is | Result |
|---|---|---|---|---|
| `kdj11` | 2 | 1,184 | 76.7 % | Failed at about 80 % |
| `kdj11` | 4 | 1,184 | 38.4 % | Done in 4.6 minutes |
| `coproc` | 6, and 6 power planes | 5,937 | 40.5 % | Done in 11.3 minutes |

- `kdj11` is a single-board PDP-11 and not a Titan board. The report used it to show the router's limit, so its failure does
  not contradict "no failure" on the 13 Titan boards. The minutes are processor time on a VAX 11/785.
- His rule: automatic routing fails where wire asks for "much more than 50 %" of the room.
- The price: twelve layers on `coproc`, and one grid for everything.
- **Placement was not compiled.** On that board it was done by hand "over a period of months", mostly for timing.

By his measure the corpus boards ask for **2 to 14 %** of two faces, at 0.4 mm for a track and its gap **[measured]**. What fails is local: the way out of a fine chip, a part with no place, a ground that has to stay whole
**[inference]**.

### What it costs on a small board

| To give up | Price | What it buys |
|---|---|---|
| Area, twice as much | Twice the bare board: [OSH Park][osh] charges by the square inch | 9 to 13 of 17 above. Most of the gain is in finding places |
| Two layers | The same again there: $5 a square inch for two, $10 for four | One board of 17 above. More in general: Quilter says that layers [simplify automated layout][quilter] |
| Freedom of parts | A menu of modules | [Gumstix's Geppetto][gep] sold such boards: modules dragged into place, routed by the system, $1,999 to start |

### Would people accept it?

I found no survey. What there is:

- **For.** Quilter tells its users to try [a larger outline, more layers or less clearance][quilter] when nets stay open. People do send
  boards to such services, by DeepPCB's count of jobs.
- **Against.** Under [Hackaday's article for four layers][had], with 44 comments, one reader says "four layer is way easier to route, but I
  seldom can afford the extra cost". Another: "I still regard having to go to 4 layers as a sign of defeat!" Two people.
- Of 1,194 public boards in PCBench 1,064 have two layers (`automated-layout-and-signoff.md`).

My reading: for prototypes and one-off boards many would pay double for the bare board. For a product in a case few could
**[inference]**. Neither would have saved the boards that were clean and of no use.

## Evidence against my own findings

- **"No reason in principle" may be too kind.** My trial shows connection, on boards of up to 73 parts. No board here has fast memory, radio
  layout or a switching supply that was measured. There a place *is* the circuit.
- **The missing facts may not be few.** I saw those that show in a picture. Heat, noise and assembly do not. The list may grow with every board.
- **The reading of the pictures is mine alone.**
- **If five rules do so well, a source may not be needed.** A form with twenty questions might do. I have not tried it.
  Against that: with the same solver and a longer search, the ten older sources all pass on their own outlines, where the five rules
  connected seven of those ten circuits and none was fit to make. The sources were tuned for those boards, so it is no fair trial.

## What I could not get

- The full text of Funke and others, and Maley's thesis on single-layer wiring.
- A maker's price list by layers and quantity. JLCPCB's page has no prices in it.
- Toradex and Cadence on area and layers as cost, and a diyAudio thread on two or four layers: refused.
- Any count of how many outlines are fixed by a case.

## How to run it

From the root of the repository. The last needs Freerouting.

```sh
uv run python experiments/limits/measure.py tell       # the figures of section B, from measure.json
uv run python experiments/limits/measure.py            # measures again, and writes measure.json
uv run python experiments/limits/measure.py sources    # how small the board files pack
uv run python experiments/limits/generic.py run OUT    # the five rules, an hour or two; OUT holds the boards
uv run python experiments/limits/generic.py tell OUT   # counts them again, and writes generic.jsonl
```

## What matters most for "should there be a readable source, and what should it say?"

1. **Hardness is no reason against it.** Boards of tens of parts are small, their wiring asks for 2 to 14 % of the room, and nine of
   17 connect with nothing said of them.
2. **So a source should not spend its lines on what a rule gives.** That a capacitor is near its pin is a default.
3. **It should say what the circuit file cannot.** Which way a plug opens, what mates with what and at what pitch, what is read or
   turned by hand, currents, what is fixed by a case. All seven boards I turned down failed on one of these.
4. **It should not try to fix the layout.** Four fifths of a placement do not follow from the circuit by my rule, and other
   layouts serve as well. What matters should be a must. The rest should be free, or in a file that nobody has to read.
5. **It is no saving in length.** The places of a board are some 40 bytes. A source earns its keep by reasons, by checks and by
   surviving a change, or not at all.
6. **It needs a check for each such fact.** Of the boards that connected, 8 of 17 in one trial and 7 of 8 in the other were of no use, and KiCad does not see why.
   The 15 are layouts of seven circuits, four of them in both trials.
7. **Room should be something one can offer**: "up to so much larger", "four layers if need be".
8. **What would change my mind:** the same facts on a plain form, given to a program or a person with KiCad, doing as well
   as a source. Then the facts are worth having, and the language is not.

[sahni]: https://www.cise.ufl.edu/~sahni/papers/complex.pdf
[manhat]: https://www.cise.ufl.edu/~sahni/papers/manhat.pdf
[zib]: https://www.zib.de/userpage/groetschel/pubnew/paper/abboudgroetschelkoch2008.pdf
[funke]: https://doi.org/10.1016/j.vlsi.2015.07.001
[ami]: https://arxiv.org/pdf/1911.11768
[cypress]: https://www.csl.cornell.edu/~zhiruz/pdfs/cypress-ispd2025.pdf
[deep]: https://deeppcb.com/pcb-autorouter-benchmark-2026/
[openroad]: https://openroad-flow-scripts.readthedocs.io/en/latest/tutorials/FlowTutorial.html
[dion]: https://ftp.mirrorservice.org/sites/www.bitsavers.org/pdf/dec/tech_reports/WRL-88-1.pdf
[osh]: https://oshpark.com/
[quilter]: https://docs.quilter.ai/llms-full.txt
[gep]: https://www.electronicdesign.com/technologies/embedded/article/21795845/game-changing-geppetto-builds-arm-based-systems
[had]: https://hackaday.com/2019/03/27/stuck-designing-two-layer-pcbs-give-four-layers-a-try
