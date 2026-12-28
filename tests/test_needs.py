"""A list of a board's needs (``experiments/floorplan/needs.py``), and the kinds of need that
the floorplan solver takes from a list and from a source alike (``kinds.py``). No router and no
KiCad."""

import importlib
import math
import re
import shutil
import sys
from pathlib import Path
from typing import cast

import pytest
from test_floorplan import LIBRARY, _box, _pad, board, corner, searched

from pkidl import A, Edge, mm
from pkidl.intent import Fixed, Place, Pour
from pkidl.units import Length

ROOT = Path(__file__).parents[1]
SOLVER = ROOT / "experiments" / "floorplan"
SMALL = ROOT / "bench" / "small-source"
sys.path.insert(0, str(SOLVER))
floorplan, kinds, needs, strength = (
    importlib.import_module(n) for n in ("floorplan", "kinds", "needs", "strength")
)
must = strength.must
# A header of four pins, longer than it is wide, and a socket that opens at its left.
PINS = {str(n): f"N{n}" for n in range(1, 5)}
LIBRARY["X:H"] = _box("H", 11, 3, *(_pad(n, (n - 2.5) * 2.54) for n in range(1, 5)))
LIBRARY["X:S"] = _box("S", 8, 5, _pad(1, 3, -1), _pad(2, 3, 1))
LIBRARY["X:MountingHole"] = _box("MountingHole", 2, 2)
LIBRARY["X:P"] = _box("P", 5, 5, '(pad "1" smd rect (at 0 0) (size 4 4) (layers "F.Cu"))')


def pads(b, plan, ref: str) -> dict[str, tuple[float, float]]:
    k = importlib.import_module("floor").prepared(b, b.statements())
    k.poses = dict(plan.solution.poses)
    return {n: (x / 1e6, y / 1e6) for n, x, y in k._pads(ref)}


def headers(wide: float = 40, high: float = 30, **parts):
    some = {r: ("X:H", {n: f"{r}{n}" for n in PINS}) for r in ("P1", "P2")}
    return board(wide, high, {**some, **parts})


# Each kind by itself


@pytest.mark.parametrize("to", [None, *Edge])
def test_a_part_opens_over_an_edge(to):
    b = board(30, 20, {"J1": ("X:S", {"1": "A", "2": "B"}), "R1": ("X:R", {"1": "A", "2": "B"})})
    b.add(must(kinds.at_edge(b["J1"], opens=Edge.LEFT, to=to, within=1 * mm)))
    b.add(kinds.anywhere(b["R1"]))
    plan = searched(b)
    assert plan.ok and not plan.given
    way = {0: Edge.LEFT, 90: Edge.BOTTOM, 180: Edge.RIGHT, 270: Edge.TOP}
    edge = way[int(plan.solution.poses["J1"].rot)]
    x0, y0, x1, y1 = corner(b, plan, "J1")
    gap = {Edge.LEFT: x0, Edge.TOP: y0, Edge.RIGHT: 30 - x1, Edge.BOTTOM: 20 - y1}[edge]
    assert to in (None, edge) and -1e-6 <= gap <= 1 + 1e-6


def test_a_part_stands_out_over_its_edge_and_over_no_other():
    b = board(30, 20, {"J1": ("X:S", {"1": "A", "2": "B"})})
    b.add(must(kinds.at_edge(b["J1"], opens=Edge.LEFT, to=Edge.TOP, past=(2 * mm, 3 * mm))))
    plan = searched(b)
    assert plan.ok, plan.solution.problems
    x0, y0, x1, _ = corner(b, plan, "J1")
    assert -3 - 1e-6 <= y0 <= -2 + 1e-6 and x0 >= 0 and x1 <= 30
    far = board(30, 20, {"J1": ("X:S", {"1": "A", "2": "B"})})
    far.add(must(kinds.at_edge(far["J1"], opens=Edge.LEFT, past=(7.9 * mm, 9 * mm))))
    assert not searched(far).ok  # its pads would be off the board


