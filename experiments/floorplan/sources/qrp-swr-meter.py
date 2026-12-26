"""SWR meter for a low-power (QRP) transmitter: a resistive bridge that a switch puts between
transmitter and antenna, a diode detector for each way the wave goes, and a needle meter that
a second switch gives one or the other. All through-hole."""

from strength import must

from pkidl import A, Board, Edge, mm

board = Board.from_inputs(__file__)  # the circuit, outline, holes and footprints beside it
board.name_nets({
    "Net-(P1-Pad1)": "TX", "Net-(P2-Pad1)": "ANT", "Net-(SW1-Pad1)": "THROUGH",
    "Net-(R2-Pad1)": "IN", "Net-(C3-Pad1)": "HALF", "Net-(D2-Pad2)": "LOAD",
})  # fmt: skip
board.ground("GNDREF")

meter, tune, wave = board.parts("PA1", "SW1", "SW2")
tx, antenna = board.parts("P1", "P2")

# The front is the panel: the meter, which is read one way up, over the two switches and the
# sockets, whose cables then hang clear of its face.
board.annotate(meter, oriented=True)
must(board.place(meter, centre=True, facing=Edge.TOP), "facing")
must(board.place(tx, against=Edge.BOTTOM), "against")
must(board.place(antenna, against=Edge.BOTTOM), "against")
board.row([tx, tune, antenna], along=Edge.BOTTOM)  # the way the signal goes
board.place(wave, against=Edge.TOP)
board.label(tx, "TX")
board.label(antenna, "ANT")
board.label(tune, {1: "OPERATE", 3: "TUNE"})
board.label(wave, {1: "REF", 3: "FWD"})

# All else is on the back, behind the meter, which leaves no room beside it. First the
# bridge, by its switch: three arms, each two resistors of 100 ohm side by side that share
# the heat. One goes from input to antenna, one from input to a half-way point, and one
# from there to ground.
over, upper, lower = board.parts("R6", "R7"), board.parts("R2", "R4"), board.parts("R3", "R5")
board.place(over[0], near=tune, within=15 * mm, side="back")
board.place(upper[0], near=tune, within=15 * mm, side="back")
board.place(lower[0], near=upper[0].pin(2), within=10 * mm, side="back")
for one, other in (over, upper, lower):
    board.place(other, near=one, within=5 * mm, side="back")


def detector(diode, taps, hold, series, smooth, trim, throw):
    """A diode at the bridge, the capacitor that holds its peak, a filter, and the trimmer
    that sets full scale, on the way to its throw of the switch."""
    board.place(diode, near=taps, within=10 * mm, side="back")
    board.place(hold, near=diode.pin(1), within=10 * mm, side="back")
    board.place(series, near=diode.pin(1), within=15 * mm, side="back")
    board.place(smooth, near=series.pin(2), within=10 * mm, side="back")
    board.place(trim, near=throw, within=15 * mm, side="back")


# Forward is the voltage at the half-way point; reflected is what lies between that point,
# through C3, and the antenna, and is nothing when the antenna is 50 ohm.
detector(*board.parts("D1", "R3", "C1", "R1", "C2", "R10"), wave.pin(3))
detector(*board.parts("D2", "R6", "C3", "R8", "C4", "R9"), wave.pin(1))

# 5 W into 50 ohm is 0.32 A, straight through or by way of the bridge, where each arm has
# half of it when the antenna is matched. The ground carries it back.
board.path(tx, tune.pin(2), current=0.32 * A)
board.path(tune.pin(5), antenna, "GNDREF", tx, current=0.32 * A)
board.path(tune.pin(3), over, current=0.16 * A)
board.path(over, tune.pin(6), current=0.16 * A)
board.path(tune.pin(3), upper, lower, "GNDREF", tx, current=0.16 * A)

board.rules(track=0.3 * mm, clearance=0.3 * mm, assembly="hand")
board.pour("GNDREF", layer="F.Cu")
board.pour("GNDREF", layer="B.Cu")
board.route()
