"""The agent benchmark: what an attempt starts from, and what fails a finished board."""

import copy
import importlib.util
import json
import re
import warnings
from pathlib import Path

import pytest

from pkidl import Board
from pkidl.footprint import library_form
from pkidl.importer import circuit, mechanical
from pkidl.sexpr import Node, Sym, dumps, find, find_all, num, parse

ROOT = Path(__file__).parents[1]
_spec = importlib.util.spec_from_file_location("bench_script", ROOT / "bench" / "bench.py")
assert _spec is not None and _spec.loader is not None
bench = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bench)

each_task = pytest.mark.parametrize("task", sorted(bench.TASKS))
each_board = pytest.mark.parametrize("task", sorted(bench.TASKS.keys() - set(bench.REVISIONS)))
each_revision = pytest.mark.parametrize("task", bench.REVISIONS)
CLEAN = {"violations": [], "unconnected_items": []}


def reference(task: str) -> Node:
    return parse((bench.source(task) / "reference.kicad_pcb").read_text())


def part(board: Node, ref: str) -> Node:
    def refs(fp: Node) -> list:
        return [p[2] for p in find_all(fp, "property") if p[1] == "Reference"]

    return next(fp for fp in find_all(board, "footprint") if ref in refs(fp))


def at(node: Node, key: str) -> Node:
    found = find(node, key)
    assert found is not None
    return found


def violation(kind: str, severity: str = "error") -> dict:
    return {"type": kind, "severity": severity}


@each_task
def test_the_start_has_the_circuit_and_the_mechanics_and_no_part_placed(task):
    board = parse(dumps(bench.start(task).sexpr()))
    given = json.loads((bench.source(task) / "circuit.json").read_text())
    assert circuit(board) == given
    assert not bench._moved(board, task)
    held = {h["ref"] for h in mechanical(board)["holes"]}
    loose = {p["ref"] for p in given["parts"]} - held
    assert len(bench._outside(board, task)) == len(loose)
    assert not find_all(board, "segment") and not find_all(board, "zone")


@each_task
def test_no_two_parts_of_the_start_overlap(task):
    boxes = []
    for fp in find_all(bench.start(task).sexpr(), "footprint"):
        x0, y0, x1, y1 = (side / 1e6 for side in bench.outline(library_form(fp)).box)
        x, y = (float(v) for v in at(fp, "at")[1:3])
        boxes.append((x + x0, y + y0, x + x1, y + y1))
    for i, a in enumerate(boxes):
        for b in boxes[:i]:
            assert a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1], (a, b)


def files_of(task: str, out: Path, layout: Path | None = None) -> tuple[dict, dict]:
    """What each arm starts from, the free one and the other, once the free one's has been
    looked through for what it is not to be told."""
    for arm in bench.ARMS:
        bench.prepare(task, arm, out / arm, layout)
    free, ours = ({p.relative_to(out / arm).as_posix(): p.read_bytes()
                   for p in (out / arm).rglob("*") if p.is_file()}
                  for arm in bench.ARMS)  # fmt: skip
    assert ours["TASK.md"].startswith(free["TASK.md"])
    for path, text in free.items():
        assert b"pkidl" not in path.lower().encode() + text.lower(), path
        assert b"corpus" not in text.lower(), path
    assert not re.search(rb"\{\w+\}", free["TASK.md"])
    return free, ours


@each_board
def test_the_arms_differ_in_the_guide_and_the_free_one_is_not_told_of_pkidl(task, tmp_path):
    free, ours = files_of(task, tmp_path)
    assert {p for p in ours if free.get(p) != ours[p]} == {"TASK.md", "pkidl-guide.md"}
    assert free.keys() <= ours.keys()


@each_board
def test_the_reference_passes_every_gate_but_kicads(task):
    assert bench.gates(task, reference(task), CLEAN, CLEAN) == []


