"""The agent benchmark: what an attempt starts from, and what fails a finished board."""

import copy
import importlib
import json
import re
import shutil
import subprocess
import sys
import time
import warnings
from pathlib import Path

import pytest

from pkidl import Board
from pkidl.footprint import library_form
from pkidl.importer import circuit, mechanical
from pkidl.sexpr import Node, Sym, dumps, find, find_all, num, parse

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "bench"))
bench, runner = importlib.import_module("bench"), importlib.import_module("run")

each_task = pytest.mark.parametrize("task", sorted(bench.TASKS))
each_board = pytest.mark.parametrize("task", bench.BOARDS)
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


def files_of(task: str, out: Path, layout: Path | None = None) -> list[dict[str, bytes]]:
    """What each arm starts from, by its files' names, once those of the arms that are not
    to be told of pkidl have been looked through for it."""
    found = []
    for arm in bench.ARMS:
        bench.prepare(task, arm, out / arm, layout)
        files = {p.relative_to(out / arm).as_posix(): p.read_bytes()
                 for p in (out / arm).rglob("*") if p.is_file()}  # fmt: skip
        assert not re.search(rb"\{\w+\}", files["TASK.md"])
        for path, text in files.items() if arm != "pkidl" else ():
            assert b"pkidl" not in path.lower().encode() + text.lower(), path
            assert b"corpus" not in text.lower(), path
        found.append(files)
    return found


def differ(a: dict, b: dict) -> set[str]:
    return {p for p in a.keys() | b.keys() if a.get(p) != b.get(p)}


@each_board
def test_each_arm_has_one_thing_more_and_two_are_not_told_of_pkidl(task, tmp_path):
    free, advice, ours = files_of(task, tmp_path)
    assert differ(free, advice) == {"TASK.md"}
    assert differ(advice, ours) == {"TASK.md", "pkidl-guide.md"}
    said = (ROOT / "bench" / "advice.md").read_bytes()
    assert advice["TASK.md"] == free["TASK.md"] + b"\n" + said
    assert ours["TASK.md"].startswith(advice["TASK.md"])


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
    # But the returns of the power boards, minutes of work on their ground pours: ``check``
    # measures them.
    ways = bench.TASKS[task]["power"]
    ways = [w for w in ways if "GND" not in w["stops"]]
    monkeypatch.setitem(bench.TASKS[task], "power", ways)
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


def test_boards_are_shown_without_saying_whose_they_are(tmp_path, monkeypatch):
    ran = []
    monkeypatch.setattr(bench, "kicad_command", lambda: ["kicad-cli"])
    monkeypatch.setattr(bench.subprocess, "run", lambda cmd, **_: ran.append(cmd))
    boards = [tmp_path / f"{arm}.kicad_pcb" for arm in bench.ARMS]
    seen = set()
    for i in range(60):
        bench.views("usb-parallel", boards, tmp_path / f"views{i}")
        key = json.loads((tmp_path / f"views{i}.key.json").read_text())
        assert sorted(key.values()) == sorted(map(str, boards))
        there = sorted(p.name for p in (tmp_path / f"views{i}").iterdir())
        assert there == ["A", "B", "C", "brief.md"]
        seen.add(key["A"])
    assert seen == {str(board) for board in boards}
    assert len(ran) == 60 * 3 * len(bench.VIEWS)
    # Those of a revision are beside the board it was, and what was to change on it.
    bench.views("usb-parallel-revised", boards, tmp_path / "revised", tmp_path)
    assert (tmp_path / "revised" / "before").is_dir()
    assert ran[-1][-1] == str(tmp_path / "before.kicad_pcb")
    assert "micro USB socket" in (tmp_path / "revised" / "brief.md").read_text()
    assert "before" not in json.loads((tmp_path / "revised.key.json").read_text())


def test_a_replys_tokens_are_counted_once(tmp_path):
    def line(reply: str, out: int) -> str:
        return json.dumps({"message": {"id": reply, "usage": {"input_tokens": 5,
                                                              "output_tokens": out}}})  # fmt: skip

    (tmp_path / "projects").mkdir()
    lines = [line("one", 1), line("one", 9), line("two", 2), '{"type": "summary"}']
    (tmp_path / "projects" / "a.jsonl").write_text("\n".join(lines) + "\n")
    assert runner.usage(tmp_path) == {
        "replies": 2, "input_tokens": 10, "cache_creation_input_tokens": 0,
        "cache_read_input_tokens": 0, "output_tokens": 11}  # fmt: skip


def test_the_containers_have_the_kicad_and_the_router_ci_has():
    ours = (ROOT / "bench" / "Containerfile").read_text()
    ci = (ROOT / ".github" / "workflows" / "corpus.yml").read_text()
    for pin in (r"kicad/kicad:\S+@sha256:\w+", r"(?<=FREEROUTING_SHA256: )\w+"):
        found = re.search(pin, ci)
        assert found is not None and found[0] in ours


def said(**result) -> str:
    return json.dumps({"type": "result", "is_error": True, **result})


AGENT = '{"type": "assistant"}'


