# A board's source, and its compiler

A source says what you mean: what a part is near, which way it faces, what current a path carries.
The compiler, `compile`, finds a place for every part, routes with Freerouting and writes KiCad
files. Statements are solved together and their order does not matter. The compiler does not know
what makes a layout good: it holds what you say, gives up what it cannot hold where you let it, and
does not check what you do not say. A need that is only in a comment is not held.

```python
"""Lamp switch: a supply at one end, a lamp at the other, and a transistor between them that a
signal turns on."""

from strength import must

from pkidl import A, Board, Edge, mm

board = Board.from_inputs(__file__)  # circuit.json, mechanical.json, footprints/ beside it
board.rails("VIN")
board.ground("GND")

supply, lamp, control = board.parts("J1", "J2", "J3")
switch = board["Q1"]

# A cable goes to each, from the side of the case it is on.
must(board.place(supply, against=Edge.LEFT, facing=Edge.TOP), "against", "facing")
must(board.place(lamp, against=Edge.RIGHT, facing=Edge.TOP), "against", "facing")
board.place(control, against=Edge.BOTTOM)
board.label(supply, {1: "+", 2: "-"})
board.label(lamp, "LAMP")

# The way of the lamp's current: short, and with the capacitor where it comes in.
board.place(switch, near=lamp.pin(2), toward=Edge.LEFT, within=8 * mm)
board.place(board["C1"], near=supply.pin(1), within=5 * mm)
board.place(board["R1"], near=switch.pin(1), within=4 * mm)

# A light that says there is power, by the supply.
board.place(board["D1"], near=supply, within=8 * mm)
board.place(board["R2"], near=board["D1"].pin(2), within=4 * mm)
board.label(board["D1"], "ON")

board.path(supply, "VIN", lamp, "LAMP", switch, current=1 * A)
board.path(switch, "GND", supply, current=1 * A)
board.rules(track=0.25 * mm, clearance=0.2 * mm)
board.pour("GND", layer="B.Cu")
board.route()
```

`board` is the name the compiler looks for. `circuit.json`, `mechanical.json` and `footprints/` are
read from beside the source: the outline and the holes come from there, and are not said in it.
Another `.py` file beside it can be imported.

## Must and wish

What a source says of where parts go is a **wish**, its numbers too: the compiler keeps it if it
can, and gives it up where the board has no room for it, as little and as few as it finds. What may
never be given up is marked, `from strength import must`:

- `must(board.place(j1, against=Edge.LEFT, inset=2 * mm), "against")` holds j1 to the left edge
  whatever happens, and leaves the inset a wish. Held with `"against"`, a part may be nearer to the
  edge than its inset and never further in.
- `must(board.row(...), "along")`, and `must(...)` with no name after the statement for all of it.
  The names are those of the arguments: `against`, `inset`, `along`, `after`, `before`, `between`,
  `facing`, `near`, `toward`, `at_least`, `centre`, `at` and `overhang` of a place, and `along`,
  `inset`, `order`, `pitch`, `turn` and `beside` of a row.
- `must(board.place(b, at=(...)), "at", to=a)` holds b to where a is, and not to a point of the
  board.

Some things are must with nothing marked: `decouple`; `near=` with `within=` for a part with two
nets that is near a pin of one of them; the edge of a part with `outward=` or `overhang=`, and that
side; the turn of a part that `board.annotate(m1, oriented=True)` says is read one way up; `align`, `keepout`,
`apart`, `side=`; and every rule and current. A part is never put over another, off the board or on
the other face to make room.

Mark what the board is of no use without, and no more: a must that cannot hold is no board, and a
wish that is given up is told.

## Needs with words of their own

`from kinds import at_edge, mates, close, legible, clear, room, screws, cool, anywhere`. Each says something that
is so of a finished board or is not, whoever drew it, and is added with `board.add(...)`:

