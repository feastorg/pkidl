"""The solar charger: a BQ24650 that charges a battery from a panel.

The current goes round the board in a U. It comes in at the top left, goes right through the
diode and the transistors, turns down through the coil, and comes back left through the sense
resistors to the battery. The controller is in the middle, with its drives up to the
transistors, its sense pins toward the resistors, and no power in between.
"""

from pkidl import A, Board, Edge, degC, mm

board = Board.from_inputs(__file__, layout="layout.json")
PANEL, VIN, SW, SENSE, VBAT = board.name_nets({
    "Net-(D101-Pad1)": "PANEL", "Net-(C106-Pad1)": "VIN", "Net-(C105-Pad1)": "SW",
    "Net-(C109-Pad2)": "SENSE", "Net-(C109-Pad1)": "VBAT", "Net-(C102-Pad2)": "VCC",
    "Net-(C104-Pad1)": "REGN", "Net-(C105-Pad2)": "BTST", "Net-(C112-Pad1)": "VFB",
    "Net-(C101-Pad1)": "TS",
})[:5]  # fmt: skip
board.rails("PANEL", "VIN", "VBAT", "REGN", "VCC", "/VREF")
board.ground("GND")

# The connectors, at the edges they are used from.
panel, battery, therm = board.parts("J103", "J104", "J101")
for j, along in ((panel, 0.2), (battery, 0.8)):
    board.annotate(j, sides={"socket": Edge.LEFT})
    board.place(j, against=Edge.LEFT, outward="socket", along=along)
board.annotate(therm, sides={"wires": Edge.BOTTOM})
board.place(therm, against=Edge.RIGHT, outward="wires", along=0.3)
for j, says in ((panel, "PANEL"), (battery, "BATTERY"), (therm, "TEMP")):
    board.label(j, says)
for j in (panel, battery):
    board.label(j, {1: "+", 2: "-"})

# The bridge, two transistors over two, each drain up: the supply is above them, the switch
# node between them and ground below, by the controller that drives them.
diode, coil, u = board.parts("D101", "L101", "U101")
high, low = board.parts("Q101", "Q103"), board.parts("Q102", "Q104")
board.row(high, along=Edge.TOP, inset=4.8 * mm, pitch=7 * mm)  # room above for C115 and C106
for above, below in zip(high, low, strict=True):
    board.place(above, facing=Edge.LEFT)
    board.place(below, near=above.pin(2), toward=Edge.BOTTOM, at_least=3.2 * mm, within=6 * mm,
                facing=Edge.LEFT)  # fmt: skip
board.place(diode, against=Edge.TOP, before=high[0], facing=Edge.TOP)
board.place(coil, against=Edge.TOP, after=high[1], facing=Edge.RIGHT)

# The way back: the sense resistors one over the other, and the output's cans by its connector.
r1, r2 = board.parts("R110", "R113")
board.place(r2, against=Edge.BOTTOM, along=0.5, facing=Edge.BOTTOM)
board.place(r1, near=r2.pin(2), toward=Edge.TOP, within=8 * mm, facing=Edge.TOP)
cans = board.parts("C116", "C111")
board.row(cans, beside=battery, toward=Edge.RIGHT)
for c in cans:
    board.place(c, facing=Edge.TOP)

# Under the bridge, as far from it as what hangs on the driving pins takes.
board.place(u, between=low, against=Edge.BOTTOM, inset=18.5 * mm, facing=Edge.TOP)

# By the controller, what each pin is for: on the pin's side, its own pad to the pin, and as far
# off as leaves the tracks of the pins beside it a way out.
UP, DOWN, LEFT, RIGHT = Edge.TOP, Edge.BOTTOM, Edge.LEFT, Edge.RIGHT
for ref, pin, toward, facing, off in (
    ("C102", 1, LEFT, RIGHT, 2), ("C101", 4, LEFT, DOWN, 2.6),  # VCC and TS
    ("C113", 8, DOWN, LEFT, 2.4), ("C109", 9, RIGHT, UP, 3.2),  # VFB, and across the sense pins
    ("C104", 12, RIGHT, UP, 2.4), ("C105", 15, UP, DOWN, 2.8),  # REGN and BTST
):  # fmt: skip
    board.place(board[ref], near=u.pin(pin), toward=toward, facing=facing,
                at_least=off * mm, within=8 * mm)  # fmt: skip
# And each of the rest beside a part it shares a net with.
for ref, by, pin, toward, facing in (
    ("C115", "Q101", 5, UP, UP), ("C106", "Q103", 5, UP, DOWN),  # the input, at the drains
    ("C108", "D101", 2, DOWN, RIGHT), ("C114", "C108", 1, LEFT, RIGHT),
    ("C110", "R110", 1, UP, LEFT),  # the output, at the sense resistors
    ("D102", "C105", 2, LEFT, UP), ("C107", "C104", 1, UP, LEFT),  # BTST and REGN
    ("C103", "C113", 2, LEFT, RIGHT),  # VREF
    ("C112", "C110", 1, RIGHT, RIGHT),  # VFB
    ("R111", "C112", 2, RIGHT, LEFT), ("R112", "C113", 2, RIGHT, RIGHT),
    ("R101", "C101", 1, DOWN, DOWN), ("R103", "R101", 1, DOWN, DOWN),  # TS
    ("R102", "R103", 1, DOWN, UP),
    ("R106", "C102", 2, LEFT, UP), ("R105", "R106", 2, UP, UP),  # VCC
    ("R115", "R106", 1, LEFT, DOWN), ("R114", "R115", 1, LEFT, UP),  # MPPTSET
):  # fmt: skip
    board.place(board[ref], near=board[by].pin(pin), toward=toward, facing=facing,
                within=20 * mm)  # fmt: skip

# The lights at the edge, between the connectors they tell of.
for led, r, along, says in (("D103", "R108", 0.42, "CHG"), ("D104", "R109", 0.59, "DONE")):
    board.place(board[led], against=Edge.LEFT, along=along)
    board.place(board[r], near=board[led].pin(2), toward=Edge.RIGHT, within=8 * mm)
    board.label(board[led], says)

board.rules(track=0.2 * mm, clearance=0.2 * mm, rise=20 * degC,
            pads_apart=1 * mm, bodies_apart=0.6 * mm)  # fmt: skip
board.path(panel, diode, high, current=5 * A)
board.path(high, coil, (r1, r2), battery, current=6 * A)
board.path(low, coil, current=6 * A)
board.path(battery, "GND", low, current=6 * A)
board.path(battery, "GND", panel, current=5 * A)

# Each power net in one piece of copper round its parts, and ground under them all.
board.pour(PANEL, layer="F.Cu", around=[panel, diode])
board.pour(VIN, layer="F.Cu", around=[diode, *high, *board.parts("C106", "C108", "C114", "C115")])
board.pour(SW, layer="F.Cu", around=[*high, *low, coil])
board.pour(SENSE, layer="F.Cu", around=[coil, r1, r2])
board.pour(VBAT, layer="F.Cu", around=[r1, r2, *cans, board["C110"], battery])
# The back joins the connectors' ground pins, by spokes as wide as their currents ask.
board.pour("GND", layer="B.Cu", whole=True, thermal_bridge=1.2)
board.pour("GND", layer="F.Cu", around=[*low, board["C108"], board["C114"]])  # the bridge's
board.pour("GND", layer="F.Cu")
board.stitch("GND")
board.route()

if __name__ == "__main__":
    built = board.build("out", "board")
    print(built.routed.unmade, "connections not made")
    print(*built.whole, *built.routed.paths, *built.unprinted, sep="\n")
