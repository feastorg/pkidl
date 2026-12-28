"""A driver for one brushless motor: the battery and the motor at the right, the DRV10975
between them, and its microcontroller at the left with a header for each thing plugged in."""

from strength import must

from pkidl import A, Board, Edge, degC, mm

board = Board.from_inputs(__file__, layout="layout.json")
board.rails("+BATT", "+3V3", "/V3P3", "/REG_OUT")
board.ground("GND")

# The power end. The driver has its phase pins toward the motor, in the motor's order, and
# its supply pins toward the battery.
drv, batt, motor = board.parts("U1", "P2", "P3")
bulk = board["C5"]
board.annotate(drv, pins={"VCP": 1, "CPN": 3, "SW": 4, "V1P8": 7, "V3P3": 9, "VCC": 23})
must(board.place(motor, against=Edge.RIGHT, along=0.5, facing=Edge.BOTTOM), "against")
board.place(drv, near=motor.pin(2), toward=Edge.LEFT, at_least=6 * mm, within=16 * mm,
            facing=Edge.TOP)  # fmt: skip
must(board.place(batt, against=Edge.TOP, along=0.88, facing=Edge.LEFT), "against")
board.place(bulk, near=drv.pin("VCC"), toward=Edge.TOP, within=10 * mm)
board.place(board["C7"], near=drv.pin("VCP"), within=8 * mm)
board.place(board["C6"], near=drv.pin("CPN"), within=8 * mm)
board.place(board["C8"], near=drv.pin("V1P8"), within=8 * mm)
# Turned so, its ground pad is out of the way of the bus to the pins beside V3P3.
board.place(board["C9"], near=drv.pin("V3P3"), toward=Edge.BOTTOM, within=10 * mm,
            facing=Edge.TOP)  # fmt: skip

# The driver's buck, in a line away from it: coil, capacitor, and the jumper to +3V3.
coil, jumper = board.parts("L1", "P6")
board.place(coil, near=drv.pin("SW"), toward=Edge.LEFT, at_least=6 * mm, within=14 * mm,
            facing=Edge.BOTTOM)  # fmt: skip
board.place(board["C11"], near=coil.pin(2), within=8 * mm)
board.place(jumper, near=board["C11"], toward=Edge.LEFT, within=14 * mm)

# The connectors and buttons on the long edges, each where the microcontroller, turned with
# its bus toward the driver, has its pins for it.
mcu = board["IC1"]
imu, ftdi, icsp, reset, user = board.parts("P4", "P5", "P1", "SW1", "SW2")
must(board.place(ftdi, against=Edge.TOP, along=0.32, facing=Edge.LEFT), "against")
must(board.place(imu, against=Edge.TOP, after=ftdi, facing=Edge.RIGHT), "against")
board.place(user, against=Edge.BOTTOM, along=0.36, facing=Edge.BOTTOM)
must(board.place(icsp, against=Edge.BOTTOM, along=0.55, facing=Edge.LEFT), "against")
board.place(reset, against=Edge.BOTTOM, after=icsp)
# Nearer the button than the header, whose labels need the room.
board.place(mcu, between=(ftdi, user), against=Edge.BOTTOM, inset=5.5 * mm, facing=Edge.TOP)

# What belongs to a pin, by that pin.
board.decouple(mcu, [board["C1"]], within=6 * mm)
board.place(board["C2"], near=mcu.pin(20), within=6 * mm)
board.place(board["Y1"], near=mcu.pin(8), within=10 * mm, facing=Edge.LEFT)
board.place(board["R6"], near=mcu.pin(1), within=14 * mm)
board.place(board["R3"], near=mcu.pin(2), within=10 * mm)
board.place(board["C10"], near=ftdi.pin(1), within=10 * mm)
# The bus's pull-ups are by the IMU's 3.3 V, below its labels.
for ref, pin in (("R4", 3), ("R5", 4)):
    board.place(board[ref], near=imu.pin(pin), toward=Edge.BOTTOM, at_least=7.5 * mm,
                within=14 * mm)  # fmt: skip
board.place(board["R2"], near=reset.pin(1), within=10 * mm)
board.place(board["R1"], near=imu.pin(1), toward=Edge.RIGHT, within=10 * mm)
board.place(board["D1"], near=board["R1"], within=8 * mm)
board.place(board["D2"], near=user.pin(2), toward=Edge.LEFT, within=10 * mm)
board.place(board["R7"], near=board["D2"].pin(2), within=8 * mm)

board.label(batt, "BATT")
board.label(batt, {1: "+", 2: "-"})
board.label(motor, {1: "U", 2: "V", 3: "W"})
board.label(imu, {1: "3V3", 2: "GND", 3: "SCL", 4: "SDA", 8: "INT"})
board.label(ftdi, {1: "DTR", 2: "TX", 3: "RX", 4: "3V3", 5: "GND", 6: "GND"})
board.label(icsp, {1: "3V3", 2: "MOSI", 3: "MISO", 4: "SCK", 5: "RST", 6: "GND"})
board.label(reset, "RESET")
board.label(user, "USER")

# The battery and each phase by copper of its own, ground by all that is left.
board.rules(track=0.2 * mm, clearance=0.2 * mm, rise=20 * degC)
board.path(batt, "+BATT", drv, current=1.5 * A)
board.pour("+BATT", layer="F.Cu", around=[batt, bulk, drv])
for phase in ("/M_PHASE_U", "/M_PHASE_V", "/M_PHASE_W"):
    board.path(drv, phase, motor, current=1.5 * A)
    board.pour(phase, layer="F.Cu", around=[drv, motor])
board.path(drv, "GND", batt, current=1.5 * A)
board.pour("GND", layer="B.Cu", whole=True)
board.pour("GND", layer="F.Cu")
board.stitch("GND", every=8 * mm)
board.route()

if __name__ == "__main__":
    built = board.build("out", "board")
    print(built.routed.unmade, "connections not made")
    print(*built.whole, *built.routed.paths, *built.unprinted, sep="\n")
