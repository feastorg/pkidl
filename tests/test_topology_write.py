"""Part E of the topology experiment, the tool: small boards written here, and no KiCad."""

import importlib
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "experiments" / "topology"))
sys.path.insert(0, str(Path(__file__).parent))
change, copper, given, readable, topology, write = (
    importlib.import_module(n)
    for n in ("change", "copper", "given", "readable", "topology", "write")
)
small = importlib.import_module("test_topology_read")
maker = importlib.import_module("test_topology_make")

CHIP = """(footprint "TWO" (layer "F.Cu")
  (property "Reference" "REF**" (at 0 0) (layer "F.SilkS"))
  (fp_rect (start -1.6 -0.8) (end 1.6 0.8) (stroke (width 0.05) (type solid)) (layer "F.CrtYd"))
  (pad "1" smd rect (at -1 0) (size 0.8 1) (layers "F.Cu"))
  (pad "2" smd rect (at 1 0) (size 0.8 1) (layers "F.Cu")))"""


def there(tmp_path: Path, things: dict[str, str]) -> Path:
    (tmp_path / "TWO.kicad_mod").write_text(CHIP)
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

    def run(things: dict[str, str], text: str) -> tuple:
        board = there(tmp_path, things)
        (tmp_path / "a.change").write_text(text)
        new = tmp_path / "new" / "new.kicad_pcb"
        code = write.main(["put", str(board), str(tmp_path / "a.change"), "-o", str(new),
                           "--footprints", str(tmp_path)])  # fmt: skip
        return code, capsys.readouterr().out, copper.load(new) if new.is_file() else None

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