def test_a_row_of_pins_lies_along_an_edge():
    b = headers()
    b.add(must(kinds.at_edge(b["P1"], within=2 * mm)), kinds.anywhere(b["P2"]))
    plan = searched(b)
    x, y = zip(*pads(b, plan, "P1").values(), strict=True)
    across = min(min(x), 40 - max(x)) if len(set(x)) == 1 else min(min(y), 30 - max(y))
    assert plan.ok and across <= 2 + 1e-6 and 1 in (len(set(x)), len(set(y)))


def test_what_mates_with_one_thing_is_parallel_and_on_its_grid():
    b = headers()
    both = b.parts("P1", "P2")
    b.add(must(kinds.mates(both, apart=(7.62 * mm, 22.86 * mm), grid=2.54 * mm)))
    plan = searched(b)
    one, two = pads(b, plan, "P1"), pads(b, plan, "P2")
    assert plan.ok
    (dx, dy), (ex, ey) = ((p["4"][0] - p["1"][0], p["4"][1] - p["1"][1]) for p in (one, two))
    assert abs(dx * ey - dy * ex) < 1e-6
    off = [two["1"][i] - one["1"][i] for i in (0, 1)]
    assert all(abs(v / 2.54 - round(v / 2.54)) < 1e-5 for v in off)
    assert 7.62 - 1e-6 <= abs(off[1] if dy == 0 else off[0]) <= 22.86 + 1e-6


@pytest.mark.parametrize(("in_line", "next_", "want"), [
    (False, Edge.BOTTOM, (0, 10)), (False, Edge.TOP, (0, -10)), (True, Edge.RIGHT, (14, 0)),
])  # fmt: skip
def test_the_next_one_is_on_the_side_that_is_said(in_line, next_, want):
    b = headers()
    apart = abs(want[0] or want[1]) * mm
    b.add(must(kinds.mates(b.parts("P1", "P2"), next=next_, apart=apart, in_line=in_line,
                           level=True)))  # fmt: skip
    plan = searched(b)
    assert plan.ok
    poses = plan.solution.poses
    assert poses["P1"].rot == poses["P2"].rot
    one, two = (pads(b, plan, r)["1"] for r in ("P1", "P2"))
    turn = math.radians(poses["P1"].rot)
    dx, dy = two[0] - one[0], two[1] - one[1]
    back = (dx * math.cos(turn) - dy * math.sin(turn), dx * math.sin(turn) + dy * math.cos(turn))
    assert back == pytest.approx(want, abs=1e-5)
    wrong = headers()
    wrong.add(must(kinds.mates(wrong.parts("P1", "P2"), next=Edge.RIGHT, apart=10 * mm)))
    with pytest.raises(ValueError, match="is not the way its next one is"):
        searched(wrong)


def test_a_gap_is_from_pad_to_pad_and_not_from_middle_to_middle():
    b = board(30, 20, {"P1": ("X:P", {"1": "A"}), "R1": ("X:R", {"1": "A", "2": "B"})})
    b.add(must(kinds.close(b["R1"].pin(1), b["P1"].pin(1), 1.5 * mm)), kinds.anywhere(b["P1"]))
    plan = searched(b)
    (px, py), (rx, ry) = pads(b, plan, "P1")["1"], pads(b, plan, "R1")["1"]
    turned = plan.solution.poses["R1"].rot % 180
    w, h = (0.4, 0.3) if turned else (0.3, 0.4)
    gap = math.hypot(max(abs(px - rx) - 2 - w, 0), max(abs(py - ry) - 2 - h, 0))
    assert plan.ok and gap <= 1.5 + 1e-6 and math.hypot(px - rx, py - ry) > 1.5