@pytest.mark.parametrize(("code", "events", "kind"), [
    (0, [AGENT, '{"type": "result", "is_error": false}'], "ended"),
    (124, [AGENT, '{"type": "resu'], "out of time"),
    (1, [AGENT, said(result="You've hit your weekly limit · resets 3pm")], "usage"),
    (1, [AGENT, said(result="API Error", api_error_status=429)], "usage"),
    (1, [AGENT, said(result="API Error: Overloaded", api_error_status=529)], "service"),
    (1, [AGENT, said(result="API Error: Connection error.")], "service"),
    (1, [AGENT, '{"type": "system", "subtype": "api_retry"}'], "service"),
    (125, [], "container"),
    (1, ['{"type": "system", "subtype": "init"}'], "container"),
    # What the agent did itself: too long a conversation, a crash, its own process killed.
    (1, [AGENT, said(result="API Error: prompt is too long", api_error_status=400)], "error"),
    (1, [AGENT, said(subtype="error_during_execution")], "error"),
    (137, [AGENT, AGENT], "error"),
])  # fmt: skip
def test_what_ended_an_attempt_is_told_apart(tmp_path, code, events, kind):
    (tmp_path / "events").write_text("\n".join(events))
    assert runner.ending(tmp_path / "events", code)[0] == kind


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
    assert any(old.get(ref, p)["footprint"] != p["footprint"] for ref, p in new.items())
    was, now = (given(name, "mechanical.json") for name in (t["revises"], task))
    # One end came in: what is left of the board is all board that was there.
    before, after = bench.shape(was["outline"]), bench.shape(now["outline"])
    assert 50 < before.area - after.area < 0.15 * before.area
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
        patch.setattr(bench, "power", lambda *_: [])  # it has no copper
        bench.build("usb-parallel-revised", out)
    # A build with a wide net writes the rules file, which this one has none of.
    for name in ("before", "start"):
        (out / f"{name}.kicad_dru").write_text("(version 1)\n")
    return out


def test_every_arm_revises_one_layout_and_two_are_not_told_of_pkidl(layout, tmp_path):
    task = "usb-parallel-revised"
    (layout / "layout.json").write_text("{}")
    free, advice, ours = files_of(task, tmp_path, layout)
    (layout / "layout.json").unlink()
    assert differ(free, advice) == {"TASK.md"}
    assert differ(advice, ours) == {"TASK.md", "pkidl-guide.md", "board.py", "layout.json"}
    assert ours["board.py"].decode() == STAND_IN
    assert json.loads(free["circuit.json"]) == given(task, "circuit.json")
    assert json.loads(free["mechanical.json"]) == given(task, "mechanical.json")
    before = parse(free["before.kicad_pcb"].decode())
    assert circuit(before) == given("usb-parallel", "circuit.json")
    for name in ("before", "start"):
        assert {f"{name}.kicad_pro", f"{name}.kicad_dru"} <= free.keys()
    assert b"micro USB socket" in free["TASK.md"]


@each_revision
def test_the_start_of_a_revision_is_the_board_before_it_updated(task):
    """Of any board of the old circuit: the reference is one, and is only read."""
    t = bench.TASKS[task]
    was = reference(t["revises"])
    now = parse(dumps(bench.updated(task, was)))
    assert circuit(now) == given(task, "circuit.json")
    assert not bench._moved(now, task)
    assert "footprint" not in " ".join(bench._altered(now, task))
    old = {p["ref"] for p in given(t["revises"], "circuit.json")["parts"]}
    a, b = bench._poses(was), bench._poses(now)
    held = {h["ref"] for h in given(task, "mechanical.json")["holes"]}
    assert all(a[ref] == b[ref] for ref in old - held)  # those that changed, too
    same = bench.differences(was, now, old, shifted=False)
    assert (same["track"], same["vias"]) == (0, 0)
    assert bench._zones(was) == bench._zones(now)
    extent = bench.shape(given(task, "mechanical.json")["outline"]).bounds
    new = t["parts"].keys() - old
    assert all(b[ref][0] > extent[2] for ref in new)


def test_the_rules_a_build_wrote_are_handed_over_without_its_name(tmp_path, monkeypatch):
    monkeypatch.setattr(bench, "LAYOUTS", tmp_path)
    monkeypatch.setattr(bench, "drc", lambda *_, **__: CLEAN)
    monkeypatch.setattr(bench, "power", lambda *_: [])
    file = tmp_path / "usb-parallel-revised" / "board.py"
    file.parent.mkdir()
    file.write_text(STAND_IN)
    (file.parent / "layout.json").write_text("not read, for the file does not say layout=")
    built = bench.Board.build

    def build(board, out, name):
        done = built(board, out, name)
        rule = '(version 1)\n# pkidl\'s build writes this file\n\n(rule "0.3 mm width")\n'
        (Path(out) / f"{name}.kicad_dru").write_text(rule)
        return done

    monkeypatch.setattr(bench.Board, "build", build)
    out = tmp_path / "out"
    bench.build("usb-parallel-revised", out)
    for name in ("before", "start"):
        rules = (out / f"{name}.kicad_dru").read_text()
        assert "pkidl" not in rules and '(rule "0.3 mm width")' in rules
        assert json.loads((out / f"{name}.kicad_pro").read_text())["meta"]["filename"] == (
            f"{name}.kicad_pro")  # fmt: skip
    assert (out / "layout.json").is_file() and (out / "board.py").is_file()


@each_task
def test_every_arm_is_told_what_width_a_current_is_held_to(task):
    said = bench._held_to(task)
    for w in bench.TASKS[task]["power"]:
        assert f" for {w['amps']:g} A" in said
    least = bench.TASKS[task]["rules"]["track"]
    assert all(float(mm) > least for mm in re.findall(r"([\d.]+) mm", said))
    assert bench._held_to("usb-parallel-revised") == "0.31 mm for 1.5 A"
    assert bench._held_to("usb-parallel") == "any track the rules allow for 0.5 A"
    for head in ("prompt.md", "prompt-revision.md"):
        assert "{widths}" in (ROOT / "bench" / head).read_text()