def test_each_thing_that_was_given_is_held():
    task = "motor-driver"
    good = reference(task)

    def why(change) -> list[str]:
        board = copy.deepcopy(good)
        change(board)
        return bench.gates(task, board, CLEAN, CLEAN)

    def off_the_board(board):
        at(part(board, "R1"), "at")[1:3] = [num(300), num(300)]

    def another_net(board):
        at(find_all(part(board, "R1"), "pad")[0], "net")[-1] = "GND"

    def smaller_pad(board):
        at(find_all(part(board, "U1"), "pad")[0], "size")[1] = num(0.1)

    def hole_moved(board):
        at(part(board, "H1"), "at")[1] = num(98)

    def wider(board):
        for line in find_all(board, "gr_line"):
            for end in ("start", "end"):
                if float(at(line, end)[1]) == 175:
                    at(line, end)[1] = num(180)

    assert why(lambda board: board.remove(part(board, "R1"))) == ["R1 is not on the board"]
    assert why(off_the_board) == ["R1 is not on the board: a pad of it is outside the outline"]
    assert why(another_net) == ["R1: its pads are not the ones given"]
    assert any("pads" in line for line in why(smaller_pad))
    assert why(hole_moved) == ["the hole H1 is not at [97.4, 64.6]"]
    assert why(wider) == ["the outline is not the one given: 125.00 mm² differ"]


def test_kicads_errors_fail_a_board_past_what_its_footprints_have():
    task = "usb-parallel"
    board = reference(task)
    own = {"violations": [violation("solder_mask_bridge")] * 2}

    def why(*found: dict, unconnected: int = 0) -> list[str]:
        report = {"violations": list(found), "unconnected_items": [{}] * unconnected}
        return bench.gates(task, board, report, own)

    assert why(*own["violations"]) == []
    assert why(violation("clearance", "warning"), violation("lib_footprint_issues")) == []
    assert why(*own["violations"], violation("solder_mask_bridge")) == [
        "3 DRC errors of solder_mask_bridge, where the footprints alone have 2"]  # fmt: skip
    assert why(violation("clearance")) == ["1 DRC errors of clearance"]
    assert why(unconnected=3) == ["3 connections are not made"]


@each_board
def test_the_copper_of_each_current_is_measured(task, monkeypatch):
    # But the motor driver's return, a minute's work on its two ground pours: ``check``
    # measures it.
    ways = bench.TASKS[task]["power"]
    monkeypatch.setitem(bench.TASKS[task], "power", ways[:4])
    found = bench.power(task, reference(task))
    assert found and all(r["needs_mm"] > 0 for r in found)
    assert all(r["neck_mm"] for r in found), found
    bare = [n for n in reference(task) if not (isinstance(n, list) and n[0] in ("segment", "zone"))]
    assert all(not r["neck_mm"] for r in bench.power(task, bare))


def test_an_arc_of_track_is_as_long_as_it_goes():
    def length(items: str) -> float:
        return bench.numbers(parse(f"(kicad_pcb {items})"), CLEAN)["track_mm"]

    line = '(segment (start 0 0) (end 30 40) (width 0.2) (layer "F.Cu") (net "GND"))'
    half = '(arc (start 0 0) (mid 20 20) (end 40 0) (width 0.2) (layer "F.Cu") (net "GND"))'
    assert length(line) == 50
    assert length(line + half) == pytest.approx(50 + 62.8, abs=0.11)


def test_the_guides_board_file_says_what_the_library_takes(tmp_path):
    guide = (ROOT / "bench" / "pkidl-guide.md").read_text()
    said = re.search(r"```python\n(.*?)```", guide, re.S)
    assert said is not None
    d = ROOT / "corpus" / "t0" / "esp12-breakout_ESP12Breakout"
    code = compile(said[1], str(d / "guide.py"), "exec")
    names: dict = {"__name__": "guide", "__file__": str(d / "guide.py")}
    exec(code, names)
    solution = names["board"].solve()
    assert not solution.problems and not solution.free
    for name in re.findall(r"board\.(\w+)\(", guide):
        assert callable(getattr(Board, name)), name


def test_a_pair_is_shown_without_saying_which_is_which(tmp_path, monkeypatch):
    ran = []
    monkeypatch.setattr(bench, "kicad_command", lambda: ["kicad-cli"])
    monkeypatch.setattr(bench.subprocess, "run", lambda cmd, **_: ran.append(cmd))
    one, other = tmp_path / "free.kicad_pcb", tmp_path / "pkidl.kicad_pcb"
    seen = set()
    for i in range(40):
        bench.pair(one, other, tmp_path / f"pair{i}")
        key = json.loads((tmp_path / f"pair{i}.key.json").read_text())
        assert set(key.values()) == {str(one), str(other)}
        assert sorted(p.name for p in (tmp_path / f"pair{i}").iterdir()) == ["A", "B"]
        seen.add(key["A"])
    assert seen == {str(one), str(other)}
    assert len(ran) == 40 * 2 * len(bench.VIEWS)


