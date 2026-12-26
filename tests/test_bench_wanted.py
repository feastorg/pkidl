"""The list of a board for another target: a board that has each point, and boards that miss it.

Only the parts a point is about are placed here, on the target's outline and beside it, and nothing
is routed: these are no layouts.
"""

import importlib
import json
import math
import re
import sys
from collections.abc import Callable
from functools import cache
from pathlib import Path

import pytest

from pkidl.footprint import Placement, place
from pkidl.sexpr import Node, dumps, find_all, parse

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "bench"))
bench, wanted = importlib.import_module("bench"), importlib.import_module("wanted")
each_target = pytest.mark.parametrize("task", bench.RETARGETS)


started = cache(bench.start)


@cache
def laid(task: str) -> Node:
    return parse(dumps(started(task).sexpr()))


class Scene:
    """A target with every part beside it, and what is then put on it."""

    def __init__(self, task: str) -> None:
        self.task, self.start = task, started(task)
        self.board: Node = list(laid(task))
        self.given = json.loads((bench.source(task) / "mechanical.json").read_text())
        self.refs = [p["ref"] for p in json.loads(
            (bench.source(task) / "circuit.json").read_text())["parts"]]  # fmt: skip

    def _index(self, ref: str) -> int:
        return next(i for i, n in enumerate(self.board) if isinstance(n, list)
                    and n[0] == "footprint"
                    and wanted._property(n, "Reference") == ref)  # fmt: skip

    def put(self, ref: str, x: float, y: float, rot: float = 0, back: bool = False) -> None:
        part = self.start[ref]
        nets = {p.number: p.net.name for p in part.pins() if p.net is not None}
        self.board[self._index(ref)] = place(
            self.start.library[part.footprint],
            Placement(part.footprint, ref, part.value, x, y, rot, back, nets=nets))  # fmt: skip

    def pin(self, ref: str, number: str) -> tuple[float, float]:
        return wanted._part(self.board[self._index(ref)]).pad(number).at

    def bring(self, ref: str, number: str, to: str, pin: str, off: float = 0) -> None:
        """Turn *ref* as it is drawn, and put its pin on the pin of another part, or *off* it."""
        (x, y), (px, py) = self.pin(to, pin), self.pin(ref, number)
        at = bench.find(self.board[self._index(ref)], "at")
        self.put(ref, float(at[1]) + x - px + off, float(at[2]) + y - py)

    def say(self, text: str, x: float, y: float, layer: str = "F.SilkS") -> None:
        self.board.append(parse(f'(gr_text "{text}" (at {x} {y} 0) (layer "{layer}") '
                                "(effects (font (size 1 1) (thickness 0.15))))"))  # fmt: skip

    def name(self, ref: str, number: str, text: str, dx: float = 0, dy: float = 0) -> None:
        x, y = self.pin(ref, number)
        self.say(text, x + dx, y + dy)

    def draw(self, item: str) -> None:
        self.board.append(parse(item))

    def unsay(self, text: str) -> None:
        self.board.remove(next(n for n in find_all(self.board, "gr_text") if n[1] == text))

    def misses(self, point: str) -> str:
        t = bench.TASKS[self.task]
        (asked,) = (p for p in t["points"] if p["id"] == point)
        found = wanted.checked(t["source"], [asked], self.board, self.given, self.refs)[point]
        assert found["so"] is ("why" not in found)
        return found.get("why", "")


Do = Callable[[Scene], object]


def puts(**where: tuple) -> Do:
    return lambda s: [s.put(ref, *at) for ref, at in where.items()]


def names(*said: tuple) -> Do:
    return lambda s: [s.name(*one) for one in said]


def unsaid(*texts: str) -> list[Do]:
    """For each text, a board that has all the others."""
    return [lambda s, text=text: s.unsay(text) for text in texts]


def brought(*said: tuple) -> Do:
    return lambda s: [s.bring(*one) for one in said]


def both(*all_of: Do) -> Do:
    return lambda s: [do(s) for do in all_of]


GND = '(via (at {} {}) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net "GND"))'