def test_a_named_current_is_said_once():
    raw = bench.tomllib.loads((ROOT / "bench" / "tasks.toml").read_text())
    named = [t for t in raw if "currents" in raw[t]]
    assert named == ["solar-charger"]
    for task in named:
        changed = {**raw[task], "currents": {"panel": 2.5, "battery": 3.25}}
        filled = bench._filled(changed)
        assert {w["amps"] for w in filled["power"]} == {2.5, 3.25}
        assert re.findall(r"(\d+(?:\.\d+)?) A\b", filled["brief"]) == ["2.5", "3.25", "3.25", "2.5"]
        # The figures of today are nowhere else, in the revision or the README either.
        revision = bench._filled({**changed, **raw[f"{task}-revised"]})
        assert re.findall(r"(\d+(?:\.\d+)?) A\b", revision["changes"]) == ["3.25"]
        readme = (ROOT / "bench" / "README.md").read_text()
        row = next(line for line in readme.splitlines() if line.startswith(f"| `{task}` |"))
        assert not re.search(r"\d A\b|\d mm", row)


def test_a_revision_is_held_to_its_new_inputs(layout):
    start = parse((layout / "before.kicad_pcb").read_text())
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
    (tmp_path / "usb-parallel-revised").mkdir()
    (tmp_path / "usb-parallel-revised" / "board.py").write_text(STAND_IN)
    with pytest.raises(SystemExit, match="1 connections are not made"):
        bench.build("usb-parallel-revised", tmp_path / "out")
    assert not (tmp_path / "out" / "board.py").exists()
    with pytest.raises(ValueError, match="starts from a layout"):
        bench.prepare("usb-parallel-revised", "free", tmp_path / "work")


def test_a_revision_does_not_start_from_a_board_that_is_thin(tmp_path, monkeypatch):
    (tmp_path / "usb-parallel-revised").mkdir()
    (tmp_path / "usb-parallel-revised" / "board.py").write_text(STAND_IN)
    monkeypatch.setattr(bench, "LAYOUTS", tmp_path)
    monkeypatch.setattr(bench, "drc", lambda *_, **__: CLEAN)
    asked = []

    def power(task, board) -> list[dict]:
        asked.append(task)
        return [{"stretch": "+5V, FB1 to P2", "neck_mm": 0.2, "needs_mm": 0.31},
                {"stretch": "GND, P2 to P1", "neck_mm": None, "needs_mm": 0.31},
                {"stretch": "wide", "neck_mm": 1.0, "needs_mm": 0.31}]  # fmt: skip

    monkeypatch.setattr(bench, "power", power)
    with pytest.raises(SystemExit) as refused:
        bench.build("usb-parallel-revised", tmp_path / "out")
    assert str(refused.value).splitlines()[1:] == [
        "+5V, FB1 to P2: a neck of 0.2 mm, where it needs 0.31 mm",
        "GND, P2 to P1: a neck of 0 mm, where it needs 0.31 mm"]  # fmt: skip
    # Under the currents from before the revision: the one that goes up is to be too much.
    assert asked == ["usb-parallel"] and not (tmp_path / "out" / "board.py").exists()


@each_revision
def test_a_revisions_currents_go_the_ways_they_went(task):
    # So that every one it does not raise is asked of the board it starts from.
    was, now = (bench.TASKS[t]["power"] for t in (bench.TASKS[task]["revises"], task))
    assert [w["stops"] for w in was] == [w["stops"] for w in now]
    assert all(a["amps"] <= b["amps"] for a, b in zip(was, now, strict=True))


def test_what_a_revision_disturbed_is_measured(layout):
    was = parse((layout / "before.kicad_pcb").read_text())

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
    assert counts == {"parts": 19, "at_a_point": 2, "pinned_on_an_edge": 0, "tracks": 0, "vias": 0,
                      "zones": 0, **want}  # fmt: skip
    assert (says["place"], says["place.at"], says["place.near"]) == (11, 2, 9)
    assert (says["row"], says["row.beside"], says["pour"], says["rules"]) == (1, 1, 1, 1)
    assert "route" not in says and "place.on" not in says
    assert not (tmp_path / "out").exists()  # it was run in a copy
    assert board is not None and len(find_all(board, "segment")) == want.get("tracks", 0)


def test_a_part_said_along_its_edge_is_pinned_and_one_against_it_is_not(tmp_path):
    bench._inputs("usb-parallel", tmp_path)
    (tmp_path / "board.py").write_text(
        "from pkidl import Board, Edge, mm\nboard = Board.from_inputs(__file__)\n"
        "board.place(board['P1'], against=Edge.LEFT, along=0.5)\n"
        "board.place(board['P2'], against=Edge.TOP)\n"
        "board.place(board['U1'], at=(20 * mm, 20 * mm))\n" + BUILD
    )
    counts, _ = bench.language(tmp_path / "board.py")
    assert (counts["pinned_on_an_edge"], counts["at_a_point"]) == (1, 1)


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


def test_a_board_kicad_cannot_read_is_a_score_and_a_kicad_that_fails_is_not(tmp_path, monkeypatch):
    broken = {"finished"}

    def drc(board: Path, **_) -> dict:
        if board.stem in broken:
            raise bench.subprocess.CalledProcessError(3, "kicad-cli")
        return CLEAN

    monkeypatch.setattr(bench, "drc", drc)
    (tmp_path / "finished.kicad_pcb").write_text("(kicad_pcb")
    found = bench.check("usb-parallel", tmp_path / "finished.kicad_pcb", tmp_path / "check")
    assert (found["passes"], found["fails"]) == (False, ["KiCad cannot read the board"])
    broken.add("start")
    with pytest.raises(bench.subprocess.CalledProcessError):
        bench.check("usb-parallel", tmp_path / "finished.kicad_pcb", tmp_path / "check")


def start_counts(task: str, text: str, tmp_path: Path) -> dict:
    """How a starting board file says its board, without routing it."""
    bench._inputs(bench.TASKS[task]["revises"], tmp_path)
    (tmp_path / "board.py").write_text(text)
    return bench.language(tmp_path / "board.py", route=False)[0]