def test_a_replys_tokens_are_counted_once(tmp_path):
    def line(reply: str, out: int) -> str:
        return json.dumps({"message": {"id": reply, "usage": {"input_tokens": 5,
                                                              "output_tokens": out}}})  # fmt: skip

    (tmp_path / "projects").mkdir()
    lines = [line("one", 1), line("one", 9), line("two", 2), '{"type": "summary"}']
    (tmp_path / "projects" / "a.jsonl").write_text("\n".join(lines) + "\n")
    assert bench.usage(tmp_path) == {
        "replies": 2, "input_tokens": 10, "cache_creation_input_tokens": 0,
        "cache_read_input_tokens": 0, "output_tokens": 11}  # fmt: skip


def test_the_containers_have_the_kicad_and_the_router_ci_has():
    ours = (ROOT / "bench" / "Containerfile").read_text()
    ci = (ROOT / ".github" / "workflows" / "corpus.yml").read_text()
    for pin in (r"kicad/kicad:\S+@sha256:\w+", r"(?<=FREEROUTING_SHA256: )\w+"):
        found = re.search(pin, ci)
        assert found is not None and found[0] in ours


def test_an_attempt_that_was_cut_short_has_not_ended(tmp_path):
    def ended(*lines: str) -> bool:
        (tmp_path / "events").write_text("\n".join(lines))
        return bench.ended(tmp_path / "events")

    done, out = '{"type": "result", "is_error": false}', '{"type": "result", "is_error": true}'
    assert ended('{"type": "assistant"}', done)
    assert not ended('{"type": "assistant"}', out)
    assert not ended('{"type": "assistant"}', '{"type": "resu')
    assert not ended("")


def given(task: str, name: str) -> dict:
    return json.loads((bench.source(task) / name).read_text())


@each_revision
def test_a_revision_changes_what_it_says_and_nothing_else(task):
    t = bench.TASKS[task]
    old, new = ({p["ref"]: p for p in given(name, "circuit.json")["parts"]}
                for name in (t["revises"], task))  # fmt: skip
    assert {r for r in old.keys() | new.keys() if old.get(r) != new.get(r)} == t["parts"].keys()
    # No change makes a net of its own by a slip: each was there, and none is left behind.
    assert given(task, "circuit.json")["nets"] == given(t["revises"], "circuit.json")["nets"]
    was, now = (given(name, "mechanical.json") for name in (t["revises"], task))
    # One end came in: what is left of the board is all board that was there.
    before, after = bench.shape(was["outline"]), bench.shape(now["outline"])
    assert 50 < before.area - after.area < 0.1 * before.area
    assert after.difference(before).area < 0.01
    assert len(now["holes"]) == len(was["holes"])
    for a, b in zip(was["holes"], now["holes"], strict=True):
        by = b["at"][0] - a["at"][0]
        assert b["at"][1] == a["at"][1] and by == pytest.approx(
            -4 if a["ref"] in ("H2", "H4") else 0)  # fmt: skip
        assert b["drills"][0][:2] == b["at"]


@each_revision
def test_a_new_footprint_is_a_corpus_boards_under_a_permissive_licence(task):
    boards = json.loads((ROOT / "corpus" / "manifest.json").read_text())["boards"]
    own = ROOT / "corpus" / bench.TASKS[task]["board"]
    for part in bench.TASKS[task]["parts"].values():
        path = Path("footprints") / bench.footprint_path(part["footprint"])
        origin = ROOT / "corpus" / part.get("from", own)
        assert boards[origin.name]["licence"] in ("MIT", "Apache-2.0")
        assert (origin / "LICENSE").is_file()
        assert (bench.source(task) / path).read_bytes() == (origin / path).read_bytes()


