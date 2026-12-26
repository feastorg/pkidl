"""Serial card for a Z80 bus: an MC68B50 on the bus, an MCP2200 that takes it to USB,
the jumpers that choose its address and handshake lines, and its two clocks."""

from strength import must

from pkidl import Board, Edge, mA, mm

# The circuit, outline and footprints beside it, and the layout its last build settled.
board = Board.from_inputs(__file__, layout="layout.json")
board.rails("VCC")
board.ground("GND")

bus, bus2, usb = board.parts("P1", "P2", "CON1")
u1, u2, osc, xtal = board.parts("U1", "U2", "U4", "Y1")
address, handshake, clock = board.parts("P4", "P3", "JP1")

# The two rows of the bus: P1's plastic at the edge and its pins out over it, and P2 behind
# it, its pins in line with P1's.
must(board.place(bus, against=Edge.BOTTOM, facing=Edge.LEFT, overhang=6.84 * mm))
must(
    board.place(bus2, against=Edge.BOTTOM, facing=Edge.LEFT, inset=6.9 * mm, along=16.5 * mm),
    "against",
    "facing",
    "inset",
)

# U2 over the middle of the bus, turned so that D0 to D7 run the same way on both.
board.place(u2, against=Edge.TOP, facing=Edge.LEFT, along=0.52, inset=3 * mm)

# USB comes in at the right, straight into U1, by the bus's serial and handshake lines.
must(
    board.place(usb, against=Edge.RIGHT, facing=Edge.BOTTOM, along=0.6, inset=4.3 * mm),
    "against",
    "facing",
)
board.place(u1, against=Edge.RIGHT, facing=Edge.RIGHT, along=0.47, inset=7.3 * mm)
board.place(board["C1"], near=u1.pin(17), toward=Edge.BOTTOM, within=9 * mm)
board.decouple(u1, [board["C6"]], within=5 * mm)
board.place(xtal, near=u1.pin(2), toward=Edge.TOP, facing=Edge.BOTTOM, within=9 * mm)
board.place(board["C2"], near=xtal.pin(1), within=8 * mm)
board.place(board["C3"], near=xtal.pin(2), within=8 * mm)
board.place(handshake, near=u1, toward=Edge.LEFT, at_least=3.2 * mm, within=8 * mm)

# The supply comes in on P1, and U2 has a capacitor at the pin that feeds it.
board.place(board["C4"], near=bus.pin(18), toward=Edge.TOP, within=12 * mm)
board.decouple(u2, [board["C5"]], within=5 * mm)

# The serial clock by the pins it drives, and the jumper that puts the bus's in its place.
board.place(osc, near=u2.pin(3), toward=Edge.LEFT, within=30 * mm)
board.place(clock, near=u2.pin(4), toward=Edge.BOTTOM, within=12 * mm)

# What the jumpers choose: the line of P2 that selects the card, the clock of U2, and which
# bus line each of U1's pins is joined to.
board.place(address, near=bus2, toward=Edge.TOP, within=8 * mm)
board.label(address, "ADDRESS")
board.label(clock, "OSC-BUS")  # as its two ends lie
for n in (2, 4, 6, 8, 10):  # the bus's side of each
    board.label(handshake.pin(n))
board.label(usb, {1: "D+", 2: "D-"})

# The transistor that turns IORQ round for U2's enable, its two resistors beside it, and
# with them R1, which holds U1 out of reset.
q1 = board["Q1"]
board.place(q1, near=u2.pin(14), toward=Edge.RIGHT, within=12 * mm)
board.row(board.parts("R5", "R6", "R1"), beside=q1, toward=Edge.RIGHT)

# The lights at the top edge, away from the bus, over a row of their resistors.
for led, along, says in zip(board.parts("D1..D3"), (0.05, 0.14, 0.23), ("TX", "RX", "READY"),
                            strict=True):  # fmt: skip
    board.place(led, against=Edge.TOP, along=along, facing=Edge.TOP)
    board.label(led, says)
board.row(board.parts("R2..R4"), beside=address, toward=Edge.TOP, pitch=5 * mm)

board.rules(track=0.2 * mm, clearance=0.2 * mm)
board.path(bus, "VCC", [u1, u2], current=250 * mA)
board.path([u1, u2], "GND", bus, current=250 * mA)
# VCC in copper from the bus through its capacitors to U2, the rest by track.
board.pour("VCC", layer="F.Cu", around=[bus.pin(18), board["C4"], board["C5"], u2.pin(8)])
board.pour("GND", layer="B.Cu", whole=True)
board.pour("GND", layer="F.Cu")
board.stitch("GND", every=10 * mm)
board.route()

if __name__ == "__main__":
    built = board.build("out", "board")
    print(built.routed.unmade, "connections not made")
    print(*built.routed.paths, *built.unprinted, sep="\n")