def test_what_is_new_in_the_language_is_counted(tmp_path):
    text = STAND_IN.replace("(__file__)", '(__file__, layout="layout.json")')
    more = """
board.pour("GND", layer="F.Cu", whole=True)
board.stitch("GND")
board.label(p2.pin(10), "5V")
board.annotate(p1, sides={"plug": Edge.BOTTOM})
place = __import__("pkidl").place
board.add(place(board["R1"], against=Edge.LEFT, outward=None, overhang=True, facing=Edge.TOP))
"""
    says = start_counts("usb-parallel-revised", text + more + BUILD, tmp_path)["says"]
    new = ("pour.whole", "stitch", "label", "place.overhang", "layout")
    assert {k: says.get(k) for k in new} == dict.fromkeys(new, 1)


def test_the_layout_file_beside_a_board_file_is_what_it_is_built_again_from(tmp_path):
    text = STAND_IN.replace("(__file__)", '(__file__, layout="layout.json")') + BUILD
    bench._inputs("usb-parallel", tmp_path)
    (tmp_path / "board.py").write_text(text)
    _, first = bench.language(tmp_path / "board.py")
    assert first is not None and not (tmp_path / "layout.json").exists()
    kept = Board.from_inputs(tmp_path)
    poses = {r: p for r, p in bench._poses(first).items() if r in {x.ref for x in kept.parts()}}
    # One capacitor a millimetre from where it would be laid out from nothing.
    seats = {r: {"at": [round(x * 1e6), round(y * 1e6)], "back": back, "rot": rot,
                 "footprint": kept[r].footprint} for r, (x, y, rot, back) in poses.items()
             if r not in kept.held and r not in ("J1", "P1")}  # fmt: skip
    seats["C1"]["at"][0] += 1_000_000
    (tmp_path / "layout.json").write_text(json.dumps({"parts": seats, "version": 1}))
    _, again = bench.language(tmp_path / "board.py")
    assert again is not None
    moved = bench.differences(first, again, set(seats), shifted=False)["moved"]
    assert [m["ref"] for m in moved] == ["C1"]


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


PODMAN = """#!/usr/bin/env python3
import json, os, sys, time
from pathlib import Path

here, args = Path(os.environ["STUB"]), sys.argv[1:]
said = " ".join(args)
with (here / "ran").open("a") as ran:
    ran.write(said + "\\n")
if args[:2] == ["image", "inspect"]:
    print((here / "image").read_text())
if args[0] == "rm":
    (here / "killed").touch()
if "claude" in args:
    probe = "Say ok." in args
    (here / "killed").unlink(missing_ok=True)
    print((here / ("probe" if probe else "attempt")).read_text(), flush=True)
    if not probe and (here / "hangs").exists():
        for _ in range(1000):
            if (here / "killed").exists():
                sys.exit(137)
            time.sleep(0.01)
if "/repo/bench/bench.py" in args:
    verb, *rest = args[args.index("/repo/bench/bench.py") + 1:]
    runs = next(Path(a[:-6]) for a in args if a.endswith(":/runs"))
    at = [runs / a[6:] for a in rest if a.startswith("/runs/")]
    if verb == "build":
        if (here / "unfit").exists() and rest[0] in (here / "unfit").read_text().split():
            print(rest[0] + " has 2 connections not made")
            sys.exit(1)
        at[0].mkdir()
        (at[0] / "board.py").touch()
    if verb == "check":
        if (here / "breaks").exists():
            sys.exit(1)
        at[1].mkdir(exist_ok=True)
        (at[1] / "finished.kicad_pcb").touch()
        (at[1] / "score.json").write_text(json.dumps({
            "task": rest[0], "passes": False, "fails": ["a reason"],
            "scorer": rest[rest.index("--scorer") + 1]}))
    if verb == "views":
        Path(str(at[0]) + ".key.json").touch()
"""
END = json.dumps({"type": "result", "is_error": False})


def limit(share: float = 0.5, resets: float = 3600, **info) -> str:
    window = {"utilization": share, "resetsAt": time.time() + resets}
    said = {"status": "allowed", "overageStatus": "rejected", "isUsingOverage": False,
            "unifiedWindows": {"seven_day": window}, **info}  # fmt: skip
    return json.dumps({"type": "rate_limit_event", "rate_limit_info": said})


class Stub:
    """The runner over a podman that does nothing but say what it was asked."""

    def __init__(self, at: Path) -> None:
        self.at = at
        (at / "bin").mkdir()
        (at / "bin" / "podman").write_text(PODMAN)
        (at / "bin" / "podman").chmod(0o755)
        self.write(probe=limit(), attempt=AGENT + "\n" + limit() + "\n" + END, image="one")

    def write(self, **files: str) -> None:
        for name, text in files.items():
            (self.at / name).write_text(text)

    def run(self, *args: str) -> tuple[int, list[str]]:
        """What it gave, and each thing asked of the agent or of bench.py, in order."""
        self.write(ran="")
        try:
            code = runner.main(list(args))
        except SystemExit as e:
            code = e.code if isinstance(e.code, int) else 1
        asked = []
        for line in (self.at / "ran").read_text().splitlines():
            if "bench.py " in line:
                asked.append(line.partition("bench.py ")[2])
            elif " claude -p " in line:
                asked.append("probe" if "Say ok." in line else "agent")
        return code, asked

    def rows(self, void: bool = False) -> list[dict]:
        """Those that count, and with *void* those that do not."""
        path = self.at / "results.jsonl"
        rows = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
        return [row for row in rows if ("void" in row) == void]

    def kept(self) -> list[dict]:
        return [json.loads(p.read_text()) for p in (self.at / "1").glob("*/attempt.json")]

    def log(self) -> str:
        return (self.at / "1" / "log.txt").read_text()