# A stand-in for bench/revisions/usb-parallel-revised/board.py: every part, and no copper.
STAND_IN = """
from pkidl import Board, Edge, mm

board = Board.from_inputs(__file__)
u1, p1, p2 = board.parts("U1", "P1", "P2")
board.hole("db25:DB25FC", (187, 113.5), rot=270, part=board["J1"])
board.hole("Connect:USB_A", (154, 110), rot=270, part=p1)
board.place(p2, at=(33.6 * mm, 15.3 * mm), facing=Edge.TOP)
board.place(u1, at=(19 * mm, 28 * mm), facing=Edge.RIGHT)
board.row(board.parts("R3..R10"), beside=p2, toward=Edge.LEFT, pitch=2.54 * mm)
for ref, pin in (("C1", 26), ("C2", 1), ("C3", 14), ("C4", 20), ("C5", 17), ("FB1", 4),
                 ("R1", 9), ("R2", 12), ("D1", 23)):
    board.place(board[ref], near=u1.pin(pin), within=15 * mm, side="back")
board.rules(track=0.2 * mm, clearance=0.2 * mm)
board.pour("GND", layer="B.Cu")
"""


@pytest.fixture(scope="module")
def layout(tmp_path_factory) -> Path:
    """What ``build`` makes of the stand-in, with KiCad finding nothing."""
    out, where = tmp_path_factory.mktemp("start"), tmp_path_factory.mktemp("layouts")
    (where / "usb-parallel-revised").mkdir()
    (where / "usb-parallel-revised" / "board.py").write_text(STAND_IN)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(bench, "LAYOUTS", where)
        patch.setattr(bench, "drc", lambda *_, **__: CLEAN)
        bench.build("usb-parallel-revised", out)
    return out


def test_both_arms_revise_one_layout_and_the_free_one_is_not_told_of_pkidl(layout, tmp_path):
    task = "usb-parallel-revised"
    free, ours = files_of(task, tmp_path, layout)
    assert ours.keys() - free.keys() == {"board.py", "pkidl-guide.md"}
    assert {p for p in free if free[p] != ours[p]} == {"TASK.md"}
    assert ours["board.py"].decode() == STAND_IN
    assert json.loads(free["circuit.json"]) == given(task, "circuit.json")
    assert json.loads(free["mechanical.json"]) == given(task, "mechanical.json")
    start = parse(free["start.kicad_pcb"].decode())
    assert circuit(start) == given("usb-parallel", "circuit.json")
    assert b"micro USB socket" in free["TASK.md"]


def test_a_revision_is_held_to_its_new_inputs(layout):
    start = parse((layout / "start.kicad_pcb").read_text())
    assert bench.gates("usb-parallel", start, CLEAN, CLEAN) == []
    why = bench.gates("usb-parallel-revised", start, CLEAN, CLEAN)
    assert {"U2 is not on the board", "C6 is not on the board",
            "P1: its footprint is not the one given"} <= set(why)  # fmt: skip
    assert any(line.startswith("the outline is not the one given") for line in why)


def test_copper_too_thin_for_a_current_that_went_up_is_named(monkeypatch):
    task, wide = "usb-parallel-revised", reference("usb-parallel")
    monkeypatch.setattr(bench, "power", lambda *_: [
        {"stretch": "a", "neck_mm": 0.2, "needs_mm": 0.31},
        {"stretch": "b", "neck_mm": 0.4, "needs_mm": 0.31},
        {"stretch": "c", "neck_mm": None, "needs_mm": 0.31}])  # fmt: skip
    assert bench.score(task, wide, CLEAN, CLEAN)["thin"] == ["a", "c"]


def test_a_current_that_goes_up_needs_more_than_the_rules_track():
    # The board before it is right with the least track there is, and the one after is not.
    def needs(task: str) -> float:
        return max(r["needs_mm"] for r in bench.power(task, reference("usb-parallel"))[:2])

    least = bench.TASKS["usb-parallel"]["rules"]["track"]
    assert needs("usb-parallel") < least < needs("usb-parallel-revised")


def test_a_revision_does_not_start_from_a_board_that_is_not_finished(tmp_path, monkeypatch):
    monkeypatch.setattr(bench, "LAYOUTS", tmp_path)
    monkeypatch.setattr(bench, "drc", lambda *_, **__: {**CLEAN, "unconnected_items": [{}]})
    with pytest.raises(SystemExit, match="is not written"):
        bench.build("usb-parallel-revised", tmp_path / "out")
    (tmp_path / "usb-parallel-revised").mkdir()
    (tmp_path / "usb-parallel-revised" / "board.py").write_text(STAND_IN)
    with pytest.raises(SystemExit, match="1 connections are not made"):
        bench.build("usb-parallel-revised", tmp_path / "out")
    assert not (tmp_path / "out" / "board.py").exists()
    with pytest.raises(ValueError, match="starts from a layout"):
        bench.prepare("usb-parallel-revised", "free", tmp_path / "work")