def vias(ref: str, pin: str, n: int) -> Do:
    def do(s: Scene) -> None:
        x, y = s.pin(ref, pin)
        for i in range(n):
            s.draw(GND.format(x, y + i * 0.8 - 1.2))

    return do


def track(net: str, layer: str, *at: float) -> Do:
    return lambda s: s.draw('(segment (start {} {}) (end {} {}) (width 0.2) (layer "{}") '
                            '(net "{}"))'.format(*at, layer, net))  # fmt: skip


def pour(net: str, layer: str, x0: float, y0: float, x1: float, y1: float) -> Do:
    points = f"(xy {x0} {y0}) (xy {x1} {y0}) (xy {x1} {y1}) (xy {x0} {y1})"
    return lambda s: s.draw(f'(zone (net "{net}") (net_name "{net}") (layer "{layer}") '
                            f'(filled_polygon (layer "{layer}") (pts {points})))')  # fmt: skip


def small(text: str) -> Do:
    """What is printed of *text* is too low to be read."""

    def do(s: Scene) -> None:
        said = next(n for n in find_all(s.board, "gr_text") if n[1] == text)
        s.board[s.board.index(said)] = parse(dumps(said).replace("(size 1 1)", "(size 0.7 0.7)"))

    return do


P1_NAMES = ("VCC", "13", "GPIO12", "IO14", "16", "EN", "ADC", "RST")
P2_NAMES = ("GND", "15", "2", "0", "4", "5", "RX", "TX")
ROWS = puts(P1=(144.785, 98, -90), P2=(144.785 + 22.86, 98, -90))
# Outlines, across and down: fan 108.97..152.17, 53.93..105.73; esp12 142.88..169.55,
# 96.52..131.45; usb2serial 130..147.1, 90..113.75; SparkFun 115.57..133.86, 99.06..134.62;
# qrp 117.95..169.45, 65.66..142.66; motor 94..166.9, 43..65.5; solar 85.6..160.4, 70..117.
# What has each point, then what is done to that board for it to miss the point, a way at a time.
CASES: dict[tuple[str, str], tuple[Do, list[Do]]] = {
    ("fan-H2", "fans"): (
        puts(P1=(130, 60), P3=(120, 100), P4=(135, 100), P5=(115, 75, 90), P6=(146, 75, 90)),
        [puts(P3=(120, 95)), puts(P4=(135, 100, 90)), puts(P6=(140, 75, 90)), puts(P1=(130, 66))]),
    ("fan-H2", "programmer"): (puts(P2=(130, 60)), [puts(P2=(130, 80))]),
    ("fan-H2", "lights"): (
        both(puts(P3=(112, 100), P4=(124, 100), P5=(136, 100), P6=(148, 100)),
             puts(D1=(112, 92), D2=(124, 92), D3=(136, 92), D4=(148, 92))),
        [puts(D2=(133, 92)), puts(D1=(148, 92)), puts(SW1=(130, 75, 0, True))]),
    ("fan-H2", "knob"): (
        puts(SW1=(130, 80)), [puts(P5=(130, 95)), puts(C7=(119, 80)), puts(P2=(130, 67))]),
    ("fan-H2", "names"): (
        both(puts(P1=(130, 62), P2=(130, 80), P3=(120, 98), P4=(140, 98), P5=(115, 75, 90),
                  P6=(146, 75, 90)),
             names(("P3", "1", "FAN1", -3, 5), ("P4", "1", "2", 0, 5), ("P5", "2", "FAN3", 6),
                   ("P6", "2", "4", -6), ("P1", "2", "HOST", 0, 5), ("P2", "1", "1", 0, 3))),
        [*unsaid("FAN1", "2", "FAN3", "4", "HOST", "1"), small("FAN1"),
         both(*unsaid("1"), names(("P2", "2", "1", 0, 3))), puts(C7=(130, 67)),
         both(*unsaid("HOST"), lambda s: s.say("HOST", 130, 67, "B.SilkS"))]),
    ("fan-H2", "screws"): (
        both(puts(C1=(117.6, 57.932)), track("GND", "F.Cu", 112, 55, 114, 55),
             track("+12V", "F.Cu", 117, 101.7, 125, 101.7)),
        [puts(C1=(115.5, 57.932)), puts(C1=(115.5, 57.932, 0, True)), puts(U1=(148.166, 101.732)),
         track("+12V", "B.Cu", 112, 55, 114, 55), track("+12V", "F.Cu", 116, 101.7, 125, 101.7)]),
    ("fan-H2", "processor"): (
        brought(("C2", "1", "U1", "28"), ("C9", "1", "U1", "13"), ("C12", "1", "U1", "20")),
        [brought(("C2", "1", "U1", "28", 40)), brought(("C9", "1", "U1", "13", 40)),
         brought(("C2", "1", "U1", "13")), brought(("C12", "1", "U1", "20", 9))]),
    ("fan-H2", "regulator"): (
        brought(("C4", "1", "U2", "1"), ("C9", "1", "U2", "3")),
        [brought(("C4", "1", "U2", "1", -8)), brought(("C9", "1", "U2", "3", 8))]),
    ("esp12-breakout-C2", "grid"): (
        ROWS, [puts(P2=(144.785 + 22.2, 98, -90)), puts(P2=(144.785 + 22.86, 99, -90)),
               puts(P2=(150, 128, 0))]),
    ("esp12-breakout-C2", "span"): (
        ROWS, [puts(P2=(144.785 + 25.4, 98, -90)), puts(P2=(144.785 + 5.08, 98, -90)),
               puts(P2=(144.785 + 20.32, 98, -90)), puts(P2=(150, 128, 0))]),
    ("esp12-breakout-C2", "strips"): (
        both(ROWS, puts(U1=(148.2, 105), R1=(150, 110, 0, True), R2=(146.5, 112))),
        [puts(R1=(146.5, 110, 0, True)), puts(U1=(148.2, 105, 0, True))]),
    ("esp12-breakout-C2", "antenna-edge"): (
        puts(U1=(148, 105)), [puts(U1=(148, 107)), puts(U1=(148, 105, 180)),
                              puts(U1=(160, 115, 90))]),
    ("esp12-breakout-C2", "antenna-clear"): (
        both(puts(U1=(148, 105)), track("VCC", "B.Cu", 150, 110, 160, 110)),
        [track("VCC", "B.Cu", 150, 100, 160, 100), track("VCC", "F.Cu", 150, 110, 150, 101),
         puts(R1=(155, 100, 0, True)), lambda s: s.draw(GND.format(150, 100)),
         lambda s: s.draw(GND.format(144, 100)), pour("GND", "B.Cu", 166, 98, 169, 131)]),
    ("esp12-breakout-C2", "supply"): (
        both(ROWS, names(("P1", "1", "VCC", 3.5), ("P2", "1", "GND", -3.5))),
        [*unsaid("VCC", "GND"), puts(U1=(148.2, 98)), puts(U1=(148.2, 105, 0, True)),
         both(*unsaid("VCC", "GND"), names(("P1", "1", "GND", 3.5), ("P2", "1", "VCC", -3.5)))]),
    ("esp12-breakout-C2", "names"): (
        both(ROWS, names(*((ref, str(n), text, dx) for ref, texts, dx in (
            ("P1", P1_NAMES, 4.5), ("P2", P2_NAMES, -3)) for n, text in enumerate(texts, 1)))),
        [*unsaid("IO14", "RST", "0", "TX"), small("ADC"),
         both(*unsaid("5"), names(("P2", "5", "5", -7)))]),
    ("usb2serial-S", "socket"): (
        puts(P1=(138, 94, 180)), [puts(P1=(138, 95, 180)), puts(P1=(138, 94)),
                                  puts(P1=(138, 94.5, 180), C1=(138, 89.5))]),
    ("usb2serial-S", "header"): (
        puts(P1=(138, 94, 180), P3=(132.2, 111.4, 90)),
        [puts(P3=(132.2, 109, 90)), puts(P3=(132.2, 92.5, 90)), puts(P1=(138, 109))]),
    ("usb2serial-S", "volts"): (
        both(puts(P2=(135, 100)), names(("P2", "1", "5V", 4), ("P2", "3", "3.3V", 4))),
        [*unsaid("5V", "3.3V"), small("5V"), puts(P2=(135, 100, 0, True)), puts(U1=(139, 100)),
         both(*unsaid("5V"), names(("P2", "2", "5V", 4)))]),
    ("usb2serial-S", "names"): (
        both(puts(P3=(132, 97), D1=(142, 95), D2=(142, 100), D3=(142, 105)),
             names(*(("P3", str(n), text, 3.5) for n, text in enumerate(
                 ("DTR", "RX", "TXD", "vcc", "CTS", "GND"), 1))),
             names(("D1", "1", "PWR", 0, 1.6), ("D2", "1", "TX", 0, 1.6),
                   ("D3", "1", "RXD", 0, 1.6))),
        [*unsaid("DTR", "RX", "TXD", "vcc", "CTS", "GND", "PWR", "TX", "RXD"),
         puts(D2=(142, 100, 0, True)),
         both(*unsaid("RX", "TXD"), names(("P3", "2", "TXD", 3.5), ("P3", "3", "RX", 3.5)))]),
    ("usb2serial-S", "one-face"): (
        puts(D1=(140, 100)), [puts(D2=(140, 100, 0, True)), puts(P2=(140, 100, 0, True))]),
    ("usb2serial-S", "crystal"): (
        brought(("X1", "1", "U2", "7"), ("C6", "1", "X1", "1"), ("C8", "1", "X1", "2")),
        [brought(("X1", "1", "U2", "7", 9)), brought(("C6", "1", "X1", "1", -7)),
         brought(("C8", "1", "X1", "2", 7))]),
    ("usb2serial-S", "regulator"): (
        brought(("C1", "1", "U1", "3"), ("C5", "1", "U1", "2")),
        [brought(("C1", "1", "U1", "3", 8)), brought(("C5", "1", "U1", "2", 8))]),
    ("usb2serial-S", "bridge-supply"): (
        brought(("C7", "1", "U2", "4")), [brought(("C7", "1", "U2", "4", 8))]),
    ("SparkFun-H2", "battery-out"): (
        puts(J1=(119.5, 116, 90)), [puts(J1=(122, 116, 90)), puts(J1=(119.5, 116)),
                                    puts(J1=(122.4, 116, 90), C1=(117, 116))]),
    ("SparkFun-H2", "load-out"): (
        puts(J2=(130, 116, -90)), [puts(J2=(127, 116, -90)), puts(J2=(130, 116, 90))]),
    ("SparkFun-H2", "plugs"): (
        both(puts(J1=(119.5, 108, 90), J2=(119.5, 121, 90)),
             lambda s: [s.say("BATT", 119.5, 102.7), s.say("OUT", 119.5, 126.5)],
             names(("J1", "2", "+", 4), ("J2", "2", "+", 4))),
        [*unsaid("BATT", "OUT", "+"), small("+"), puts(J1=(119.5, 108, 90, True)),
         both(*unsaid("+"), names(("J1", "1", "+", 4)))]),
    ("SparkFun-H2", "header-names"): (
        both(puts(J3=(118.5, 110)), lambda s: [
            s.name("J3", str(n), text, 0, 2.5 if n % 2 else -2.5) for n, text in enumerate(
                ("OUT", "OFF", "PUSH", "BTN", "VIN", "GND"), 1)]),
        [*unsaid("OUT", "OFF", "PUSH", "BTN", "VIN", "GND"), small("OFF")]),
    ("SparkFun-H2", "one-face"): (
        puts(SW1=(125, 130)), [puts(D3=(125, 120, 0, True)), puts(SW1=(125, 130, 0, True)),
                               puts(J2=(125, 120, 0, True))]),
    ("SparkFun-H2", "button"): (
        puts(J1=(119.5, 116, 90), SW1=(131.2, 116, 90)), [puts(SW1=(130.8, 116, 90))]),
    ("SparkFun-H2", "screws"): (
        puts(R1=(122.7, 101.6)),
        [puts(R1=(122.3, 101.6)), puts(R1=(122.3, 101.6, 0, True)),
         track("VOUT", "B.Cu", 116, 104, 125, 104)]),
    ("SparkFun-H2", "decoupling"): (
        both(brought(("C3", "1", "U2", "5"), ("C4", "1", "U4", "5"), ("U3", "5", "C4", "1"))),
        [brought(("C3", "1", "U2", "5", 9)), brought(("C4", "1", "U4", "5", 9)),
         brought(("U3", "5", "C4", "1", 9))]),
    ("qrp-swr-meter-R", "panel"): (
        puts(PA1=(143.7, 119)), [puts(PA1=(143.7, 119, 0, True)), puts(SW2=(143, 70, 0, True))]),
    ("qrp-swr-meter-R", "meter"): (
        puts(PA1=(143.7, 119), R2=(135, 105, 0, True)),
        [puts(R2=(135, 105)), puts(SW2=(143, 95)), puts(PA1=(135, 119))]),
    ("qrp-swr-meter-R", "cables"): (
        puts(P1=(130, 135), P2=(145.1, 135)), [puts(P2=(144.8, 135))]),
    ("qrp-swr-meter-R", "names"): (
        both(puts(P1=(125, 135), P2=(160, 135), SW1=(132, 74), SW2=(155, 74), R9=(130, 100),
                  R10=(155, 100)),
             lambda s: [s.say("TX", 125, 129), s.say("ANT", 160, 129), s.say("REF", 146, 74),
                        s.say("FWD", 164, 74)],
             names(("SW1", "4", "OPERATE", 1, -5), ("SW1", "6", "TUNE", 0, -5),
                   ("R9", "1", "REF", 0, 4), ("R10", "1", "FWD", 0, 4))),
        [*unsaid("TX", "ANT", "OPERATE", "TUNE"),
         lambda s: [s.unsay("REF") for _ in "12"], lambda s: [s.unsay("FWD") for _ in "12"],
         puts(PA1=(143.7, 119)), puts(P1=(125, 135, 0, True)),
         both(*unsaid("TUNE"), names(("SW1", "1", "TUNE", 0, 5)))]),
    ("qrp-swr-meter-R", "heat"): (
        lambda s: [s.put(f"R{n}", 130, 70 + 6 * n) for n in range(2, 8)],
        [puts(R3=(130, 84.5)), puts(R7=(140, 80)), puts(D1=(135, 85))]),
    ("qrp-swr-meter-R", "detectors"): (
        brought(("D1", "2", "R3", "1"), ("D2", "2", "R7", "1")),
        [puts(D1=(0, 0)), puts(D2=(0, 0))]),
    ("qrp-swr-meter-R", "solder"): (
        both(puts(R3=(125, 100)), pour("GNDREF", "F.Cu", 140, 99.6, 160, 100.4),
             pour("GNDREF", "B.Cu", 122, 98, 128, 102)),
        [pour("GNDREF", "F.Cu", 140, 95, 160, 105), pour("GNDREF", "B.Cu", 140, 95, 160, 105)]),
    ("qrp-swr-meter-R", "screws"): (
        both(puts(PA1=(143.7, 119), R1=(127.95, 79.16))),
        [puts(R1=(127.5, 79.16)), puts(R1=(127.5, 79.16, 0, True)), puts(PA1=(143.7, 123)),
         track("Net-(C1-Pad2)", "F.Cu", 120, 132, 130, 132)]),
    ("motor-driver-S2", "edges"): (
        puts(P2=(130, 62, 90), P3=(163, 52), P4=(105, 46, 90), P5=(130, 46, 90)),
        [puts(P2=(110, 60, 90)), puts(P3=(163, 52, 90)), puts(P5=(150, 46))]),
    ("motor-driver-S2", "one-face"): (
        puts(D1=(120, 50)), [puts(D1=(120, 50, 0, True)), puts(SW2=(120, 50, 0, True)),
                             puts(P4=(120, 50, 0, True)), puts(P6=(120, 50, 0, True))]),
    ("motor-driver-S2", "battery"): (
        both(puts(P2=(110, 52)), lambda s: s.say("BATT", 110, 49),
             names(("P2", "1", "+", 3), ("P2", "2", "-", 3))),
        [*unsaid("BATT", "+", "-"), small("-"), puts(P2=(110, 52, 0, True)),
         both(*unsaid("+", "-"), names(("P2", "1", "-", 3), ("P2", "2", "+", 3)))]),
    ("motor-driver-S2", "names"): (
        both(puts(P1=(98, 50), P3=(108, 50), P4=(120, 45), P5=(130, 50), SW1=(142, 50),
                  SW2=(142, 60)),
             names(*((ref, "2", text, 4.5) for ref, text in (
                 ("P1", "ICSP"), ("P3", "MOTOR"), ("P4", "IMU"), ("P5", "Serial")))),
             lambda s: [s.say("RESET", 142, 53), s.say("USER", 142, 57)]),
        [*unsaid("ICSP", "MOTOR", "IMU", "Serial", "RESET", "USER"),
         both(*unsaid("RESET", "USER"),
              lambda s: [s.say("USER", 142, 53), s.say("RESET", 142, 57)])]),
    ("motor-driver-S2", "screws"): (
        puts(P2=(103.5, 46.4)), [puts(P2=(101, 46.4)), puts(R1=(97.4, 62.1, 0, True)),
                                 track("+BATT", "F.Cu", 96, 49, 110, 49)]),
    ("motor-driver-S2", "supply"): (
        brought(("C5", "1", "U1", "23")), [brought(("C5", "1", "U1", "23", 9))]),
    ("motor-driver-S2", "pump"): (
        brought(("C7", "1", "U1", "1"), ("C6", "1", "U1", "3"), ("C8", "1", "U1", "7"),
                ("C9", "1", "U1", "9")),
        [brought((c, "1", "U1", pin, -9)) for c, pin in (
            ("C7", "1"), ("C6", "3"), ("C8", "7"), ("C9", "9"))]),
    ("motor-driver-S2", "heat"): (
        both(puts(U1=(130, 54)), vias("U1", "EP", 5), pour("GND", "B.Cu", 120, 44, 140, 64.5)),
        [puts(U1=(140, 54)), lambda s: s.board.remove(find_all(s.board, "via")[0]),
         lambda s: s.board.remove(find_all(s.board, "zone")[-1]),
         puts(U1=(130, 54, 0, True))]),
    ("motor-driver-S2", "processor"): (
        brought(("Y1", "1", "IC1", "8"), ("C1", "1", "IC1", "4")),
        [brought(("Y1", "1", "IC1", "8", -16)), brought(("C1", "1", "IC1", "4", -9)),
         brought(("C1", "1", "IC1", "18"))]),
    ("solar-charger-C2", "plugs-out"): (
        puts(J103=(92, 80), J104=(92, 96)),
        [puts(J103=(95, 80)), puts(J104=(92, 96, 180)), puts(J104=(92, 110))]),
    ("solar-charger-C2", "thermistor"): (
        puts(J101=(130, 113)), [puts(J101=(130, 110)), puts(J101=(130, 113, 180))]),
    ("solar-charger-C2", "plugs"): (
        both(puts(J103=(92, 79), J104=(92, 96)),
             names(("J103", "2", "PANEL", 5, -2), ("J104", "2", "Battery", 6, -2)),
             names(*((ref, pin, sign, 3) for ref in ("J103", "J104")
                     for pin, sign in (("1", "+"), ("2", "-"))))),
        [*unsaid("PANEL", "Battery", "+", "-"), puts(J104=(92, 96, 0, True))]),
    ("solar-charger-C2", "names"): (
        both(puts(J103=(92, 79), J104=(92, 96), J101=(130, 113), D103=(130, 90), D104=(130, 95)),
             names(("J101", "1", "TEMP", -5), ("D103", "1", "CHG", 0, 2),
                   ("D104", "1", "DONE", 0, 2))),
        [*unsaid("TEMP", "CHG", "DONE"), puts(D104=(130, 95, 0, True))]),
    ("solar-charger-C2", "input"): (
        both(puts(Q101=(120, 80), Q102=(120, 87), Q103=(130, 80), Q104=(130, 87)),
             brought(("C106", "1", "Q101", "5"), ("C115", "1", "Q103", "5"))),
        [brought(("C106", "1", "Q101", "5", 400)), puts(Q102=(120, 100)), puts(Q104=(130, 100)),
         puts(Q103=(130, 60)), lambda s: [s.put(c, *s.pin(q, "5"), 0, True) for c, q in (
             ("C106", "Q101"), ("C115", "Q103"))]]),
    ("solar-charger-C2", "loop"): (
        # Either of the upper two will do for each.
        brought(("Q102", "5", "Q103", "1"), ("Q104", "5", "Q101", "3"), ("L101", "1", "Q101", "1"),
                ("R110", "2", "L101", "2"), ("R113", "1", "L101", "2")),
        [brought(("Q102", "5", "Q103", "1", 400)), brought(("Q104", "5", "Q101", "3", 400)),
         puts(Q101=(400, 400), Q103=(400, 420)), brought(("R110", "2", "L101", "2", 400)),
         brought(("R113", "1", "L101", "2", 400))]),
    ("solar-charger-C2", "gates"): (
        puts(U101=(120, 90), Q101=(115, 80), Q102=(125, 80), Q103=(115, 100), Q104=(125, 100)),
        [puts(**{q: (150, 90)}) for q in ("Q101", "Q102", "Q103", "Q104")]),
    ("solar-charger-C2", "controller"): (
        both(puts(U101=(120, 90)),
             brought(("C102", "2", "U101", "1"), ("C103", "1", "U101", "6"),
                     ("C107", "1", "U101", "12"), ("C105", "2", "U101", "16"),
                     ("C109", "1", "U101", "9")),
             lambda s: [s.draw(GND.format(120 + x, 90 + y)) for x in (-0.5, 0.5)
                        for y in (-0.5, 0.5)]),
        [*(brought((c, pad, "U101", pin, 14)) for c, pad, pin in (
            ("C102", "2", "1"), ("C103", "1", "6"), ("C107", "1", "12"), ("C105", "2", "16"),
            ("C109", "1", "9"))),
         lambda s: s.board.remove(find_all(s.board, "via")[0])]),
    ("solar-charger-C2", "diode"): (
        both(puts(D101=(120, 90)), pour("Net-(C106-Pad1)", "F.Cu", 115, 80, 135, 100),
             pour("Net-(C106-Pad1)", "B.Cu", 115, 80, 130, 98)),
        [lambda s: s.board.remove(find_all(s.board, "zone")[-1]), puts(D101=(20, 90))]),
}  # fmt: skip