def test_things_are_kept_apart_and_room_before_a_side():
    parts = {"J1": TWO_PINS, "J2": TWO_PINS, "R1": ("X:R", {"1": "A", "2": "B"})}
    b = board(40, 20, parts)
    b.add(kinds.clear(b["J1"], b["J2"], 6 * mm), kinds.room(b["J1"], Edge.TOP, 5 * mm))
    b.add(kinds.close(b["R1"].pin(1), b["J1"].pin(1), 1 * mm), kinds.anywhere(b["J2"]))
    plan = searched(b)
    one, two, r = (corner(b, plan, ref) for ref in ("J1", "J2", "R1"))
    gap = math.hypot(max(one[0] - two[2], two[0] - one[2], 0),
                     max(one[1] - two[3], two[1] - one[3], 0))  # fmt: skip
    assert plan.ok and gap >= 6 - 1e-5
    x0, y0, x1, y1 = one
    before = {0: (x0, y0 - 5, x1, y0), 90: (x0 - 5, y0, x0, y1), 180: (x0, y1, x1, y1 + 5),
              270: (x1, y0, x1 + 5, y1)}[int(plan.solution.poses["J1"].rot)]  # fmt: skip
    for box in (two, r):
        assert not (box[0] < before[2] - 1e-6 and before[0] < box[2] - 1e-6
                    and box[1] < before[3] - 1e-6 and before[1] < box[3] - 1e-6)  # fmt: skip
    tight = board(17, 5, parts)
    tight.add(kinds.clear(tight["J1"], tight["J2"], 6 * mm), kinds.anywhere(tight["R1"]))
    plan = searched(tight)
    assert not plan.ok and "clear([J1], [J2], 6 mm)" in str(plan.solution.problems[0])


def test_two_places_are_told_apart_by_what_is_never_given_up():
    b = board(60, 60, {"J1": TWO_PINS, "J2": TWO_PINS})
    b.add(kinds.clear(b["J1"], b["J2"], 6 * mm), kinds.room(b["J1"], Edge.TOP, 20 * mm))
    f = floorplan.Planner(b, 400).floor

    def wrong(x: float, y: float) -> bool:
        """With J1, 8 by 4, in the middle and J2 so far from it."""
        at = (30_000_000, 30_000_000, 0)
        spots = {"J1": at, "J2": (at[0] + round(x * 1e6), at[1] + round(y * 1e6), 0)}
        return f.clashes(spots) == [("J1", "J2")]

    assert wrong(13.9, 0) and not wrong(14, 0) and wrong(0, 9.9) and not wrong(0, 10)
    assert wrong(8 + 4.2, 4 + 4.2) and not wrong(8 + 4.3, 4 + 4.3)  # by a corner it is round
    assert wrong(0, -23.9) and not wrong(0, -24.1) and not wrong(0, 24.1)


def test_a_grid_is_held_along_the_rows_too():
    b = headers(60, 60)
    b.add(must(kinds.mates(b.parts("P1", "P2"), apart=(5 * mm, 30 * mm), grid=2.54 * mm)))
    f = floorplan.Planner(b, 400).floor

    def short(x: float, y: float) -> float:
        spots = {"P1": (20_000_000, 20_000_000, 0),
                 "P2": (20_000_000 + round(x * 1e6), 20_000_000 + round(y * 1e6), 0)}  # fmt: skip
        return sum(s for _, s in f.broken(spots))

    assert short(2.54, 10.16) == 0 and short(3.54, 10.16) == pytest.approx(1)
    assert short(0, 11.16) == pytest.approx(1) and short(0, 2.54) == pytest.approx(2.54)


TWO_PINS = ("X:J", {"1": "A", "2": "B"})


def test_the_head_of_a_screw_has_room():
    b = board(20, 10, {"J1": TWO_PINS})
    b.fixed.append(Fixed("a hole", "X:MountingHole", Length(4_000_000), Length(5_000_000)))
    b.add(kinds.screws(3.2 * mm), kinds.anywhere(b["J1"]))
    plan = searched(b)
    x0, y0, x1, y1 = corner(b, plan, "J1")
    off = math.hypot(max(x0 - 4, 4 - x1, 0), max(y0 - 5, 5 - y1, 0))
    assert plan.ok and off >= 3.2 - 1e-5
    (kept,) = plan.solution.keepouts  # and no copper there, on either face
    assert [v.mm for v in kept.box] == pytest.approx([0.8, 1.8, 7.2, 8.2])
    assert kept.front and kept.back