def test_what_a_revision_disturbed_is_measured(layout):
    was = parse((layout / "start.kicad_pcb").read_text())

    def track(net: str, x0: float, x1: float) -> Node:
        return [Sym("segment"), [Sym("start"), num(x0), num(120)], [Sym("end"), num(x1), num(120)],
                [Sym("width"), num(0.2)], [Sym("layer"), "F.Cu"], [Sym("net"), net]]  # fmt: skip

    def via(net: str, x: float) -> Node:
        return [Sym("via"), [Sym("at"), num(x), num(120)], [Sym("size"), num(0.6)],
                [Sym("net"), net]]  # fmt: skip

    def found(change, copper=()) -> dict:
        now = copy.deepcopy(bare)
        now += copper or drawn
        change(now)
        return bench.disturbed("usb-parallel-revised", was, now)

    def shift(board, by=1.5):
        for fp in find_all(board, "footprint"):
            at(fp, "at")[1] = num(float(at(fp, "at")[1]) + by)

    def rework(board):
        for ref in ("R3", "P1", "MH1"):  # P1 is named by the changes, and MH1 is fixed
            at(part(board, ref), "at")[2] = num(float(at(part(board, ref), "at")[2]) + 3)
        at(part(board, "R4"), "at")[3:] = [num(90)]
        at(part(board, "R5"), "layer")[1] = "B.Cu"

    bare = copy.deepcopy(was)
    drawn = [track("GND", 160, 170), track("+5V", 160, 170), via("GND", 160), via("GND", 170)]
    was += copy.deepcopy(drawn)
    same = found(lambda board: None)
    assert (same["moved"], same["track"], same["vias"], same["nets"]) == ([], 0, 0, {})
    assert same["compared"] == 20 and same["shift_mm"] == [0, 0]
    # One line in two pieces is the line it was.
    halves = [track("GND", 160, 164), track("GND", 164, 170), *drawn[1:]]
    assert found(lambda board: None, halves)["track"] == 0
    moved = {m["ref"]: m for m in found(rework)["moved"]}
    turned = 90 - float(at(part(was, "R4"), "at")[3:][0] if at(part(was, "R4"), "at")[3:] else 0)
    assert moved.keys() == {"R3", "R4", "R5"}
    assert moved["R3"]["mm"] == 3 and moved["R4"]["turned"] == turned % 360
    assert moved["R5"]["flipped"] and not moved["R4"]["flipped"]
    # The board as a whole, and one part of it by itself.
    whole = [track("GND", 161.5, 171.5), track("+5V", 161.5, 171.5), via("GND", 161.5),
             via("GND", 171.5)]  # fmt: skip
    all_of_it = found(shift, whole)
    assert all_of_it["shift_mm"] == [1.5, 0]
    assert (all_of_it["moved"], all_of_it["track"], all_of_it["vias"]) == ([], 0, 0)
    # GND's track ends 5 mm short, of 10, and one of its two vias went with it.
    less = found(lambda board: None, [track("GND", 160, 165), drawn[1], drawn[2]])
    assert less["nets"] == {"GND": {"track": 0.33, "vias": 0.33}}
    assert less["track"] == pytest.approx(5 / 35, abs=0.001)


MORE = "board.track((160, 100), (161, 100), 0.2, 'GND')\nboard.via((161, 100), 0.6, 0.3, 'GND')\n"
AREA = "board.zone('+5V', 'F.Cu', [(1, 1), (2, 1), (2, 2)])\n"
BUILD = "board.build('out', 'b')\n"


@pytest.mark.parametrize(("more", "want"), [
    (BUILD, {}),
    (MORE + AREA + BUILD, {"tracks": 1, "vias": 1, "zones": 1}),
    ("if __name__ == '__main__':\n    " + BUILD, {}),
    # The last board built is the one that is counted.
    (BUILD + MORE + BUILD + "raise SystemExit(3)",
     {"tracks": 1, "vias": 1, "then": "it ended with 3: "}),
])  # fmt: skip
def test_how_a_board_file_says_its_board_is_counted(layout, tmp_path, more, want):
    bench._inputs("usb-parallel", tmp_path)
    (tmp_path / "board.py").write_text(STAND_IN + more)
    counts, board = bench.language(tmp_path / "board.py")
    says = counts.pop("says")
    assert counts == {"parts": 19, "at_a_point": 2, "tracks": 0, "vias": 0, "zones": 0, **want}
    assert (says["place"], says["place.at"], says["place.near"]) == (11, 2, 9)
    assert (says["row"], says["row.beside"], says["pour"], says["rules"]) == (1, 1, 1, 1)
    assert "route" not in says and "place.on" not in says
    assert not (tmp_path / "out").exists()  # it was run in a copy
    assert board is not None and len(find_all(board, "segment")) == want.get("tracks", 0)


