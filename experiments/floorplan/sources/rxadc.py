"""Receiver ADC: a radio signal in at an SMA jack, through a balun, into a 14-bit ADC14C105
clocked at 80 MHz, and its bits out to a host by two Pmod headers. The signal goes straight
across the board: analog at the left, digital at the right."""

from strength import must

from pkidl import A, Board, Edge, inch, mm

board = Board.from_inputs(__file__)  # the circuit, outline, hole and footprints beside it
board.name_nets({
    "Net-(J101-Pad1)": "RF", "Net-(P102-Pad11)": "HOST", "Net-(C105-Pad2)": "VCM",
    "Net-(C107-Pad1)": "IN+", "Net-(C107-Pad2)": "IN-", "Net-(C115-Pad2)": "VREF",
    "Net-(R106-Pad1)": "CLK", "Net-(R104-Pad2)": "MODE",
})  # fmt: skip
board.rails("+5V", "+3V3", "+3.3VADC", "HOST")
board.ground("GND")

jack, balun, adc, clock = board.parts("J101", "T101", "U103", "U102")
high, low, supply = board.parts("P102", "P101", "P103")
regulator, bead = board.parts("U101", "FB101")

# The headers plug into a host's pair of Pmod sockets, which are 0.9 inch apart, both the
# same way round: the way that has their pins in the order of the ADC's.
must(board.row([high, low], along=Edge.RIGHT, pitch=0.9 * inch), "along", "order", "pitch")
for header in (high, low):
    must(board.place(header, facing=Edge.BOTTOM))

# The jack straddles the middle of the opposite edge. The balun is by it, its one-sided
# winding to the jack, where the line is terminated, and the ADC is beyond, with room before
# it for a resistor and a capacitor on their sides.
must(board.place(jack, against=Edge.LEFT, facing=Edge.TOP, along=1 / 2), "against")
board.place(balun, near=jack.pin(1), toward=Edge.RIGHT, facing=Edge.LEFT, within=5 * mm)
board.place(adc, near=balun, toward=Edge.RIGHT, facing=Edge.TOP, at_least=4 * mm, within=7 * mm)
board.place(board["R101"], near=balun.pin_on("RF"), within=4 * mm)
board.place(board["C105"], near=balun.pin_on("VCM"), within=3 * mm)

# Each input has its series resistor, and the capacitor across the two takes the kick of the
# ADC's sampling.
board.place(board["C107"], near=adc.pin_on("IN+"), toward=Edge.LEFT, within=3 * mm)
board.place(board["R102"], near=adc.pin_on("IN+"), toward=Edge.LEFT, within=5 * mm)
board.place(board["R103"], near=adc.pin_on("IN-"), toward=Edge.LEFT, within=5 * mm)

# Its references and supplies are only as quiet as their capacitors are close. They are on
# the back, which leaves the front to the signal, the clock and the bits, and far enough
# from the pin for the via that takes each through.
for cap, pin in (
    ("C108", 1), ("C109", 2), ("C112", 1), ("C114", 32), ("C115", 31), ("C116", 31),
    ("C104", 3), ("C110", 8), ("C113", 10), ("C103", 20),
):  # fmt: skip
    board.place(board[cap], near=adc.pin(pin), at_least=1.2 * mm, within=4 * mm, side="back")
for resistor in board.parts("R104", "R105"):  # what sets its data format, a steady level
    board.place(resistor, near=adc.pin_on("MODE"), at_least=1.2 * mm, within=8 * mm, side="back")

# Resistors in each bit's line, at the ADC, keep its outputs' edges out of its input.
bits_high, bits_low = board.parts("RP101", "RP102")
board.row([bits_high, bits_low], beside=adc, toward=Edge.RIGHT)
for bits in (bits_high, bits_low):
    board.place(bits, facing=Edge.TOP)

# The clock below, by its pin and away from the input: its jitter is noise in every sample.
board.place(clock, near=adc.pin_on("CLK"), toward=Edge.BOTTOM, at_least=3 * mm, within=8 * mm)
board.place(board["R106"], near=clock.pin(3), within=4 * mm)
board.place(board["C111"], near=clock.pin(4), within=3 * mm)

# Power comes from the host, or from a supply on P103, as its jumper says: 5 V, which the
# regulator makes 3.3 V, and the bead keeps the clock's and the bits' noise from the ADC's.
board.place(supply, against=Edge.TOP)
board.place(regulator, near=supply, within=6 * mm, facing=Edge.RIGHT)  # output to the ADC
board.place(board["C101"], near=regulator.pin_on("+5V"), within=4 * mm)
board.place(board["C102"], near=regulator.pin(4), within=4 * mm)
board.place(board["C118"], near=regulator.pin(4), within=6 * mm)
board.place(bead, near=regulator.pin(4), within=8 * mm)
for cap in board.parts("C106", "C117"):
    board.place(cap, near=bead.pin_on("+3.3VADC"), within=4 * mm)
board.label(supply, {1: "HOST", 2: "5V", 3: "GND"})

# The ADC takes 0.13 A and the clock and the bits 0.05 A, all of it through the regulator.
board.path(high, "HOST", supply, "+5V", regulator, current=0.18 * A)
board.path(regulator.pin(4), bead, "+3.3VADC", adc, "GND", high, current=0.13 * A)
board.path(regulator.pin(4), "+3V3", clock, "GND", high, current=0.05 * A)

board.rules(track=0.15 * mm, clearance=0.15 * mm)  # the ADC's pins are 0.25 mm apart
board.pour("GND", layer="B.Cu", whole=True)
board.pour("GND", layer="F.Cu")
board.stitch("GND")
board.route()