def test_heat_goes_through_a_pad_and_no_track_is_under_it():
    b = board(20, 20, {"P1": ("X:P", {"1": "G"}), "R1": ("X:R", {"1": "G", "2": "B"})})
    b.add(kinds.cool(b["P1"].pin(1), 5), kinds.anywhere(b["R1"]))
    planner = floorplan.Planner(b, 400)
    plan = planner.plan()
    vias, ((face, area),) = floorplan._copper(b, planner, plan)
    x, y = pads(b, plan, "P1")["1"]
    assert plan.ok and len(vias) >= 5 and face == "B.Cu" and {net for _, net in vias} == {"G"}
    assert all(max(abs(u - x), abs(v - y)) <= 2 - 0.3 + 1e-6 for (u, v), _ in vias)
    assert all(math.dist(p, q) >= 0.85 - 1e-6 for p, _ in vias for q, _ in vias if p != q)
    xs, ys = zip(*area, strict=True)
    assert min(xs) >= x - 2 - 1e-6 and max(ys) <= y + 2 + 1e-6
    assert sum(i[0] == "via" for i in floorplan._with(b, vias).items) == len(vias)
    assert not any(i[0] == "via" for i in b.items)
    many = board(20, 20, {"P1": ("X:P", {"1": "G"})})
    many.add(kinds.cool(many["P1"].pin(1), 40))
    assert "has room for" in str(searched(many).solution.problems[0])


def test_names_have_room_where_there_is_any():
    def taken(ask: bool) -> float:
        b = headers(16, 12, R1=("X:R", {"1": "P11", "2": "P12"}))
        del b.circuit._parts["P2"]
        b.label(b["P1"], {n: "RESET" for n in PINS})
        b.place(b["P1"], at=(8 * mm, 3 * mm), facing=Edge.TOP)
        b.add(kinds.close(b["R1"].pin(1), b["P1"].pin(1), 8 * mm))
        if ask:
            b.add(kinds.legible(b["P1"]))
        plan = searched(b)
        assert plan.ok
        x0, y0, x1, _ = corner(b, plan, "R1")
        return max(min(min(x1, 12.3) - max(x0, 3.7), 4.5 + 5.5 - y0), 0)

    assert taken(True) < 1e-5


def test_what_is_marked_and_what_cannot_be():
    b = headers()
    with pytest.raises(TypeError, match="must already"):
        must(kinds.screws(3 * mm))
    wish = kinds.at_edge(b["P1"], within=1 * mm)
    assert not strength.marked(wish) and strength.marked(must(wish))
    for bad in (lambda: kinds.at_edge(b["P1"], past=2 * mm), lambda: kinds.mates([b["P1"]]),
                lambda: kinds.close(b["P1"], b["P1"].pin(1), 1 * mm),
                lambda: kinds.clear(b["P1"], b["P1"], 1 * mm)):  # fmt: skip
        with pytest.raises(ValueError):
            bad()


def test_a_part_that_only_a_row_speaks_of_still_lies_along_its_edge():
    b = headers()
    b.row(b.parts("P1", "P2"), along=Edge.TOP)
    k = importlib.import_module("floor").prepared(b, b.statements())
    said = importlib.import_module("wishes").Said(k, list(b.statements()))
    assert [w.refs for w in said.wishes if w.kind == "lies"] == [("P1",), ("P2",)]


# The list


@pytest.fixture
def listed(tmp_path):
    """The small board's list, with its text changed."""
    shutil.copytree(SMALL, tmp_path / "small")
    file = tmp_path / "small" / "needs.toml"
    was = file.read_text()

    def made(*changes: tuple[str, str], more: str = "") -> Path:
        text = was
        for a, b in changes:
            assert text.count(a) >= 1, a
            text = text.replace(a, b, 1)
        file.write_text(text + more)
        return file

    return made