@pytest.fixture
def stub(tmp_path, monkeypatch) -> Stub:
    for task in bench.REVISIONS:
        (tmp_path / "layouts" / task).mkdir(parents=True)
        (tmp_path / "layouts" / task / "board.py").touch()
    monkeypatch.setattr(runner, "BATCHES", tmp_path)
    monkeypatch.setattr(runner, "RUNS", tmp_path / "1")

    def prepare(task, arm, out, layout) -> None:
        out.mkdir(parents=True)
        (out / "TASK.md").write_text(f"{task} {arm} {layout and layout.name}")

    monkeypatch.setattr(runner, "prepare", prepare)
    monkeypatch.setattr(runner, "RESULTS", tmp_path / "results.jsonl")
    monkeypatch.setattr(runner, "LAYOUTS", tmp_path / "layouts")
    monkeypatch.setattr(runner.time, "sleep", lambda _: None)
    monkeypatch.setenv("PATH", str(tmp_path / "bin"), prepend=":")
    monkeypatch.setenv("STUB", str(tmp_path))
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "none")
    for name in runner.BILLED:
        monkeypatch.delenv(name, raising=False)
    return Stub(tmp_path)


def test_all_of_it_is_run_once_and_the_free_arm_may_go_first(stub):
    code, asked = stub.run("revisions", "--arms", "free")
    assert code == 0, stub.log()
    assert [a for a in asked if a.startswith("build")] == [
        f"build {t} /runs/{t}-start" for t in bench.TASKS if t in bench.REVISIONS]  # fmt: skip
    assert asked.count("agent") == 4 and not any(a.startswith("views") for a in asked)
    code, asked = stub.run()
    assert code == 0 and asked.count("agent") == 8 * 3 - 4
    for line in asked:
        verb, task, *_ = line.split() if " " in line else ("", "")
        if verb in ("check", "views"):
            assert (f"--start /runs/{task}-start" in line) == (task in bench.REVISIONS)
            assert ("--file" in line) == (verb == "check" and f"{task}-pkidl-1" in line)
    assert sum(a.startswith("views") for a in asked) == 8
    rows = stub.rows()
    assert len(rows) == 24
    for task in (*bench.BOARDS, *bench.REVISIONS):
        orders = {r["arm"]: r["order"] for r in rows if r["task"] == task}
        assert sorted(orders.values()) == [1, 2, 3]
        assert task not in bench.REVISIONS or orders["free"] == 1
    assert {(r["model"], r["effort"], r["passes"], r["trial"], r["batch"], r["ending"])
            for r in rows} == {(runner.MODEL, runner.EFFORT, False, 1, "1", "ended")}  # fmt: skip
    # What the account had left is kept with the attempt and is not in the tracked results.
    assert not any("plan" in r for r in rows)
    for kept in stub.kept():
        assert kept["plan"] == {w: {"seven_day": 0.5} for w in ("before", "after")}
    # Nothing is left to do, so Claude is not asked for anything.
    assert stub.run() == (0, [])
    assert stub.run("revision")[0] == 2 and stub.run("--arms", "none")[0] == 2


def test_the_order_of_the_arms_is_drawn(stub, monkeypatch):
    monkeypatch.setattr(runner.random, "sample", lambda left, n: list(reversed(left)))
    assert stub.run("usb-parallel")[0] == 0
    assert [(r["arm"], r["order"]) for r in stub.rows()] == [
        ("pkidl", 1), ("advice", 2), ("free", 3)]  # fmt: skip


def test_an_attempt_that_ended_is_scored_later_and_not_run_again(stub):
    stub.write(breaks="")
    code, asked = stub.run("usb-parallel", "--arms", "free")
    assert code == 1 and asked.count("agent") == 1 and stub.rows() == []
    (stub.at / "breaks").unlink()
    code, asked = stub.run("usb-parallel", "--arms", "free")
    assert code == 0 and [a.split()[0] for a in asked] == ["check"]
    assert len(stub.rows()) == 1 and not list((stub.at / "1").glob("*.void-*"))


def test_a_batch_is_scored_again_by_a_scorer_that_changed(stub, monkeypatch):
    assert stub.run("usb-parallel", "motor-driver", "--arms", "free,advice")[0] == 0
    was = stub.rows()
    assert all(r["scorer"] == runner.scorer(r["task"]) for r in was)
    # What is said of one task: its scores alone are made again, though another is asked for.
    changed = {**bench.TASKS["motor-driver"], "power": []}
    monkeypatch.setitem(runner.TASKS, "motor-driver", changed)
    code, asked = stub.run("usb-parallel", "--arms", "free")
    assert code == 0 and [a.split()[:2] for a in asked] == [["check", "motor-driver"]] * 2
    now = stub.rows()
    assert [(r["date"], r["arm"]) for r in now] == [(r["date"], r["arm"]) for r in was]
    assert [a["scorer"] == b["scorer"] for a, b in zip(was, now, strict=True)] == [
        r["task"] == "usb-parallel" for r in was]  # fmt: skip
    # A script: all of them, with no agent. One that cannot be is not taken for scored.
    (stub.at / "bench").mkdir()
    for name in ("bench.py", "points.py"):
        (stub.at / "bench" / name).write_text("another")
    monkeypatch.setattr(runner, "ROOT", stub.at)
    stub.write(breaks="")
    assert stub.run("usb-parallel", "--arms", "free")[0] == 1
    (stub.at / "breaks").unlink()
    code, asked = stub.run("usb-parallel", "--arms", "free")
    assert code == 0 and [a.split()[0] for a in asked] == ["check"] * 4
    assert stub.run("usb-parallel", "--arms", "free") == (0, [])