| Say | Means |
|---|---|
| `must(at_edge(j1, opens=Edge.LEFT, within=1 * mm))` | j1 is at an edge, whichever there is room at, and the left side of its footprint as that is drawn faces out over it, no more than 1 mm in. Nothing is before it. `to=Edge.TOP` where the outside fixes which edge. `past=(2 * mm, 5 * mm)`, or one number for the most, where it stands out over the edge |
| `must(at_edge(p1, within=5 * mm))` | with no `opens=`, its row of pins lies along the edge, the middles of the nearest no more than 5 mm in |
| `must(mates([p1, p2], apart=22.86 * mm))` | their rows of pins are parallel and so far apart. `apart=` takes the least and the most as well, `grid=2.54 * mm` has them on one grid, `level=True` their first pins level, and `in_line=True` puts them end to end, `apart` from first pin to first pin. `next=Edge.RIGHT`: the next is on that side of the one before, as its footprint is drawn, and all are turned one way |
| `must(close(c1.pin(1), u1.pin(4), 3 * mm))` | the gap between the two pads is no more than 3 mm |
| `legible(j1, j2)` | there is room by them for all that their labels say, on their own face |
| `clear([sw1], [j1, j2], 5 * mm)` | outline to outline, each of the first is 5 mm or more from each of the others |
| `room(sw1, Edge.LEFT, 10 * mm)` | no other part is before that side of it, as its footprint is drawn. `both_sides=True` is of both faces |
| `screws(3.2 * mm)` | no part, and no copper but ground's, is so near the middle of a mounting hole, on either face |
| `cool(u1.pin(9), vias=5)` | so many vias in that pad, through to the other face, where its net needs a pour and no part is |
| `anywhere(r1, r2)` | they go where their wires are shortest |

The first five are wishes without `must(...)`, which takes the whole of them. The rest are never
given up. An outline is the part's courtyard where it has one.

## Parts, pins, nets

- `board["U1"]`, `board.parts("R1..R5", "C2")`, `u1.pin(3)`, `u1.pin_on("GND")`.
- `board.annotate(q1, pins={"B": 1, "E": 2, "C": 3})`, then `q1.pin("B")`.
- `board.rails(...)` and `board.ground(...)` say which nets are supplies. Say them first.
  `r.signal_net` is then the one net of a part that is not a rail.
- `board.name_nets({"Net-(C1-Pad1)": "VIN"})` gives a net a name to use in the file. The
  board keeps the circuit's name.

## Placement

Every part needs something said of its place. `board.place(part, ...)` takes one way of saying where:

| Say | Means |
|---|---|
| `near=pin_or_part, within=5 * mm` | the nearest clear place; add `toward=Edge.TOP` for a side of it, `at_least=1 * mm` for room |
| `against=Edge.LEFT` | along that edge; add `inset=` (from the edge to the middle of its nearest pads), `along=0.3` (a share of the edge) or `after=`/`before=` a part |
| `between=(a, b)` | midway; an edge may be added |
| `centre=True` | the middle of the board |
| `at=(10 * mm, 4 * mm)` | a point, across and down from the outline's top left corner; `of=pin` puts that pin there |

`within=` and `at_least=` are from pad to pad, and not between outlines. A part that hangs
over the edge, a plug or a connector whose body stands past it, says `overhang=True`, or how
far, with `against=`.

With any of them: `side="back"`, and `facing=Edge.TOP`, the edge that the top of the
footprint as it is drawn turns to. For a connector whose opening matters, name a side of
the footprint and send it to the edge: `board.annotate(j1, sides={"socket": Edge.LEFT})`,
then `board.place(j1, against=Edge.RIGHT, outward="socket")`.

- `board.row(parts, along=Edge.BOTTOM)`, or `board.row(parts, beside=u1,
  toward=Edge.RIGHT, pitch=3 * mm)`.
- `board.decouple(u1, [c1, c2], within=3 * mm)`: capacitors by its supply pins, one each,
  the supply's pad to the pin. `near=` a pin may bring the ground pad to it.
- Which way round a part is, where nothing says, is by its shortest wiring. Where it matters
  say `facing=`.
