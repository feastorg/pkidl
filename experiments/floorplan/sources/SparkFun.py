"""Soft power switch: a battery in by one JST connector and out by the other, through a
resettable fuse and a P-channel MOSFET that a push button and a flip-flop turn on and off.

SPDX-License-Identifier: CC-BY-SA-4.0
Made from the circuit, outline and footprints of SparkFun's Soft Power Switch Mk2, with a
layout of its own: https://github.com/sparkfun/SparkFun_Soft_Power_Switch_Mk2"""

from pkidl import A, Board, Edge, degC, mm

board = Board.from_inputs(__file__)  # the circuit, outline, holes and footprints beside it
board.name_nets({"Net-(Q3B-1)": "FUSED", "Net-(C2-Pad1)": "HOLD", "Net-(Q3A-D)": "GATE"})
board.rails("VIN", "VOUT")
board.ground("GND")

# Battery in on the left and load out on the right, each lead coming in from its edge.
battery, load = board.parts("J1", "J2")
board.annotate(battery, sides={"socket": Edge.TOP})
board.place(battery, against=Edge.LEFT, outward="socket", along=0.5)
board.place(load, against=Edge.RIGHT, outward="socket", along=0.53)
# The signals along the top, the button at the bottom where a thumb finds it. The header is
# in from the edge: between the standoffs there it is 0.25 mm over the outline of each.
header, button = board["J3"], board["SW1"]
board.place(header, against=Edge.TOP, inset=7 * mm)
board.place(button, against=Edge.BOTTOM)

# The way the current goes: the fuse by the battery's pin, the MOSFET after it.
fuse, switch = board["F1"], board["Q3"]
board.place(fuse, near=battery.pin(2), within=8 * mm)
board.place(switch, near=fuse.pin(1), within=8 * mm, toward=Edge.BOTTOM, facing=Edge.RIGHT)
board.place(board["R10"], near=switch.pin(6), within=8 * mm, side="back")
board.place(board["R9"], near=switch.pin(1), within=8 * mm, side="back")

# The logic is on the back, under the connectors, each part where its signals come from:
# the button's on the left, the flip-flop in the middle by the MOSFET it drives, and what
# a long press and the OFF pin do on the right. Each is at a point found by trying: 60
# placements near this one were built, and this is the one that routed whole.
flop, press, hold = board["U4"], board["U2"], board["U3"]
board.place(press, at=(7.2 * mm, 13.9 * mm), side="back")
board.place(flop, at=(11.5 * mm, 15.3 * mm), side="back")
board.place(hold, at=(17.1 * mm, 16.3 * mm), side="back")
board.place(board["C2"], at=(20.2 * mm, 15.4 * mm), side="back")
board.place(board["Q1"], at=(21.9 * mm, 9.9 * mm), side="back")
board.place(board["Q2"], at=(14.0 * mm, 12.0 * mm), side="back")
for part, pin in (
    ("C4", flop.pin(5)), ("C3", press.pin(5)), ("R1", press.pin(2)), ("C1", press.pin(2)),
    ("R8", press.pin(4)), ("R5", board["Q1"].pin(3)), ("R6", board["Q1"].pin(1)),
    ("R7", header.pin(2)), ("R2", button.pin(2)), ("D1", button.pin(2)),
):  # fmt: skip
    board.place(board[part], near=pin, within=9 * mm, at_least=0.6 * mm, side="back")

# A light on each side of the switch, with the jumper that turns it off, between the
# header and the top edge.
for jumper, resistor, led, pin in (("JP1", "R3", "D2", 5), ("JP2", "R4", "D3", 1)):
    board.place(board[jumper], near=header.pin(pin), toward=Edge.TOP, within=8 * mm)
    board.place(board[resistor], near=board[jumper].pin(1), within=8 * mm)
    board.place(board[led], near=board[resistor].pin(2), within=8 * mm)

# The maker's rating: 2 A continuous, out and back. At 20 °C that is 0.507 mm of track; at
# 10 °C it is 0.926 mm, near the 0.95 mm between the MOSFET's pins.
board.path(battery, fuse, switch.pin(2), switch.pin(4), load, current=2 * A)
board.path(load, "GND", battery, current=2 * A)

board.rules(track=0.2 * mm, clearance=0.2 * mm, rise=20 * degC,
            pads_apart=0.8 * mm)  # fmt: skip
board.pour("GND", layer="B.Cu")
board.pour("GND", layer="F.Cu")
board.route()