def test_an_attempt_the_service_cut_short_is_voided_and_run_again(stub):
    stub.write(attempt=AGENT + "\n" + said(result="API Error: Overloaded", api_error_status=529))
    assert stub.run("usb-parallel", "--arms", "free")[0] == 1
    assert stub.rows() == [] and [r["void"] for r in stub.rows(void=True)] == ["service"]
    assert "free: 0 counted, 1 not, 1 for service" in stub.log()
    stub.write(attempt=AGENT + "\n" + END)
    code, asked = stub.run("usb-parallel", "--arms", "free")
    assert code == 0 and asked.count("agent") == 1
    assert len(list((stub.at / "1").glob("*.void-*"))) == 1
    assert [r["order"] for r in stub.rows()] == [1]
    assert "free: 1 counted, 1 not, 1 for service" in stub.log()


def test_an_agents_own_error_counts_as_a_failure_and_the_next_one_runs(stub):
    stub.write(attempt=AGENT + "\n" + said(subtype="error_during_execution"))
    code, asked = stub.run("usb-parallel")
    assert code == 0 and asked.count("agent") == 3
    assert [r["ending"] for r in stub.rows()] == ["error"] * 3 and stub.rows(void=True) == []
    scored = runner.row({"ending": "error"}, {"task": "x", "passes": True, "fails": []})
    assert not scored["passes"] and scored["fails"] == ["its agent ended in an error"]
    assert runner.row({"ending": "ended"}, {"passes": True, "fails": []})["passes"]


def test_an_attempt_the_limit_cut_short_is_not_the_arms_and_is_run_after_the_reset(stub):
    out = limit(1.0, resets=3600, status="rejected")
    stub.write(hangs="", attempt="\n".join([AGENT, limit(0.99), out]))
    assert stub.run("usb-parallel", "--arms", "free")[0] == 1
    assert stub.rows() == [] and [r["void"] for r in stub.rows(void=True)] == ["usage"]
    (stub.at / "hangs").unlink()
    stub.write(attempt=AGENT + "\n" + END)
    # Before the window resets nothing starts. After it, that same attempt does.
    assert stub.run("usb-parallel", "--arms", "free") == (1, [])
    kept = stub.at / "1" / "limits.jsonl"
    past = [json.loads(line) for line in kept.read_text().splitlines()]
    for info in past:
        info["unifiedWindows"]["seven_day"]["resetsAt"] = time.time() - 1
    kept.write_text("".join(json.dumps(info) + "\n" for info in past))
    code, asked = stub.run("usb-parallel", "--arms", "free")
    assert code == 0 and asked.count("agent") == 1
    assert [(r["trial"], r["order"]) for r in stub.rows()] == [(1, 1)]


def test_one_that_was_stopped_with_the_benchmark_is_voided(stub, monkeypatch):
    claude = runner.claude

    def interrupted(arm, events, *args):
        if events.parent.name.startswith("usb"):
            raise KeyboardInterrupt
        return claude(arm, events, *args)

    monkeypatch.setattr(runner, "claude", interrupted)
    with pytest.raises(KeyboardInterrupt):
        stub.run("usb-parallel", "--arms", "free")
    monkeypatch.setattr(runner, "claude", claude)
    assert stub.run("usb-parallel", "--arms", "free")[0] == 0
    assert [r["void"] for r in stub.rows(void=True)] == ["stopped"] and len(stub.rows()) == 1


@pytest.mark.parametrize("changed", ["image", "prompt", "board"])
def test_what_was_made_from_something_else_is_not_mixed(stub, monkeypatch, changed):
    task = "usb-parallel-revised"
    assert stub.run(task, "--arms", "free")[0] == 0
    if changed == "image":
        stub.write(image="two")
    elif changed == "prompt":

        def prepare(task, arm, out, layout) -> None:
            out.mkdir(parents=True)
            (out / "TASK.md").write_text("other words")

        monkeypatch.setattr(runner, "prepare", prepare)
    else:
        (stub.at / "layouts" / task / "board.py").write_text("another board")
    code, asked = stub.run(task)
    assert code == 1 and asked == [] and "just bench --batch" in stub.log()
    code, asked = stub.run(task, "--batch", "2", "--arms", "free")
    assert code == 0 and asked.count("agent") == 1
    assert [r["batch"] for r in stub.rows()] == ["1", "2"]
    assert stub.run(task, "--batch", "../x")[0] == 2


@pytest.mark.parametrize("asked", [[], ["usb-parallel"], ["revisions", "--arms", "free"]])
def test_nothing_runs_until_every_starting_board_is_there(stub, capsys, asked):
    (stub.at / "layouts" / "motor-driver-revised" / "board.py").unlink()
    assert stub.run(*asked) == (2, []) and (stub.at / "ran").read_text() == ""
    assert "nothing runs until all have: motor-driver-revised" in capsys.readouterr().err


@pytest.mark.parametrize("name", ["ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"])
def test_it_does_not_start_where_use_would_be_billed(stub, monkeypatch, capsys, name):
    monkeypatch.setenv(name, "x")
    assert stub.run("usb-parallel") == (2, []) and (stub.at / "ran").read_text() == ""
    assert name in capsys.readouterr().err


@pytest.mark.parametrize("info", [{"isUsingOverage": True}, {"status": "rejected"}])
def test_an_attempt_that_leaves_the_plan_is_stopped_at_once(stub, info):
    # It goes on for ever unless it is stopped, and the end it came to is no end.
    stub.write(hangs="", attempt="\n".join([AGENT, limit(), limit(**info), END]))
    code, asked = stub.run("usb-parallel")
    assert code == 1 and asked.count("agent") == 1 and stub.rows() == []
    assert "does not count (usage)" in stub.log()
    assert stub.run("usb-parallel", "--arms", "free")[1].count("agent") == 1


def test_a_status_that_warns_still_allows(stub):
    stub.write(attempt=limit(status="allowed_warning") + "\n" + END)
    assert stub.run("usb-parallel", "--arms", "free")[0] == 0


