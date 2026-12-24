"""Part E of the topology experiment, the tool: small boards written here, and no KiCad."""

import importlib
import os
import subprocess
import sys
from pathlib import Path

import pytest
from shapely.geometry import LineString

from pkidl import sexpr

sys.path.insert(0, str(Path(__file__).parents[1] / "experiments" / "topology"))
sys.path.insert(0, str(Path(__file__).parent))
change, copper, given, judge, letters, readable, topology, write = (
    importlib.import_module(n)
    for n in ("change", "copper", "given", "judge", "letters", "readable", "topology", "write")
)
small = importlib.import_module("test_topology_read")
maker = importlib.import_module("test_topology_make")

CHIP = """(footprint "TWO" (layer "F.Cu")
  (property "Reference" "REF**" (at 0 0) (layer "F.SilkS"))
  (fp_rect (start -1.6 -0.8) (end 1.6 0.8) (stroke (width 0.05) (type solid)) (layer "F.CrtYd"))
  (pad "1" smd rect (at -1 0) (size 0.8 1) (layers "F.Cu"))
  (pad "2" smd rect (at 1 0) (size 0.8 1) (layers "F.Cu")))"""


def there(tmp_path: Path, things: dict[str, str], chip: str = CHIP) -> Path:
    (tmp_path / "TWO.kicad_mod").write_text(chip)
    return maker.drawn(tmp_path, "old", things)


def told(tmp_path: Path, board: Path, text: str) -> str:
    file = tmp_path / "a.change"
    file.write_text(text)
    found, _, _ = write.read_change(board, file, [tmp_path])
    return "\n".join(found.told())


