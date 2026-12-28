# pkidl in one page

A board file says what you mean: what a part is near, which way it faces, what current a
path carries. pkidl places the parts, routes with Freerouting and writes KiCad files.
Statements are solved together and their order does not matter. pkidl does not know what
makes a layout good: it holds what you say, and what you do not say is not checked.

```python
"""ESP-12E breakout: the module, its boot straps, and two breadboard headers."""

from pkidl import A, Board, Edge, inch, mm

board = Board.from_inputs(__file__)  # circuit.json, mechanical.json, footprints/ beside it
board.rails("VCC")
board.ground("GND")

u1, p1, p2 = board.parts("U1", "P1", "P2")
board.place(p1, against=Edge.LEFT, inset=0.075 * inch)
board.place(p2, against=Edge.RIGHT, inset=0.075 * inch)
board.place(u1, between=(p1, p2), against=Edge.TOP, facing=Edge.TOP)
board.keepout(u1.area("antenna"), copper=True, both_sides=True)
for r in board.parts("R1..R5"):
    board.place(r, near=u1.pin_on(r.signal_net), within=3 * mm, side="back")

board.path(p1, "VCC", u1, current=0.3 * A)
board.rules(track=0.25 * mm, clearance=0.2 * mm)
board.pour("GND", layer="B.Cu")
board.route()

if __name__ == "__main__":
    built = board.build("out", "board")  # out/board.kicad_pcb and out/board.kicad_pro
    print(built.routed.unmade, "connections not made")
    for reading in built.routed.paths:
        print(reading)
```

## Parts, pins, nets

- `board["U1"]`, `board.parts("R1..R5", "C2")`, `u1.pin(3)`, `u1.pin_on("GND")`.
- `board.annotate(q1, pins={"B": 1, "E": 2, "C": 3})`, then `q1.pin("B")`.
- `board.rails(...)` and `board.ground(...)` say which nets are supplies. Say them first.
  `r.signal_net` is then the one net of a part that is not a rail.
- `board.name_nets({"Net-(C1-Pad1)": "VIN"})` gives a net a name to use in the file. The
  board keeps the circuit's name.

## Placement

Every part needs a place. `board.place(part, ...)` takes one way of saying where:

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
- `board.route()` routes the board when it is built.

## Labels

`board.label(j1, {1: "5V", 2: "GND"})` prints a text by each pin, `board.label(j1)` each pin's
net, and `board.label(led, "PWR")` one by the part. They follow the part, and parts are kept
out of their way. References are placed by the build. What has no clear place is in
`built.unprinted`.

## Drawing directly

`zone`, `track(start, end, width, net, layer)`, `via(at, size, drill, net)` and
`text("REV A", at, layer="F.SilkS")` draw at a place. They take plain millimetres in KiCad's
own coordinates, and not from the outline's corner: `board.extent` is the outline's
`(left, top, right, bottom)` in them.

## Changing a board that is built

`Board.from_inputs(__file__, layout="layout.json")` keeps what the last good build settled in
that file. The next build starts from it: a part stays where it was while what is said of it
holds there, and a track while nothing is in its way. `board.solve().changes` says each part
that moved and why. So change what the file says and build again. Deleting the file lays the
board out from nothing.

## When it does not build

`BuildError` lists every problem with its line: a part with no place within its distance
and how far off the nearest is, two statements that conflict, a part nothing places.
`board.solve()` gives the same without routing, in seconds: `.problems`, `.free`,
`.poses`. A build that leaves connections unmade is still written:
`built.routed.unmade`. Then move or turn what is crowded, or put parts on the back, and
build again.

Look at what was built. `kicad-cli pcb drc --refill-zones --save-board` and `kicad-cli pcb
render` work on it as on any board.