def test_nothing_starts_on_a_plan_that_is_all_but_used(stub):
    stub.write(probe=limit(0.98))
    code, asked = stub.run("usb-parallel")
    assert code == 1 and asked == ["probe"] and "98% of the plan's seven_day" in stub.log()
    # It is known now, and Claude is not asked again until the window resets.
    assert stub.run("usb-parallel") == (1, [])
    (stub.at / "1" / "limits.jsonl").unlink()
    stub.write(probe=limit(0.99, resets=-1))
    assert stub.run("usb-parallel", "--arms", "free")[0] == 0


def test_the_plan_is_looked_at_between_attempts(stub):
    stub.write(attempt=limit(0.99) + "\n" + END, probe=limit(0.4))
    assert stub.run("usb-parallel", "--arms", "free")[0] == 0  # the last word is the probe's
    (stub.at / "probe").write_text(limit(0.97))
    stub.write(attempt=END)
    assert stub.run("usb-parallel", "--arms", "advice")[0] == 0
    assert sorted(k["plan"]["after"]["seven_day"] for k in stub.kept()) == [0.4, 0.97]


def test_no_agent_starts_where_a_starting_board_does_not_pass(stub):
    stub.write(unfit="motor-driver-revised solar-charger-revised")
    code, asked = stub.run("revisions", "--arms", "free")
    # Every board is tried, so that one run says all that is wrong.
    assert code == 1 and [a.split()[0] for a in asked] == ["build"] * 4
    log = stub.log()
    assert "motor-driver-revised has 2 connections not made" in log
    assert "the board motor-driver-revised and that solar-charger-revised starts from" in log
    # The boards that passed are not built again.
    (stub.at / "unfit").unlink()
    code, asked = stub.run("revisions", "--arms", "free")
    assert code == 0 and sum(a.startswith("build") for a in asked) == 2


def test_extra_usage_has_to_be_off_or_understood(stub):
    stub.write(probe=limit(overageStatus="allowed"))
    code, asked = stub.run("usb-parallel")
    assert (code, asked) == (1, ["probe"]) and "/usage-credits" in stub.log()
    assert stub.run("usb-parallel", "--extra-usage-understood")[0] == 0
    assert len(stub.rows()) == 3


def test_nothing_starts_where_the_plan_is_not_known(stub):
    stub.write(probe=END)
    assert stub.run("usb-parallel") == (1, ["probe"])


# The arm that writes its changes in words

SMALL = ROOT / "bench" / "small"  # the board that its container is tried on


def words_image(to: Path) -> Path:
    """The folder that the container's tool is in, by the lines that copy it there."""
    text = (ROOT / "bench" / "Containerfile").read_text().replace("\\\n", " ")
    stage = text.partition("FROM free AS words\n")[2].partition("\nFROM ")[0]
    for line in re.findall(r"^COPY (.+)$", stage, re.M):
        *froms, there = line.split()
        out = to / Path(there).relative_to("/opt/words")
        for path in (p for pattern in froms for p in sorted(ROOT.glob(pattern))):
            if path.is_dir():
                shutil.copytree(path, out, ignore=shutil.ignore_patterns("__pycache__"))
            else:
                out.mkdir(parents=True, exist_ok=True)
                shutil.copy(path, out)
    return to


def test_the_words_container_has_what_the_tool_runs_on_and_no_more(tmp_path):
    image = words_image(tmp_path / "words")
    has = {p.relative_to(image).as_posix() for p in image.rglob("*") if p.is_file()}
    needs, todo = set(), ["write"]
    while todo:
        needs.add(name := todo.pop())
        # At the top of a module: what a function of it imports is for the experiment's own use.
        text = bench.TOOL.with_name(f"{name}.py").read_text()
        found = re.findall(r"^(?:from|import) (\w+)", text, re.M)
        todo += [m for m in found if bench.TOOL.with_name(f"{m}.py").is_file() and m not in needs]
    assert {p for p in has if "/" not in p} == {f"{name}.py" for name in needs}
    assert not needs & {"judge", "bench", "cases", "asked"}
    assert all(p.startswith("pkidl/") for p in has if "/" in p)
    for name in needs:
        text = (image / f"{name}.py").read_text()
        assert not any(board in text for board in bench.TASKS), name

    # It runs there on numpy and shapely alone, with nothing of this repository to be found.
    packages = tmp_path / "packages"
    packages.mkdir()
    for name in ("numpy", "shapely"):
        home = Path(str(importlib.import_module(name).__file__)).parent
        for one in home.parent.glob(f"{name}*"):
            (packages / one.name).symlink_to(one)
    work = tmp_path / "work"
    shutil.copytree(SMALL, work)

    def words(*args: str) -> str:
        env = {"PYTHONPATH": str(packages), "TOPOLOGY_OUT": str(tmp_path / "out")}
        done = subprocess.run([sys.executable, "-S", image / "write.py", *args], cwd=work, env=env,
                              text=True, capture_output=True)  # fmt: skip
        assert done.returncode == 0, done.stdout + done.stderr
        return done.stdout

    assert "/IN: J1.2 to R1.1, front, 0.2 mm" in words("show", "before.kicad_pcb")
    words("put", "before.kicad_pcb", bench.CHANGES, "--footprints", "footprints", "-o",
          "finished.kicad_pcb")  # fmt: skip
    made = parse((work / "finished.kicad_pcb").read_text())
    assert bench._poses(made).keys() == {"J1", "J2", "R1", "C1"}


def test_the_tool_reckons_a_width_as_the_benchmark_does():
    sys.path.insert(0, str(bench.TOOL.parent))
    change = importlib.import_module("change")
    assert (change.OUNCE, change.RISE) == (bench.OUNCE, bench.RISE)