- `board.inside(board.area(Edge.LEFT, share=1 / 3), parts)` keeps parts in an area.
- `board.align(p1, p2, grid=0.1 * inch)` keeps parts a whole number of steps apart, across and
  along.
- `place(...)` and `row(...)` imported from pkidl make the same statements without a
  board, so a repeated block is a function that returns a list for `board.add(*...)`.

A mounting hole that is a part of the circuit is placed already.

## Copper

- `board.rules(track=, clearance=)`, once. `assembly="hand"` leaves room to solder.
  `rise=20 * degC` is how much a track may warm (10 where you say nothing).
- `board.path(j1, u1.pin("IN"), u1.pin("OUT"), l1, "GND", current=2 * A)` says the way a
  current goes: parts, pins, or nets by name. The nets on it are laid as wide as it needs,
  and the build measures the copper it got. **A supply with no path is laid as thin as a
  signal.** Say the return as well.
- `board.pour("GND", layer="B.Cu", whole=True)`: a net over all of a layer, `"F.Cu"` or
  `"B.Cu"`. With `whole=True` the router keeps other tracks off it but for short hops.
- `board.pour("VIN", layer="F.Cu", around=[j1, q1.pin(5), c3])`: a net in copper round those
  parts and pins, which follows them. This is how to carry a current, or to give a supply
  more copper than its current asks for. A `path` both of whose ends are in it is held to
  the pour's width and needs no wide track.
- `board.stitch("GND", every=5 * mm)`: vias between a net's pours on the two faces. They take
  room labels would have: where labels are left out, say more than 5 mm.
- `board.route()` has the board routed.

## Labels

`board.label(j1, {1: "5V", 2: "GND"})` prints a text by each pin, `board.label(j1)` each pin's
net, and `board.label(led, "PWR")` one by the part. They follow the part, and parts are kept
out of their way. They are printed on the part's own face. References are placed by the compiler.
A label with no clear place is not printed, and the compiler says so.

## Drawing directly

`zone`, `track(start, end, width, net, layer)`, `via(at, size, drill, net)` and
`text("REV A", at, layer="F.SilkS")` draw at a place. They take plain millimetres in KiCad's
own coordinates, and not from the outline's corner: `board.extent` is the outline's
`(left, top, right, bottom)` in them.

## The compiler

```sh
compile board.py --places                            # only the places, in a minute or so
compile board.py --places -o places.kicad_pcb        # and a board of them, with no track, to look at
compile board.py -o finished.kicad_pcb               # the finished board, filled and checked
```

It searches for places that hold every must and give up the fewest wishes. Where the ones you
said all hold it takes those. Then the board is routed. If the router cannot finish, or a current
has too little copper, the next arrangement of the parts is tried, 2 to 16 in all, for 15 minutes at
the most, and the best board is kept. It begins from nothing each time: `layout=` has no effect
here. The same source gives the same board.

What it says:

- **`NO BOARD: there is no place for every part`**, with the parts and the musts, each with its
  line, that cannot all be met. That is a search that failed and not a proof, but look there first:
  let one of them be a wish, or say another thing.
- **`wishes were given up`**, each with what it asked, its line and what it got: `along=0.16
  (board.py:48): 0.192, 2.31 mm along the edge from there`. If the board is as good without it,
  leave it. If not, say what matters more, or mark it.
- **`NO BOARD. The time ran out`**: the router finished none of the arrangements, and how many
  connections the nearest left unmade. `--places` draws where the parts go. Give what is crowded
  room, turn a part, or put parts on the back.
- **`connections are NOT MADE`**, `cut off from its pour`: the board is written and is not finished.
- **`TOO LITTLE COPPER for its current`**: the way of a `path` is narrower somewhere than it needs.
  Give it a pour, or shorten it. Every path is told with its copper.
- **`NOT PRINTED`**: a label that found no clear place.
- What **KiCad** finds, once it has filled the pours. What the footprints have wrong by themselves is
  among it.

It ends with 0 where nothing is wrong, and with 1 where something is. Look at what was made:
`kicad-cli pcb render` works on it as on any board. The compiler says nothing of what you did not
say.
