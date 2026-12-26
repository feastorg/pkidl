"""USB to serial dongle: a CH340G between a micro-USB socket at one end and the six-pin
serial header at the other, with a jumper that runs both at 5 V or at 3.3 V."""

from strength import must

from pkidl import A, Board, Edge, mm

board = Board.from_inputs(__file__)  # the circuit, outline and footprints beside it
board.name_nets({"Net-(P1-Pad2)": "D-", "Net-(P1-Pad3)": "D+", "Net-(C7-Pad1)": "V3"})
board.rails("+5V", "+3.3V", "VCC")
board.ground("GND")

usb, bridge, regulator, crystal = board.parts("P1", "U2", "U1", "X1")
serial, volts = board.parts("P3", "P2")

# It goes between a cable and a target: USB in at one end, serial out at the other.
board.annotate(usb, sides={"mouth": Edge.BOTTOM})
must(board.place(usb, against=Edge.TOP, outward="mouth"))
# The header is nearly as long as the edge: the inset is what clears its round corners.
must(
    board.place(serial, against=Edge.BOTTOM, facing=Edge.RIGHT, inset=2.3 * mm),
    "against",
    "facing",
)
board.label(serial, {1: "DTR", 2: "RXD", 3: "TXD", 4: "VCC", 5: "CTS", 6: "GND"})

# The bridge between them, its USB and crystal pins to the socket and its handshake pins to
# the header. The crystal and its load capacitors are close: 12 MHz on long tracks radiates.
board.place(bridge, between=(usb, serial), facing=Edge.BOTTOM)
board.place(crystal, near=bridge.pin(7), within=4 * mm)
board.place(board["C6"], near=crystal.pin(1), within=3 * mm)
board.place(board["C8"], near=crystal.pin(2), within=3 * mm)
board.place(board["C7"], near=bridge.pin_on("V3"), within=3 * mm)  # its own 3.3 V

# 5 V from the socket, with the bulk capacitor there, and the regulator that makes 3.3 V of
# it, with the 1 uF that it needs on each side to be stable.
board.place(board["C1"], near=usb.pin_on("+5V"), within=5 * mm)
board.place(regulator, near=usb, within=5 * mm)
board.place(board["C3"], near=regulator.pin_on("+5V"), within=3 * mm)
board.place(board["C5"], near=regulator.pin_on("+3.3V"), within=3 * mm)

# The jumper takes one of the two to VCC, which is the bridge's supply and the target's.
# VCC has no capacitor: the 0.1 uF on each side of the jumper serves the bridge through it.
board.place(volts, near=bridge.pin_on("VCC"), within=5 * mm)
board.place(board["C2"], near=volts.pin_on("+5V"), within=4 * mm)
board.place(board["C4"], near=volts.pin_on("+3.3V"), within=4 * mm)
board.label(volts, {1: "5V", 3: "3V3"})

# Power is lit by the socket, and traffic by the header, on the two lines it is on.
for led, resistor, by, name in (
    ("D1", "R1", usb, "PWR"),
    ("D2", "R2", serial.pin_on("/TXD"), "TX"),
    ("D3", "R3", serial.pin_on("/RXD"), "RX"),
):
    board.place(board[led], near=by, within=6 * mm)
    board.place(board[resistor], near=board[led].pin(2), within=4 * mm)
    board.label(board[led], name)

# A target may take what a USB port gives, 0.5 A, at 5 V, or the regulator's 0.2 A at 3.3 V.
board.path(usb, "+5V", volts, "VCC", serial, current=0.5 * A)
board.path(serial, "GND", usb, current=0.5 * A)
board.path(usb, "+5V", regulator, "+3.3V", volts, current=0.2 * A)

board.rules(track=0.2 * mm, clearance=0.2 * mm)
board.pour("GND", layer="B.Cu")
board.pour("GND", layer="F.Cu")
board.route()