def test_each_point_is_tried_and_the_rest_are_for_an_eye():
    asked = {(task, p["id"]): p["by"] for task in bench.RETARGETS
             for p in bench.TASKS[task]["points"]}  # fmt: skip
    assert {key for key, by in asked.items() if by == "program"} == CASES.keys()
    assert set(asked.values()) == {"program", "eye"}
    for task in bench.RETARGETS:
        has = wanted.CHECKS[bench.TASKS[task]["source"]]
        assert has.keys() == {point for t, point in CASES if t == task}
        assert 7 <= sum(t == task for t, _ in asked) <= 10
        assert sum(by == "eye" for (t, _), by in asked.items() if t == task) <= 2


@pytest.mark.parametrize(("task", "point"), CASES)
def test_a_board_that_has_a_point_and_boards_that_miss_it(task, point):
    has, breaks = CASES[task, point]
    bare = Scene(task)
    good = Scene(task)
    has(good)
    assert good.misses(point) == ""
    assert breaks
    for i, broken in enumerate(breaks):
        s = Scene(task)
        has(s)
        broken(s)
        assert s.misses(point), f"break {i}"
    # What is printed is asked for of every board: one with nothing on it misses it.
    if "names" in point or point in ("plugs", "supply", "volts", "battery"):
        assert bare.misses(point)