def test_a_list_is_musts_and_the_rules_are_wishes(listed):
    made = needs.board(listed())
    firm = [s for s in made.statements() if strength.marked(s)]
    assert {str(s.source).partition(":")[0] for s in firm} == {"needs.toml"}
    for s in made.statements():
        if isinstance(s, kinds.AtEdge | kinds.Close):
            assert (s in firm) == (str(s.source) != "a general rule"), s
        assert not isinstance(s, Place) or strength.marked(s)
    lines = listed().read_text().splitlines()
    for s in firm:
        assert lines[int(str(s.source).partition(":")[2]) - 1].startswith("[[")
    plan = searched(made)
    assert plan.ok and not plan.given
    assert corner(made, plan, "J1")[0] < 101 and corner(made, plan, "J2")[2] > 127


@pytest.mark.parametrize(("change", "why"), [
    (('at = "left"\n', 'at = "west"\n'), r"needs.toml:4: \[edge\] at = 'west' is not one of"),
    (("why = \"the supply's cable comes from that side of the case\"\n", ""),
     r"needs.toml:4: \[edge\] does not say why"),
    (('at = "left"\n', 'at = "left"\nalong = 0.5\n'), r":4: \[edge\] has no along"),
    (('parts = "J3"', 'parts = "J9"'), r":14: \[edge\] .*J9"),
    (('"C1.1", "J1.1"', '"C1.9", "J1.1"'), r":19: \[near\] C1 has no pin 9"),
    (("within = 5\nwhy = \"it holds", "within = -5\nwhy = \"it holds"), "no number of millimetres"),
    (("[[near]]", "[[left_of]]"), "no kind of need called left_of"),
    (("[rules]", "[[rules]]"), r"rules is written \[rules\]"),
    (("track = 0.25\n", ""), "does not say track"),
    (("amps = 1\n", "amps = true\n"), "amps = True is not what it takes"),
    (('J2 = "LAMP"', "J2 = 5"), "names"),
    (("[rules]", "[rules"), "needs.toml: "),
])  # fmt: skip
def test_what_cannot_be_said_is_refused_with_its_line(listed, change, why):
    with pytest.raises(needs.Wrong, match=why):
        needs.board(listed(change))


def test_every_kind_can_be_written(listed):
    more = """
[[mates]]
parts = ["J1", "J2"]
apart = [5, 25]
why = "a"
[[room]]
by = "J3"
side = "top"
deep = 1
copper = false
why = "b"
[[room]]
by = "J2"
box = [-1, -1, 1, 1]
faces = "both"
why = "b"
[[face]]
parts = "R2"
side = "back"
why = "c"
[[upright]]
parts = "J3"
top = "left"
why = "d"
[screws]
clear = 3
why = "e"
[[cool]]
pin = "Q1.3"
vias = 1
why = "f"
[[pour]]
net = "VIN"
round = ["J1", "J2.1"]
"""
    made, said = needs.read(listed(more=more))
    names = {type(s).__name__ for s in said}
    assert {"Mates", "Keepout", "Place", "Screws", "Cool", "Pour", "Legible"} <= names
    assert set(needs.counted(listed(more=more))) == {*needs.KINDS, "names"}
    (box,) = [s for s in said if type(s).__name__ == "Keepout" and s.both_sides]
    assert box.area.box == (-1_000_000, -1_000_000, 1_000_000, 1_000_000)
    assert needs.counted(listed(("[rules]", "[rules"))).keys() == {"not_counted"}


def test_the_guide_has_every_kind_and_the_example_is_the_one_that_is_tried():
    guide = (ROOT / "bench" / "needs-guide.md").read_text()
    said = re.search(r"```toml\n(.*?)```", guide, re.S)
    assert said is not None and said[1] == (SMALL / "needs.toml").read_text()
    for kind, (_, reasons) in needs.KINDS.items():
        head = f"[{kind}]" if kind in needs.ONCE else f"[[{kind}]]"
        assert (f"| `{head}` *" in guide) == reasons and f"| `{head}`" in guide, kind
    # What a list can ask of the solver a source can too, and is told so.
    other = (ROOT / "bench" / "source-guide.md").read_text()
    for word in ("at_edge", "mates", "close", "legible", "clear", "room", "screws", "cool",
                 "anywhere"):  # fmt: skip
        assert callable(getattr(kinds, word)) and f"`{word}(" in other.replace("must(", ""), word