@pytest.mark.parametrize(("text", "why"), [
    (None, "there is no board.py"),
    ("print('at=')", "it builds no board"),
    ("import nothing_of_the_kind", "it ended with 1: ModuleNotFoundError: No module named "
     "'nothing_of_the_kind'"),
    ("import time; time.sleep(60)", "it was stopped after 3 s"),
])  # fmt: skip
def test_a_board_file_that_cannot_be_counted_says_so(tmp_path, text, why):
    if text is not None:
        (tmp_path / "board.py").write_text(text)
    assert bench.language(tmp_path / "board.py", limit=3) == ({"not_counted": why}, None)


def test_a_board_is_held_beside_what_its_file_builds(layout, tmp_path, monkeypatch):
    monkeypatch.setattr(bench, "drc", lambda *_, **__: CLEAN)
    work = tmp_path / "work"
    bench._inputs("usb-parallel", work)
    (work / "board.py").write_text(STAND_IN + MORE + AREA + BUILD)
    _, board = bench.language(work / "board.py")

    def said(change) -> dict:
        submitted = copy.deepcopy(board)
        change(submitted)
        (work / "finished.kicad_pcb").write_text(dumps(submitted))
        return bench.check("usb-parallel", work / "finished.kicad_pcb", tmp_path / "check",
                           file=work / "board.py", run=tmp_path / "again")["rebuilt"]  # fmt: skip

    def nudged(board):
        at(part(board, "R3"), "at")[1] = num(100)

    same = {"same": True, "parts": [], "track": 0, "vias": 0, "zones": 0}
    assert said(lambda board: None) == same
    assert said(nudged) == {**same, "same": False, "parts": ["R3"]}
    assert said(lambda b: b.remove(find(b, "segment"))) == {**same, "same": False, "track": 1}
    assert said(lambda b: b.remove(find(b, "via"))) == {**same, "same": False, "vias": 1}
    assert said(lambda b: b.remove(find_all(b, "zone")[-1])) == {**same, "same": False, "zones": 1}
    (work / "board.py").write_text("print('done')")
    assert said(lambda board: None) == {"same": False, "why": "it built no board here"}


def start_counts(task: str, text: str, tmp_path: Path) -> dict:
    """How a starting board file says its board, without routing it."""
    bench._inputs(bench.TASKS[task]["revises"], tmp_path)
    (tmp_path / "board.py").write_text(text)
    return bench.language(tmp_path / "board.py", route=False)[0]


def test_a_start_by_points_is_told_from_one_in_the_language(tmp_path):
    routed = "board.route()\nif __name__ == '__main__':\n    " + BUILD
    points = """
from pkidl import Board, mm
board = Board.from_inputs(__file__)
for i, part in enumerate(board.parts("R1..R10", "C1..C5")):
    board.place(part, at=(2 * i * mm, 30 * mm))
"""

    def why(text: str) -> list[str]:
        return bench.not_language(start_counts("usb-parallel-revised", text, tmp_path))

    assert why(STAND_IN + routed) == []
    assert why(STAND_IN + MORE + BUILD) == ["it does not say route()",
                                            "it draws 1 tracks by coordinates"]  # fmt: skip
    assert why(points + routed) == ["it puts 15 of its 21 parts at a point, and may 4"]
    assert why(STAND_IN) == ["it is not counted: it builds no board"]


@each_revision
def test_the_board_a_revision_starts_from_is_in_the_language(task, tmp_path):
    file = bench.LAYOUTS / task / "board.py"
    if not file.is_file():
        missing = f"NOT CHECKED: {task} has no starting board, {file.relative_to(ROOT)}"
        warnings.warn(missing, stacklevel=1)
        pytest.skip(missing)
    counts = start_counts(task, file.read_text(), tmp_path)
    assert bench.not_language(counts) == []
    assert bench.TASKS[task].get("start") == counts, "write these counts in bench/tasks.toml"
