# A list of a board's needs, and its compiler

A list of needs says what has to be so of the finished board: what plugs in and where, what mates with
what, what is close to what, what current a path carries. Each line of it is true or false of a board,
whoever drew it. It does not say how the parts are arranged. The compiler, `compile`, decides that: it
finds a place for every part, routes with Freerouting and writes KiCad files. It knows the circuit and
some general rules, the same for every board, and nothing of what this board is for. It holds what the
list says, and does not check what it does not say. A need that is only in a comment is not held.

```toml
# Lamp switch: a supply at one end, a lamp at the other, and a transistor between them that a
# signal turns on.

[[edge]]
parts = "J1"
at = "left"
why = "the supply's cable comes from that side of the case"

[[edge]]
parts = "J2"
at = "right"
why = "the lamp's cable leaves on the other side, away from the supply's"

[[edge]]
parts = "J3"
within = 5
why = "a cable goes to it, and where from does not matter"

[[near]]
pins = ["C1.1", "J1.1"]
within = 5
why = "it holds the supply up where the cable comes in"

[[apart]]
parts = "Q1"
from = ["J1", "J2", "J3"]
by = 0.5
why = "it gets warm, and the plugs are of plastic"

[[current]]
way = ["J1", "VIN", "J2", "LAMP", "Q1"]
amps = 1

[[current]]
way = ["Q1", "GND", "J1"]
amps = 1

[rules]
track = 0.25
clearance = 0.2

[names]
"J1.1" = "+"
"J1.2" = "-"
J2 = "LAMP"
D1 = "ON"
```

It is a TOML file, `needs.toml`. `circuit.json`, `mechanical.json` and `footprints/` are read from
beside it: the outline and the holes come from there, and are not said in it. Lengths are plain
millimetres. The order of the entries does not matter.

## Must and wish

Everything in the list is a **must**: it is never given up, and a must that cannot hold is no board. The
one thing in it that is a wish is the room for its names.
The general rules are **wishes**: the compiler keeps them if it can, and gives one up where the board
has no room for it, as little and as few as it finds. So write what the board is of no use without, by
the numbers it needs and no tighter. What you leave out is left to the rules.

`why` says what outside the arrangement asks for it: a cable, a case, a hand, a data sheet, heat, a
person who reads it. It is wanted wherever the table below has a star. If the reason would be that the
board looks better so, or that you would put it there, it is no need: leave it out. There is no way to
say that a part is to the left of another, between two, after one, in a row for its looks, or at a
point.

## Parts, pins, nets

- `"U1"` is a part and `"U1.3"` a pin of it, by the number in `circuit.json`.
- A net goes by its name in `circuit.json`: `"GND"`, `"Net-(C1-Pad1)"`.
- `parts` takes one name or a list of them. Where it is a list, what is said is said of each.
- A side of a part, `"left"`, `"right"`, `"top"` or `"bottom"`, is a side of its footprint **as that
  is drawn** in `footprints/`, whichever way it is turned on the board. A side of the board is as the
  board is seen from the front.

## Kinds of need

| Table | Says |
|---|---|
| `[[edge]]` * | `parts`, `opens = "left"`, `within = 1`: each is at an edge, whichever there is room at, and that side of it faces out over the edge, no more than 1 mm in. Nothing is before it. `at = "top"` where the outside fixes which edge. `past = [2, 5]`, or one number for the most, where it stands out over the edge |
| | with no `opens`, its row of pins lies along the edge, the middles of the nearest no more than `within` in |
| `[[mates]]` * | `parts`, `apart = 22.86`: they go into one thing, so their rows of pins are parallel and so far apart. `apart = [7.62, 22.86]` is the least and the most, `grid = 2.54` has them on one grid, `level = true` their first pins level, and `in_line = true` puts them end to end, `apart` from first pin to first pin. `next = "right"`: the next is on that side of the one before, and all are turned one way |
| `[[near]]` * | `pins = ["C1.1", "U1.4"]`, `within = 3`: the gap between the two pads is no more than that. A part in place of a pin is any pad of it |
| `[[apart]]` * | `parts`, `from`, `by = 5`: outline to outline, each is so far or further from each of the others. Without `from`, from each other |
| `[[room]]` * | `by = "SW1"`, `side = "left"`, `deep = 10`: no other part is before that side of it. In place of those two, `box = [x0, y0, x1, y1]` is an area of its footprint in the footprint's own coordinates, for an antenna say. `copper = false` keeps copper out as well, as a `box` always does. `faces = "both"` is of both faces |
| `[[face]]` * | `parts`, `side = "back"`: which face they are on. Everything is on the front where nothing says |
| `[[upright]]` * | `parts`, `top = "top"`: they are read or worked one way up, with the top of the footprint to that side of the board |
| `[screws]` * | `clear = 3.2`: no part, and no copper but ground's, is so near the middle of a mounting hole, on either face |
| `[[cool]]` * | `pin = "U1.9"`, `vias = 5`: so many vias in that pad, through to the other face, where its net needs a pour and no part is |
| `[[current]]` | `way = ["J1", "U1.4", "U1.3", "L1", "GND"]`, `amps = 2`: the way a current goes |
| `[[pour]]` | `net = "VIN"`: it is poured over both faces. With `round = ["J1", "Q1.5"]`, in copper round those |
| `[rules]` | `track`, `clearance`, once; `edge`, copper to the board's edge, is 0.5 where nothing says. `rise = 20` is how many degrees a track may warm (10 where nothing says). `by_hand = true` leaves room to solder |
| `[names]` | `J1 = "BATT"`, `"J1.2" = "+"`: what is printed by a part, or by a pin |