def test_words_has_what_free_has_and_the_tools_guide(layout, tmp_path):
    task = "usb-parallel-revised"
    (layout / "layout.json").write_text("{}")
    has = {}
    for arm in ("free", "words"):
        bench.prepare(task, arm, tmp_path / arm, layout)
        has[arm] = {p.relative_to(tmp_path / arm).as_posix(): p.read_bytes()
                    for p in (tmp_path / arm).rglob("*") if p.is_file()}  # fmt: skip
    (layout / "layout.json").unlink()
    assert differ(has["free"], has["words"]) == {"TASK.md", "writing.md"}
    said = (ROOT / "bench" / "prompt-words.md").read_bytes()
    assert has["words"]["TASK.md"] == has["free"]["TASK.md"] + b"\n" + said
    for path, text in has["words"].items():
        assert b"pkidl" not in path.lower().encode() + text.lower(), path
    guide = has["words"]["writing.md"].decode()
    assert "W=words\n" in guide and "uv run" not in guide and "experiments/" not in guide
    with pytest.raises(ValueError, match="changes a finished board"):
        bench.prepare("usb-parallel", "words", tmp_path / "none")


@pytest.fixture
def small(monkeypatch) -> Node:
    """The board that the tool makes of the small one and the change beside it."""
    monkeypatch.setattr(bench, "source", lambda _: SMALL)
    made, why = bench.reworded("small", SMALL / bench.CHANGES, SMALL)
    assert not why
    return made


def test_a_board_is_held_beside_what_its_change_file_makes(small, tmp_path, monkeypatch):
    monkeypatch.setattr(bench, "start", lambda _: bench.Board())
    monkeypatch.setattr(bench, "project", lambda *_: None)
    monkeypatch.setattr(bench, "drc", lambda *_, **__: CLEAN)
    monkeypatch.setattr(bench, "score", lambda *_: {"power": []})
    monkeypatch.setattr(bench, "disturbed", lambda *_: {})
    file = tmp_path / bench.CHANGES

    def said(change, text: str | None = None) -> dict:
        submitted = copy.deepcopy(small)
        change(submitted)
        (tmp_path / "finished.kicad_pcb").write_text(dumps(submitted))
        file.unlink(missing_ok=True)
        if text != "":
            file.write_text(text or (SMALL / bench.CHANGES).read_text())
        return bench.check("small", tmp_path / "finished.kicad_pcb", tmp_path / "check",
                           layout=SMALL, words=file)["rebuilt"]  # fmt: skip

    def nudged(board):
        at(part(board, "C1"), "at")[1] = num(100)

    same = {"same": True, "parts": [], "track": 0, "vias": 0, "zones": 0}
    assert said(lambda _: None) == same
    assert said(nudged) == {**same, "same": False, "parts": ["C1"]}
    drawn = said(lambda board: board.remove(find(board, "segment")))
    assert not drawn["same"] and drawn["track"] > 0
    assert said(lambda _: None, "") == {"same": False, "why": f"there is no {bench.CHANGES}"}
    refused = said(lambda _: None, "place Q9: near R1")
    assert not refused["same"] and refused["why"].startswith("it ended with 1: ")
    assert "Q9" in refused["why"]


def test_words_runs_where_it_is_named_and_is_scored_by_its_change_file(stub):
    def ran() -> str:
        return (stub.at / "ran").read_text()

    task = "motor-driver-revised"
    assert stub.run(task)[0] == 0
    assert "bench-words" not in ran() and {r["arm"] for r in stub.rows()} == set(bench.ARMS)
    code, asked = stub.run(task, "--arms", "words", "--batch", "words")
    assert code == 0 and asked.count("agent") == 1
    (check,) = (a for a in asked if a.startswith("check"))
    assert f"--start /runs/{task}-start" in check and "--file" not in check
    assert f"--words /runs/{task}-words-1/work/{bench.CHANGES}" in check
    assert "--target words -t board-bench-words" in ran()
    # It is tried in its own container before an agent is started there.
    text = ran()
    assert text.index("words put before.kicad_pcb") < text.index("claude -p Read TASK.md")
    assert re.search(r"bench/small:/small:ro board-bench-words bash", text)
    ran_in = f"board-bench-words timeout {runner.LIMIT} claude"
    assert re.search(rf"{task}-words-1/work:/work .* {ran_in}", text)
    (row,) = (r for r in stub.rows() if r["arm"] == "words")
    assert (row["batch"], row["model"], row["effort"]) == ("words", runner.MODEL, runner.EFFORT)
    assert stub.run(task, "--arms", "words", "--batch", "words") == (0, [])


def test_words_is_for_a_finished_board(stub, capsys):
    assert stub.run("motor-driver", "--arms", "words") == (2, [])
    assert "words changes a finished board" in capsys.readouterr().err


def test_a_board_whose_holes_share_a_name_is_rebuilt_in_whatever_order_they_are_written():
    text = "(kicad_pcb {})"
    hole = '(footprint "Hole" (layer "F.Cu") (at {} {}) (property "Reference" "REF**"))'
    ones = [hole.format(x, y) for x, y in ((1, 1), (9, 1), (1, 9))]
    board = parse(text.format(" ".join(ones)))
    assert bench.rebuilt(board, parse(text.format(" ".join(reversed(ones)))))["same"]
    other = parse(text.format(" ".join([*ones[:2], hole.format(1, 8)])))
    assert not bench.rebuilt(board, other)["same"]


def test_the_log_says_how_far_a_batch_is_and_counts_what_ran_before(stub):
    assert stub.run("usb-parallel", "--arms", "free")[0] == 0
    assert "[1/1] usb-parallel-free-1: started" in stub.log()
    assert stub.run("usb-parallel", "motor-driver", "--arms", "free")[0] == 0
    assert "[2/2] motor-driver-free-1: started" in stub.log()
