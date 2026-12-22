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
| `against=Edge.LEFT` | along that edge; add `inset=`, `along=0.3` (a share of the edge) or `after=`/`before=` a part |
| `between=(a, b)` | midway; an edge may be added |
| `centre=True` | the middle of the board |
| `at=(10 * mm, 4 * mm)` | a point, across and down from the outline's top left corner; `of=pin` puts that pin there |

With any of them: `side="back"`, and `facing=Edge.TOP`, the edge that the top of the
footprint as it is drawn turns to. For a connector whose opening matters, name a side of
the footprint and send it to the edge: `board.annotate(j1, sides={"socket": Edge.LEFT})`,
then `board.place(j1, against=Edge.RIGHT, outward="socket")`.

- `board.row(parts, along=Edge.BOTTOM)`, or `board.row(parts, beside=u1,
  toward=Edge.RIGHT, pitch=3 * mm)`.
- `board.decouple(u1, [c1, c2], within=3 * mm)`: capacitors by its supply pins, one each.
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
- `board.pour("GND", layer="B.Cu")`: a net over all of a layer, `"F.Cu"` or `"B.Cu"`. One
  net to a layer this way. For a pour of your own shape, `board.zone("VIN", "F.Cu", [(x,
  y), ...], priority=1)`.
- `board.route()` routes the board when it is built.

`zone`, `track(start, end, width, net, layer)`, `via(at, size, drill, net)` and
`text("5V", at, layer="F.SilkS")` draw directly. They take plain millimetres in KiCad's
own coordinates, and not from the outline's corner: `board.extent` is the outline's
`(left, top, right, bottom)` in them. Label connectors with `text`.

## When it does not build

`BuildError` lists every problem with its line: a part with no place within its distance
and how far off the nearest is, two statements that conflict, a part nothing places.
`board.solve()` gives the same without routing, in seconds: `.problems`, `.free`,
`.poses`. A build that leaves connections unmade is still written:
`built.routed.unmade`. Then move or turn what is crowded, or put parts on the back, and
build again.

Look at what was built. `kicad-cli pcb drc --refill-zones --save-board` and `kicad-cli pcb
render` work on it as on any board.
