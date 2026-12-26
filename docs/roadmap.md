# Roadmap

Where pkidl stands, and the next milestones. The charter (`docs/charter.md`) says why;
the board files (`docs/design/board-files.md`) say what the language should look like.

This file is orientation: what is done, what was decided, and the order of what is
next. The work itself is in the issues, and each milestone below names its own. What
is open and belongs to no milestone is in the issue list, not here.

## Done (2026-11-11)

- Charter and prior-art survey (`docs/charter.md`, `docs/survey/`).
- Library at the root, Apache-2.0; the BREAD boards in `spike/` as an outside user,
  GPL-3.0-or-later; the history of the repository `spike/` began in carried in, and
  that repository archived.
- Corpus: 15 public boards in five tiers with `circuit.json` and `mechanical.json`
  (`pkidl.importer`) and a reference scorecard (`just corpus`, the Corpus workflow).
- Board files written first for one board per tier; API style decided: a board added
  to with immutable, order-independent statements, no `remove()`, variants as functions.

## Milestone 1: the T0 board end to end

Done 2026-11-11: the eight steps below are merged, and the T0 board file builds a board
with the circuit's netlist, 0 unconnected, 8 DRC errors beside the reference's 8, all
eight parts placed by a stated relation, in 29 lines (`docs/design/board-files.md`, "As
built, the build", has the scorecard rows and what is open).

**Done when** `corpus/t0/esp12-breakout_ESP12Breakout/board.py`, as written in the board
files, builds a board that `just corpus` scores: the netlist matches `circuit.json`, 0
unconnected, DRC errors no more than the reference's own, every part placed by a stated
relation, and the board file under 30 lines.

In order; each a PR with its tests:

1. **Footprints for corpus boards.** The corpus boards name footprints from KiCad 5
   libraries and project-specific ones that KiCad 10 doesn't ship. The importer writes
   each footprint's definition, put back in library form (origin, no rotation, front
   side, no nets or label positions), into `corpus/<tier>/<board>/footprints/`. A
   footprint is the part's package, an input like a library, not layout (decided
   2026-11-11: this reads the reference for more than the circuit and the outline).
2. **`Board.from_inputs`**: a board from `circuit.json`, `mechanical.json` and those
   footprints; the outline from `mechanical.json`.
3. **Parts, pins and nets as objects**: `board["U1"]`, `board.parts("R1..R5")`,
   `u1.pin_on(net)`, `r.signal_net`, `board.rails(...)`, `board.name_nets(...)`; typed
   selectors with string shorthand.
4. **The intent model**: statements as immutable values recording their source line;
   `board.place`/`board.add` return them; solved together at build; conflicts reported
   with both lines.
5. **Placement v1**: against an edge with inset, between parts, near a pin within a
   distance, grid alignment, facing; parts left free or over-constrained reported.
6. **Part annotations**: the format, and the ESP-12E's antenna area; `keepout(area)`.
7. **Routing in pkidl**: the staged routing in `spike/` (power, signals, crossings,
   planes) moved behind a router interface, Freerouting the first backend.
8. **Build and score**: `board.build(dir)` writes the KiCad files; `just corpus` builds
   every `board.py` and scores it beside its reference.

## Milestone 2: T2, blocks

fan_controller: blocks as functions, rows, decoupling from the circuit. The other T0
and T2 boards follow it, each with its own board file, and are not part of what done
means here.

**Done when** `corpus/t2/fan_controller_fan_controller/board.py` builds a board that
`just corpus` scores: the netlist matches `circuit.json`, 0 unconnected, DRC errors no
more than the reference's own, every one of its 49 parts placed by a stated relation,
and the four fan channels placed by one block function.

How long the board file is goes in the scorecard and is not a bar to pass. A line
that says which capacitor goes to which pin is worth more than its absence, and a
target on length is a reason to leave it out.

