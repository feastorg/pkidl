# Board files, written first

Step 4 of the charter: the pkidl files we would want to write for corpus boards, before
pkidl can run them. They are the API design; reviewing them is reviewing the language.
Each is written from the board's circuit (`circuit.json`), mechanical requirements
(`mechanical.json`), its parts' footprints (`footprints/`) and what its purpose implies,
never from the reference layout.

Status: a sketch for review. Names and signatures are proposals.

## T0: `esp12-breakout_ESP12Breakout`

**What the board is, from its circuit:** an ESP-12E Wi-Fi module (U1); five 10k
resistors strapping its boot pins (R1, R2 pull RST and EN up; R3, R4 pull GPIO0 and
GPIO2 up; R5 pulls GPIO15 down); two 8-pin headers (P1, P2) carrying every module pin
out. A breakout: the headers are what plugs into a breadboard. Board 26.67 x 34.93 mm,
no mounting holes.

```python
"""ESP-12E breakout: the module, its boot straps, and two headers that sit in a
breadboard."""

from pkidl import Board, Edge, inch, mm

board = Board.from_inputs(__file__)  # the circuit, outline, holes and footprints beside it
board.rails("VCC", "GND")

u1, p1, p2 = board.parts("U1", "P1", "P2")
straps = board.parts("R1..R5")

# The headers plug into a breadboard: one down each long edge, their rows 0.9 inch
# apart on the 1.05 inch board, an exact number of 0.1-inch grid steps.
board.place(p1, against=Edge.LEFT, inset=0.075 * inch)
board.place(p2, against=Edge.RIGHT, inset=0.075 * inch)
board.align(p1, p2, grid=0.1 * inch)

# The module between them, its antenna end on the top edge with no copper under it.
board.place(u1, between=(p1, p2), against=Edge.TOP, facing=Edge.TOP)
board.keepout(u1.area("antenna"), copper=True, both_sides=True)

# Each strap sits by the module pin it biases, on the back: the module and the headers
# fill the front.
for r in straps:
    board.place(r, near=u1.pin_on(r.signal_net), within=3 * mm, side="back")

board.rules(track=0.25 * mm, clearance=0.2 * mm)
board.pour("GND", layer="B.Cu")
board.route()
```

Under thirty lines, blank ones counted; no coordinates except the outline's (from
`mechanical.json`) and the two insets.

**What it needs from pkidl:**

| Line | Feature | Exists today |
|---|---|---|
| `Board.from_inputs` | load `circuit.json` + `mechanical.json`; footprints by name from `footprints/` | yes: the outline drawn, the holes placed, the parts loaded and waiting for placement; takes the directory or a file in it (`__file__`) |
| `board.parts("R1..R5")` | typed part handles, range selectors | yes (`pkidl.circuit`): references, runs, `on_net(...)`, `where(value=...)` |
| `place(against=Edge.LEFT, inset=)` | placement relative to the outline | yes (`pkidl.placement`): `board.solve()` works out a pose for each part, and `board.build()` puts it there |
| `align(p1, p2, grid=)` | grid alignment across parts | yes: checked, and reported when it does not hold |
| `place(between=, against=, facing=)` | relative placement, orientation by intent | yes |
| `u1.area("antenna")` | named regions on a footprint | yes (`pkidl.annotations`): shipped for the ESP-12E, or said in the board file with `board.annotate` |
| `keepout(area, copper=True)` | an area kept clear | yes: placement keeps other parts out of it and says where it is, the build draws it as a rule area on each face it holds on, and the router is told to keep out of it |
| `keepout(board.fixed(name), copper=True)` | no copper under something fixed on the board | yes: the box round the thing's outline, on its face or on both, drawn as a rule area and told to the router; pads are let be, and a track or via the routed board has in it is in the build's result |
| `apart(parts, board.fixed(name), 5 * mm)` | parts kept a distance from something fixed | yes: a place that is looked for keeps it, and a place that is given and breaks it is a problem |
| `path(jack, switch, regulator, current=1 * A)` | the way a current goes through the board, and how much of it | sized by heating, and measured: each stretch between two stops is one net, whose tracks are as wide as the current needs where that is wider than `rules(track=)`, and the build's result has what its tracks come to on the routed board, and the neck of the stretch through all its copper, pours among it |
| `u1.pin_on(net)`, `r.signal_net` | pins and nets as objects; "the net that isn't a rail" | yes, with `board.rails(...)` declared first |
| `place(near=, within=)` | proximity placement | yes: the nearest clear place, looked for in 0.1 mm steps |
| `3 * mm`, `0.1 * inch` | lengths with their unit | yes (`pkidl.units`); the calls that draw copper directly still take millimetres as numbers |
| `board.rules(...)` | design rules from intent | yes: a statement, said once; the build writes them into the project and routes to them. `assembly="hand"` keeps parts far enough apart to solder, which placement holds |
| `board.pour("GND", layer=)` | whole-layer pour | yes: a statement, drawn when it is said; its net and layer are ones the board has |
| `board.stitch("GND", every=5 * mm)` | vias that join a net's pours on the two faces | yes: a statement about a net poured on both faces; the vias go in once the board is routed (`pkidl.stitch`), and the build's result says how many |

| `board.pour("GND", layer=, whole=True)` | a layer kept for its pour | yes: other nets' tracks cost the router many times their length there, and the build's result has what is on the layer all the same and how much of the pour is left |
| `board.pour("VIN", layer=, around=[q1, q3, c115.pin(1)])` | a pour round some parts | yes: a statement, drawn when the parts are placed; two of different nets share the room between them, and a path both ends of which it takes in is carried by it |
| `board.route()` | staged routing | yes: a statement; the build has a router (`pkidl.route.Freerouting` unless given another) route the board, with its pours known and checked (`pkidl.routing`) |
| the build and the scorecard | KiCad files, refill, DRC, measures | yes: `board.build(dir)` writes the board and its project; `just corpus` builds each `board.py`, has KiCad refill and check it, and scores it under its reference |

**Design questions it raises:**

1. **Where a footprint's meaning lives.** "Antenna, keep copper out" is not in KiCad's
   ESP-12E footprint. Options: a small pkidl annotation per footprint (`antenna` region,
   `tab`, `pin 1 side`), shipped for common parts and declared in the board file
   otherwise; or the keepout written in the board file in footprint coordinates. The
   first scales; the second is honest about what is known.
2. **`r.signal_net`.** "The net that isn't VCC or GND" reads well, but depends on knowing
   which nets are rails. Declared (`board.rails("VCC", "GND")`), or inferred from net
   names and fan-out? Declaring is predictable; inferring is shorter.
3. **How much placement is solved, and how much stated.** Here every part is placed by a
   relation. The solver has to report when relations conflict or leave a part free
   (charter: results, not booleans). For larger boards: are unplaced parts an error, or
   left to an autoplacer?
4. **Mutation vs values.** `board.place(...)` changes the board object. Explicit, not
   ambient; but should placement return a value instead (`board = board.place(...)`)?
   Mutation on an explicit object reads like SKiDL and stays simple; the model underneath
   records each call either way.
5. **Units.** `0.25 * mm` against `"0.25mm"`: both, with typed quantities underneath?

**Decided (2026-11-11):** footprint meaning lives in pkidl part annotations (shipped for
common parts, declarable in a board file); rails are declared (`board.rails(...)`); the
API style is the working choice below, to be confirmed by the comparison that follows.

**As built:** `board.rails(...)` and `board.name_nets(...)` give back the nets they were
given, not the board, and a named net keeps the circuit's name in the KiCad files, so
the netlist still matches. Rails are declared before `signal_net` is read: a rail
declared afterwards is refused, since the answer already given would no longer hold.
A pin is found by number (`fan.pin(4)`), or by a name the board file gave it
(`driver.pin("B")`, below), since no corpus reference carries pin names.

**As built, statements** (`pkidl.intent`): `place(...)` and `align(...)` make a
statement and move nothing; `board.place`, `board.align` and `board.add` add it to a
board and give it back. A statement is a value: two that say the same thing are equal
wherever they were written, and saying one twice says it once. Each records the line of
the board file that made it, the line inside a block function when a block made it.
`board.statements(about=part)` reads back what has been said, and `statement.data()` is
the same plain data however it was written (`{"place": "P1", "against": "left",
"inset": 1905000}`).

What one statement alone can say about a part is said once: its inset from an edge, the
edge it faces, its distance from a pin. Two statements that give one of these
differently are a conflict, reported with both lines and neither winning: `P1: inset
from the left edge is 1.905 mm (board.py:33) and 2.54 mm (board.py:40)`. An inset left
out and an inset given are also two answers. Against the left edge and against the top
edge is a corner, not a conflict. `board.conflicts()` finds these before anything is
solved, in an order that does not depend on the order the statements were added. Whether
the statements can all hold on the board at once (a part between two others and against
an edge, parts on a grid) is geometry, and is the placement solver's to report.

**As built, placement** (`pkidl.placement`): `board.solve()` reads the statements and
gives a `Solution`: a pose for each part it could place (`poses`), the parts nothing
places (`free`), each statement it could not make hold with the line that made it
(`problems`), and what it settled where the board file left it open (`chosen`). It
moves nothing, and never drops a statement to make the others fit; putting the poses on
the board is the build's.

- `against=` an edge: the part lies along it, its longer side to the edge. `inset=` is
  from the edge to the centres of the part's pads nearest it, which is what a header's
  row spacing is measured between; with no inset the part's outline touches the edge,
  or the part is as far in as keeps its copper the distance the board's `rules(edge=)`
  say from it, whichever is further, and the choices say which. Along the edge it is
  centred. Two edges are a corner.