An outline is the part's courtyard where it has one. A star is where `why` is wanted. A part never goes
over another or off the board, whatever is said.

## What the general rules do

They are for what the list leaves open, and are the same for every board:

- a connector is at an edge, and the side its body reaches out on faces over it;
- a capacitor to ground is by a pin it serves: small ones first, one to a pin of a chip on its net, and
  then by whatever else is on that net; one on a crystal's net is by the crystal;
- a crystal is by the pins it is for;
- any other part with two nets is by the largest part on the one of them that joins the least;
- what is left goes where its wires are shortest;
- ground is poured on both faces, and vias join the two every 10 mm;
- a net whose current asks for more than 1.2 mm of copper is poured round what the current goes
  through.

A `near` for a part with two nets takes the place of the rule for that part, and an `edge` or a `mates`
that of the rule for a connector.

## Copper

- `current`: name parts, pins, and nets between them where two parts share more than one. A list in the
  way is parts side by side. The nets on it are laid as wide as it needs, and the build measures the
  copper it got. **A supply with no current is laid as thin as a signal.** Say the return as well.
- `pour` with `round` is how to carry a current, or to give a supply more copper than its current asks
  for. It is on the front.
- Everything is routed. There is no way to draw a track or a via.

## Names

They follow the part, and are printed on its own face where there is a clear place. The compiler looks
for places that leave room for them: `legible(J1)` in what it says is that. References are placed by the
compiler. A name with no clear place is not printed, and the compiler says so.

## The compiler

```sh
compile needs.toml --places                            # only the places, in a minute or so
compile needs.toml --places -o places.kicad_pcb        # and a board of them, with no track, to look at
compile needs.toml -o finished.kicad_pcb               # the finished board, filled and checked
```

It searches for places that hold every must and give up the fewest wishes. Then the board is routed. If
the router cannot finish, or a current has too little copper, the next arrangement of the parts is tried,
2 to 16 in all, for 15 minutes at the most, and the best board is kept. It begins from nothing each time.
The same list gives the same board.

What it says:

- **`NO BOARD: the list of needs cannot be read`**, with the line and why.
- **`NO BOARD: there is no place for every part`**, with the parts and the musts, each with its line, that
  cannot all be met. That is a search that failed and not a proof, but look there first: ask for no more
  than is needed.
- **`wishes were given up`**, each with what a general rule asked and what it got: `close(C4.1, U1.7, 4 mm):
  within 4 mm (a general rule): 6.20 mm from U1.7`. If the board is as good without it, leave it. If the
  board needs it, say so in the list.
- **`NO BOARD. The time ran out`**: the router finished none of the arrangements, and how many connections
  the nearest left unmade. `--places` draws where the parts go. Look for needs that crowd it.
- **`connections are NOT MADE`**, `cut off from its pour`: the board is written and is not finished.
- **`TOO LITTLE COPPER for its current`**: the way of a `current` is narrower somewhere than it needs. Give it
  a pour, or have its ends nearer. Every current is told with its copper, as `path(...)`.
- **`NOT PRINTED`**: a name that found no clear place.
- What **KiCad** finds, once it has filled the pours. What the footprints have wrong by themselves is
  among it.

It ends with 0 where nothing is wrong, and with 1 where something is. Look at what was made:
`kicad-cli pcb render` works on it as on any board. The compiler says nothing of what the list does not
say.