@each_target
def test_a_part_that_is_missing_misses_its_points_and_ends_nothing(task):
    s = Scene(task)
    s.board[:] = [n for n in s.board if not (isinstance(n, list) and n[0] == "footprint")]
    t = bench.TASKS[task]
    found = wanted.checked(t["source"], t["points"], s.board, s.given, s.refs)
    assert [k for k in found] == [p["id"] for p in t["points"]]
    for p in t["points"]:
        if p["by"] == "eye":
            assert found[p["id"]] == {"so": None}
        elif p["id"] not in ("screws", "solder"):  # nothing is in their way
            assert found[p["id"]]["why"] and not found[p["id"]]["so"]


def test_the_numbers_of_a_point_are_the_ones_it_is_checked_by():
    """Each distance a point says is one its check has, tried on either side of it."""
    s = Scene("solar-charger-C2")

    def gap(asked: float) -> str:
        s.bring("C109", "1", "U101", "9")
        parts = {r: wanted._part(s.board[s._index(r)]) for r in ("C109", "U101")}
        a, b = parts["C109"].pad("1").copper.bounds, parts["U101"].pad("9").copper.bounds
        s.bring("C109", "1", "U101", "9", (b[2] - b[0]) / 2 + (a[2] - a[0]) / 2 + asked)
        return s.misses("controller")

    assert "C109 is 5.1 mm from U101" in gap(5.1)
    assert "C109 is 4.9 mm" not in gap(4.9) and gap(4.9).count("C109 is") == 1
    s = Scene("fan-H2")
    x, y = s.given["holes"][0]["at"]
    for far, clear in ((3.25, True), (3.15, False)):
        s.put("R1", x, y)
        edge = min(p[0] for p in wanted._part(s.board[s._index("R1")]).body.exterior.coords) - x
        s.put("R1", x + far - edge, y)
        assert (s.misses("screws") == "") is clear