- `overhang=` with `against=` an edge, in place of `inset=`: past the edge ("As built, a
  part past the edge", below).
- `facing=` an edge: the side that is up in the library footprint is turned to it.
- `outward=` a side of the part, with `against=` an edge: that side is the one at the
  edge. A side is named once, by where it is on the footprint as it is drawn:
  `board.annotate(jack, sides={"socket": Edge.LEFT})`, then `place(jack,
  against=Edge.LEFT, outward="socket")`, and every part with that footprint has the
  name. Finding the side is looking at the footprint once; saying it after that is
  saying what is meant. Nothing is worked out from the footprint (decided 2026-11-13).
- `along=` the edge a part is `against=`: where along it the middle of the part's
  outline is, as a share of the edge, `along=1 / 3`, or a distance, `along=12 * mm`,
  from the edge's top end for the left and right edges and its left end for the top
  and bottom. It is to the middle of the outline, where `inset=` is to the centres of
  pads: half way along is then where a part with nothing said already goes, whatever
  its pads. The edge is the side of the box around the outline, as for `against=`.
  With nothing said the part is centred, as it was. A corner, a row or
  `between=` that puts it somewhere else along the edge is the usual problem of two
  places (decided 2026-11-14).
- `after=` or `before=` a part, with `against=` an edge: further along the edge than
  that part's outline reaches, or not as far, by the same top-to-bottom and
  left-to-right, and as near it as there is a clear place. The other part need not be
  against the edge: `place(esp, against=Edge.RIGHT, after=sr2)` is the module below
  the register. Both together are between two parts, and said in two statements they
  are both held. A part that looks for its place this way is placed after the parts
  whose place is given, as one placed `near=` is, and is clear of them; it is turned
  a way round that has a place, where it is free to turn. The place is looked for a
  step of 0.1 mm at a time and hard against the far side of each thing in the way: a
  gap just the part's size is found, and one just the part's size and the clearance
  the rules keep round it is found only where a step lands on it. A
  part that something else puts along the edge is held to what was said, and is a
  problem where it is not.
- `at=` a point of the board: `place(pot, at=(72 * mm, 76 * mm), facing=Edge.TOP)`. The
  point is two lengths, across and down from the top left corner of the box around
  the outline, where `board.area(box=)` measures from, and the footprint's origin
  goes there: the point KiCad's position is of. `of=` a pin of the part puts that pin
  there instead, `place(post, at=(40 * mm, 92 * mm), of=post.pin(1))`, whichever way
  round the part is. A point says nothing of the way round: `facing=` does, and with
  neither the part is turned for its shortest connections, about its origin, or about
  the pin where one is named. The point is of the board as the front shows it, on
  either face. It is for what a drawing fixes, a control behind a panel or a post a
  lead reaches, and is not looked for: a part put off the board, over a hole, on
  another part or outside its area is the problem it would be wherever its place was
  given. A point says where both ways, so a statement that gives one gives no
  `against=`, `between=`, `centre=True` or `near=` beside it. Two statements that
  give a part different points are a conflict, and a point and an edge said apart
  that do not agree are two places (decided 2026-11-14).
- `on=` something fixed on the board: `sink = board.fixed("530002B02500G")`, then
  `place(limit, on=sink, at=(12.7 * mm, 0 * mm), facing=Edge.TOP)`. `board.fixed` gives
  the one thing fixed on the board with that footprint or that label, and for several
  of a kind the one `at=` a place in board millimetres. The point is then one of that
  thing, in its own footprint's coordinates as a footprint editor shows them, and it
  turns and mirrors with the thing as it sits on the board; with no `at=` it is the
  thing's origin. `of=` a pin is as before. The part may overlap that thing, which is
  what being on it is, and nothing else: a second fixed thing or another part in the
  way is still a problem, and a part that looks for its place keeps off both the
  thing and the part on it. Which face the part is on is still `side=`'s to say.
  `board.fixed` is still the list of what is fixed that it was, to go through or
  count, and called with a name it gives one of them (decided 2026-11-14).
- An area of the board is made once and named, and parts are said to be inside it:
  `left = board.area(Edge.LEFT, share=1 / 3)`, the left third of the box around the
  outline, or `board.area(box=((0 * mm, 0 * mm), (30 * mm, 40 * mm)))`, two corners
  across and down from its top left; then `board.inside(left, [jack, reg5, c1])`. The
  whole outline of each part is inside. A part that looks for its place, `near=`
  something or `after=` a part, looks inside its area, and is told the area is in the
  way where it has none. A part whose place is given is a problem where that is
  outside. An area keeps parts in and does nothing else: nothing spreads them over it
  (decided 2026-11-14).
- `at_least=` beside `within=`: no pad that is to be near is nearer what it is near
  than that, measured as `within=` is, pad to pad. Parts placed `near=` go as near as
  they can, which packs a supply against its connector; the least distance is how a
  board file says otherwise, where it matters.
- A part whose way round matters is never turned by choice. `board.annotate(display,
  oriented=True)` marks it, and so does naming a side of it: that part, and not
  another with the same footprint, which may be a header whose way round is nobody's
  concern (decided 2026-11-13: marked part by part). The word says the part has a
  way round and not which: `upright` was the first word, and a part marked and placed
  `facing=Edge.LEFT` is not upright (decided 2026-11-14). Left to itself the solver
  turns a part for its shortest wiring, which put the next-bus clock's displays on
  their sides. A part so marked that no `facing=` or `outward=` speaks of is a
  problem: `DIG1's way round matters and nothing says it: give facing= an edge, or
  outward= a side of it`. It is still given a place, so the rest of the board can be
  looked at, and a board with a problem is not built (decided 2026-11-13).
- `between=` two parts: its centre is midway between theirs, across and along. With
  `against=` an edge as well, the edge says how far the part is from it and
  `between=` where it is along it.
- `near=` a pin or part, `within=`: the nearest place that is on the board and clear of
  every other part, a pad of the part within the distance of a pad of what it is near,
  centre to centre. `toward=` an edge: on that side of what it is near.
- `centre=True`: the middle of its outline at the middle of the board.
- `side="back"`: the face it is on. Parts on one face may touch and not overlap; a part
  with holes takes both faces. Where the board has `rules(...)`, pads of two parts on
  different nets are no closer than its clearance: a pair that is closer is reported
  by its two pads, and a part placed `near=` something looks only where it is clear.
  A pad is no nearer the board's edge than the rules' `edge=`, held the same way.
- A part's outline is the box around its pads, its courtyard and its fabrication
  drawing. A footprint with neither a courtyard nor a fabrication drawing has its body
  on the silk, as older libraries draw it, and its outline takes that in: seven of the
  fan controller's ten footprints are such, its fan headers among them, whose housing
  reaches 2.4 mm past their pads. A connector
  drawn to overhang the board's edge is off the board unless it is said to (`overhang=`,
  below). What follows from it and is not settled: a through-hole part's
  housing on the front keeps parts off the back beneath it (#35), and a row moved in
  for its copper can meet a hole it cleared (#36).
- `align`: the parts' first pins are a whole number of grid steps apart. Checked, not
  moved to.
- `keepout` of an area of a part: no other part's outline reaches into it, on the
  part's face or on both.
- `keepout` of something fixed on the board: no copper in the box round its outline,
  on its face or on both. It keeps no part out, which the thing does already
  ("As built, clear of something fixed", below).
- `apart`: the outline of each part named is no nearer the outline of a fixed thing
  than the distance said, whichever face either is on.

Which way round a part is, where nothing says, is the way that makes its connections
shortest, and is reported: `P1: turned 90 degrees, of 90, 270, for the shortest
connections`.

Question 3, in part: a part nothing places is named in `free`, and a statement that
cannot hold is a problem with its line. Neither is settled silently. Whether a build
refuses a board that has either is the build's to decide.

The T0 file above was first sketched with the headers 1.27 mm in and the straps on the
front. Solved on the board's inputs, neither holds, and both are reported
(`test_what_does_not_fit_on_the_t0_board_is_said`):

```
P1 does not fit on the board: it reaches 0.48 mm past the left edge
align(P1, P2, grid=2.54 mm) does not hold: P1 and P2 are 24.13 mm apart across the board, 9.5 steps
R1 has no place within 3 mm of U1.1 that is on the front of the board and clear of the other parts: the nearest is 3.5 mm from it, with U1, P1 and the board's edge in the way
```

A part with no place is told how far off the nearest one is, to the next 0.1 mm up,
and the three things that take the most of the places it was tried in. The distance is
the one that would do with every other part where it is; a part placed by its wires
can turn once this one has a place, and the distance is then another. It is looked for
three times as far as was said, no less than 10 mm and no more than 30, and not at all
where 30 mm or more was said.

The board is 1.05 inch wide, so rows 0.9 inch apart are 0.075 inch in from each edge;
and with the module between the headers, 0.48 mm of the front is left between its pads
and each header's courtyard, so the straps go on the back, under the pins they bias.
With those two values every part is placed
(`test_what_the_t0_board_file_says_about_placement_places_every_part`).

**As built, annotations** (`pkidl.annotations`): what a footprint does not say about
its part, here that one end of the module is its antenna, is a part annotation: a
TOML file for each footprint in `src/pkidl/parts/`, found by the footprint's name
whichever library it is in.

```toml
footprint = "ESP-12E"

[pads]
1 = [0, 0]
22 = [16, 0]

[areas]
antenna = [[0, -8.4], [16, -2.6]]
```

It is written against two of the part's pads and not a footprint's origin, since
libraries draw one package about different origins and turned different ways. It is
fitted to the footprint a board has by those two pads, moved and turned through right
angles. A footprint whose pads are not that far apart is some other part under the
name: its annotation is not used, and `u1.area("antenna")` says why not.
`Board.from_inputs` fits what ships to the board's footprints. A part with nothing
shipped gets its areas in the board file, in its footprint's coordinates:
`board.annotate(u1, antenna=((0 * mm, -8.4 * mm), (16 * mm, -2.6 * mm)))`. An area is
said once; a different box for one that is there is refused.

`u1.area("antenna")` is the area as an object, and `board.keepout(area, copper=True,
both_sides=True)` a statement like `place`. A keepout claims nothing about a part, so
two never conflict. `Solution.keepouts` says where each area is on the board and on
which faces: on T0, the width of the module between its two rows of pads, from the top
edge down 5.8 mm, on both. The call that draws a rule area from an outline is now
`board.rule_area(...)`.

The antenna's box is the one the T0 board's footprint draws on its courtyard layer and
labels "No Copper"; a test holds the two together
(`test_the_esp12e_annotation_is_the_box_its_footprint_marks_no_copper`). It has not
been checked against a datasheet.

**As built, pin names:** a board file names a part's pins, each name with the pin's
number, and then finds a pin by its name:

```python
for q in board.parts("Q2..Q5"):
    board.annotate(q, pins={"B": 1, "E": 2, "C": 3})
```

The names are the part's, not its footprint's, where an area is every part's with that
footprint: the fan controller's drivers are `lib_pcb:SOT-23` with value `Q_NPN_BEC`,
and a SOT-23 with another transistor in it has its base on another pad. `q.pin("B")` is
the pin `q.pin(1)` is, so a statement made by either says the same thing and its data
names the pin by number (`"near": "Q2.1"`). A name is said once, as an area is: a
second pin for it is refused, and so is a name that is all digits, which would be taken
for a pin's.
No annotation that ships names pins yet: one could, for a footprint that does fix them,
as the ESP-12E's does.

**`between=` and an edge**, left open by placement, is settled: `between=` alone centres
the module along the board as well as across it, 4.79 mm from the top edge, and with
`against=Edge.TOP` as well it gives way along the board to the edge. A part that
looks for a place (`near=`) looks once every part given a place has one, so it keeps
out of their areas whatever its reference.

Open after this:

- **An annotation that ships holds areas only**, each a box, and a footprint drawn as
  the mirror image of the annotation is not fitted.
- **An area of a part that itself looks for its place** (`near=`) is not kept out of
  by parts placed before it. What is in it is reported (`R1 is in U1's antenna area,
  which is kept clear of copper`), not moved.
- **`side=`.** Here it is the face of the board. The fan channel below first wrote
  `side=Edge.TOP` for which side of the fan the LED sits; that is `toward=Edge.TOP`
  (decided 2026-11-11; "As built, the centre and a side", below).
- **The narrow variant below** moves the straps to the back; on this board they are
  there already, and the spacing is the whole difference.
- **A placement that goes round.** A part is turned to bring its pads nearer what they
  connect to, and that can leave a part placed `near=` it with no place; without that
  part it turns back. Two parts on one net can each be nearest the other where the
  other was, and swap every pass. A placement come round to one it has been at is
  kept at one of those it goes round: the one with the fewest problems, counted with
  everything placed, and of those the first. Each of them has every part placed
  `near=` something where its statement says; a part against an edge can be off the
  board turned one way and on it turned the other, which is why they are counted. The choices
  say so and name the parts (`K1 and R1: each is placed by where the others are, and
  they go round 2 placements; kept as in the one with the fewest problems, the first
  of them`). One still moving after two dozen passes without coming round is a problem
  of the parts that moved, with what is said of them. Seen so far, in tests and in
  boards made at random: rounds of two to eight placements, after up to six passes
  that are not gone back to.
- **Limits of this solver:** an edge is a side of the box around the outline, so on a
  board cut to another shape a part against an edge can be off the board, and is said
  to be; `near=` is solved alone, not with `against=`, `between=`, `centre=True` or a
  row beside it, and one `near=` to a part; parts turn in right angles; a part and a
  mounting hole are each the box around what they are drawn with, so a part is held
  off the corners of the square about a round hole.

**As built, rows:** `row(parts, along=Edge.BOTTOM)` is a statement about several parts
at once, which a block can return and `board.add` or `board.row` adds. Each part lies
against the edge as `against=` has it, `inset=` likewise, and they follow one another
in the order named: from the left along the top or bottom, from the top down a side.
With `pitch="even"`, which is what is meant when no pitch is given, the gaps are equal,
between the parts' outlines and from each end of the edge to the outline nearest it;
with a length, the middles of their outlines are that far apart, about the middle of
the edge. A row longer than its edge, by its parts or by its pitch, is said, and none
of it is placed.

The parts of a row are turned the same way, the way that makes the row's connections
to the rest of the board shortest, which is said once for the row. Turned each on its
own, the fan controller's four fan headers came out end for end by turns. A part of the
row that is `facing=` an edge keeps to that. The turn is counted from how each part
lies along the edge with its length running the way the row runs, so a header drawn on
end and one drawn across are in one row a quarter turn apart, pin 1 of each at the
same end, on either face.

A part is in one row along an edge: a second is a conflict, as an `inset=` that differs
from the row's is. Any other place said for a part of a row is held together with it,
and reported where the two are apart (`R1 is put in two places 4.8 mm apart across the
board`). `near=` is still solved alone, so not beside a row.

On the fan controller, `row(fans, along=Edge.BOTTOM)` first put the four headers,
then taken as 9.398 mm each by their pads, along the whole 60 mm edge with five gaps
of 4.48 mm, the end two over the mounting holes 4 mm in from the corners. A row spreads over what the holes leave
clear (decided 2026-11-11), and now does: below.

**As built, a row beside a part:** `row(resistors, beside=switch, toward=Edge.RIGHT)`
is a row on the side of a part that is toward an edge, where `along=` is a row along an
edge of the board (decided 2026-11-14). A row is one or the other: both, or neither,
is refused at the line that says it, and so is `toward=` with no `beside=`, `beside=`
with no `toward=`, an `inset=`, which is measured from an edge, and `pitch="even"`,
which spreads a row along one. It is what a bank of parts by the part they belong to
wants: the bench supply's twelve sense resistors beside the rotary switch that picks
one of them, which `near=` a pin of the switch, each on its own, left in loose stacks.

The parts are side by side in the order named: one above another down the part's left
or right side, the first uppermost, or from the left along its top or bottom. Each
stands across the row, the shorter side of its outline along the row's line and its
length away from the part, like the rungs of a ladder, so the row is as short as it
can be. The sides of their outlines nearest the part are in one line. They are turned
the same way, the way that makes the row's connections shortest where the row first
looks for its place at its least pitch, whatever pitch is given, which is said once
for the row; a part of it that is `facing=` an
edge keeps to that, whichever way that lays it, and a square part may stand either
way, as in a row along an edge.

`pitch=` is the distance from the middle of each part's outline to the next, along the
row's line. With none given it is the least at which every outline is clear of the
others and their pads on different nets are as far apart as the board's `rules` keep
copper: outlines touching, where no rules are said or the pads are well inside. It is
one pitch for the whole row, that of the two parts that need the most. A pitch given
that is less than that is a problem, and none of the row is placed (`row(R1, R2, R3,
beside=Q1, toward=Edge.RIGHT, pitch=1.7 mm) does not fit: R1 and R2 are clear of each
other at a pitch of 1.8 mm or more`). The pitch it names is the one the row has when
none is given: given, it places the row as none does. Where the rules keep parts
apart for the way the board is assembled ("room between parts", below), the pitch
with none given keeps that as well, and the one named is the least that may be said,
which keeps the pads apart and lets the outlines touch.

The row is wholly on that side of the part's outline, and never over it. It first
looks touching the part, or as far off it as keeps their pads the rules' clearance
apart, with the middle of the row level with the middle of the part's outline. Where
that place is not clear, it looks further out and along its line, 0.1 mm at a time and
no more than 30 mm from that first place, and takes the nearest place to it that is
clear. Of two as near, it takes the one less far along, so further out before
sideways, and then the one toward the top or the left. Clear is what it is for a part
placed `near=` something: every part of the row inside the outline, off what is fixed
on the board, off the parts already placed and the areas they keep clear, inside any
area it is said to be inside, and its pads the rules' distances from other pads and
from the board's edge. The choices say where it went (`row(R1, R2, R3, beside=Q1,
toward=Edge.RIGHT): 2.5 mm from Q1, level with it`, or `touching Q1, 3.6 mm above level
with it`).

A row with no such place is one problem, of all its parts, and none of them is placed.
It says how big the row is and the three things most often in the way, as a part with
no place `near=` something is told (`row(R1, R2, R3, beside=Q1, toward=Edge.RIGHT) has
no place within 30 mm of Q1 that is on the front of the board and clear of the other
parts: it is 3.6 mm across the board and 5.4 mm down it, with the board's edge in the
way`).

The row is placed after the part it is beside, and with the parts that look for a
place, after those whose place is given: among them it comes where the lowest of its
references does, as references are ordered (R2 before R10), whichever part is named
first, its parts one after another, and a part placed by one of its parts waits for
them all, a row beside one of them too. So a part placed `near=` something whose reference comes before
the row's is there first, and the row goes round it. Its parts are on one face, the one
their place statements say, and a row said to be on both is a problem. A place
statement may say `side=` or `facing=` of a part of the row. One that says where the
part is, an edge or a point, is the usual problem of two places, and `near=` is still
solved alone. A part is in one row beside a part: a second is a conflict, and a row
along an edge as well is a problem of that part (`R1 is in two rows`), with each row
going on without it.

**As built, room between parts:** the clearance in `rules` is between copper on two
nets, 0.2 or 0.3 mm on the corpus boards, and it was the only distance kept between two
parts that have nothing to do with each other: their outlines could touch. That is what
a board may be electrically, and not how one is laid out to be soldered. Measured on
two corpus boards as they were placed: an LED's pad 0.55 mm from a barrel jack's, pads
on different nets 0.47 mm apart between two banks of resistors, a resistor's body
0.13 mm from a binding post's outline, and resistor bodies shoulder to shoulder. So
`rules` says how the board is assembled (decided 2026-11-14):

```python
board.rules(track=0.5 * mm, clearance=0.3 * mm, assembly="hand")
board.rules(track=0.5 * mm, clearance=0.3 * mm, assembly="hand", pads_apart=1.5 * mm)
board.rules(track=0.5 * mm, clearance=0.3 * mm, pads_apart=1 * mm, bodies_apart=0.3 * mm)
```

`assembly=` is a word, `"hand"` or `"machine"`, and any other is refused at the line
that says it. It stands for two distances. `pads_apart` is between the copper of pads
of different parts, whatever their nets, two pads on one net as well. The clearance
between nets is unchanged and holds everywhere, and between two parts the larger of the
two is kept. `bodies_apart` is between the outlines of different parts, and between a
part's outline and the outline of what is fixed on the board. By hand they are 1.27 mm
and 0.5 mm. By machine both are nothing, which is what a board that says none of this
has: it is placed exactly as it was. Either distance may be said as a length, with the
word or without, and is then the one kept. Two `rules` that give the word or either
distance differently are a conflict, as for the widths.

Two things are not held to `bodies_apart` with each other. The parts of one row whose
pitch is said are as far apart as the pitch puts them, the pitch being the board
file's word for it. A part placed `on=` something fixed may overlap that thing, and
may be as near it as it likes. Each is an exemption from `bodies_apart` only, and only
between those two: the pads of a row's parts are still `pads_apart` from each other,
and both parts are held to both distances with everything else.

A place that is looked for keeps both distances from every part already placed and
from what is fixed: `near=`, `after=` and `before=` along an edge, and a row beside a
part. A row beside a part with no pitch said takes the least pitch that keeps both
between its parts, and first looks as far from the part it is beside as keeps both
from it. A part with no place is told as before, and the distance it is told is the
nearest is one that would do. Along an edge the place is tried hard against each
thing in the way at `bodies_apart` from it, so that distance is kept exactly, and the
pads' distance to the 0.1 mm step that first keeps it.

A place that is given is not moved: against an edge, at a point, on a thing, between
two parts, at the centre, in a row along an edge. Where it breaks either distance it is
a problem of the solve, with the statements about both parts and the `rules` (`R1.2 is
0.36 mm from J1.1, and the rules keep the pads of different parts 1.27 mm apart`, `R212
is 0.13 mm from P101, and the rules keep parts 0.5 mm apart`). Two parts are one
problem: that they overlap, or else their nearest pads that are too near, or else
their outlines. Pads on two nets that are nearer than the clearance are told the
larger of the two distances. A row spread evenly along an edge, whose gaps are all
one size, does not fit where that size is less than `bodies_apart`, and none of it is
placed (eight resistors 3.6 mm long along a 30 mm edge: `row(R1, R2, R3, R4, R5, R6,
R7, R8, along=Edge.BOTTOM, pitch="even") does not fit: its parts are 28.8 mm along the
bottom edge, which is 30 mm: that leaves 0.133333 mm between them, and the rules keep
parts 0.5 mm apart`). Its pads are told pair by pair, as the clearance between them is.

Both are measured as the clearance is: a pad as the box around its copper, a part as
its outline, as far apart as the nearest points of the two boxes, between parts that
share a face. A part's unplated hole is a pad here as it is there. The pads of what is
fixed on the board are not measured, as they are not for the clearance: a part keeps
off a fixed thing by its outline.

`Solution.chosen` says once what is kept and where each number came from (`the rules
keep the pads of different parts 1.5 mm apart (pads_apart=) and parts 0.5 mm apart
(assembly="hand")`). KiCad's board setup has no rule for either distance, and
nothing is written into the project for them, so its DRC does not check them: they are
held where the parts are placed. Its custom rules could say both (`physical_clearance`,
`courtyard_clearance`), and writing them is not done.

**As built, clear of something fixed:** the bench supply has a heatsink the board is
drilled for, with both regulators standing on it. Nothing kept copper from under it:
the board as routed had 69.5 mm of track on the front inside its outline, under the
metal. And what stood beside it was kept 5 mm off by two boxes of the board worked out
by hand from where the heatsink is. Two statements say both (decided 2026-11-14):

```python
sink = board.fixed("530002B02500G")
board.keepout(sink, copper=True)                    # no copper on its face, under it
board.keepout(sink, copper=True, both_sides=True)   # nor on the other face
board.apart(board.parts("C101", "C105", "C106", "C107"), sink, 5 * mm)
```

`keepout` takes a fixed thing, as `board.fixed(name)` gives it, where it takes an area
of a part. The area is the box round the thing's outline, the one the solver keeps
parts off, on the face the thing is on, and on both with `both_sides=True`. As of an
area of a part, what is kept out has to be said: without `copper=True` it is refused.
It is in `Solution.keepouts` with the areas of parts, after them, and from there on it
is one of them: a rule area on each face in the board that is written, named for the
thing (`530002B02500G at (186.055, 149.225)`), so KiCad's DRC checks it; a keepout on
that layer for the router, which lays no track in it there and no via in it at all, a
via being on both faces; and no pour fills it on that face. Nothing is kept from under
a fixed thing unless the board file says so, and a board that does not say is built
byte for byte as it was.

Two things differ from an area of a part. It keeps no part out: a fixed thing keeps
parts off its outline already, but for a part placed `on=` it, and that is not
changed. And a pad is not copper that is kept out. The regulators' pins are inside the
heatsink's box and tracks have to reach them: a pin in a hole has copper on both faces
and is reached from the one that is not kept. The thing's own pads, the heatsink's two
mounting pins, are nothing either.

A pad no track can reach is a problem of the solve, a part and a thing at a time, and
not a router's failure minutes later. It is a pad on a net, inside the box, every face
of whose copper is kept. With one face kept that is a pad on the surface of that face:
no track may come to it there, and no via inside the box brings one from the other
face (`T1.1 is inside the outline of M at (115, 65), which is kept clear of copper on
the front: no track can reach it`). A pin in a hole is not one, and nor is a surface
pad on the other face. With `both_sides=True` it is every pad inside: `U102.1, U102.2
and U102.3 are inside the outline of 530002B02500G at (186.055, 149.225), which is
kept clear of copper on both sides: no track can reach them`. A pad is inside by its
middle, the middle of the box round its copper: a pad mostly over the side of the box
is inside, and one whose middle is exactly on the side is not.

The build checks what it wrote. A track or a via that the routed board has in an area
kept clear of copper, a fixed thing's or a part's, is a line of the result
(`Routed.kept_out`), and nothing is changed for it:

```
A has 2 segments of track in S at (120, 66) on F.Cu, which is kept clear of copper: 12 mm of it
a via of B at (123, 51) is in U1's antenna area, which is kept clear of copper
```

A track is in an area where its copper is, to its width, and the length given is of
its middle line. Pads are not looked at. Before this an area of a part was told to the
router and the routed board was not checked for it.

`apart(parts, thing, distance)` takes one part or several, a fixed thing, and a length
or a string such as `"5 mm"`. Anything but a fixed thing is refused at the line: a part
kept apart from a part is not taken yet. It is a statement about each of its parts,
and it places none. The outline of each is at least the distance from the outline of
the thing, box to box as `bodies_apart` is measured, whichever face either is on: a
capacitor on the back is as near a heatsink on the front as one beside it.

A place that is looked for keeps it, as it keeps `bodies_apart` from that thing, with
this distance for these parts: `near=`, `after=` and `before=` along an edge, and a
row beside a part, where the row moves for any part of it that is named. A part with
no place is told as before, the nearest distance given is one that would do, and the
thing is named among what is in the way. A place that is given is not moved. Where it
breaks the distance it is a problem of the solve, one for each part and thing, with
the statements about the part and the `apart`: `C101 is 0.6 mm from 530002B02500G at
(186.055, 149.225), and apart(C101, C105, C106, C107, 530002B02500G at (186.055,
149.225), 5 mm) keeps it 5 mm from it`. A part over a thing on the thing's own face is
told that it is over it, as before, and nothing more.

Every distance said of a part and a thing is a least distance, so the largest holds:
of `bodies_apart` and an `apart`, and of two `apart` statements, which are never a
conflict. One problem is told, the larger's, and where the two are equal the rules'.
A part placed `on=` a thing and kept `apart` from the same thing is a contradiction,
told when the board is solved with both statements, and the part stays where it was
put: `U102 is placed on 530002B02500G at (186.055, 149.225), and apart(...) keeps it
5 mm from it`.

On the bench supply, written so in a copy of its board file with the two boxes taken
out, all 45 parts are placed with no problem and the four electrolytics are 5.03 to
5.09 mm from the heatsink. The four diodes the boxes also held are then 0.51 to
0.57 mm from it, as near as `bodies_apart` lets them be, since nothing says otherwise
of them. Routed once (2026-11-14), the board has no track on the front inside the
heatsink's box, where it had 69.5 mm, and no via; every connection is made, 92.7 mm
of track runs under it on the back, and KiCad's DRC reports no rule area broken. The
corpus board file is not changed here.

**As built, the way a current goes:** the first slice of milestone 3 (decided
2026-11-15) is a statement and a measurement, and the second (2026-11-20) has the
current set how wide the tracks of its nets are. A board file with a `path` whose
current needs no more than `rules(track=)` builds the same files, byte for byte, as
the same file without it.

```python
from pkidl import A, mA

board.path(jack, power, limit, current=500 * mA)
board.path(vin, board.parts("Q101", "Q103"), sw, board.parts("Q102", "Q104"), "GND", current=8 * A)
```

`path(*stops, current=)` is a statement like the others, with its line, and
`pkidl.path` makes one for a block. A stop is a part; a net, as `board.net` gives it or
by its name; or a list of parts side by side, which share the current. A string is a
net's name and never a part's reference: the circuit's name for the net or the one
`name_nets` gave it, looked up at the line in the circuit the path's parts are of. Said
by the net or by either name it is one statement, with one data form, and is measured
once. So is a list of one part, which is that part, and a list of the same parts in
another order. `current=` is a current with its unit, `1 * A` or `500 * mA`, and
anything else is refused at the line, as are two nets in a row, a part twice in one
list, a part at two stops of one path and a path with fewer than two parts in it. A
current that comes back through a part it has been through, as through the second pole
of a switch, is a second path.

A path is a stretch of copper between each two parts in a row, and a stretch is one
net. Two parts in a row are joined by the one net both have a pin on. Parts that share
none are a problem of the solve, with the line, and so are parts that share several
(`path(J1, J2, current=1 A): J1 and J2 share IN and GND: name the one meant between
them as a stop, as in path(J1, "IN", J2, ...)`): the net named between two parts is the
net of that stretch. A net named first or last is no stretch: it says where the path
comes into its first part or leaves its last. A part with no pad on a net named beside
it is a problem (`J1 has no pad on OUT`). An end of a stretch is every pad the part has
on the net, and every pad the parts of a list have, taken as one point.

A stop may be a pin as well, `u1.pin("IN")`, alone or in a list, and is then that pin and
none of the part's others. A part named whole that is on the net by several pins is
measured to all of them as one, which is the way to the nearest where the current goes
to one: a buck's enable pin, on its supply and nearer the jack, read 2.8 mm where its
supply pin is 6.3 mm away. Such a reading says which pins it took for one. Pins of a part
in two stops in a row are the way through it, and no stretch:

```python
board.path(supply, buck.pin("IN"), buck.pin("LX"), coil, load, current=1.5 * A)
```

A pin is on one net, so a current that goes in by one comes out by another, which is
named after it. A pin not on the net it is said to be on is a problem, and a path that
only goes through a part, with no copper in it, is refused.

A build that routes the board measures each stretch on the board that is written, its
tracks and vias as they are, and `Built.routed.paths` has what it found: a `Measured`
for each path, with a `Reading` for each stretch. The paths are in the order
statements have everywhere, whenever they were added: by the file each was written in,
then by its line there, and two written on one line, in a loop, by what they say.

```
path(J1, Q1, J3, current=1 A) (board.py:12): 50.1 mΩ of track, 50.1 mV at 1 A, 1 of its 2 stretches not in it
  IN, J1 to Q1: not joined by track
  OUT, Q1 to J3: 51 mm of track, 0.5 mm at its narrowest, 50.1 mΩ, 50.1 mV; Q1 is on OUT by pins 2 and 3, taken as one
```

What is measured, and what is assumed:

- **Resistance, by track.** The net's tracks are a network of resistors, a track of
  length L and width w being ρ·L/(w·t). ρ is 1.72e-8 Ω·m, copper at 20 °C, and warmer
  copper is more. t is the thickness of the outer copper, which
  `rules(copper=)` says and which is 0.035 mm, 1 oz, where nothing does. The figure is
  the resistance of the whole network between the two ends, so two tracks in parallel
  count as in parallel. A straight 100 mm of 0.5 mm track in 1 oz copper is 98.3 mΩ.
- **What joins.** A track is where its middle line is, and as long as that line; one
  no longer than a tenth of a micrometre is no copper. Two points of a layer are one
  place where they are no more than a tenth of a micrometre apart, and so are two that
  are each one place with a third. A line passes through a point where it is no
  further than that from it, and its point nearest is then one place with that one.
  1. Two tracks of one layer, where an end of each is at one place.
  2. An end of a track to another track of its layer part way along it: where the
     point of that track's middle line nearest the end is more than a tenth of a
     micrometre from each of that track's ends, and the end is no further from that
     point than half that track's width. They are joined at that point.
  3. Two tracks of one layer whose middle lines cross, where they cross, if that is
     more than a tenth of a micrometre from each end of both.
  4. A track to a pad or a via with copper on its layer, where the track's middle
     line touches that copper: at the point of the line within the copper nearest the
     pad's own place, which is where its hole is, or its middle where it has none,
     and for a via its middle. Where pieces of track that lie within the copper join
     several such points to each other, the pad is joined to the nearest of them
     alone, so a track that comes into a pad in pieces counts as far as the one track
     would.
  5. A pad or a via to another pad or via, where the copper of the two touches on a
     layer both have copper on.

  Every track is cut at each end of a track of its layer, and at each point of 2, 3
  and 4 on its layer, that its middle line passes through, and is joined there to
  every other track cut there. A via and a pad have no
  resistance of their own. Nothing else joins: not two ends near each other that are
  not at one place, not an end beside the end of another track, and not a track whose
  copper reaches a pad, a via or another track that its middle line stays off.
- **Copper laid twice is one strip.** Of the pieces of track on one layer between the
  same two places, the widest is the piece: the same track written twice, or two on
  one line that run over each other, are no two conductors side by side, whatever
  else joins either. Two tracks side by side that are not on one line are two,
  however near.
- **Ends that are one piece of copper**, pads over each other or joined by a via with
  no track between, are joined: `joined at one place, with no track between: 0 mΩ,
  0 mV`.
- **Length and narrowest width** are of the way of least resistance between the ends.
- **The drop** is the resistance times the path's current. For parts side by side the
  whole current is taken through the stretch, their pads being one end.
- **The resistance of a pour is not measured.** Ends that no track joins have no
  figure in ohms and read `not joined by track`, with `GND has a pour, whose
  resistance is not measured` where the net has a pour. Where tracks join the ends
  and the net has a pour as well, the figure is given as `at most`, which it is
  whatever the pour carries. What a pour is measured for is the neck of the stretch
  ("the neck of a stretch", below).
- **A figure is printed to three figures**, written out with no exponent: in mΩ and
  mV where that is under a thousand of them, in Ω and V where that is, and in kΩ and kV
  otherwise.
- **A measurement never stops a build.** One that raises is a reading that says what
  was raised (`could not be measured: ...`, `Reading.failed`), and the board is
  written as it would have been.
- **Parts are not counted**: what a switch, a fuse or a sense resistor is between its
  own pads is not in any figure.

A path's total is of its measured stretches, and says how many are not in it. Nothing
measured is a problem or a warning: it is reported. The bench supply's board file says
the way its load current goes, in and out: the limited way through the current
switch's 500 mA position and the four resistors of it, and the way round the limiter.
The switch's other five positions, which carry less, are not said.

**How wide a current needs its tracks.** Every net that is the net of a stretch has
its tracks, all of them and not only those between the two stops, as wide as the
path's current needs to warm them by no more than the board allows:

```python
from pkidl import degC

board.rules(track=0.5 * mm, clearance=0.3 * mm, rise=20 * degC)
```

`rules(rise=)` is how much warmer than the board a track may be, `10 * degC` where
nothing says, and like `copper=` it is said once and written nowhere in the project
itself. The width is Brooks and Adam's fit to the charts of IPC-2152 for an outer
layer, as the source of KiCad's master branch has it
(`common/track_width_calculations.cpp` and
`pcb_calculator/tracks_width_versus_current_formula.md`, read 2026-11-19): ΔT =
215.3 · I² · W^-1.15 · Th^-1, with I in
amps, ΔT in °C, and the width W and the copper's thickness Th in mils, so W =
(215.3 · I² / (ΔT · Th)) ^ (1 / 1.15), taken up to the next whole micrometre
(`pkidl.paths.needed`). At 10 °C in 1 oz copper, 500 mA needs 0.084 mm, 1 A 0.278 mm,
1.5 A 0.562 mm and 3 A 1.874 mm. pkidl routes on outer layers only, and the fit for an
inner layer is not in it.

KiCad 10.0.8's calculator does not reckon so. It is by IPC-2221,
I = 0.048 · ΔT^0.44 · A^0.725 for an outer layer with the track's section A in square
mils, which for 1.5 A at 10 °C in 1 oz copper is 0.5255 mm: narrower than the
0.562 mm here. pkidl uses the fit because IPC-2152 took the place of IPC-2221's
charts in 2009. A width checked against the calculator of an installed KiCad will
not agree with it.

The fit is to IPC-2152's data, and nothing here says where it stops holding: `needed`
gives a width for any current, 45.7 m of it for 1000 A, and what it gives for a
current beyond that data is the fit's and nobody's measurement. A current, a rise or
a thickness that is not more than nothing is refused.

- **The whole net, or the path alone.** The net is laid at the width, branches and all. A
  branch to a fine-pitch part may not fit so. A board left with connections unmade is
  routed again with each path laid first, between its own ends, and everything else round
  it at `rules(track=)`, and that is the board where it leaves fewer unmade
  (`docs/design/path-widths.md`). The path's tracks are then a KiCad group the rules file
  holds to the width, in place of a class.
- **A pin with no room for it is said** (#156, `pkidl.reach`). A track ends at the middle of
  a pad. The widest that can leave it by one of its sides is twice the distance from that way
  out to the nearest copper of another net, less the clearance. That is worked out for each
  pin a path goes to before the router is run, and `Built.tight` has each that comes to less
  than the path's width. Freerouting 2.5.0 keeps a hair more than the clearance: in 0.5 mm
  of room between two pads it brought in a track of 0.496 mm and not one of 0.498 mm
  (2026-12-22), so 4 µm are taken off.
- **The way in to such a pin is narrower, and nothing else is.** The nets with one are
  routed first, by a run let narrow a track into a pin. Freerouting does that where it need
  not and for longer than it must, and to every net it lays, so no other run is let. Each
  stretch it hands back narrower than its class is made the class's width wherever there is
  room for that, and as wide as there is room for where there is not. One still narrow more
  than 2 mm from the copper of a pin with no room has the run thrown away. A stub drawn
  from the pin and given as fixed copper was tried first: Freerouting did not reliably take
  a wide track up from the end of one. That run is made once in a build for a net. What it
  laid from a pin to where there is 0.1 mm to spare each side of the track is fixed in every
  later run; the rest is what the next run starts from, and may be moved.

  What is left narrow is a group in KiCad for each pin,
  `in to U1.17`, with a rule after the class's that holds it to the width it was laid.
  `Built.tight` and the path's reading say how narrow and how long. Nothing here reckons
  what that stretch warms by: only that it is short, and between a pad and wide copper.

  On `bldc-gimbal-1d`, laid out by relation, four paths of 1.5 A at the default 10 °C need
  0.562 mm, and go to a TSSOP with room for 0.496 mm. Eight connections were unmade and
  none of the paths was made. Now one is, on another net, which is what `rise=20 * degC`
  leaves at 0.308 mm, and all four paths are made: 0.034, 0.081, 0.081 and 0.726 mm narrow
  at the path's own pins, 0.176 mm of the last past its pad. KiCad 10.0.8 has the same four
  errors of both boards, holes with no ring, and with the groups taken out nine more, one
  for each stretch in them (2026-12-22).

  The same board with ground poured on both faces and stitched, the back kept `whole`, is why
  only the way in is fixed. The run for what was left unmade was given the narrowed nets'
  track twice, fixed and loose, and did not finish a pass in 50 s. With it once, and all of
  it fixed, two connections were unmade after every run: one phase's track shut in two pins
  of the driver. With only the narrow stretches fixed, a phase that was moved was not brought
  back to its pin. With the way in fixed nothing is unmade, in 2 minutes. That is so with
  0.1 mm to spare and with 0.2; with 0.05 some were left.
- **Never narrower than a track.** A net whose current needs no more than
  `rules(track=)` is laid at that, in the Default class, as a net no path goes
  through is.
- **The largest current, not the sum.** A net on stretches of several paths is as
  wide as the largest of their currents needs. Two paths over one net are often two
  ways through a switch, and nothing yet says which copper two currents share.
- **Parts side by side do not share it out.** The net into a list of parts, and the
  net out of it, is given the path's whole current.
- **A net class a width.** The nets of one width are a net class named for it
  (`0.562 mm`), with the board's clearance. The router is given the classes and lays
  each net at its class's width; `<name>.kicad_pro` has them and which nets are in
  each; and `<name>.kicad_dru`, written beside it only where there is such a class,
  holds each to its width as the least a track of it may be, as an error: a class's
  width alone is what KiCad draws a new track at, and no minimum. Above each rule is
  why, for whoever opens the file: `a path's 1.5 A needs 0.562 mm to warm by no more
  than 10 °C in 0.035 mm copper`, the current being the most a path carries on a net
  of the class.
- **The rules file is the build's, by a line in it.** KiCad reads only the rules file
  named for the project, so the file a build writes has a line under its version,
  `# pkidl's build of this board writes this file, and deletes it when no rule is
  left`, and a build knows its own by it. A board with a wider net is not built over a
  file at that path without the line, or a link: the build says to move it, where it
  wrote over it once and a rule of one's own there was lost. Nothing merges the two. A
  build whose board has no wider net deletes a file with the line and leaves anything
  else alone. The file an earlier build left had held to a class no net was in, and
  KiCad's DRC then had nothing to hold to it: on such a pair, a project with no member
  and the rules file left from a build that had one, KiCad 10.0.8 found no track too
  narrow and said nothing of the rule, where with the member it found the one track
  that was (2026-11-20). KiCad 10.0.8 reads a file with the line: a rule in it that
  every track breaks was found of 63 tracks (2026-12-13).
- **A net is in its class by a pattern only its name matches.** KiCad reads each
  entry of a project's `netclass_patterns` as a regular expression and as a wildcard,
  and takes a net that either matches whole, in the case written. Written as it is,
  the name `V+` is a pattern for `V` and `VV`, `A.B` for `AxB`, `D*` for `DATA` and
  `Net-(U1-Pad3)` for `Net-U1-Pad3`; and a net two classes' patterns match is in
  both, held to whichever's rule is later in the rules file (KiCad 10.0.8, by its
  DRC, 2026-11-20). So a name is written with a backslash before each of `\ ^ $ . |
  + ( ) [ ]`, a brace as `[{]` or `[}]`, since two with backslashes round a name
  matched nothing, and `*` and `?` as `\x2a` and `\x3f`, which leaves the wildcard
  nothing to read (`pkidl.project.exactly`). The router is told of each net by its
  name as it is. What is left: a net named as another's pattern is written, `V\+`
  beside `V+`, is taken with it. A project also has a map from a net's name to its
  classes (`netclass_assignments`), and KiCad 10.0.8 took every name tried from it
  as itself. Patterns are written as most of the demo projects KiCad ships with have
  them: of those that give a class its nets, eight do it by patterns and two by the
  map, and those two have net-class labels in their schematics.
- **A reading says where the copper is narrower than its current needs.** Each
  `Reading` has its path's current and what that needs (`Reading.needs`), and reads
  `0.5 mm at its narrowest where 1.5 A needs 0.562 mm` where the narrowest track on
  the way is narrower. It is reported and stops nothing.

A run that joins what a pour left cut off (`poured`, below) is told of the classes and
their nets as the first run is: a track laid to join a net of a wider class is of
that class, at its width. The pours stand for that run where a track of the widest
class can end in them, whichever net is joined. Where a board is routed again without
its pours, the nets of the wider classes are routed first and alone, as `staged`
routes every class but Default.

On the bench supply (2026-11-20, `scripts/corpus.py`'s build of that board alone, its
pours checked by pkidl's model, then `kicad-cli pcb drc --refill-zones --severity-all
--format json` on the board as written, KiCad 10.0.8), the six nets of the stretches
of its 1.5 A paths are in the one class `0.562 mm`: `/current_limit_r/R_LIM-`,
`N-0000010`, `N-0000014`, `N-0000017`, `N-0000018` and `N-000006`, by the circuit's
names for them. Its 500 mA path needs 0.084 mm, and the two nets only it goes through
stay at 0.5 mm. Of the board's 223 segments of track 112 are 0.562 mm wide and 111
are 0.5 mm. The build says:

```
poured: 0 unrouted, poured-join: 0 unrouted; pours checked by model
    DS101.3 is cut off from the rest of GND: no pour reaches there
    GND keeps its pour: 3.371 mm of track on F.Cu and 1 via join what was cut off to the rest of GND
    DS101.3 is taken off the pour of GND, which joins it to nothing: a track joins it to the rest of GND
    path(CON101, SW101, current=1.5 A) (board.py:115): 13.6 mΩ of track, 20.4 mV at 1.5 A
      JACK, CON101 to SW101: 15.5 mm of track, 0.562 mm at its narrowest, 13.6 mΩ, 20.4 mV
    path(CON102, SW101, current=1.5 A) (board.py:115): 23.9 mΩ of track, 35.8 mV at 1.5 A
      JACK, CON102 to SW101: 27.3 mm of track, 0.562 mm at its narrowest, 23.9 mΩ, 35.8 mV
    path(SW101, U102, SW201, [R204, R205, R206, R207], U103, current=500 mA) (board.py:116): 163 mΩ of track, 81.6 mV at 500 mA
      RAW, SW101 to U102: 40.2 mm of track, 0.562 mm at its narrowest, 35.2 mΩ, 17.6 mV
      /current_limit_r/R_LIM+, U102 to SW201: 68.7 mm of track, 0.5 mm at its narrowest, 67.5 mΩ, 33.7 mV
      N-0000021, SW201 to [R204, R205, R206, R207]: 7.6 mm of track, 0.5 mm at its narrowest, 6.78 mΩ, 3.39 mV
      /current_limit_r/R_LIM-, [R204, R205, R206, R207] to U103: 61.6 mm of track, 0.562 mm at its narrowest, 53.8 mΩ, 26.9 mV
    path(SW101, SW102, U103, SW103, P101, current=1.5 A) (board.py:117): 273 mΩ of track, 410 mV at 1.5 A
      RAW, SW101 to SW102: 63.1 mm of track, 0.562 mm at its narrowest, 55.2 mΩ, 82.8 mV
      /current_limit_r/R_LIM-, SW102 to U103: 124.6 mm of track, 0.562 mm at its narrowest, 109 mΩ, 163 mV
      VOUT, U103 to SW103: 87.3 mm of track, 0.562 mm at its narrowest, 76.3 mΩ, 114 mV
      N-0000010, SW103 to P101: 37.5 mm of track, 0.562 mm at its narrowest, 32.8 mΩ, 49.2 mV
    path(P102, DS102, GND, current=1.5 A) (board.py:118): 39.4 mΩ of track, 59.1 mV at 1.5 A
      N-0000014, P102 to DS102: 45 mm of track, 0.562 mm at its narrowest, 39.4 mΩ, 59.1 mV
```

A 0.562 mm track of `N-000006` on the back fences one pad of the voltmeter off the
ground pour, which the join mends with the pour kept. Ground is in the Default class,
and its joining track is 0.5 mm wide. KiCad finds nothing unconnected, the 4 errors
of copper too near the edge and 309 warnings that the board has at one width, no
relief starved, and no track under its class's width.

**What a width for heat does not do.** At 1.5 A and 10 °C the fit asks 0.562 mm, a
track that warms no more than it may. The way round the bench supply's limiter is
then 273 mΩ where at 0.5 mm it was 318 mΩ, and still drops 410 mV at 1.5 A where it
dropped 476 mV: its four stretches are about 312 mm of track. Resistance goes with length
over width, and the width a current needs for heat does not shorten its path: a drop
that matters wants a shorter way, a wider track than heat asks, or a pour, and
nothing here chooses one.

**The neck of a stretch** (2026-12-13) is the least total width of copper there is to
cut to part its two ends, through all the copper of its net on every layer: tracks,
arcs, pads, vias, and its pours as they fill (`pkidl.neck`). It is measured and nothing
is changed for it. It is a cut, and not the narrowest passage: a pin in a pour on the
four 0.5 mm spokes of its relief has a neck of 2 mm, the current dividing among them,
and two tracks side by side between the same two places are the sum of their widths.
Where one chain of tracks is all that joins the ends it is the narrowest of them,
which the reading says already, and the reading is as it was.

```
GND, J1 to J2: not joined by track; GND has a pour, whose resistance is not measured; a neck of 2 mm in 4 pieces, the widest 0.5 mm of the relief of J1.2 at (109.17, 64.83) on B.Cu, on pkidl's model of the fill
LOAD, [R1, R2] to J4: 31 mm of track, 0.5 mm at its narrowest where 2 A needs 0.926 mm, 15.2 mΩ, 30.5 mV; a neck of 1 mm in 2 pieces, the widest 0.5 mm of track at (191.5, 78) on F.Cu
```

- **A reading has it.** `Reading.neck` is the width, nothing wide where no copper
  joins the ends and None where the ends are one piece of copper. `Reading.across` is
  each piece of copper the cut goes across (`pkidl.neck.Piece`), the widest first:
  how wide it is there, the middle of the cut across it in board millimetres, its
  layer, and what it is of, `track`, `pour`, `the relief of J1.2`, `the copper round
  J1.2`, `the barrel of J1.2` or `the barrel of a via`. `Reading.filled` is what the
  pours were measured on. The reading says the neck, how many pieces it is in, and the
  widest of them with where it is, so that it can be found on the board. A neck whose
  measuring raises is `Reading.neck_failed`, what was raised, and reads `; its neck
  could not be measured: ...` after figures that are what they are without a neck.
- **It is held to nothing.** What a track needs for a current (`needed`) is of a long
  track of an outer layer with no plane near. A neck is often a millimetre long, between
  a pad and a pour, and how warm it runs goes with its length and with what it joins.
  Nothing here reckons what a short neck may carry, so a neck is said and not set
  against a width.
- **The pads of the two ends are each one piece that no cut goes through.** A cut may
  fall round them, across the copper that meets them: for a pad on a relief that is its
  spokes, and for a pad joined all round it is all round its edge. Ends whose copper
  touches have no neck. **Every other pad, and every via, is copper** a cut can go
  across: a pad that bridges a slot in a pour is as wide as the pad is across.
- **A plated hole is its barrel.** A via, and a pad with a hole, has its copper on every
  layer of the net's, with its hole in it. The barrel joins the layers, and a cut can go
  round it on each layer at the edge of the hole: pi times the drill, the barrel's
  plating round, as drawn. Tracks 3 mm wide through one via with a hole 0.4 mm across
  have a neck of 1.256 mm, `of the barrel of a via`. How thick the plating is is not
  known, and a barrel is taken to be as thick as the copper of a face.
- **Which fill.** A zone the board has KiCad's fill of, as a board KiCad refilled and
  saved has, is measured on that fill. A zone with none, as on the board a build has
  just written, is measured on pkidl's model of how KiCad fills it (`pkidl.fill`),
  each piece cut back round each pad that has a relief and the spokes that have their
  copper put in. The reading says which: `on KiCad's fill` or `on pkidl's model of
  the fill`. `just corpus` scores a built board on KiCad's refill of it, and the
  scorecard has each path measured on that.
- **It is never narrower than is said.** The copper of a layer, less the pads of the
  ends and the holes, is cut into triangles whose corners are all on its edge, and the
  least cut along their sides is found as the most that flows from one end to the
  other. A side is a chord the copper has, so what is found is a cut that can be made.
  For it to be the least there is, the chords a least cut is of are put in as sides,
  the cut found is pulled tight, and the narrowest cut of every round is kept. On
  shapes whose neck is known, strips at any angle, strips with a hole, an hourglass,
  pads on spokes, a slotted plane, a plane with holes in rows, chains of track, two
  layers through a via, and strips with holes scattered in them against the shortest
  way through the holes, turned and moved off any grid, it is the neck to within 0.1
  µm (`tests/test_pkidl_neck.py`).
- **It can be said wider than it is where the least cut bends round a lump.** Among
  pads that no cut goes through, scattered with holes in a strip and each reckoned
  exactly, the least cut may go by the corner of one that the cut found does not go by.
  Of 2000 such strips, 9 are said wider than they are by more than 2.3 % and 3 by more
  than 5 %, the most 5.9 %, and none is said narrower. On a board the lumps are the two
  ends' pads and the holes, and every other pad is copper.
- **What it assumes.** A pad's copper is the box, oval or circle of its size, and an arc
  of track is its middle line in pieces no more than a tenth of a micrometre off it. A
  track that stops short of a pad with its round end over it is `not joined by track`,
  its middle line staying off the pad, and has a neck, its copper touching: both are
  said.

On the bench supply (2026-11-21, the build of that board alone, its pours checked by
pkidl's model) each of the eleven stretches of its five paths is one chain of tracks,
and its neck is its narrowest track: nine of 0.562 mm and two of 0.5 mm, each one
piece, of track. On the two vendor boards, as built and refilled by KiCad 10.0.8
(2026-12-13): BB-PWR-8009's 1.5 A ground return has a neck of 1.339 mm, three spokes of
the relief of P2.2, and the Soft Power Switch Mk2's 2 A return one of 0.507 mm, its
track. An earlier layout of the Mk2, that left its return to its pours, has one of
0.2 mm, of track, where the board as routed had been taken to be whole.

Not yet: a track let narrow into a pad it does not fit, a drop checked against one
that is allowed and copper sized for it, which copper two currents may share, a pour
sized or its resistance measured, where the fit stops holding for a large current,
what a current needs of a pour or of an inner layer, and inner layers.
Nor a via sized: every class has the one via, 0.8 mm with a 0.4 mm hole, so a via on
a net sized for its current is not sized for it. A reading counts its barrel as a
resistance and says where it has less copper across than a track for the current
needs, and the neck goes round it at pi times its hole (`docs/design/via-sizing.md`). Nor a rule of one's own beside a build's: a build is not made over it, and
nothing merges the two.

**As built, the outline and the holes:** a part lies inside the board's outline as it
is drawn, and clear of its mounting holes. `board.edge()` is the area the outline
encloses (`pkidl.edge`): the lines and arcs joined end to end, an arc followed to
within a micrometre, a cut-out a hole in it. Five of the fifteen corpus boards are not
the box around their outline: three have rounded corners, one has an arc bitten out of
each corner, and one narrows on a slant to a tab at one side and is 68% of its box.
Each closed line turns board into cut-out and cut-out into board, so a rectangle drawn
inside the outline is a hole in it and one drawn on its edge is a notch. An outline
that does not close, or that encloses two areas apart from each other, is not a board:
that is the one problem `board.solve()` gives, and nothing is placed. A stub of a line
that closes nothing is ignored within the box around the board, since real outlines
have them where an edge is drawn on past a rounded corner. `board.hole(footprint, at)` puts a mounting hole on the board and
tells the solver of it, and `Board.from_inputs` does so for each hole in
`mechanical.json`; `board.fixed` lists them. A hole is the box around its own
footprint, as a part is: the drill alone on the fan controller, a courtyard 6.9 mm
across on the SWR meter.

Neither moves a part. One put outside the outline or over a hole is reported:

```
U2 does not fit on the board: it reaches 1.656854 mm outside the outline at (108.966 mm, 53.932 mm)
U2 is over MountingHole_0.13in at (112.966, 57.932)
```

That is the fan controller's regulator against the left and top edges, in a corner
rounded to 4 mm about a hole. A part that looks for a place (`near=`) looks only where
it is inside the outline and clear of the holes.

A row spreads over the longest stretch of its edge that is clear, across the strip from
the edge to the far side of its parts: clear of the holes that reach into that strip,
and of where the outline is cut back from the edge. Its gaps are equal within that stretch, and a pitch is about
its middle. Only what is fixed narrows a row, never another part, so where a row's
parts go still does not depend on where anything is placed. The fan headers are
6.095 mm deep and 10.3 mm long with their housings, and the holes reach to 2.349 mm
from the edge, so the bottom edge is clear
for 48.698 mm between them: five gaps of 1.4996 mm, and the solver says so
(`row(P3, P4, P5, P6, along=Edge.BOTTOM, pitch="even"): over the 48.698 mm of the bottom
edge that is clear, of 60 mm`).

The router is given the same outline, and each cut-out in it (`Job.outline`,
`Job.cutouts`). Its boundary is the outline's convex hull, in by `rules(edge=)`; what the
hull has and the board has not, each notch and each cut-out, is a keepout, wider by the
same less the clearance the router keeps from a keepout itself. A notch is not left to
the boundary, since from a pad whose copper reaches over its boundary Freerouting lays a
track outside it and says nothing is unmade.

Open after this:

- **A part against an edge is centred along the whole edge**, not along what is clear
  of it as a row is, and is reported where that puts it over a hole.
- **A cut-out left unfinished is ignored**, as a stub is: three sides of a slot drawn
  inside a closed outline leave the board whole, with nothing said.

**As built, a part past the edge** (#34): a USB plug or a DB25 is drawn with a body that
has to stand past the edge to be of use. `place(j1, against=Edge.RIGHT,
outward="socket", overhang=7 * mm)` puts its outline 7 mm past that edge, and
`overhang=True` as far past it as its copper allows: until a pad, or a hole of it, is as
near the edge as `rules(edge=)` let copper be. The choices say how far that is. It goes
with `along=`, `after=` and `before=` as any part against an edge does. With nothing said,
a part past the edge is off the board, as it was.

The edge is a side of the box around the outline, as it is for `against=`, and `overhang=`
is measured from there on an outline of any shape. The part may be past that side, and
over what is cut out of it: a rounded corner, or a notch that opens on it. Past any other
edge, or over a slot inside the board, it does not fit. Its pads are held to the outline
as it is drawn, notches and all, and `overhang=True` does not look for a notch: it is
reported where its pads are too near one. A problem says the most there is:

```
P1.5 is on or past the board's edge, and the rules keep copper 0.5 mm from it: overhang= can be 8.53525 mm at the most
```

Which way round the part is has to be said, by `outward=` or `facing=`: turned for its
shortest connections, a plug could as well open onto the board. What of a part is past the
edge is not counted against an `inside`.

On `pcb-usb-ft245r-parallel-adapter`, whose edge narrows to a tab with rounded corners, the USB
plug is 8.535 mm past the left edge and the DB25 14.74 mm past the right, both by
`overhang=True`. Placed, routed and checked by KiCad 10.0.8 (2026-12-22): no error,
nothing unconnected, and six `silk_edge_clearance` warnings, where the silk of the two
bodies crosses the edge. That silk is the footprints' own and is left as it is.

**As built, the centre and a side:** `place(u1, centre=True)` puts the middle of the
part's outline at the middle of the board. It is one place, so an edge or `between=`
beside it is held to it and reported where they are apart.

`place(led, near=fan, toward=Edge.TOP, within=7 * mm)` says which side of what it is
near the part is on: its whole outline is beyond that part's outline on the side toward
the edge. `side=` stays the face of the board. `toward=` goes with `near=`, is said
once for what it is near, and a part with no place on that side is told so (`R1 has no
place within 4 mm of P1, toward the bottom edge, that is on the front of the board and
clear of the other parts: there is none within 12 mm either, with the board's edge in
the way`). `within=` is still from pad to pad, so toward a side that
what it is near has more of itself on, it has to be longer: a module whose body
reaches 4 mm above its pads leaves a part no place above it within 4 mm.

On the fan controller, with the fan headers in their row, the processor at the centre
and each LED near its fan toward the top edge, the four LEDs are placed, each 1.3 mm
from its header and above it.

**As built, decoupling:** `decouple(part, caps, within=2 * mm)` is a statement, and
`board.decouple` adds it. Each capacitor is placed as `near=` one pin of the part has
it, and one capacitor to a pin: they take the part's pins on a supply in the order
they are named and the order of the pin numbers. A part's capacitors are said in one
statement, so that the order named is the only order there is: two statements for one
part are a conflict.

A capacitor decouples a part by being across one of its supplies and ground, and
which net is ground is for the board file to say, once: `board.ground("GND")`. A ground
is a rail as well. The capacitor goes by the part's pin on the supply, with its own pad
on that supply the one within the distance; its ground pad may be further off. The
part is on both nets: a capacitor to a ground the part is not on is refused. A ground
the board file did not declare is taken for a supply.

Nothing is settled silently. Each of these is a problem, and the capacitor is not
placed:

```
decouple(U1, C2, C8, C9, C12, C1, within=3 mm): C1 is across +12V and GND, and U1 is not on +12V
decouple(U1, C2, C8, C9, C12, C1, within=3 mm): C9 has no pin of U1 on +5V left: C2 is by U1.13 and C8 is by U1.28
decouple(U1, R1, within=3 mm): R1 is across GND and VCC, and no net is said to be ground: say which is, as in ground("GND")
```

The first two are the fan controller. Its processor has two pins on +5V, and three
capacitors are on that net with the regulator's output: the first sketch gave all
three to the processor, and one of them has no pin. The netlist does not say which of
the three is the regulator's, since they are the same part on the same nets; the board
file does, by which two it names for the processor. C12, alone with the processor's
pin 20, is its own. The board file as committed gives the processor C2, C8 and C12 and
the regulator C1 and C9.

The pin was first chosen as the one on whichever of the capacitor's two nets had fewer
pins on it in the whole circuit, taking that for the supply. On a module with five
pull-ups and a header, ground is the smaller net.

Open after this:

- **The sketches for T1, T3 and T4 below write `decouple(part)` with no capacitors**
  and no `board.ground(...)`, so each would be told no net is said to be ground.
  Choosing the capacitors from the circuit is where three on one net with two parts
  cannot be told apart (#29).
- **A capacitor is whatever the board file names**: one across ground and an input
  pin's net, a filter, is placed by that pin like any other.

**As built, routing** (`pkidl.routing`): a router is an engine behind one interface.
It is given a `Job` (the placed footprints, the outline, the net classes, what copper
is there already, the areas to keep out of, the pours, and how to route: `neck_down`,
`fan_out`, `cross_planes`, `quick`) and hands back a `Run`: wires, vias, and how many connections
it says it left unmade. `pkidl.route.Freerouting` is the first; it writes the job as a
DSN file, runs Freerouting on it and reads the session and the log.

`staged(router, job, outdir, name)` routes a board in up to three runs: the nets of
every class but Default first and alone, with neck-down off; everything left around
those, necking where the job's `neck_down` lets a track neck; and, on a board with pours, a last run for what the corridors between the pours
left unconnected, which may cross a signal net's pour and never a power one. It gives
back a `Routed`: the tracks and vias proposed, each once, and each stage's run. Nothing
is on the board until `lay(board, routed)` puts it there. What a router says of its
own work is reported and not trusted: KiCad's DRC judges the board.

`poured(router, job, outdir, name, cut, refill)` is how a build routes: with the board's pours
known to the router, carrying their nets, where that can be shown to hold. A router
told of a pour counts every pad on it as joined, and tracks across the pour can leave a
piece of it apart with pads on it. So the run is checked: the pours are filled
round what was proposed and each poured net's pads, tracks, vias and pieces of pour are
asked to be all joined. Where they are, that run is the routing. Where they are
not, what was cut off is in the result (`Routed.cut`), and it is mended, the smaller
way first.

A run that made every connection and left pads of a poured net cut off keeps its
tracks, and the router is asked for a track to join what was cut off to the rest of
its net: a run named `poured-join`, of the nets cut off alone, with everything laid so
far fixed. What it is told of the pours is how they stand now, by the model
(`pkidl.fill.standing`, which a build gives `poured` as its sixth argument, `refill`):

- **The pours as they fill round the tracks**, less each piece that joins only pads
  cut off: a piece is a plane where it has fill that the copper joins to a pad not
  cut off, as the check has pads joined, and such a pad lying on a piece with a
  relief that does not join it does not make the piece one. A pad on no plane is one
  the router has to bring to the rest of its net. Freerouting
  2.5.0 does not join two planes of a net to each other: handed a piece apart as a
  plane of its own it counts a connection to make and lays nothing (two planes with a
  pad on each, 2026-11-19), so it is the pads that are joined.
- **One pad of each piece apart.** The pads a piece of pour joins to each other need
  one track between them, not one each: all but the first are on no net in the
  footprints the router is given (`pkidl.fill.surplus`, `unnet`), copper to keep clear
  of. A pad with a track or a via of its own stays, with it. They all stay on their
  pour in the board that is written.
- **Less each pad the pour joins to nothing** (`pkidl.fill.unreached`): one no pour
  reaches though one is drawn over it, whose relief has no room, and which a router
  told of the pour counts joined because its middle is inside the outline; and one
  alone on a piece apart, whose relief KiCad calls starved once a track joins the
  pad. The pad is taken off the pour, `(zone_connect 0)` in the board that is
  written, as a starved pad that a track joins is: the pour is cut back from it and
  the track alone joins it. A pad that says it joins no pour, or joins solidly, is
  left as it says.
- **Less what is nearer a piece's edge than half a track** (`pkidl.fill.landings`):
  a track of the board's widest class, where a `path` makes some nets wider.
  Anywhere in what is left, the middle of a track has all its copper in the pour.
  Told of the whole fill, Freerouting 2.5.0 aimed one board's joining track at the
  nearest corner of the pour, 0.3 mm from the pad between two other nets' copper,
  could not lay it there, and tried nothing else in 18 passes (2026-11-19). A neck of
  the pour narrower than a track parts a plane in two, and a part that no pad still
  joined lies on is left out.
- **The pour of a net that is not being joined is a keepout**, as much of it as would
  be its plane: drawn in by half a track, and only the parts a pad of its net lies
  on. The check found it whole, and a track laid for the join does not cross that
  much of it. Two nets joined in one run have each its planes and no keepout of the
  other's: their tracks may cross each other's pours, as in the first run.

It is the model that says all of this, whoever the judge is: KiCad's report names
pads and no copper. Where the model sees nothing cut off that KiCad does, the router
is told nothing new, lays nothing, and the net gives up its pour as before. So it
does for pads on a part of the pour that only the gaps round its own net's pads cut
from the rest: that part is no piece of its own, so it is inside a plane's outline
with the rest, the router counts its pads joined, and a track for another pad can
end in it and reach nothing. The check finds that, and no such join is kept.

What the run lays is checked as the first run was, with the pads taken off. Where the
check finds nothing it is the routing: `Routed.joined` has a line for each net, and
`Routed.taken_off` and `Routed.unjoined` each pad taken off. The two judges do not
ask the same of a join, as they do not of the first run. KiCad's report has each
relief it finds starved beside what it leaves unconnected, of any pad of a poured
net, and a join it reports one after is not kept, whether the join touched that pad
or not: a track would not mend it, so the net gives up its pour, as it does after a
first run KiCad says the same of. The model's check of a join says only what is cut
off, and what it finds starved is asked of the board that is written.

```
C5.1 is cut off from the rest of GND: no pour reaches there
GND keeps its pour: 12.379 mm of track on F.Cu joins what was cut off to the rest of GND
C5.1 is taken off the pour of GND, which joins it to nothing: a track joins it to the rest of GND
```

A check that still finds something cut off is mended the same way, three times at most
(`JOINS`). Nothing is said to be joined that a check did not pass, and the check is all
that decides: every connection a join is asked for is of a net the check is of, so
what the router says it left unmade of one (`poured-join: 1 unrouted`) is reported
and is no verdict. A router that says so of a join the check does not pass is not
asked again. Where the run lays nothing, where the check is not passed, and where a
track for the net would not mend what was found (a net with no pour, a first run that
left connections unmade, a relief that is only starved), nothing laid for the join is
kept, no pad is taken off, and the board is routed again with that net carried by
tracks and its pour beside them, as a board was before. `Routed.cut` has what each
check found, in order, so what a join did not mend is there twice. Which of the two is
the board is by what each leaves unmade: where the one with the net on tracks leaves
more than the first had pads cut off, the first stands, with what a join did mend, and
`Routed.again` says so.

**A pour on both faces** is told to the router on one: the face kept whole, or else the
one with more copper (`pkidl.fill.grounded`). Told of both, it takes each surface-mounted
pad of the net as joined where it lies and then cuts the pour round it to pieces. On the
benchmark's motor board (30 parts, 2026-12-22) that left 9 ground pads cut off on a run
that said it had made everything, and a join asked for 14 connections: those 9, and 5
between pieces of pour that the stitching vias joined, of which it was not told. Told of
the back alone the router takes each pad down by a via and nothing is cut off. A join is
told of both faces, as they then fill, and of the stitches.

The board routed again is asked the same question. Each check asks KiCad afresh, so
one can be KiCad's and the next the model's, and `Routed.judge` names who answered
last. Its pours are still drawn,
round the tracks that carry their nets, and can leave what KiCad's DRC rejects: a pad
whose relief joins a piece of pour that joins nothing else. What the check finds of
that board is in the result apart (`Routed.left`), since it is of the board that is
written. The pour stays, and no track is changed for what is found (decided 2026-11-13).

The router is not given a pour's every corner. The fill goes round each pad and track by
fine arcs, and Freerouting 2.5.0 took ten times as long over a plane with all of them, a
pass of its autorouter 20 to 30 s where it now takes 2. `write_dsn` leaves out what a
curve can spare within 0.01 mm. The check is of the fill itself, as before.

**A pour kept whole** (#46): `board.pour("GND", layer="B.Cu", whole=True)`. A track on that
layer costs the router 12 times its length (`pkidl.routing.AVOID`), so it goes round on
the other face, and where it must cross it does so in a short hop. An unmade connection is
worse than a cut pour, so where a run leaves some unmade (`pkidl.routing.Sparing`):

1. the router starts again from what it laid, with the layer open, and may move any of it
   (`Job.loose`);
2. the run is made again at 3 times the length, and what that leaves is asked for so too;
3. where that still has connections unmade, the whole board is routed from nothing with
   the layer open, and that is the board where it leaves fewer (`pkidl.routing.opened`),
   which `Routed.again` says.

A run that joins what a pour left cut off is not held off any layer: its tracks are of the
pour's own net.

`Built.whole` has, for each such pour, the share of it that is copper by pkidl's model and
the track each other net has on the layer, whatever laid it. Copies of the six corpus board
files that pour the back, as they are and with `whole=True` (2026-12-22, checked by KiCad
10's DRC, whose fill the share is of; Freerouting on a machine shared with other work):

| Board | Unmade | Other nets' track on the back, mm | Back that is copper | Vias | Track, mm | Build, s |
|---|---|---|---|---|---|---|
| ESP-12E breakout | 0, 0 | 69.5, 22.4 | 52%, 72% | 1, 6 | 142, 135 | 6, 7 |
| Bus clock | 0, 0 | 599.5, 31.8 | 77%, 90% | 2, 8 | 1110, 1267 | 42, 68 |
| Bench supply | 0, 0 | 636.4, 143.2 | 75%, 83% | 3, 24 | 1236, 1491 | 39, 44 |
| BB-PWR-8009 | 0, 0 | 18.7, 18.7 | 59%, 59% | 6, 6 | 54, 54 | 6, 58 |
| Mk2 power switch | 0, 0 | 167.4, 167.4 | 57%, 57% | 11, 11 | 378, 378 | 515, 1014 |
| Fan controller | 0, 0 | 216.5, 30.9 | 80%, 86% | 42, 40 | 864, 850 | 44, 46 |

The BB-PWR-8009 and the Mk2 were not made whole with the back held at either cost: each
is the board it was, and takes longer to come to. Since #157 a path on a net with a
layer kept whole asks no wide track of it, and the BB-PWR-8009 is routed at the first
cost, in 9 s, to much the same: 18.9 mm of other nets' track on the back, 4 vias. What I
tried beside it, on the ESP-12E breakout: the layer closed outright leaves 9 connections
unmade; Freerouting's optimiser and other via costs change nothing worth having. On the
motor board: Freerouting stops after 10 passes with no gain, which is no setting of
2.5.0, and a limit of 8 or 14 on the passes of the first run leaves twice the track on
the back (196 and 163 mm, for 83). The cost is not one the boards rise or fall by in
order (the bench supply is made whole at 12 and at 2, and not at 5, 8 or 30), so 12 is
the best of eight tried across them and no law. Freerouting 2.5.0 has to be told of the
cost before the planes: after one it reads neither the cost nor the nets, routes nothing
and says nothing is unrouted.

**A pour round some parts** (#157): `board.pour("VIN", layer="F.Cu", around=[q1, q3, c115])`
(`pkidl.around`). It takes parts and pins, is drawn once they are placed, and is worked
out again at each build, so it is where they are.

- **Its outline** is the hull of the net's pads on what is named, each grown by the
  clearance. Its pads join it solidly: a relief of four half-millimetre spokes would be
  the neck of a pour that is there to carry a current. They take more heat to solder.
- **It fills where a pour over the whole layer would**: its priority is above the highest
  of those.
- **Two of different nets share the room** where their outlines come within the clearance
  of each other: each part of it goes to the one whose pads are nearer, whatever order
  they are said in. What each gives up, in square millimetres, is a line of
  `Built.shared`, and so is one that other nets' pads or pours leave in pieces, with the
  pads on each.
- **The router** is told of it, so a pin of the net in it is joined by it. It is written as
  an area of wiring and not as a plane, which Freerouting 2.5.0 can reach from its own
  face only, never from the other by a via. Other nets' tracks are kept out of it by
  strokes laid across it for the router alone (`pkidl.around.held`), which leave room by
  each pad of another net for a via to the other face: free to cross, the router fenced
  the solar charger's sense and battery pours into pieces with signals. A connection that
  is left for it is asked for again with the pours open, as for a layer kept `whole`.
- **A `path`** with both ends of a stretch in one piece of it is carried by it, and so is
  one on a net with a layer kept `whole` for its pour. A net all of whose stretches are
  carried has tracks as wide as any net's, not as wide as the current asks. The reading
  has the neck of the stretch through its pour, as before, and says where it is narrower
  than a track for the current would be: `a neck of 2 mm where 8 A needs 5.647 mm`. That
  is a long track's width, and a neck a millimetre long is cooled by what it joins, so it
  is said and fails nothing.

The motor driver's battery and three phases are four such lines. Its driver is a TSSOP,
and no wide track is asked for at it: the phases have necks of 0.61 to 0.79 mm, and the
battery one of 1.92 mm, where 1.5 A needs 0.308 mm.

One thing is mended (decided 2026-11-14, and as it is now 2026-12-22,
`pkidl.routing.relieved`). A pad whose relief a pour starves, and that its net joins by
something else, the pour on the other face, a via or a track, is joined to its pours
solidly: `(zone_connect 2)` on that pad in the board that is written. No connection of the
board changes, and nothing is routed again for it, whoever judges. What it costs is said:
the pad takes more heat to solder. The pours are then filled and checked again, by KiCad
where KiCad is the judge, since a pad joined solidly can change what another's relief
reaches, and again until a check names no pad to change, five checks at most. Each pad is
a line of `Routed.solid`:

```
P5.5 is joined solidly to the pour of GND, which starved its relief on F.Cu: it takes more heat to solder
```

`Routed.left` is what the last check found. A starved pad that nothing else joins is
there, left exactly as it was, and so is one still starved after the fifth check. Named
by KiCad of a run with the pours known, such a pad still sends the board to be routed
again.

Whether something else joins it is asked of pkidl's model, with that relief on that face
taken to join nothing (`pkidl.fill.otherwise`): the pad has to be with the most of its
net's pads all the same. A pad that says how it joins a pour, itself or by its footprint,
is not overridden. Until 2026-12-22 a pad a track joined was taken off its pour instead,
which left a pad starved on one face and joined on the other an error by KiCad's DRC.
Nothing in a board file asks for any of this. A board with no pour, and one whose pours
starve no pad, is written byte for byte as before.

Where the model is the judge it finds the starved pads itself, of the board that is
written (`pkidl.fill.starved`): a pad with a relief of which a spoke has its copper,
and fewer than two spokes reach a piece of the fill that another pad of the net is
joined to or a via of the net is on. A piece that only the pad holds is an island, and
spokes into it do not count. A track of the net that leads out of the pad on that face
counts as a spoke beside one into the pour, as KiCad's does. It is not asked this of a run
with the pours known.

Who checks: KiCad, where it is installed. A build writes the board with what was
proposed laid, has `kicad-cli pcb drc --refill-zones` fill it to the board's own rules,
and takes what KiCad reports unconnected (`pkidl.kicad.unconnected`): its word decides,
since its fill is the one the board will have. Where KiCad is not installed, or does not
finish, `pkidl.fill.cut_off` answers from pkidl's model of that fill, below, and
`Routed.judge` says which it was: `KiCad` or `model`. Decided 2026-11-13, after the model
was found, twice by then and five times in all, to pass a pad KiCad leaves unconnected.

So a net is left to its pour only where its pour was checked to carry it. The check is
of the nets that have pours. What the router says it left unmade of the others, and
of a board routed again with no pour, is in each run and is the router's word, as it
was: KiCad's DRC judges the board.

The model is of KiCad's fill, and a model can be wrong. It is meant to be wrong
only toward calling a pad cut off that KiCad joins, which costs a second run of the
router and not a board with a pad left unconnected. What it models:

- A pad is joined to a pour by the spokes of its thermal relief, and by two of them,
  which is what KiCad asks before it calls a relief starved. A spoke counts where the
  fill covers its whole width out past the gap and the fill's least width beyond.
- Spokes are at the pad's `thermal_bridge_angle` where it says one; else along a pad's
  sides and on a round pad's diagonals, about the middle of its copper, which a drill's
  offset puts off its hole. The defaults are measured on fills KiCad made: of the corpus
  references as their own designers' KiCad filled them, every spoke found is within
  8 degrees of that (251 on round pads, 476 on rectangular, 195 on oval). No corpus pad
  says an angle of its own.
- The gap and the spoke's width are the pad's own where it says them. Solid, or no
  connection, is as the pad, its footprint or the zone it lies in says.
- The fill is cut away, by its gap, round every pad of the net that has a relief, and
  what that leaves thinner than the fill's least width is gone: a pad in the only way
  through a wall parts the pour. A pad is joined to each piece a spoke of its reaches,
  with two spokes in all; a spoke has its copper across the pad's own gap and beyond.
  KiCad may join two neighbouring pads spoke to spoke, and the model does not.
- A pad of the pour's own net that joins no pour is cut back from like other copper,
  and other copper is kept the clearance its pad or footprint asks for itself.
- The fill is inside the outline as it is drawn, cut-outs and all, and as far from an
  unplated hole as KiCad asks.

It has been wrong the dangerous way five times, each found by trying to break it, each
confirmed by KiCad 10.0.6 but the first, and each now a test: a pad taken as joined
for lying in the pour; a spoke counted across the gap round a neighbouring pad of its
own net; a pour filled over a pad of its own net that joins no pour; a pad's own
clearance not kept; and the gap round a pad of the net, which parts the pour where the
pad is in the only way through. Two boards of such cases, one case to a net, were filled
by KiCad and by the model: of the twenty-two with a pour the model now joins none that
KiCad leaves unconnected, and is the stricter on four. That is why KiCad is asked where
it is there.

KiCad's verdict is its unconnected items, and with them any pad it joins by fewer
spokes than it asks (`starved_thermal`): connected, by its fill, and an error by its
DRC, so not a pour to leave a net to.

Of starved reliefs the model is not KiCad either, and here it errs toward naming a pad
KiCad passes. Six boards built from the fan controller's and the next-bus clock's board
files were filled and checked by KiCad 10.0.8 and by the model: KiCad named six pads
starved, all of them with spokes into an island, and the model named those six and
twelve more. KiCad counts a spoke the model's stricter test does not, and it passed
some pads whose every spoke is into a piece of fill that nothing else of the net
touches; what tells those from the ones it names was not found. A pad the model gives
no spoke at all is not called starved, though KiCad may count one. Under the model a
pad can so be taken off a pour that KiCad would have left it on, with a track joining
it either way, and that is all the model's word can cost here. On the clock placed for
hand assembly both name C5.1 and ESP1.2, and with those two pads off the pour KiCad
finds no error and nothing unconnected.

On the T0 board the first run stands: ground is its pour, with one segment of track and
a via bringing the module's ground pad to it, where it had seven segments; KiCad finds the same
eight errors and nothing unconnected. On the fan controller the first run makes every
connection by the router's count and leaves a pad of ground cut off, which the build
says:

```
P2.3 is cut off from the rest of GND: on a piece of its pour on B.Cu that is apart from the rest, fenced in by tracks of +5V, PGEC
```

A run to join it lays 2.9 mm of track and a via, with the pad taken off the pour. The
check finds nothing cut off, and ground keeps its pour. Before the router was given the
board's rounded corners (#13) the first run left three pads cut off, the run to join
them could not, and a third run carried ground by tracks.

A build routes with `neck_down` and `fan_out` off: a class's track width is
the least its rules allow, so a track that narrows into a pin is an error, and in
Freerouting 2.5.0 the fan-out stage narrows its stubs to three quarters of the track
width whatever the neck-down setting is. On the fan controller the 27
tracks KiCad found at 0.1874 mm under a 0.25 mm minimum are none.

The stages are the ones `spike/` routed its boards in, moved; its boards are built
through them. The flags a stage sets are Freerouting's reasons (a router that may neck
narrows a wide track along whole runs; against planes its optimizer and fan-out cost
minutes for nothing), said in terms another router could answer.

Open after this:

- **A `Run` says a number**, not which connections are unmade. The charter's "routed,
  partly routed, infeasible or not found" needs the nets named, which Freerouting's
  log does not give and its REST API does.
- **Stages come from net classes**: a class other than Default is routed first. The
  nets a `path` makes wider are the only ones a board file has words for yet.

**As built, the build** (`pkidl.build`): `board.rules(track=, clearance=, edge=)` and
`board.route()` are statements like the rest: each is said once, and a second `rules`
that gives a width differently is a conflict with both lines. `board.build(dir)` solves
what was said, puts each part where the solution has it, draws each kept area as a rule
area on the faces it holds on, has the router route the board if the board file said
`route()`, and writes `<name>.kicad_pcb` and `<name>.kicad_pro` into `dir`, and
`<name>.kicad_dru` where a `path` makes a net wider, the name
being the directory the inputs came from unless `name=` gives another. It gives back a
`Built`: the two files, the solution, and what the router proposed.

A board is not built from statements that conflict or do not hold, with a part nothing
places, or with `route()` and no `rules`: `BuildError` says each, with its line, and
nothing is written. A router that leaves connections unmade does not stop the build:
its number is in the result, and KiCad's DRC judges the board. The `Board` is not
changed by building it, so it can be built again.

**As built, the silkscreen:** the last thing a build does is put each part's reference
where it can be read (`pkidl.silk`): above, below or beside the part, off pads, holes,
other text, the bodies of other parts and the board's edge, at the size its footprint
gives it and then at 0.8 mm. It is no nearer to another part than to its own. One with no such place is on the fabrication layer, where
the assembly drawing still has it, and is not printed; `Built.unprinted` says so. A
mounting hole's `REF**` names nothing and is not printed. It is done after the board is
routed, and moves no copper, part or via.

**As built, labels:** `label` is a statement about what is printed by a pin or a part.

```python
board.label(header, {1: "5V", 2: "GND", 3: "SDA", 4: "SCL"})
board.label(header.pin(1), "5V")  # the same, a pin at a time
board.label(header)               # each pin by its net's name
board.label(led, "PWR")
```

It is said of the part and not of a place, so it moves with the part. Two texts for one
pin are a conflict with both lines. With no text it is the net's name as it is when that
is said, the last of it where the net is on a sheet (`/power/5V` is `5V`); a net KiCad
named itself, `Net-(P1-Pad2)`, is refused, and wants a text or `name_nets`.

A line of pins has its labels in one line on one side of it, beyond the part's body: the
side nearest the pins that has room for all of them, toward the middle of the board where
both do. They are level where the pitch lets them be, and otherwise turned to read
upwards. A header of two rows has each row on its own side, or by the board's edge both
on the other, the far row's beyond the near one's. No label is past another pin that has
none, whose it would seem, nor past another part. Where one line does not fit, as many as
do are in one and the rest in another. A part's label is by the middle of a side of it,
and nearer to it than to any other part.

A label is 1 mm high with a 0.15 mm line, what JLCPCB asks for at the least, and 0.9 or
0.8 mm where that fits more of a part's pins or fits them in one line: 0.8 mm is the
least PCBWay prints legibly (both from their capability pages, 2026-12-22). There is no
option for it. Labels are placed after routing, off the holes of vias, and before the
references.

The placement keeps room for them: on the part's face, a box beside its line of pins as
deep as the longest label, and one for a part's own label. Where that is comes from the
function that prints them (`pkidl.silk.place_labels`), asked with only the parts there
that are given their place or are placed before it, so on the side away from the board's
edge. What is `near=` something, or in a row beside a part, looks for its place outside
that room, and `within=` is measured as it was. Where it has none there, or another part
is then left with none, it is placed as if there were no label, and the label it covers
is in `Built.unprinted`: a label does not fail a board that builds without it. A part
whose place is given does not move for a label. Tracks and vias may be in the room. On a
board with a layout a new label moves what is in its room, where that has a place
outside it that leaves what is placed by it holding, and `Solution.changes` names the
label.

Not done: a label under a part that stands over the board on a socket, where the space
beside its pins is, is not offered, and is said to have no place.

**As built, stitching** (`pkidl.stitch`): `board.stitch("GND", every=5 * mm)` joins a
net's pours on the two faces with vias. A pour may be said after it, so what it needs is
asked when the board is solved: a net with no pour on one of the faces is a problem with
the line of the `stitch`. The vias are on a grid of that pitch, and where the grid is
taken others go in beside it: no place with room for a via is further than 0.8 of
`every` from one. A piece of pour that no pad is on, which the fill would drop, or whose
pads are cut off from the rest, gets a via wherever one fits. They are not the router's.
Each time a board is tried they are worked out from the copper it has and put in, before
KiCad or the model is asked what the pours leave cut off, so the board that is checked
has the vias of the one that is written, and pads that a via joins are not routed again.
The size is the net's class's, and nothing in a board file says another. `REACH`, the
0.8, is a choice: at 0.71, what a square grid itself leaves, a via moved a little off the
grid had others put in beside it.

SparkFun's soft power switch, and the fan controller with ground poured on the front as
well, each on the same tracks with `board.stitch("GND")` and without (2026-12-22, KiCad
10's fill and DRC). The fan controller's tracks are those of its own board file, routed
with the one pour on the back. Its error is a starved relief of C7, whichever way:

```
                      vias   uncon   errors   split pours   pieces of ground apart
soft power switch       11       0        0             1        3
  stitched              32       0        0             0        1
fan controller          41       0        1             1        2
  stitched             119       0        1             0        1
```

On what the router first made of the fan controller with both pours known, before
anything is joined by track, KiCad finds three unconnected without and one with.

Working out where the vias go took 0.4 to 1.7 s on the first and 2.6 s on the second,
once for each routing the build tries: five on the first.

**As built, a layout that is kept** (`pkidl.keep`, `pkidl.layout`, #154): solved from
nothing, a small change moves nearly everything. `Board.from_inputs(__file__,
layout="layout.json")` names a file beside the board file. A build that succeeds writes in
it where each part is, and the next starts from it. It is an input, committed with the
board file: a part to a line, so that a diff of it is what moved. Deleting it lays the
board out from nothing.

A part stays where what is said of it holds, not where it would be chosen again: anywhere
within its `within=`, anywhere along the edge it is `against=`, either way round where
nothing says. An even row, `centre=True`, `between=` and `along=` are places, and follow
the board. A row stays or moves whole, and one beside a part follows that part away. Where
a part whose place is given comes down on another, the other makes way, to the nearest place
that holds. Where one that looks for its place has none, the fewest near it make way, and
never a part held to an edge or a point. Only where that does not do, and laying it
out from nothing does better, is it laid out from nothing. `Solution.changes` says it:

```
P1 moved 3.756 mm: its footprint is Connect:USB_Micro-B, and was Connect:USB_A
C1 moved 1.4 mm: where it was, C1 and P1 overlap (board.py:16, board.py:10)
R1 moved 2 mm: it makes way for R2, which had no place with it where it was (board.py:25)
```

On the benchmark's `usb-parallel` written by relation, `usb-parallel-revised` moves 20 of
the 23 parts from nothing, and 7 from the layout: the new connector, the processor at the
centre of a narrower board, and five by them that one or the other now overlaps. The solve
is 0.1 s for 1.2 s (2026-12-22). A placement that goes round several from nothing does not
from its layout, where nothing is placed again.

**As built, the copper that is kept** (`pkidl.copper`, #154): the file has the router's
tracks and vias as well, one to a line by net. A stretch of track stays where its net is
as wide as it has to be now, and it is as far as the rules say from every pad, hole, area
kept clear, edge and other net. What hangs then is dropped, back to a pad that did not
move, a via, a pour or another track. A net whose path is wider now keeps none of its thin
track, and a layer newly said to be `whole=True` keeps no track. The router has the rest as
fixed, and is not run where nothing is left to join: built again with nothing changed, the
board and the file are the same bytes, and no router is run.

Where that leaves a connection unmade, the kept copper near it is let go, a little further
each time (`TURNS`), and the board is routed again. The router is run four times round
kept copper at the most (`RUNS`), and then once from nothing, which is the board only where
it leaves fewer unmade. Where less than a quarter of the track could stay (`LEAST`), or
where the first run leaves more than four connections unmade (`FEW`), it is routed from
nothing at once. `Built.kept` says it:

```
125.0 of 410.3 mm of track and 2 of 22 vias stay as they were
Net-(D1-Pad2): C3.1 is in its way
Net-(R8-Pad2): U1, which it joins, moved
```

A build that leaves a connection unmade does not write the file (`Built.unsaved`): the next
starts from the last that was whole. Pads taken off their pours, or joined to them
solidly, stay so, and paths that were laid first are known as that. A track narrowed into
a pin with no room for it stays as narrow, with its group and its rule; a net that has
lost one is laid whole again, narrowed as in a first build. The strokes that keep other
nets out of a pour round parts are no copper and not in the file, and leave room for the
kept tracks that cross it. Stitching vias, labels and references
are worked out each time. The grid of the vias is the sheet's and not the outline's, so
that an edge that moves takes none with it; a reference moves only beside a via that did.

What is not as it was, of the board's track and of its vias, as the benchmark counts it
(`bench.differences`), with the board routed by Freerouting 2.5.0 (2026-12-22). A cell
with a dash is a change whose parts have no place from nothing:

| change | from nothing | from the layout |
| --- | --- | --- |
| `usb-parallel` to `usb-parallel-revised` | 98 %, 100 % | 72 %, 92 % |
| the same, with ground on both faces, one kept whole, and stitched | 98 %, 57 % | 71 %, 45 % |
| `motor-driver` to `motor-driver-revised`, poured as that is and round its power parts | 99 %, 88 % | 98 %, 87 % |
| `fan_controller`, a capacitor half as large again | 84 %, 100 % | 3 %, 2 % |
| `fan_controller`, a resistor nearer its pin | — | 6 %, 11 % |
| `fan_controller`, the right edge 2 mm in | 93 %, 100 % | 88 %, 98 % |
| `fan_controller`, a part added | 61 %, 54 % | 1 %, 1 % |
| `nextbusclock`, a regulator half as large again | 43 %, 100 % | 14 %, 0 % |
| `nextbusclock`, a resistor nearer its pin | — | 7 %, 0 % |
| `nextbusclock`, a part added | — | 20 %, 0 % |

Every one of them is whole. Where the part most of the nets end on moves, as the processor
at the centre of a board that is narrower does, most of the track is laid again. On
`motor-driver-revised` 148 of 901 mm could stay, and it is routed from nothing at once. A
revision can take longer than from nothing: by the runs round kept copper where one or two
turns are needed, and where parts that stay where they were are harder to route between.

A run of Freerouting 2.5.0 for some of the nets knows nothing of a via on any other, and
passes over it. Every such run, a join of what a pour left cut off among them, is given
the copper on the other nets as areas kept clear (`pkidl.route.alone`).

Copper is not moved with the parts it joins. On `usb-parallel-revised` no net is wholly
between parts that moved by one shift, and on `motor-driver-revised` 57 of 901 mm of track
is.

The T0 board file above is `corpus/t0/esp12-breakout_ESP12Breakout/board.py`, and a
test holds the two to the same text. Built, refilled and checked by KiCad 10.0.6, then
scored (`scripts/corpus.py build`, `kicad-cli pcb drc --refill-zones --save-board
--severity-all`, `scripts/corpus.py score`: the steps of `just corpus`, 2026-11-11):

```
tier board                           parts nets  err warn uncon  vias  track mm
t0   esp12-breakout_ESP12Breakout        8   22    8   22     0    10     200.9
       built from its board.py           8 same    8   13     0     2     138.3
```

The eight errors on each are the same eight: `malformed_courtyard`, all on U1, whose
footprint is the reference's own. The built board's 13 warnings are all
`silk_over_copper`.

Both corpus board files, as the Corpus workflow scored them on 2026-11-13 (run
43485652557, KiCad 10.0.6 and Freerouting 2.5.0, the same steps):

```
tier board                                        parts nets  err warn uncon  vias  track mm split pours board.py
t0   esp12-breakout_ESP12Breakout                     8   22    8   22     0    10     200.9           0       29
       built from its board.py                        8 same    8   13     0     1     142.4           0
t2   fan_controller_fan_controller                   49   43    0   42     0    23     534.0           0       65
       built from its board.py                       49 same    0  218     0    23    1085.4           1
```

The fan controller meets milestone 2's bar: its circuit's netlist, all 49 parts placed,
nothing unconnected and no DRC error, beside a reference that has none. What the row
also says, and the bar does not ask:

- **Twice the track**, 1085 mm to the reference's 534. Ground was carried by tracks in
  this run: with the pour known the router left pads of ground cut off, KiCad said so,
  and the board was routed again without it. Since the router was given the board's
  rounded corners (#13) ground keeps its pour, and the board has 824 mm and 41 vias.
- **218 warnings to 42**: 188 are reference text over pads and over other text (#26),
  and 30 are silk by the board's edge, where the fan headers' housings are.
- **The ground pour is in two pieces**, joined by track, where the reference's is one.
  Since #13 it is one.

On T0 the pour does carry ground, by KiCad's word: one via and 142 mm of track, where
with ground routed by track it had 157 mm. Its
pour is one piece by the count, with about a fifth of the back bare under the module:
tracks on the back fence it off, no pad of ground is in it, and KiCad removes it.
Nothing in a board file said then which layer to keep for a pour, and nothing in the
scorecard how much of a pour is left. Since #46 `whole=True` does, and the scorecard has
the share of each pour that is copper.

Open after this:

- **Reference text is where the footprint has it**, which on this board is over pads:
  the 13 warnings. (Since #26 a build moves them clear, "As built, the silkscreen".)
- **The pour is not a statement.** `board.pour("GND", layer=)` draws a zone when it is
  called, as `Board.pour` always has, and has no line of its own. (Since #19 it is one,
  with its line, and is still drawn when it is called.) A build does tell
  the router of it (`poured`, above), and does size it: a pour
  that does not say its clearance or its thermal gap has both from the board's rules,
  as near other copper and its own pads as a track may be, where a zone drawn by hand
  has 0.4 and 0.5 mm. The thermal gap is not made wider than that by rules that ask
  more clearance: it is between a pad and its own net. On the fan controller, whose rules say 0.2 mm, that is the
  difference between two ground pins of its headers with too few spokes into the pour
  and none.
- **Telling the router of a pour, on the fan controller** (#19), before `poured` was
  built. Kept off the pour until a last pass, Freerouting 2.5.0 left 2 connections
  unmade: a whole layer of a two-layer board is the pour. Free to cross it, it made
  every connection by its own count and left the back with 16 short tracks and no
  ground track, and those tracks fenced off 26 mm2 of the pour with the via of a
  capacitor's ground pad inside it: unconnected, by KiCad's. Filling the pours
  round what was routed (`pkidl.fill.prefill`) finds that, and the router asked to
  join the pieces did not, with the other tracks fixed or free to move. Decided
  2026-11-13: a build routes with the pours known, checks each poured net is one
  piece, and where it is not says what was cut off and routes again with that net
  carried by tracks. That is `poured`, above.
- **Every net is in one class**, with the board's one track width and clearance,
  but for the nets a `path` makes wider, each in a class of its width. Classes of
  another clearance wait for words that say which nets need one.
- **The build does not have KiCad check the board it writes.** It asks KiCad one thing,
  where KiCad is installed: what the pours leave unconnected (`poured`, above). Refill
  and DRC of the finished board are `just corpus`'s, on the files the build wrote.

Question 5, units: both. A length is `1.27 * mm`, `50 * mil`, `0.1 * inch`, or the text
`"1.27mm"`, `"50mil"`, `"0.1in"`, and is kept as a whole number of nanometres, as KiCad
stores it, so the three are one value. A bare number is refused rather than taken for
millimetres. `align(..., grid=)` means the parts are a whole number of grid steps from
each other, across and along; it does not put them on a grid fixed to the board, which
has no physical meaning for a board that plugs into a breadboard.

## API style: a board you add to, made of statements

`board.place(...)` records an intent; nothing moves until the build solves them all
together. The working choice:

- **The board is added to** (`board.place(...)`, `board.add(...)`), and each call
  returns the statement it added, an immutable value that can be named, inspected or
  removed.
- **Order never matters.** Statements are solved together; two that contradict each
  other are a reported conflict naming both source lines, never "last one wins".
- **Blocks and variants are functions that return statements**; `board.copy()` makes a
  variant explicitly.

The alternative is pure values: every call returns a new board (`board =
board.place(...)`), as in build123d's algebra mode. Both are written out below on two
boards, to compare.

### T2: `fan_controller_fan_controller`

**As built:** the board file below places all 49 parts with no problem and builds a
board Freerouting routes with nothing left, every track at the 0.25 mm the rules say.
What it has that the first sketch had not: the fifth channel, the fan input from the
host; the two headers on the top edge as a row, since each alone is centred on the
edge; ground declared, and the capacitors that are the regulator's; `rules(...)`; and
distances behind the fan headers that leave room for their housings, 5 to 7 mm where
the sketch said 2 to 5, with each tach pull-up said to be on the side of its header
toward the top edge: nearest its pin, it went into the gap between two housings. The encoder is against the right edge where the sketch had it
at the top, which the input header has. It solves in under a second, and
what KiCad says of the built board is under "As built, the build", with its row in the
scorecard.

A PIC24 (U1) driving four PC fans: each fan channel is a 4-pin fan header, an NPN
low-side driver with its base resistor, a pull-up on the tach line, a status LED with
its resistor, and a 12 V decoupling capacitor. A fifth channel reads a fan's PWM input
(P1, Q1, R14). A 7805 (U2) makes 5 V; a rotary encoder (SW1) and a programming header
(P2). Board 60 x 37 mm with four 3.3 mm holes.

**Added to, with a block function.** This is the board file as committed
(`corpus/t2/fan_controller_fan_controller/board.py`), and a test holds the two to the
same text:

```python
"""Fan controller: four PWM fan channels, the fan input from the host that they follow,
a processor, a 5 V regulator, a rotary encoder and a programming header."""

from pkidl import Board, Edge, mm, place

board = Board.from_inputs(__file__)  # the circuit, outline, holes and footprints beside it
board.rails("+12V", "+5V")
board.ground("GND")
for q in board.parts("Q1..Q5"):  # a SOT-23 does not say which pin is which
    board.annotate(q, pins={"B": 1, "E": 2, "C": 3})


def fan_channel(fan, driver, base_r, tach_r, led, led_r, cap):
    """A fan header with its driver, tach pull-up, supply capacitor and status LED."""
    return [
        place(driver, near=fan.pin(4), within=6 * mm),
        place(base_r, near=driver.pin("B"), within=4 * mm),
        place(tach_r, near=fan.pin(3), toward=Edge.TOP, within=6 * mm),
        place(cap, near=fan.pin(2), within=5 * mm),
        place(led, near=fan, toward=Edge.TOP, within=7 * mm),
        place(led_r, near=led, within=3 * mm),
    ]


# The fans plug in along one edge, each with its channel behind it.
fans = board.parts("P3..P6")
board.row(fans, along=Edge.BOTTOM)
for parts in zip(fans, board.parts("Q2..Q5"), board.parts("R15..R18"), board.parts("R10..R13"),
                 board.parts("D1..D4"), board.parts("R7", "R8", "R9", "R19"),
                 board.parts("C3..C6"), strict=True):  # fmt: skip
    board.add(*fan_channel(*parts))

# The processor in the middle, with the capacitors that are its own and the parts on
# its pins.
u1, u2 = board.parts("U1", "U2")
board.place(u1, centre=True)
board.decouple(u1, board.parts("C2", "C8", "C12"), within=3 * mm)
board.place(board["R1"], near=u1.pin(1), within=3 * mm)
board.place(board["R5"], near=u1.pin(10), within=4 * mm)
board.place(board["R6"], near=board["R5"], within=3 * mm)
board.place(board["C11"], near=u1.pin(3), within=3 * mm)

# The regulator by the edge, its capacitors on its pins and the bulk capacitor by its
# input.
board.place(u2, against=Edge.LEFT)
board.decouple(u2, board.parts("C1", "C9"), within=3 * mm)
board.place(board["C7"], near=u2.pin(1), within=6 * mm)

# The fan input from the host and the programming header along the other long edge,
# and what conditions the input's two signals.
p1 = board["P1"]
board.row([p1, board["P2"]], along=Edge.TOP)
board.place(board["Q1"], near=p1.pin(3), within=4 * mm)
board.place(board["R14"], near=board["Q1"].pin("B"), within=2 * mm)
board.place(board["R2"], near=p1.pin(4), within=3 * mm)
board.place(board["R3"], near=board["R2"], within=3 * mm)
board.place(board["C10"], near=board["R3"], within=3 * mm)
board.place(board["R4"], near=board["C10"], within=3 * mm)

# The encoder where a hand reaches it.
board.place(board["SW1"], against=Edge.RIGHT)

board.rules(track=0.25 * mm, clearance=0.2 * mm)
board.pour("GND", layer="B.Cu")
board.route()
```

**Pure values**, as it was sketched before the language was built, for the comparison
below and not kept up with it:

```python
board = Board.from_inputs("corpus/t2/fan_controller_fan_controller").rails("+12V", "+5V", "GND")

def fan_channel(board, fan, driver, base_r, tach_r, led, led_r, cap):
    return (board
            .place(driver, near=fan.pin(4), within=4 * mm)
            .place(base_r, near=driver.pin("B"), within=2 * mm)
            .place(tach_r, near=fan.pin(3), within=3 * mm)
            .place(cap, near=fan.pin(2), within=2 * mm)
            .place(led, near=fan, toward=Edge.TOP, within=5 * mm)
            .place(led_r, near=led, within=2 * mm))

fans = board.parts("P3", "P4", "P5", "P6")
board = board.row(fans, along=Edge.BOTTOM, pitch="even")
for fan, q, rb, rt, d, rd, c in zip(...):                  # as above
    board = fan_channel(board, fan, q, rb, rt, d, rd, c)
board = (board.place(board["U1"], centre=True)
              .place(board["U2"], against=Edge.LEFT)
              .place(board["SW1"], against=Edge.TOP)
              .place(board["P2"], against=Edge.RIGHT)
              .decouple(board["U1"], board.parts("C2", "C8", "C9"))
              .pour("GND", layer="B.Cu")
              .route())
```

### T0 variant: the ESP-12E breakout, narrow

The same breakout with its headers 0.6 inch apart instead of across the full board width,
for narrow breadboards, and the straps moved to the back.

**Added to:**

```python
def breakout(board, spacing):
    u1, p1, p2 = board.parts("U1", "P1", "P2")
    return [
        place(p1, against=Edge.LEFT, inset=1.27 * mm),
        place(p2, right_of=p1, distance=spacing),
        align(p1, p2, grid=0.1 * inch),
        place(u1, between=(p1, p2), facing=Edge.TOP),
        keepout(u1.area("antenna"), copper=True, both_sides=True),
    ]

wide = Board.from_inputs(ESP12)
wide.rails("VCC", "GND")
wide.add(*breakout(wide, spacing=0.9 * inch))
narrow = wide.copy()                                   # explicit copy for the variant
narrow.remove(*narrow.statements(about="P2"))          # or build it from breakout(..., 0.6)
narrow.add(place(narrow["P2"], right_of=narrow["P1"], distance=0.6 * inch))
narrow.add(*[place(r, side="back") for r in narrow.parts("R1..R5")])
```

**Pure values:**

```python
base = Board.from_inputs(ESP12).rails("VCC", "GND")
wide = breakout(base, spacing=0.9 * inch)              # breakout returns a new board
narrow = breakout(base, spacing=0.6 * inch).place(base.parts("R1..R5"), side="back")
```

### What the comparison shows

| | Added to | Pure values |
|---|---|---|
| Everyday statements | one per line, as Python reads | chained or reassigned; `board =` everywhere |
| Blocks | a function returning statements; reusable on any board | a function taking and returning a board; also reusable |
| Variants | `copy()` plus edits, or rebuild from the block function: two ways, the first clumsy | natural: build each from the shared base |
| The silent mistake | none: a call always lands | `board.place(...)` without `board =` does nothing, no error |
| Removing or overriding a statement | possible (`remove`), but invites order-dependence | not needed: build what you want |

**Reading:** for the everyday board (fan_controller), adding reads better and has no
silent failure. For variants, pure values are cleaner, and the added-to version's
`copy()`/`remove()` path is the weak point: it is where order-dependence creeps back in.

**Proposal:** keep the board added to, drop `remove()`, and make variants the pure way:
a variant is a function that builds a board from a base and parameters, never a copy
edited afterwards. `copy()` stays only as an explicit snapshot. That takes the strength
of each and closes both weak points (the silent no-op, and edit-after-copy).

**Decided (2026-11-11):** the proposal above. A board is added to with statements
(`board.place(...)`, `board.add(...)`), each an immutable value, solved together
regardless of order, contradictions reported as conflicts; there is no `remove()`;
variants are functions that build a board from a base and parameters; `copy()` is only
an explicit snapshot.

## T1: `OpenMPPT_OpenMPPT`

**From its circuit:** a BQ24650 (U101) solar MPPT charger driving a synchronous buck.
Solar in on an XT30 (J103), through a blocking diode (D101, a 10 A dual Schottky) to the
input rail; two paralleled high-side FETs (Q101, Q103) and two low-side (Q102, Q104)
around the switch node; a 3.3 uH inductor (L101); two paralleled 10 mOhm sense
resistors (R110, R113) whose ends U101 reads on pins 9 and 10; the battery rail out on
a second XT30 (J104). Bulk and ceramic capacitors on both rails. Its author states no
current for it. The sense resistors, 5 mOhm together, set 8 A of charge current by the
BQ24650's 40 mV (`corpus/PROVENANCE.md`); until 2026-11-21 this said "about 10 A", which
was the rating of its diode and connectors and not the design's. Board 74.8 x 47 mm, no
holes.

```python
from pkidl import A, Board, Edge, mm

board = Board.from_inputs("corpus/t1/OpenMPPT_OpenMPPT")
vin, sw, vbat = board.name_nets({"Net-(C106-Pad1)": "VIN", "Net-(C105-Pad1)": "SW",
                                 "Net-(C109-Pad1)": "VBAT"})  # fmt: skip
board.rails("VIN", "VBAT", "GND")

j_in, j_bat = board.parts("J103", "J104")
board.place(j_in, against=Edge.LEFT)                   # solar in one end
board.place(j_bat, against=Edge.RIGHT)                 # battery out the other

# The power path, with the current each stretch carries. pkidl sizes the copper for it
# and checks the narrowest neck on the filled board.
board.path(j_in, board["D101"], vin, current=8 * A)
board.path(vin, board.parts("Q101", "Q103"), sw, board.parts("Q102", "Q104"), "GND", current=8 * A)
board.path(sw, board["L101"], board.parts("R110", "R113"), vbat, j_bat, current=8 * A)

# The switching loop: input ceramic, high side, low side, back to its ground. As small
# as it can be; the switch node no bigger than the parts it joins.
board.loop("C115", ["Q101", "Q103"], ["Q102", "Q104"], area="min")
board.limit(sw, area="min")

# Kelvin sense: U101 reads the resistors' own pads, as a pair, away from the power copper.
board.kelvin(["R110", "R113"], to=board["U101"].pins(9, 10))

# The FETs shed heat into copper under them, through vias to the other side.
for q in board.parts("Q101..Q104"):
    board.heatsink(q)                                  # sized from its part annotation

board.place(board["U101"], near=["Q101", "Q102"], within=10 * mm)
board.decouple(board["U101"])                          # the caps on its pins, by its pins
board.route()
```

**Needs, beyond T0/T2:** naming nets the schematic left anonymous; `path(..., current=)`
sizing copper and checking it on the result (the gap the survey found nobody fills);
`loop(area="min")` and `limit(net, area=)` as placement and pour objectives; `kelvin`;
`heatsink` from part annotations (thermal pad, via pattern); `decouple` choosing which
capacitors go to which pins from the circuit.

**Questions:** how `loop(area="min")` is checked (the loop's enclosed area on the
result is measurable; is a threshold stated or only minimised?); whether `path` with a
list of parallel parts means "share the current" (it should, and the check counts each
branch).

**As built (2026-11-20):** `path` is said and measured, and sets how wide the tracks of
its nets are ("the way a current goes", above). It sizes no pour and measures no neck of
one, and a stretch narrower than its current needs is said and fails nothing. A string
among its stops is a net's name, so a part is given as a handle. Parts side by side are
one end of a stretch, and the whole current is taken through it: no branch is counted by
itself.


## T3: `usb2serial-CH340G_USB2TTL-CH340G`

**From its circuit:** a CH340G USB-to-serial chip (U2) with its 12 MHz resonator (X1)
and load capacitors; a micro-USB connector (P1) whose D+ and D- go to U2; a 3.3 V
regulator (U1); a 3-pin header choosing the I/O voltage (P2); a 6-pin serial header
(P3); power, TX and RX LEDs. Board 18 x 25 mm, two layers.

```python
from pkidl import Board, Edge, mm, ohm

board = Board.from_inputs("corpus/t3/usb2serial-CH340G_USB2TTL-CH340G")
board.rails("+5V", "+3.3V", "VCC", "GND")
board.stackup("2L-1.6mm-1oz")                          # impedance needs the stackup
dp, dm = board.name_nets({"Net-(P1-Pad3)": "USB_DP", "Net-(P1-Pad2)": "USB_DM"})

board.place(board["P1"], against=Edge.BOTTOM, overhang=0.6 * mm)  # plug reachable
board.place(board["P3"], against=Edge.TOP)
board.place(board["U2"], near=board["P1"], within=8 * mm)

board.diff_pair(dp, dm, impedance=90 * ohm, skew=0.1 * mm, reference="GND")
board.place(board["X1"], near=board["U2"].pins(7, 8), within=3 * mm)
board.keepout(below=board["X1"], signals=True)         # no tracks under the resonator
board.decouple(board["U2"])
board.pour("GND", layer="B.Cu")                        # the pair's reference plane
board.route()
```

**Needs:** a stackup and impedance-driven width and gap; `diff_pair` with skew and a
reference plane that must be unbroken under it (checked); keepouts relative to a part.

**Question:** on two layers, a 90 Ohm pair over a 1.6 mm board is wide; pkidl should say
so ("the pair needs 1.9 mm width at this stackup") rather than silently route it narrow.
That is a diagnostic in intent terms, not a DRC error.

## T4: `icehat_icehat`

**From its circuit:** a Lattice iCE40-family FPGA (U401, value `ice5lp4k_sg48`, QFN-48
with exposed pad) on a
Raspberry Pi HAT: the Pi's 40-pin header (J2), three PMOD connectors (P401, P403, P404)
with 3-pin voltage selectors, 3.3 V and 1.2 V regulators (U301, U302), LEDs and test
points. Board 65 x 30 mm, four layers, four holes.

```python
from pkidl import Board, Edge, mm, row
from pkidl.std import rpi_hat                          # a published mechanical standard

board = Board.from_inputs("corpus/t4/icehat_icehat", template=rpi_hat(variant="mini"))
board.rails("+5V", "+3V3", "+1V2", "GND")
board.stackup("4L-1.6mm", layers=["F.Cu", "GND", "PWR", "B.Cu"])
board.plane("GND", layer=2)
board.plane({"+3V3": ..., "+1V2": ...}, layer=3)       # split power plane, by region

board.fix(board["J2"], at=rpi_hat.header)              # the standard places the header
pmods = board.parts("P401", "P403", "P404")
board.add(row(pmods, along=Edge.RIGHT))                # PMODs on the open edge
for pmod, sel in zip(pmods, board.parts("P402", "P405", "P406")):
    board.place(sel, near=pmod, within=4 * mm)

board.place(board["U401"], centre=True)
board.fanout(board["U401"], via="0.3/0.15mm")          # escape the QFN to inner layers
board.decouple(board["U401"])
board.route(layers=["F.Cu", "B.Cu"])                   # signals outside, planes inside
```

**Needs:** mechanical templates for published standards (Pi HAT, Arduino shield, PMOD,
Eurocard), with a `variant`; a stackup with named roles; planes and split planes by
region; QFN fanout with via types; routing restricted to layers.

**Question:** is a standard (`rpi_hat`) part of pkidl, or a separate package of
templates others contribute to? The first is quicker; the second scales.

## What the five boards ask for, together

| Feature | T0 | T2 | T1 | T3 | T4 |
|---|---|---|---|---|---|
| Load circuit + mechanical; part handles; selectors | x | x | x | x | x |
| Placement relative to edges, parts, pins; rows; grids | x | x | x | x | x |
| Rails declared; nets named | x | x | x | x | x |
| Part annotations (antenna, thermal pad, keep-clear) | x | | x | x | x |
| Decoupling from the circuit | | x | x | x | x |
| Blocks as functions | | x | | | x |
| Copper for current, checked on the result | | | x | | |
| Loops and areas as objectives | | | x | | |
| Kelvin and differential pairs; impedance from a stackup | | | x | x | |
| Stackup, planes, fanout, layer-restricted routing | | | | x | x |
| Mechanical standards as templates | | | | | x |

The first four rows are needed by every board and are where implementation starts.