@pytest.fixture
def put(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(write, "OUT", tmp_path)
    monkeypatch.setattr(importlib.import_module("plan"), "OUT", tmp_path)

    def run(things: dict[str, str], text: str, chip: str = CHIP, poured: bool = False) -> tuple:
        board = there(tmp_path, things, chip)
        (tmp_path / "a.change").write_text(text)
        new = tmp_path / "new" / "new.kicad_pcb"
        code = write.main(["put", str(board), str(tmp_path / "a.change"), "-o", str(new),
                           "--footprints", str(tmp_path)])  # fmt: skip
        out = capsys.readouterr().out
        # A board with a pour is not to be read until KiCad has filled it.
        return code, out, copper.load(new) if new.is_file() and not poured else None

    return run


# The readable form


@pytest.mark.parametrize("things", [small.BASE, maker.PARTS | maker.WAYS])
@pytest.mark.parametrize("vias_are_corners", [False, True])
def test_the_strands_are_read_back_from_their_lines(tmp_path, things, vias_are_corners):
    c = copper.load(small.board(tmp_path, **(dict.fromkeys(small.BASE, "") | things)))
    c = given.pinned(c) if vias_are_corners else c
    t = topology.topology(c)
    text = "\n".join(readable.lines(t))
    layers, left_open = readable.read(text, c)
    assert not left_open
    assert [readable.same(a, b) for a, b in zip(t.layers, layers, strict=True)] == [[], []]


def test_a_line_that_says_another_side_is_read_as_that_or_refused(tmp_path):
    c = copper.load(small.board(tmp_path, **(dict.fromkeys(small.BASE, "") | maker.PARTS
                                             | maker.WAYS)))  # fmt: skip
    t = topology.topology(given.pinned(c))
    rows = readable.lines(t)
    n = next(n for n, row in enumerate(rows) if "R1.1 on its left" in row)
    swap = {"left": "right", "right": "left"}
    rows[n] = " ".join(swap.get(w.rstrip(";"), w) + ";" * w.endswith(";") for w in rows[n].split())
    try:
        layers, _ = readable.read("\n".join(rows), given.pinned(c))
    except ValueError:
        return
    assert any(readable.same(a, b) for a, b in zip(t.layers, layers, strict=True))


# A change, and what is wrong with it


def test_all_that_is_wrong_is_told_at_once_in_the_words_of_the_file(tmp_path):
    board = there(tmp_path, maker.PARTS | maker.WAYS)
    said = told(tmp_path, board, """
part U1, chip, x:TWO: 1 A
place U1: near J9.1 within 3 mm, beside R1
A: J1.1 to R1, front
F: J1.1 to U1.1
A: J1.1 to J2.1, front, past R1 on its left, then Q1.1 on its right
take out A: J1.1 to J2.1
what is this
""")  # fmt: skip
    for text in (
        "pad 2 of U1 is on no net",
        "there is nothing called J9.1",
        "'beside R1' is no place that I know",
        "R1 is a part: which pad of it, R1.1 or R1.2?",
        "there is no net F",
        "J2.1 is on B, and not on A",
        "there is nothing called Q1.1 to pass",
        "A has no strand from J1.1 to J2.1. It has J1.1 to P1.1, front",
        "line 8: what is this",
    ):
        assert text in said


def test_two_strands_between_the_same_ends_are_to_be_told_apart(tmp_path):
    things = {
        "K1": small.part("K1", 5, 5, ("1", 0, "A")).replace('"F.Cu") (net', '"*.Cu") (net'),
        "K2": small.part("K2", 15, 5, ("1", 0, "A")).replace('"F.Cu") (net', '"*.Cu") (net'),
        "a": small.track("A", (5, 5), (15, 5)),
        "b": small.track("A", (5, 5), (15, 5), layer="B.Cu"),
    }
    board = there(tmp_path, things)
    assert "there are two of A from K1.1 to K2.1: say back or front" in told(
        tmp_path, board, "take out A: K1.1 to K2.1")  # fmt: skip
    assert not told(tmp_path, board, "take out A: K1.1 to K2.1, back")


def test_what_is_passed_may_be_said_in_several_ways():
    assert [(p.how, p.names) for p in change.passed("C1 R2.1 on its left")] == [
        ("left", ("C1",)), ("left", ("R2.1",))]  # fmt: skip
    one = change.Change.read("A: J1.1 to J2.1, front, past R1 on its left, then above C1; the edge"
                             " on its right, 0.3 mm")  # fmt: skip
    assert not one.wrong
    (leg,) = one.ways[0].legs
    assert (leg.layer, leg.width) == ("F.Cu", 0.3)
    assert [(p.how, p.names[0]) for p in leg.by] == [
        ("left", "R1"), ("above", "C1"), ("right", "the edge")]  # fmt: skip


# Putting it in

OPEN = {
    "K1": small.part("K1", 5, 10, ("1", 0, "A")),
    "K2": small.part("K2", 35, 10, ("1", 0, "A")),
    "X1": small.part("X1", 20, 10, ("1", 0, "X")),
    "X2": small.part("X2", 20, 5, ("1", 0, "X")),
    "B1": small.part("B1", 28, 3, ("1", 0, "B")),
    "B2": small.part("B2", 28, 17, ("1", 0, "B")),
}


@pytest.mark.parametrize(
    ("said", "hands"),
    [
        ("X1 on its left", {"X1.1": "left"}),
        ("X1 on its right", {"X1.1": "right"}),
        ("above X1", {"X1.1": "right"}),
        ("between X2 and X1", {"X2.1": "left", "X1.1": "right"}),
    ],
)
def test_a_strand_passes_things_as_it_says(put, said, hands):
    code, out, new = put(OPEN, f"A: K1.1 to K2.1, front, past {said}")
    assert code == 0 and new is not None, out
    t = topology.topology(new)
    sheet = readable.sheet_of(t.layers[0])
    (s,) = (s for s in t.layers[0].strands.values() if s.net == "A")
    by = dict(readable.items(sheet, s))
    assert {n: by.get(n) for n in hands} == hands


def test_a_way_that_would_cross_names_what_it_crosses_and_where(put):
    wall = OPEN | {
        "B1": small.part("B1", 28, 1.3, ("1", 0, "B")),
        "B2": small.part("B2", 28, 18.7, ("1", 0, "B")),
        "b": small.track("B", (28, 1.3), (28, 18.7)),
    }
    code, out, new = put(wall, "A: K1.1 to K2.1, front")
    assert code == 1 and new is None
    assert "line 1: A: K1.1 to K2.1, front" in out
    assert "cross B from B1.1 to B2.1, between " in out
    # By the back it can go, and where the vias are is chosen.
    code, out, new = put(wall, "A: K1.1 to K2.1, front, via, back, via, front")
    assert code == 0 and new is not None, out
    assert {s.layer for s in new.strands if s.net == "A"} == {"F.Cu", "B.Cu"}


def test_a_gap_with_too_little_room_is_told_with_what_it_has_and_needs(put):
    near = {**OPEN, "X2": small.part("X2", 20, 8.5, ("1", 0, "X"))}
    code, out, _ = put(near, "A: K1.1 to K2.1, front, past between X1 and X2")
    assert code == 1
    assert "X1.1 to X2.1 has 0.50 mm and needs 0.60, for A" in out


def test_what_is_not_on_a_layer_is_not_passed_there(put):
    code, out, _ = put(OPEN, "A: K1.1 to K2.1, front, via, back, past X1 on its left, via, front")
    assert code == 1 and "'X1 on its left': that is not on this layer" in out
    code, out, _ = put(OPEN, "A: K1.1 to K2.1, back")
    assert code == 1 and "K1.1 is not on that layer" in out


def test_a_part_goes_where_it_is_said_and_into_the_net(put):
    code, out, new = put(OPEN | {"a": small.track("A", (5, 10), (10, 13), (30, 13), (35, 10))}, """
part R9, 1k, x:TWO: 1 A, 2 A2
pad K2.1: A2
place R9: must near K2.1 within 6 mm, left of K2, R9.2 facing K2.1
A: K1.1 to R9.1, front, past X1 on its left
""")  # fmt: skip
    assert code == 0 and new is not None, out
    assert new.corners["K2.1"].net == "A2" == new.corners["R9.2"].net
    x, y = (new.corners["R9.2"].at[i] / copper.NM for i in (0, 1))
    assert 29 <= x < 35 and abs(y - 10) < 6
    assert "said, and so: must near K2.1 within 6 mm" in out
    assert "chosen: A2: " in out  # nothing says how that goes
    ends = {j[1] for s in new.strands if s.net == "A2" for j in s.ends}
    assert ends == {"K2.1", "R9.2"}


def test_a_part_that_is_there_makes_way_if_there_is_no_other_place(put):
    things = OPEN | {
        "K2": small.part("K2", 35, 1.5, ("1", 0, "A")),
        "X1": small.part("X1", 32.6, 1.5, ("1", 0, "X")),
        "x": small.track("X", (32.6, 1.5), (20, 5)),
    }
    code, out, new = put(things, """
part R9, 1k, x:TWO: 1 A, 2 Y
part R8, 1k, x:TWO: 1 Y, 2 B
place R9: must near K2.1 within 1.6 mm, must left of K2
place R8: near B1.1 within 5 mm
""")  # fmt: skip
    assert code == 0 and new is not None, out
    assert "chosen: X1 moves by" in out
    assert {j[1] for s in new.strands if s.net == "X" for j in s.ends} == {"X1.1", "X2.1"}


def test_a_part_with_no_place_is_told_with_what_it_must(put):
    code, out, _ = put(OPEN, """
part R9, 1k, x:TWO: 1 A, 2 X
place R9: must left of K1, must near K2.1 within 2 mm
""")  # fmt: skip
    assert code == 1
    assert "there is no place for R9 on the board" in out
    assert "must left of K1; must near K2.1 within 2 mm" in out


def test_the_gaps_about_a_part_are_told(tmp_path):
    board = there(
        tmp_path, OPEN | {"b": small.track("B", (28, 3), (22, 7), (18, 7), (18, 13), (28, 17))}
    )
    said = "\n".join(write.around(board, "X1", 6.0))
    assert "X1.1 is on X" in said
    assert "X1.1 to X2.1: 4.00 mm, up; through it, from X1.1: B (B1.1 to B2.1); room for" in said
    with pytest.raises(ValueError, match="nothing called X7"):
        write.around(board, "X7", 6.0)


# What a real revision needs


def widths(new, net: str) -> dict[float, float]:
    """How many millimetres of the tracks of *net* are how wide."""
    out: dict[float, float] = {}
    for s in new.strands:
        if s.net == net:
            wide = s.width / copper.NM
            out[wide] = out.get(wide, 0) + LineString(s.way).length / copper.NM
    return out


LINE = {"a": small.track("A", (5, 10), (17, 10), (18, 13), (30, 13), (35, 10))}


def test_a_track_that_is_there_is_made_wider_where_it_is(put):
    code, out, new = put(OPEN | LINE, "A: K1.1 to K2.1, 0.8 mm")
    assert code == 0 and new is not None, out
    assert [*widths(new, "A")] == [0.8]
    assert "said: A: K1.1 to K2.1, front, 0.8 mm, past X1.1 on its left" in out


def test_a_wide_track_is_narrower_at_a_fine_pin_and_that_is_told(put):
    pin = small.part("K2", 34, 8.9, ("1", 0, "A")).replace("(size 1 1)", "(size 2 0.4)")
    fine = OPEN | {"F1": small.part("F1", 34, 10.2, ("8", 0, "X")),
                   "F2": small.part("F2", 34, 7.6, ("9", 0, "B")), "K2": pin}  # fmt: skip
    code, out, new = put(fine, "A: K1.1 to K2.1, front, 1.2 mm")
    assert code == 0 and new is not None, out
    wide = widths(new, "A")
    assert max(wide) == 1.2 and min(wide) < 1.2
    assert wide[1.2] > 5 * sum(far for w, far in wide.items() if w < 1.2)
    assert "GIVEN UP: line 1: A: K1.1 to K2.1, front, 1.2 mm: it is only" in out
    code, out, new = put(fine, "A: K1.1 to K2.1, front, must 1.2 mm")
    assert code == 1 and new is None, out


def test_a_current_has_the_width_that_it_needs_and_what_was_made_is_measured(put):
    code, out, new = put(OPEN | LINE, "flow K1, K2: 2 A")
    assert code == 0 and new is not None, out
    (wide,) = widths(new, "A")
    assert wide == 0.51  # pkidl's own rule: 2 A, 20 degrees, 35 micrometres
    assert "so: flow K1, K2: 2 A: from K1.1 to K2.1 0.51 mm at the narrowest" in out


def test_a_part_goes_and_what_it_joined_is_joined_without_it(put):
    code, out, new = put(OPEN | {
        "M1": small.part("M1", 20, 14, ("1", 0, "A")),
        "a": small.track("A", (5, 10), (20, 14)), "b": small.track("A", (20, 14), (35, 10)),
    }, "remove M1")  # fmt: skip
    assert code == 0 and new is not None, out
    assert "M1" not in new.poses
    (s,) = (s for s in new.strands if s.net == "A")
    assert {j[1] for j in s.ends} == {"K1.1", "K2.1"}


def test_a_part_is_exchanged_for_one_with_other_pads_where_it_was(put):
    code, out, new = put(OPEN | {
        "M1": small.part("M1", 20, 14, ("7", 0, "A")), "a": small.track("A", (5, 10), (20, 14)),
        "b": small.track("A", (20, 14), (35, 10)),
    }, "exchange M1, 1k, x:TWO: 1 A, 2 B")  # fmt: skip
    assert code == 0 and new is not None, out
    at = [new.corners[f"M1.{n}"].at for n in "12"]
    assert abs((at[0][0] + at[1][0]) / 2 - 20e6) < 1.5e6
    assert abs((at[0][1] + at[1][1]) / 2 - 14e6) < 1.5e6
    ends = {j[1] for s in new.strands if s.net == "A" for j in s.ends if j[0] == "pad"}
    assert ends == {"K1.1", "K2.1", "M1.1"}


def test_a_part_that_is_there_moves_as_it_is_said(put):
    code, out, new = put(OPEN | LINE, "place X1: must moved 2 mm left 1.5 mm down")
    assert code == 0 and new is not None, out
    assert new.poses["X1"][:2] == (18_000_000, 11_500_000)
    assert "chosen" not in out.split("Strands:")[0]


def test_an_edge_moves_with_what_is_fixed_to_it(put):
    code, out, new = put(OPEN | LINE, "edge right: moved 3 mm left, with K2")
    assert code == 0 and new is not None, out
    assert new.edges.bounds[2] == 37e6 and new.poses["K2"][0] == 32e6
    assert new.poses["K1"][0] == 5e6


def test_the_tracks_of_a_net_are_laid_anew(put):
    round_ = {"a": small.track("A", (5, 10), (5, 18), (35, 18), (35, 10))}
    code, out, new = put(OPEN | round_, "take out A")
    assert code == 0 and new is not None, out
    assert sum(widths(new, "A").values()) < 32


def test_a_pour_is_asked_for_and_told_of(put):
    code, out, new = put(OPEN | {"M1": small.part("M1", 20, 17, ("1", 0, "A"))},
                         "pour A, front: K1.1 M1.1 K2.1", poured=True)  # fmt: skip
    assert code == 0, out
    assert "so: the pour of A on the front joins K1.1 M1.1 K2.1" in out
    assert "is in parts" not in out


def test_a_pad_is_on_no_side_of_a_part_that_stands_the_other_way(put):
    """Both pads are as far to the right where the part is upright."""
    code, out, new = put(OPEN | LINE, """
part R9, 1k, x:TWO: 1 A, 2 X
place R9: must near X1.1 within 6 mm, must turned 90, R9.1 facing right, R9.1 facing down
""")  # fmt: skip
    assert code == 0 and new is not None, out
    assert "GIVEN UP: R9.1 facing right" in out
    assert "GIVEN UP: R9.1 facing down" in out or "said, and so: R9.1 facing down" in out


def test_a_long_way_is_told_of_with_what_stands_in_the_way(put):
    wall = OPEN | {
        "B1": small.part("B1", 28, 1.3, ("1", 0, "B")),
        "B2": small.part("B2", 28, 16, ("1", 0, "B")),
        "b": small.track("B", (28, 1.3), (28, 16)),
        "K1": small.part("K1", 24, 3, ("1", 0, "A")),
        "K2": small.part("K2", 32, 3, ("1", 0, "A")),
    }
    code, out, _ = put(wall, "A: K1.1 to K2.1, front")
    assert code == 0, out
    assert "LONG, said: A: K1.1 to K2.1 is " in out and "if B on the front left it a way" in out


def test_a_text_that_is_set_by_its_end_takes_its_room_to_one_side():
    text = sexpr.parse('(gr_text "TX" (at 10 10 90) (layer "F.SilkS") '
                       "(effects (font (size 1 1)) (justify right)))")  # fmt: skip
    side, (x0, y0, x1, y1) = letters._box(text)
    assert side == "F" and x0 < 10 < x1
    assert abs(y0 - 10) < 0.2 and y1 > 11.9


def test_which_must_it_is_that_leaves_no_place_is_named(put):
    code, out, _ = put(OPEN, """
part R9, 1k, x:TWO: 1 A, 2 X
place R9: must left of K1, must near K2.1 within 2 mm, must below X2
""")  # fmt: skip
    assert code == 1
    assert "Without 'must left of K1' there is one" in out
    assert "Without 'must below X2'" not in out


def test_the_same_change_gives_the_same_board_in_any_process(tmp_path):
    """Sets are in another order in each, and which worker has what is chance."""
    board = there(tmp_path, OPEN | LINE)
    (tmp_path / "a.change").write_text("""
part R9, 1k, x:TWO: 1 A, 2 A2
pad K2.1: A2
place R9: near K2.1 within 6 mm
A: K1.1 to R9.1, 0.5 mm
""")
    made = []
    for seed in "123":
        new = tmp_path / seed / "new.kicad_pcb"
        subprocess.run([sys.executable, str(write.__file__), "put", board, tmp_path / "a.change",
                        "--footprints", tmp_path, "-o", new], check=True, capture_output=True,
                       env={**os.environ, "PYTHONHASHSEED": seed})  # fmt: skip
        made.append(new.read_bytes())
    assert made[0] == made[1] == made[2]


# Lettering


def test_lettering_is_on_nothing_that_is_new_and_goes_where_it_is_said(put, tmp_path):
    named = CHIP.replace(
        '(at 0 0) (layer "F.SilkS")',
        '(at 0 0) (layer "F.SilkS") (effects (font (size 1 1) (thickness 0.15)))',
    )
    text = (
        '(gr_text "HOT" (at 28 10) (layer "F.SilkS") (effects (font (size 1 1) (thickness 0.15))))'
    )
    code, out, _ = put(OPEN | {"t": text}, """
part R9, 1k, x:TWO: 1 A, 2 Y
part R8, 1k, x:TWO: 1 Y, 2 B
place R9: must near K2.1 within 9 mm, must left of K2, must between X1 and K2
label R9: below R9
""", chip=named)  # fmt: skip
    assert code == 0, out
    nodes = judge.read(tmp_path / "new" / "new.kicad_pcb")
    parts = {
        str(letters._property(fp, "Reference")): fp for fp in judge.find_all(nodes, "footprint")
    }
    _, name = letters._box(parts["R9"])
    assert name[1] > letters.silk._body(parts["R9"])[3]
    pads = [b for fp in parts.values() for _, b in letters.silk._pad_boxes(fp)]
    for thing in (parts["R9"], parts["R8"], *judge.find_all(nodes, "gr_text")):
        assert not any(letters.silk._overlap(letters._box(thing)[1], b) for b in pads)


# At an edge

PLUG = """(footprint "PLUG" (layer "F.Cu")
  (property "Reference" "REF**" (at 0 0) (layer "F.SilkS"))
  (fp_rect (start -5 -2) (end 1 4) (stroke (width 0.05) (type solid)) (layer "F.CrtYd"))
  (fp_rect (start -4.75 -1.75) (end 0.75 3.75) (stroke (width 0.1) (type solid)) (layer "F.Fab"))
  (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu"))
  (pad "2" smd rect (at 0 2) (size 1 1) (layers "F.Cu")))"""
MARKED = PLUG.replace("(pad", """(fp_line (start 0.4 -1.75) (end 0.4 3.75) (layer "Dwgs.User"))
  (fp_text user "PCB Edge" (at 0.2 1) (layer "Dwgs.User"))
  (pad""", 1)  # fmt: skip
SOCKET = small.part("K1", 1, 10, ("1", 0, "A")).replace(
    "(pad", '(fp_rect (start -3 -1) (end 1 1) (layer "F.Fab")) (pad', 1
)
edges = importlib.import_module("edges")


def bodied(tmp_path: Path, new, ref: str) -> tuple[float, float, float, float]:
    """The box round the body of a part of the board that was made, in millimetres."""
    board = judge.read(tmp_path / "new" / "new.kicad_pcb")
    (fp,) = (
        f for f in judge.find_all(board, "footprint") if letters._property(f, "Reference") == ref
    )
    lib = importlib.import_module("pkidl.footprint").library_form(fp)
    x, y, rot, _ = new.poses[ref]
    return tuple(v / 1e6 for v in edges._moved(  # type: ignore[return-value]
        edges._turned(edges.body(lib)[0], rot, False).box, x, y))  # fmt: skip


def test_which_side_is_the_front_is_known_by_a_mark_or_by_the_shape_or_not():
    plug, marked, chip = map(sexpr.parse, (PLUG, MARKED, CHIP))
    assert edges.front(plug, "x:PLUG")[:1] == ("left",)
    side, _, over = edges.front(
        marked, "x:PLUG"
    )  # the mark is on the other side, and is what counts
    assert side == "right" and abs(over - 0.35) < 1e-6
    boxed = PLUG.replace("(pad", """(fp_line (start -4.75 3.75) (end 0.75 3.75) (layer "F.Fab"))
  (fp_line (start 0.75 -1.75) (end 0.75 3.75) (layer "F.Fab"))
  (fp_text user "pcb edge" (at 0 5) (layer "F.Fab")) (pad""", 1)  # fmt: skip
    assert edges.front(sexpr.parse(boxed), "x:PLUG")[:1] == ("left",)  # which line is not said
    assert edges.front(chip, "x:TWO") is None
    turns = [edges.faces("left", rot, False) for rot in (0, 90, 180, 270)]
    assert turns == ["left", "down", "right", "up"]


@pytest.mark.parametrize(
    ("said", "i", "at", "turn"),
    [
        ("against the left edge", 0, 0, 0),
        ("against the right edge, inset 2 mm", 2, 38, 180),
        ("against the top edge, over it by 1.5 mm", 1, -1.5, 270),
        ("against the bottom edge, over it by 1.5 mm, in the middle of it", 3, 21.5, 90),
    ],
)
def test_a_part_goes_against_an_edge_with_its_front_to_it(put, tmp_path, said, i, at, turn):
    code, out, new = put(OPEN, f"""
part J9, USB, x:TWO: 1 A, 2 Y
part R8, 1k, x:TWO: 1 Y, 2 B
place J9: must {said}
""", chip=PLUG)  # fmt: skip
    assert code == 0 and new is not None, out
    box = bodied(tmp_path, new, "J9")
    assert abs(box[i] - at) < 0.003 and new.poses["J9"][2] == turn, out
    assert f"said, and so: must {said.split(', in ')[0]}" in out
    assert "chosen: its front " in out
    if "middle" in said:
        assert abs((box[0] + box[2]) / 2 - 20) < 0.003


def test_a_part_is_level_with_a_pad_and_no_nearer_the_edge_than_its_copper_may_be(put, tmp_path):
    code, out, new = put(OPEN, """
part T9, X, x:TWO: 1 X, 2 A
place T9: must against the left edge, must level with X2.1
""")  # fmt: skip
    assert code == 0 and new is not None, out
    x0, y0, x1, y1 = bodied(tmp_path, new, "T9")
    assert abs((y0 + y1) / 2 - 5) < 0.003
    assert "nothing says which side is its front" in out
    near = min(new.corners[f"T9.{n}"].shapes["F.Cu"].bounds[0] for n in "12")
    assert x0 >= 0 and (x0 < 0.003 or abs(near - new.rules.edge) < 3000)
    assert near > new.rules.edge - 3000


def test_what_cannot_be_at_an_edge_is_told_before_anything_is_tried(put):
    code, out, new = put(OPEN, """
part J9, USB, x:TWO: 1 A, 2 Y
part R8, 1k, x:TWO: 1 Y, 2 B
place J9: against the left edge, over it by 4.6 mm
place R8: level with K1
""", chip=PLUG)  # fmt: skip
    assert code == 1 and new is None
    assert "0.35 mm over the edge" in out and "mm over it at the most" in out
    assert "say which one, as in 'against the left edge, level with K1'" in out
    code, out, _ = put(OPEN, "part R9, 1k, x:TWO: 1 A, 2 X\nplace R9: R9 facing the left edge")
    assert code == 1 and "nothing says which side of R9 is its front" in out


def test_a_part_in_the_place_of_one_at_an_edge_keeps_that_edge_and_how_far_it_was_over(
        put, tmp_path):  # fmt: skip
    code, out, new = put(
        OPEN | {"K1": SOCKET}, "exchange K1, USB, x:TWO: 1 A, 2 nothing", chip=PLUG
    )
    assert code == 0 and new is not None, out
    box = bodied(tmp_path, new, "K1")
    assert abs(box[0] + 2) < 0.003 and new.poses["K1"][2] == 0
    assert "chosen: 2.00 mm over the left edge, as the old one" in out


def test_a_part_over_an_edge_is_over_no_other_and_its_front_may_be_said_by_a_pad(put, tmp_path):
    code, out, new = put(OPEN, """
part T9, X, x:TWO: 1 X, 2 A
place T9: against the right edge, inset 1 mm, T9.1 facing the right edge
""")  # fmt: skip
    assert code == 0 and new is not None, out
    assert new.corners["T9.1"].at[0] > new.corners["T9.2"].at[0]
    assert "nothing says which side" not in out


def test_only_pads_made_for_the_edge_of_a_board_may_be_at_it(put):
    said = (
        "part T9, X, x:TWO: 1 X, 2 A\nplace T9: must against the left edge, inset 0 mm, turned 90"
    )
    code, out, _ = put(OPEN, said, chip=CHIP.replace("(size 0.8 1)", "(size 0.8 1.6)"))
    assert code == 1 and "0.00 mm from the edge, and copper keeps 0.5 mm from it" in out
    code, out, new = put(OPEN, said, chip=CHIP.replace("(size 0.8 1)", "(size 0.8 1.6)").replace(
        "smd rect", "connect rect"))  # fmt: skip
    assert code == 0 and new is not None, out
    assert new.corners["T9.1"].shapes["F.Cu"].bounds[0] == 0


def test_an_edge_that_moves_takes_what_comes_in_the_place_of_a_part_at_it(put, tmp_path):
    code, out, new = put(OPEN | {"K1": SOCKET}, """
edge left: moved 4 mm right, with K1
exchange K1, USB, x:TWO: 1 A, 2 nothing
""", chip=PLUG)  # fmt: skip
    assert code == 0 and new is not None, out
    assert new.edges.bounds[0] == 4e6 and abs(bodied(tmp_path, new, "K1")[0] - 2) < 0.003
