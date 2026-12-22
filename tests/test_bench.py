"""The agent benchmark: what an attempt starts from, and what fails a finished board."""

import copy
import importlib.util
import json
import re
from pathlib import Path

import pytest

from pkidl import Board
from pkidl.footprint import library_form
from pkidl.importer import circuit, mechanical
from pkidl.sexpr import Node, dumps, find, find_all, num, parse

ROOT = Path(__file__).parents[1]
_spec = importlib.util.spec_from_file_location("bench_script", ROOT / "bench" / "bench.py")
assert _spec is not None and _spec.loader is not None
bench = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bench)

each_task = pytest.mark.parametrize("task", sorted(bench.TASKS))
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


@each_task
def test_the_arms_differ_in_the_guide_and_the_free_one_is_not_told_of_pkidl(task, tmp_path):
    for arm in bench.ARMS:
        bench.prepare(task, arm, tmp_path / arm)
    files = {arm: {p.relative_to(tmp_path / arm): p.read_bytes()
                   for p in (tmp_path / arm).rglob("*") if p.is_file()}
             for arm in bench.ARMS}  # fmt: skip
    free, ours = files["free"], files["pkidl"]
    assert {p for p in ours if free.get(p) != ours[p]} == {Path("TASK.md"), Path("pkidl-guide.md")}
    assert ours[Path("TASK.md")].startswith(free[Path("TASK.md")])
    for path, text in free.items():
        assert b"pkidl" not in text.lower(), path
        assert b"corpus" not in text.lower(), path
    assert not re.search(rb"\{\w+\}", free[Path("TASK.md")])


@each_task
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


@each_task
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