def test_a_word_is_read_as_it_is_turned_and_mirrored():
    def word(how: str, at: str = "10 20"):
        board = parse(f'(kicad_pcb (gr_text "A LONG" (at {at}) (layer "F.SilkS") '
                      f"(effects (font (size 1 1)) {how})))")  # fmt: skip
        return list(wanted._words(board))[1]

    assert word("").at == pytest.approx((11, 20))
    assert word("(justify left)").at == pytest.approx((14, 20))
    assert word("(justify right)").at == pytest.approx((8, 20))
    assert word("(justify left mirror)").at == pytest.approx((6, 20))
    assert word("(justify left)", "10 20 90").at == pytest.approx((10, 16))
    hidden = parse('(kicad_pcb (gr_text "A" (at 1 1) (layer "F.Fab")))')
    assert not list(wanted._words(hidden))


def test_a_part_is_read_where_its_pads_are():
    s = Scene("fan-H2")
    for rot, back in ((0, False), (90, False), (180, True), (270, True)):
        s.put("U2", 130, 80, rot, back)
        part = wanted._part(s.board[s._index("U2")])
        assert part.back is back
        for pad in part.pads:
            mid = pad.copper.centroid
            assert math.dist((mid.x, mid.y), pad.at) < 0.01
    one = part.pad("2").copper.bounds
    assert (one[2] - one[0], one[3] - one[1]) == pytest.approx((7.02, 7.02), abs=0.05)


@each_target
def test_a_point_is_a_plain_statement_in_the_units_of_the_board(task):
    for p in bench.TASKS[task]["points"]:
        # One for an eye is asked, and answered from the pictures.
        assert p["say"].endswith("?" if p["by"] == "eye" else ".")
        assert p["say"].count("?") == (p["by"] == "eye")
        # Nothing of how a board is made, or by whom.
        assert not re.search(r"pkidl|source|compil|script|track by hand|KiCad", p["say"]), p["id"]
