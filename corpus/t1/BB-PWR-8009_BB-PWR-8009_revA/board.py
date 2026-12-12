"""Breadboard supply: a SY8009 buck that makes 3.3 V at up to 1.5 A from 3 to 5.5 V. It
plugs into a breadboard by two pairs of pins, supply in on one side and 3.3 V out on the
other, on a board 11.43 mm square."""

from pkidl import A, Board, Edge, inch, mm

board = Board.from_inputs(__file__)  # the circuit, outline and footprints beside it
vin, vout, lx, fb = board.name_nets({"Net-(C1-Pad1)": "VIN", "Net-(C2-Pad1)": "VOUT",
                                     "Net-(L1-Pad1)": "LX", "Net-(C2-Pad2)": "FB"})  # fmt: skip
board.rails("VIN", "VOUT")
board.ground("GND")

# In on the left, out on the right, 0.3 inch apart to straddle a breadboard's holes, each
# pair of pins down its side in two rows of them. They are at the front, and leave the
# width of the board behind them to the buck and its inductor.
supply, load = board.parts("P1", "P2")
board.place(supply, at=(1.905 * mm, 8.5 * mm), facing=Edge.RIGHT)
board.place(load, at=(1.905 * mm + 0.3 * inch, 8.5 * mm), facing=Edge.RIGHT)

# The buck: its input capacitor on its supply pin, the inductor on its switch pin, the
# output capacitors where the inductor lands.
buck, coil = board["U1"], board["L1"]
board.annotate(buck, pins={"EN": 1, "GND": 2, "LX": 3, "IN": 4, "FB": 5})
board.place(buck, at=(4 * mm, 4 * mm), facing=Edge.RIGHT)
board.place(board["C1"], near=buck.pin("IN"), within=5 * mm)
board.place(coil, near=buck.pin("LX"), within=6 * mm)
board.place(board["C3"], near=coil.pin(2), within=6 * mm)
board.place(board["C4"], near=coil.pin(2), within=6 * mm)

# What sets the voltage, on the feedback pin.
for part in board.parts("R1", "R2", "C2"):
    board.place(part, near=buck.pin("FB"), within=6 * mm)

# The power light, on the supply.
board.place(board["D1"], near=supply.pin(1), within=8 * mm)
board.place(board["R3"], near=board["D1"].pin(1), within=6 * mm)

# The maker's rating: 1.5 A out. The input carries less, but for a supply near 3.3 V, and
# the return is the output's. It goes by the pour.
# The way in is said to the input capacitor, which is at the buck's supply pin: its enable
# pin is on the supply too and nearer the header, and would be taken for where it ends.
board.path(supply, "VIN", board["C1"], current=1.5 * A)
board.path(buck, coil, load, current=1.5 * A)
board.path(load, "GND", supply, current=1.5 * A)

board.rules(track=0.25 * mm, clearance=0.2 * mm)
board.pour("GND", layer="B.Cu")
board.route()