Done 2026-11-13: the seven steps are merged, and the Corpus workflow scores the built
board with its circuit's netlist, all 49 parts placed, nothing unconnected and no DRC
error, beside a reference that has none (`docs/design/board-files.md`, "As built, the
build", has the row and what it shows that the bar does not ask). Tracked in #8, whose last
step gave the router the board's outline and not the box around it (#13).

In order; each a PR with its tests:

1. **Pin names, said in the board file.** No corpus reference carries pin names
   (`pinfunction` appears in none of the 15), so `circuit.json` has pad numbers only,
   and the board file selects pins by name (`driver.pin("B")`). A footprint does not
   fix them: the drivers are `lib_pcb:SOT-23` with value `Q_NPN_BEC`, and a SOT-23's
   pin order differs by part. So the board file says them (decided 2026-11-11):
   `board.annotate(q, pins={"B": 1, "E": 2, "C": 3})`. The names are that part's alone,
   where an area said the same way is every part's with the footprint: on
   UProgrammer one SOT-23 footprint holds two MOSFETs and two bipolar transistors.
   Shipped names, for a footprint that does fix them, can follow.
2. **Rows**: `row(parts, along=Edge.BOTTOM, pitch="even")`, a statement a block can
   return.
3. **`centre=True`, and one word for two sides.** `side="back"` is the face of the
   board; the fan channel wrote `side=Edge.TOP` for which side of the fan its LED
   sits. `side=` stays the face, and which side of what a part is near is
   `toward=Edge.TOP` (decided 2026-11-11): a relation the solver has to keep, not only
   a word.
4. **What the solver leaves out that this board has**: its four mounting holes kept
   clear of, and its corners, rounded to a 4 mm radius about those holes, where the
   solver takes the board as the box around its outline. A row then spreads over what
   the holes leave clear of an edge (decided 2026-11-11). `near=` solved with
   `against=` or `between=` beside it is the other limit (#14); no line of the sketch
   needs it yet, so it is built when a board file does.
5. **Decoupling from the circuit**: `board.decouple(u1, caps, within=)` puts each
   capacitor by one of the part's pins on the supply it is across, one capacitor to a
   pin (decided 2026-11-12), with ground declared by `board.ground("GND")` (decided
   2026-11-12). The sketch gives U1 three capacitors on +5V (C2, C8, C9), and U1 has
   two +5V pins (13, 28), with U2's output on the same net: the third has no pin and is
   reported. C12 is the one capacitor alone with a pin of U1 (pin 20), and the sketch
   leaves it out.
6. **The whole board file.** The sketch in the board files placed 35 of the 49 parts.
   The fifth channel (P1, Q1, R14), the bulk capacitor (C7) and C1, C10..C12, R1..R6
   were not in it, and a build refuses a board with a part nothing places. It also
   said `route()` with no `rules(...)`, which a build refuses as well, and named its
   inputs by a path where the T0 board file uses `__file__`. `board.py` is committed
   with all 49 placed, and the board files show it, held to the same text.
7. **Build and score**: its row in the scorecard under its reference, with DRC errors
   no more than the reference's, which has none. With its pour sized by its rules it
   has none either and nothing unconnected, by the Corpus workflow's scorecard.

## Milestone 2b: a board with the library as it stands

Tracked in #23.

Every step of milestones 1 and 2 changed pkidl for the board it was made for. That is
how the language gets built, and it is not evidence that the language carries over.
The evidence is a board written afterwards with nothing added.

The board is `corpus/t0/nextbusclock_NextBusClockV1`: 26 parts and 54 nets, all
through-hole, two seven-segment displays, three DIP chips, a barrel jack and a radio
module. It is a different kind of board from the two that shaped the library, in a tier
the library already claims, and its reference has no DRC error and nothing
unconnected, so the bar is plain. The SWR meter was the first choice, for its mounting
holes and the arcs in its corners; its reference has 47 errors of its own, most of
them one footprint stacked over others, which is no bar to hold a board to (decided
2026-11-13).

**Done when** that board file is committed as far as it can be written, and what it
could not say is listed: each thing the board needed that pkidl did not have, one line
each, with the statement that would have said it, and each filed as an issue. The
count is the measure. Nothing on the list is built in that PR.

What the count means is decided before it is known. None or one: the next board is
written the same way, from the next tier down the list. More than a few of one kind,
as with relations the solver cannot hold together: that kind is the next milestone,
ahead of copper for current.

### The count: eight

Done 2026-11-13. The board file was 63 lines, written with no change under `src/pkidl`;
milestone 2c has changed it since, as it gives the board what it could not say.
It places all 26 parts with no problem and builds a board with its circuit's netlist,
routed with nothing left. KiCad 10.0.6 finds nothing unconnected and two DRC errors,
where the reference has none: the bar is not met, and both errors are on the list.

Everything the board needed was said with statements the library had: the two displays
in a row, each with its shift register below it and a resistor by each common pin from
one block; the processor along the bottom edge with its crystal, capacitors and reset;
the jack at the left edge, its socket off the board, with the supplies by it; the radio
module in a corner, its antenna end at the edge. It took six tries at the board file,
each a solve of 43 s to 272 s.

What it could not say, or got wrong:

1. **Which side of a part goes to an edge.** The jack's socket, the module's antenna
   end and the processor's crystal pins were each got the right way by reading the
   footprint or by trying. Would have said it: `place(jack, against=Edge.LEFT,
   outward="socket")` (#47).
2. **That a display's way up matters.** The row turned both displays on their sides
   for shorter wiring; one `facing=` line put them right, and nothing asked for it.
   Would have said it: an annotation that a part's orientation is not the solver's to
   choose (#48).
3. **A placement that does not settle**, until three parts had their facing said
   (#15).
4. **How long a solve takes**: most of the work was waiting for it (#18).
5. **How far is far enough.** "No place within 6 mm" does not say that 8 would do;
   five of the six tries were that. Would have said it: the least distance at which
   there is a place, in the problem (#49).
6. **Where along an edge.** The middle or a corner. Would have said it:
   `place(esp, against=Edge.RIGHT, after=other)` or a distance from a corner (#50).
7. **Two things KiCad rejects that the build let through**: a resistor's pad inside the
   LED's courtyard (#51), and an island of pour on a starved relief, on the board
   routed again after its pour was found cut (#52).
8. **Where a group of parts goes.** The supply parts are packed against the jack and a
   third of the board is bare; every relation is one part to one thing. Would have
   said it: `region(supply, Edge.LEFT, share=1 / 3)` (#53).

Two of the eight were known (#15, #18) and six are new. Five are of one kind, placement
and what the solver tells the person writing the board file (1, 2, 5, 6, 8), and two
more are the solver itself (3, 4). By the rule above that kind is the next milestone,
ahead of copper for current.

## Milestone 2c: placement that says what is meant

What milestone 2b's count asks for. Tracked in #9.

**Done when** the three corpus board files say what they mean with no knowledge of how
a footprint is drawn and no distance found by trying, each solves in a few seconds, and
the next-bus clock meets its bar: no DRC error, as its reference has none. Then a
fourth board is written with the library as it stands, and its count is set beside
eight.

In order; each a PR with its tests:

1. **Solve time** (#18). Everything after it is slowed by it, the tests among it.
2. **How far the nearest place is**, when a part has none within its distance (#49).
3. **What KiCad rejects and the build let through**: a pad in another part's courtyard
   (#51), and the pour of a board routed again without it (#52).
4. **Which side of a part goes to an edge, and a way up that matters** (#47, #48): a
   part's annotation names a side.
5. **A placement that does not settle** (#15).
6. **Where along an edge** (#50), **then where a group of parts goes** (#53): what a
   layout looks like, judged by eye on the renders as well as by the scorecard.

Not in it, since no board has needed them: `near=` beside another relation (#14), a
part that overhangs the edge (#34), a part beneath a through-hole part's housing (#35).

### The fourth board: seven

Done 2026-11-14. The six steps are merged (#56 to #65), and the next-bus clock's board
file says its supply's part of the board and stands its capacitors off the 7805 (#67).

The fourth board is `corpus/t1/DualLM317BenchSupply_DualLM317BenchSupply`: a bench
supply, 45 parts, all through-hole, its own front panel. Its board file
was written with the library as it stood after step 6, in eleven tries. It places all
45 parts with no problem and routes with nothing left, its pour carrying ground on the
first run. KiCad 10.0.6 finds four errors, the four mounting holes at the board's
corners, which are the reference's own four: the bar is met.

It also found a defect. Every pad on this board has its copper offset from its hole,
and the solver took copper to be on the hole: two pads were placed 0.1 mm into each
other with no problem said, and KiCad called it a short (#68, fixed; #70 for the
three places that still read a pad so).

What it could not say:

1. **A part on something fixed.** The board is drilled for a heatsink and nothing can
   be put on it; both LM317s stand along the back edge uncooled (#71).
2. **A placement going neither round nor to rest**: 43 s to say so of eleven parts,
   until the regulators' places were given (#72).
3. **What is in the way along an edge.** A part with no place `after=` another is told
   only that (#73).
4. **A place by its coordinates.** Meters, pot, switches: where a panel is drilled.
   Shares along an edge were guessed five times (#74).
5. **A bank of parts beside a part**: twelve resistors by the switch that picks one
   (#75).
6. **Which pin of a part shares a net with another part**, where neither net is a
   rail (#76).
7. **How long a solve takes**: 13 s for this board, 6.4 s for the next-bus clock with
   its supply in an area (#77).

Seven to the next-bus clock's eight, and of another kind. That board could not say
which way round a part goes or how near; this one says both and cannot say where the
mechanics put things: on a heatsink, at a drilled hole, in a bank. Of milestone 2c's
own bar, two things are not met: a solve in a few seconds (2, 7), and no distance
found by trying (4).

## Milestone 2d: where the mechanics put a part

Done 2026-11-14. Tracked in #79. Three of the seven are said: a part at a point of the
board (#74), a part on something fixed (#71), a row of parts beside a part (#75). With
them, room between parts by how the board is assembled (#66): the bench supply as first
rewritten was inside its rules and not a board to solder, with pads of two parts 0.30 mm
apart and 37 pairs of outlines nearer than 0.5 mm.

The bench supply's board file is written again. Both LM317s are on the heatsink, back
to back, each at this heatsink's seat for a TO-220. The meters, the switches, the pot
and the trimmer are at points in millimetres. The twelve sense resistors are in two
banks of six beside the switch that picks among them: one line of twelve is longer than
the panel has there. It is assembled by hand. It places all 45 parts with no problem in
2 s, where the first took 13 s, and routes with nothing left. KiCad 10.0.8 finds the
same four errors, the reference's own.

Looked at as a design, by measurement of the written board and by eye on its render:
no pads of different parts nearer than 1.34 mm, no outlines nearer than 0.4 mm and
those the resistors of a bank at their pitch, every electrolytic 5 mm or more from the
heatsink. What is wrong with it:

1. **Copper under the heatsink.** 69.5 mm of track on the front lay inside its
   outline, where its body sits on the board. Mended 2026-11-14 (#82): the board file
   keeps copper from under it, and holds its electrolytics 5 mm and the regulators'
   diodes 1 mm from it by saying so, in place of two boxes worked out by hand. No
   track or via is on the front under it now. With the diodes held 2 mm off, the
   router left four connections unmade: the regulators are reached from the back
   alone, and there is little room there to spare.
2. **The ammeter is 0.65 mm from the heatsink's outline**, by their boxes. Moved
   further, the second bank has no place under it.
3. **Silkscreen over silkscreen**, 199 warnings (#26).

It has no panel over it and no case: its source shows it lying face up on the bench
with everything standing on the one face, the heatsink among the controls. So the
heatsink on the face the meters and knobs are on is as it is meant, and nothing has to
fit over it.

Gone over part by part as a circuit (#90), it is not a board to send for fabrication,
and most of why is copper a board file has no words for. Tracks pass under the heads
of the screws that hold the meters. Every track is 0.5 mm, the output's among them.
R102, which sets the voltage, reaches the regulator's output pin over track the load
shares.

Of what a board file can say, two things are mended. The two toggles are 12.7 mm
between centres, where they were 10.0 mm. And no copper is under the meters' screws on
either face: each of the four has an area 6 mm across, named by hand from where the
footprint has the hole, that the board file keeps clear. A track was 1.9 mm from the
middle of a 3.2 mm hole and the pour 1.85 mm; none is nearer now than 4.1 mm, nor the
pour than 3.0 mm. At 7 mm across the router leaves four connections unmade. Two are
not mended. The posts' pads are 0.76 mm from the
board's edge, and the posts moved in by 0.3 mm leave the second bank no place between
them and the ammeter. And where R102 stands does not decide its track: with that one
toggle moved 2.7 mm and no other part moved, the router took R102 to the output pin
over 29.3 mm of track, 18.8 mm of it shared with the load, where it had taken 46.2 mm
and 10.4 mm. Which copper a current shares is milestone 3's to say.

The next-bus clock is assembled by hand too, since a pad starved of its pour is taken
off it (#52): built so, two of its ground pads are, and KiCad 10.0.8 finds no error.
Its solve takes 12 s for it, where it took 6.4 s (#77).

Not in it: what is in the way along an edge (#73), which pin shares a net (#76), a
placement going neither round nor to rest (#72), solve time with the distances said
(#77).

## Does pkidl help: asked on 2026-12-22

Milestone 2's bar passed a board that is not a good one. The fan controller has no DRC error
and nothing unconnected, and its four fans' +12 V goes by 97.7 mm of 0.25 mm track, where the
reference has pours (the Corpus run of 2026-12-21). So I asked whether an agent does better
with pkidl than without it (`bench/README.md`, #153).

**Laying a board out.** Two boards by each of two agents. All passed, with pkidl and without,
in under ten minutes each. The agents with pkidl wrote coordinates and none of the language.

**What was built for what they went round it for:** a pour that keeps its layer whole (#46), a
part that overhangs the edge (#34), stitching (#150), labels and references that can be read,
and room for them (#151, #26, #155), a pour round parts (#157), a track that narrows into a
fine pin (#156), and a layout kept from build to build (#154). With them four boards of 21 to
42 parts are written in 57 to 114 lines, with no part at a point and nothing drawn, and pass
(`bench/revisions/`).

**Changing a board.** The claim was that a source file makes a finished board easier to change.
It does not, as pkidl stands. On four revisions an agent with only the KiCad files redid 0.10
to 0.41 of the track, and one with pkidl 0.59 to 0.96, with as many parts moved or more. Why
is in #161: where the router cannot go round what was kept, nearly all of it is laid again.

**What is not shown,** then, is any gain in quality, time or care from working through pkidl.
What is left to ask:

- Whether the reasons in a board file are worth having when somebody else changes the board: a
  change that breaks a reason nobody told them. A plain notes file beside the KiCad files
  is what pkidl has to beat there, and comes first.
- Whether the check of stated currents against real copper (`pkidl.paths`, `pkidl.neck`) is of
  use by itself. It reads any KiCad board, and scored every board of the benchmark.

No layout feature is begun before one of these says so. Milestone 3 and what is after it wait.

**What comes next is `docs/design/compiler.md`**, agreed on 2026-12-22: pkidl as a compiler with levels
between what is meant and the copper, which I asked for at the start and which was left out. Its
first step in code, one experiment, passed on 2026-12-23 (`docs/design/topology-experiment.md`). The
milestones below wait.

## Milestone 3: T1, copper for current

OpenMPPT: `path(..., current=)` sizing copper and checking the narrowest neck on the
filled board, loops and areas as objectives, Kelvin sense, heatsinking. This is where
DCMT's copied copper in `spike/` gets replaced by intent.

Tracked in #10. What was known to be in the way: a pour was not a statement (#19, since
built), a board file has no words for which nets carry power (#20), a pour is filled on
outer layers only, which are all the layers a board has yet (#145), and there is no way
to write a track by hand from a pin (#22).

**2026-11-15: the first slice is in.** `path(..., current=)` is a statement, and a
build that routes the board measures it: for each stretch of one net between two
stops, the resistance of its tracks as a network, the drop at the path's current, and
the length and narrowest width of the way of least resistance (`Routed.paths`,
`docs/design/board-files.md`). `rules(copper=)` says how thick the copper is. The bench
supply's board file says the way its load current goes. It changed no copper,
placement or routing. What the measurement itself leaves is #94.

**2026-11-20: a path's current sets the width of its nets' tracks.** Each net a path
goes through is laid as wide as its current needs to warm by no more than
`rules(rise=)`, 10 °C where nothing says, by the fit to IPC-2152 for an outer layer
that the source of KiCad's master branch has (read 2026-11-19) and KiCad 10.0.8's
calculator, which is by IPC-2221, has not, and never narrower than `rules(track=)`. The nets of a
width are a net class the router, the project and a `.kicad_dru` all have, and a
reading says where the narrowest track is narrower than its current needs. On the
bench supply the six nets of its 1.5 A paths are 0.562 mm wide. A wider track leaves
one pad apart from the ground pour, which a track and a via then join with the pour
kept (#101), and KiCad finds every connection made. The way round the limiter is
273 mΩ where it was 318 mΩ and still drops 410 mV at 1.5 A, over about 312 mm of track:
the width is for heat, and a drop wants a shorter way or a pour, which nothing here
gives it. Not yet: a track let narrow into a pad, checking a drop against a budget
and sizing for one, saying which copper two currents may share, sizing a pour or
measuring its resistance, a via sized for the current of its net, where the fit stops holding for a large current, a rule of one's own beside
a build's, and inner layers.

**2026-12-13: the neck of a stretch is measured through all its copper.** Each
reading has the least total width of copper there is to cut to part the two ends of
its stretch, through the tracks, arcs, pads, vias and pours of its net on every layer
(`pkidl.neck`, `docs/design/board-files.md`): where it is, what it is of, how many
pieces of copper the cut goes across, and whether the pours were measured on KiCad's
fill or on pkidl's model of it. It measures, holds the neck to no width, changes no
copper and fails no build. First drafted 2026-11-21 (#105) and held for four faults,
each now a test: a narrower cut thrown away for a wider one, a pad that was no end
taken for a lump no cut goes through, a via's barrel taken as the way round its pad,
and arcs of track taken for no copper. On the vendor boards, refilled by KiCad 10.0.8:
BB-PWR-8009's 1.5 A return has a neck of 1.339 mm, three spokes round P2.2, and the
Mk2's 2 A return 0.507 mm, its track; an earlier layout of the Mk2 that left the return
to its pours has 0.2 mm. Not yet: anything held to a neck, which wants a figure for
what a short neck carries; the resistance of a pour.

**2026-11-22: real products to measure against.** The fifteen corpus boards are mostly
one person's projects, with no sign that most were made, and only three state a rating
(`corpus/PROVENANCE.md`). So the boards that Olimex, SparkFun and Adafruit make and sell
are now listed beside them, pinned by commit and blob (`corpus/vendors/`, fetched by
`scripts/corpus.py fetch`). The importer reads the current ones as a board's inputs:

| Set | Read | What stops the rest |
|---|---|---|
| Olimex, KiCad | 117 of 120 | two outlines open in the file; one board of three areas (#110) |
| SparkFun, KiCad | 106 of 108 | two outlines open in the file |
| Olimex, EAGLE XML (by KiCad 10.0.8) | 5 of 7 | an outline open in the file; an unfinished layout |
| Olimex, EAGLE binary | 43, not read | KiCad 10.0.8 refused the two tried; the nightly with a reader for the format (10.99.0-6401) crashed on them |
| Adafruit, KiCad | 16, not read yet | |
| SparkFun and Adafruit, EAGLE | not read yet | |

None had a board file then, and none had been laid out or scored. What they are for is
this milestone's evidence: a product's power board, with the ratings its maker
states, is a bar for copper sized for current, where a hobby board with no rating is
not. The neck of a pour (#105) waited for that: its comparison of a short neck against a
width for a long trace was wrong, and it needed a vetted board to be shown on.
Next: choose a few vendor power boards with stated ratings, write their board files
from circuit and mechanics, and measure their copper and pkidl's.

**2026-12-12: the first vendor board.** Olimex's BB-PWR-8009, a 3.3 V buck its maker rates
at 1.5 A, has a board file, written with the library as it stood. All twelve parts are
placed on its 11.43 mm square, every connection is made in one run, and KiCad 10.0.8
finds no error where it finds 18 on the reference. The tracks of its supply, switch node
and output are 0.562 mm wide. What the board file could not say:

1. **Where a part leaves room to route.** Of 440 places and ways round tried for the
   buck, 134 hold every statement, and 2 of those route with nothing left. Nothing but
   building tells them apart, so its place is a point found by trying.
2. **Which pin a current goes to.** The buck's enable pin is on its supply and nearer the
   header: said to the buck, the way in read 2.8 mm and 1.7 mΩ. To the supply pin it is
   6.3 mm and 5.5 mΩ. Built since (2026-12-12, #94): a stop may be a pin, and the board
   file says this one.
3. **What a via carries.** The whole 1.5 A goes in by one via, which no reading counts
   (#104).
4. **The way back.** It is the ground pour, which is not measured (#105).
5. **That the output is sensed at the output.** The feedback divider's track leaves by
   whatever copper the router gave it: `kelvin` is not built (#10).
6. **A capacitor across two pins.** The input capacitor is near the supply pin, and that
   its other end is by the ground pin cannot be said beside it (#14).
7. **Two headers on a breadboard's holes.** Each against its edge, they are not a whole
   number of steps apart, and `align` reports it and moves neither: they are at points.

**2026-12-12: the second.** SparkFun's Soft Power Switch Mk2, 2 A continuous, has a board
file. With the library as it stood it could not be routed. One draft placement left 3
connections unmade with every track 0.2 mm, and 17 with its 2 A said: every track of a
net was as wide as its path, to a flip-flop's pins 0.65 mm apart among them. Built for it,
a board left unmade is routed again with its paths laid first and alone (#104,
`docs/design/path-widths.md`). All thirty parts are placed, KiCad 10.0.8 finds no error,
and the 2 A goes out and back by 0.507 mm, what it needs at 20 °C. What it could not say:

1. **Where the logic leaves room to route.** Of 60 placements near one another that hold
   every statement, 1 routed whole. Its six main parts are at points found so.
2. **That parts are to be spread out.** Nearest to a pin is the rule, and parts end up
   touching with half the board bare. `pads_apart=` is the one way to say room, and is
   said of the whole board.
3. **That two outlines may overlap.** The header is 0.25 mm over the outline of a standoff
   at each end, on SparkFun's board too. Here it is in from the edge.
4. **How much of the return the pour carries** (#105). Left to its pours, the ground
   return was 0.15 to 0.3 mm wide at its narrowest, and nothing said so. It is laid as a
   track now.

## Later

T3 (stackup, impedance, differential pairs), T4 (planes, fanout, mechanical standards as
templates), and `spike/`'s boards rewritten in the language.

## The placement solver

The solver places one part at a time, each after what it is placed by, and goes round
until nothing moves. It reports what it cannot hold together and does not search for
it. Where it has been seen to stop, and is open: `near=` solved alone (#14), a part
against an edge centred on the whole edge (#16), an area of a part placed `near=`
something (#17), a placement that goes neither round nor to rest (#72), and the time a
solve takes with the distances said (#77). Milestones 2b to 2d say what that cost on
boards it was not built for.

## Open, outside the milestones

In the issue list. The ones a milestone will meet:

- KiCad 10 never finishes refilling three corpus references, OpenMPPT among them (#24).
- A routing run says how many connections it left unmade, not which (#25).
- Whether tools should edit the intent model's data form or the Python: the charter's
  open question (#30).