# The rules that are the same for every board


def test_the_rules_have_nothing_of_any_one_board():
    text = (SOLVER / "needs.py").read_text()
    for d in (ROOT / "corpus").glob("t*/*"):
        assert d.name.split("_")[0] not in text
    assert not re.search(r"\b[A-Z]{1,3}\d{2,}\b", text)


def test_capacitors_go_by_pins_small_ones_first():
    parts = {
        "U1": ("X:U", {"1": "VCC", "2": "GND", "3": "VCC", "4": "S"}),
        "J1": ("X:J", {"1": "VCC", "2": "GND"}),
        "C1": ("X:R", {"1": "VCC", "2": "GND"}), "C2": ("X:R", {"1": "GND", "2": "VCC"}),
        "C3": ("X:R", {"1": "VCC", "2": "GND"}), "R1": ("X:R", {"1": "VCC", "2": "S"}),
    }  # fmt: skip
    b = board(40, 30, parts)
    for ref, value in (("C1", "10uF"), ("C2", "100nF"), ("C3", "0.1u")):
        cast(dict, b.circuit._parts[ref])["value"] = value
    out = needs.general(b, [*b.statements()])
    near = {str(s.one): (str(s.other), s.within.mm) for s in out if isinstance(s, kinds.Close)}
    assert near["C2.2"] == ("U1.1", 4) and near["C3.1"] == ("U1.3", 4)
    assert near["C1.1"] == ("J1.1", 8) and near["R1.2"] == ("U1.4", 8)
    (edge,) = [s for s in out if isinstance(s, kinds.AtEdge)]
    assert str(edge.part) == "J1"
    assert {(s.net.name, s.layer) for s in out if isinstance(s, Pour)} == {
        ("GND", "F.Cu"), ("GND", "B.Cu")}  # fmt: skip
    # What the list says of a part takes the place of the rule for it.
    said = [*b.statements(), kinds.close(b["C1"].pin(1), b["U1"].pin(1), 2 * mm)]
    assert not any(s.one.part.ref == "C1" for s in needs.general(b, said)
                   if isinstance(s, kinds.Close))  # fmt: skip


def test_a_large_current_has_a_pour():
    parts: dict[str, tuple[str, dict[str, str]]] = {"J1": TWO_PINS, "J2": TWO_PINS}
    b = board(40, 30, parts)
    b.path(b["J1"], "A", b["J2"], current=8 * A)
    (one,) = [s for s in needs.general(b, [*b.statements()]) if isinstance(s, Pour)]
    assert one.net.name == "A" and {str(p) for p in one.around} == {"J1.1", "J2.1"}
    b = board(40, 30, parts)
    b.path(b["J1"], "A", b["J2"], current=1 * A)
    assert not any(isinstance(s, Pour) for s in needs.general(b, [*b.statements()]))


@pytest.mark.parametrize(("value", "farads"), [
    ("100nF", 1e-7), ("0.1u", 1e-7), ("4u7", 4.7e-6), ("22uF/6.3V", 2.2e-5), ("22pF", 2.2e-11),
    ("DNP", 0), ("10µF", 1e-5)])  # fmt: skip
def test_what_a_capacitor_says_it_is(value, farads):
    assert needs.farads(value) == pytest.approx(farads)


def test_the_corpus_lists_are_read(tmp_path):
    given = importlib.import_module("held_back").retarget.SOURCES
    files = sorted((SOLVER / "lists").glob("*.toml"))
    assert files
    for file in files:
        shutil.copytree(given[file.stem][1], tmp_path / file.stem)
        made = needs.board(Path(shutil.copy(file, tmp_path / file.stem / "needs.toml")))
        assert made.statements()
