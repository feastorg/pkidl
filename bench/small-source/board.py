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
