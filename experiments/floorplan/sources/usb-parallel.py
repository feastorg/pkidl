"""A USB to parallel adapter: an FT245RL between a USB plug at the left and a DB25 socket
at the right, with its eight data lines and the port's 5 V on a header as well."""

from pkidl import A, Board, Edge, degC, mm

board = Board.from_inputs(__file__, layout="layout.json")
board.name_nets({"Net-(C2-Pad1)": "VBUS", "Net-(C5-Pad1)": "3V3OUT"})
board.rails("VBUS", "+5V", "3V3OUT")
board.ground("GND")

# The two ends of the adapter, each with its mouth past the edge.
usb, db25 = board.parts("P1", "J1")
board.annotate(usb, sides={"plug": Edge.BOTTOM})
board.annotate(db25, sides={"socket": Edge.TOP})
board.place(usb, against=Edge.LEFT, outward="plug", overhang=True)
board.place(db25, against=Edge.RIGHT, outward="socket", overhang=True)

# The chip is close to the plug, with room between for the bead and the capacitors, so the
# USB pair is short. Its data pins are along its top, in no order. Turned this way they
# leave under it with D0 uppermost, as the header has it, and 9 pairs of the lines have to
# cross. Leaving outward, 19 would.
chip = board["U1"]
board.place(chip, near=usb.pin(3), toward=Edge.RIGHT, at_least=8 * mm, within=16 * mm,
            facing=Edge.RIGHT)  # fmt: skip
board.decouple(chip, board.parts("C3", "C4", "C5"), within=6 * mm)
board.place(board["R2"], near=chip.pin(12), within=8 * mm)

# The data goes straight across: a resistor to each line, the header, the socket.
header = board["P2"]
board.place(header, between=(chip, db25), facing=Edge.TOP)
board.row(board.parts("R3..R10"), beside=header, toward=Edge.LEFT, pitch=2.54 * mm)

# The port's 5 V, filtered where it comes in, and the light that says it is there.
bead, light = board.parts("FB1", "D1")
board.place(bead, near=usb.pin(1), toward=Edge.RIGHT, within=8 * mm)
board.place(board["C2"], near=bead.pin(1), at_least=3 * mm, within=8 * mm)
board.place(board["C1"], near=usb.pin(5), within=10 * mm)
board.place(board["R1"], near=header.pin(10), toward=Edge.BOTTOM, within=10 * mm)
board.place(light, near=board["R1"].pin(2), toward=Edge.BOTTOM, within=8 * mm)

board.label(usb, "USB")
board.label(db25, "PARALLEL")
board.label(light, "PWR")
board.label(header, {**{n + 1: f"D{n}" for n in range(8)}, 9: "GND", 10: "5V"})

board.rules(track=0.2 * mm, clearance=0.2 * mm, rise=20 * degC)
board.path(usb, bead, header, current=0.5 * A)
board.path(header, "GND", usb, current=0.5 * A)
board.pour("GND", layer="B.Cu", whole=True)
board.pour("GND", layer="F.Cu")
board.stitch("GND", every=10 * mm)
board.route()

if __name__ == "__main__":
    built = board.build("out", "board")
    print(built.routed.unmade, "connections not made")
    print(*built.whole, *built.routed.paths, *built.unprinted, sep="\n")
