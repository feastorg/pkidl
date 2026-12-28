"""The agent benchmark's boards for another target: what the three arms are given, the compiler that
two of them have, and what is made of what they hand in. No KiCad, and the router where it is
there."""

import copy
import importlib
import json
import random
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from test_bench import AGENT, CLEAN, END, Stub, at, differ, part, stub  # noqa: F401

from pkidl.importer import circuit
from pkidl.route import RouterError, router_command
from pkidl.sexpr import Node, dumps, find, find_all, num, parse

ROOT = Path(__file__).parents[1]
BENCH = ROOT / "bench"
SOLVER = ROOT / "experiments" / "floorplan"
SMALL = BENCH / "small-source"
sys.path.insert(0, str(BENCH))
bench, compiler, runner, targets = (
    importlib.import_module(n) for n in ("bench", "compiler", "run", "targets")
)
each_target = pytest.mark.parametrize("task", bench.RETARGETS)
SIX = runner.GROUPS["retarget"]
THREE = ("free", "source", "needs")


def files(at: Path) -> dict[str, bytes]:
    return {p.relative_to(at).as_posix(): p.read_bytes() for p in at.rglob("*") if p.is_file()}


# The targets


def test_the_six_are_the_ones_that_were_drawn_and_the_pilot_is_none_of_them():
    rows = map(json.loads, (SOLVER / "results-held-back.jsonl").read_text().splitlines())
    tried = {(r["source"], r["target"]) for r in rows if "left_out" not in r}
    assert len(tried) == 43
    drawn = random.Random(20261226).sample(sorted(tried), 6)
    assert [tuple(bench.TASKS[t][k] for k in ("source", "target")) for t in SIX] == drawn
    (pilot,) = set(bench.RETARGETS) - set(SIX)
    mine = tuple(bench.TASKS[pilot][k] for k in ("source", "target"))
    assert mine in tried and mine[0] not in {source for source, _ in drawn}


def test_the_targets_are_the_ones_held_back_makes(tmp_path, monkeypatch):
    held = targets._rules()
    monkeypatch.setattr(held.retarget, "OUT", tmp_path)
    monkeypatch.setattr(held.trial, "OUT", tmp_path)
    monkeypatch.setattr(held, "OUT", tmp_path)
    monkeypatch.setattr(held, "HERE", tmp_path)  # what it writes is not written over
    for name in ("scaled", "cornered", "make"):
        monkeypatch.setattr(held.retarget, name, getattr(held.retarget, name))
    jobs = [tuple(bench.TASKS[t][k] for k in ("source", "target")) for t in bench.RETARGETS]
    monkeypatch.setattr(held, "JOBS", jobs)
    monkeypatch.setattr(held, "STAYS", None)
    held.make_all()
    for source, target in jobs:
        made, ours = tmp_path / source / target / "inputs", targets.inputs(source, target)
        theirs = files(made)
        text = theirs.pop("board.py").decode()
        assert theirs == files(ours)
        assert (text == targets.board_file(source, target)) == (target != "R")


def test_a_coarser_maker_is_in_the_source_and_changes_nothing_else_in_it():
    was = (SOLVER / "sources" / "qrp-swr-meter.py").read_text().splitlines()
    now = targets.board_file("qrp-swr-meter", "R").splitlines()
    (changed,) = [(a, b) for a, b in zip(was, now, strict=True) if a != b]
    assert changed == (
        'board.rules(track=0.3 * mm, clearance=0.3 * mm, assembly="hand")',
        'board.rules(track=0.375 * mm, clearance=0.375 * mm, assembly="hand")')  # fmt: skip


@each_target
def test_what_is_said_of_the_outline_and_the_rules_is_so(task):
    t = bench.TASKS[task]
    mech = json.loads((bench.source(task) / "mechanical.json").read_text())
    x0, y0, x1, y1 = bench.shape(mech["outline"]).bounds
    said = [float(n) for n in re.findall(r"[\d.]+(?= mm)", t["wanted"])]
    for side in (x1 - x0, y1 - y0):
        assert any(abs(side - n) < 0.006 for n in said), (side, said)
    if task in bench.BUILT:
        old = json.loads((bench.source(f"{task}-before") / "mechanical.json").read_text())
        ax, ay, bx, by = bench.shape(old["outline"]).bounds
        assert any(abs(bx - ax - n) < 0.006 for n in said)
    # The source is held to the rules both arms are told.
    text = targets.board_file(t["source"], t["target"])
    for key in ("track", "clearance"):
        assert f"{key}={t['rules'][key]:g} * mm" in text


# What the arms are given


@pytest.fixture(scope="module")
def finished(tmp_path_factory) -> Path:
    """In place of the finished boards that ``build`` makes: an engineer's, of one circuit."""
    out = tmp_path_factory.mktemp("start")
    was = parse((bench.source("fan-H2-before") / "reference.kicad_pcb").read_text())
    (out / "before.kicad_pcb").write_text(dumps(was))
    (out / "start.kicad_pcb").write_text(dumps(bench.updated("fan-H2", was)))
    for name in ("before", "start"):
        bench.project("fan-H2", out / f"{name}.kicad_pro")
    return out


def given(task: str, out: Path, layout: Path) -> dict[str, dict[str, bytes]]:
    for arm in THREE:
        bench.prepare(task, arm, out / arm, layout if task in bench.BUILT else None)
    return {arm: files(out / arm) for arm in THREE}


@each_target
def test_all_arms_are_told_the_same_of_the_board(task, tmp_path, finished):
    has = given(task, tmp_path, finished)
    text = {arm: found["TASK.md"].decode() for arm, found in has.items()}
    assert not any(re.search(r"\{\w+\}", said) for said in text.values())
    head, mark = "# Make a circuit board for another target", "## What is here"
    a, b, c = (said.partition(mark)[0] for said in text.values())
    assert a == b == c and a.startswith(head)
    for p in bench.TASKS[task]["points"]:
        assert p["say"] in a
    # And after what is there, the two with a compiler are told how it is worked with, and no more.
    a, b, c = (said.partition("## What it has to be")[2] for said in text.values())
    assert b == a + "\n" + (BENCH / "prompt-source.md").read_text()
    assert c == a + "\n" + (BENCH / "prompt-needs.md").read_text()
    inputs = {n for n in has["free"] if n in bench.INPUTS or n.startswith("footprints/")}
    assert {n: has["free"][n] for n in inputs} == {n: has["source"][n] for n in inputs}
    extra = has["source"].keys() - inputs
    assert extra == {"TASK.md", "board.py", "source-guide.md"}
    assert {n: has["free"][n] for n in inputs} == {n: has["needs"][n] for n in inputs}
    assert has["needs"].keys() - inputs == {"TASK.md", "needs-guide.md"}
    boards = [f"{name}.{kind}" for name in (("before",) if task in bench.BUILT else ())
              + ("start",) for kind in ("kicad_pcb", "kicad_pro")]  # fmt: skip
    assert has["free"].keys() - inputs == {"TASK.md", *boards}


@each_target
def test_free_is_not_told_of_pkidl_and_source_not_of_the_trials(task, tmp_path, finished):
    has = given(task, tmp_path, finished)
    for path, text in has["free"].items():
        said = path.lower().encode() + text.lower()
        assert b"pkidl" not in said and b"corpus" not in said and b"board.py" not in said, path
    own = bench.TASKS[task]["source"]
    others = {p.stem for p in (SOLVER / "sources").glob("*.py")} - {own}
    for path in ("TASK.md", "board.py", "source-guide.md"):
        text = has["source"][path].decode()
        words = set(re.findall(r"[\w-]+", text))
        assert not words & (others - {"fan"}), path  # a fan is a word too
        assert not re.search(r"held.?back|experiment|retarget|corpus|results|trial\b", text), path


@each_target
def test_the_arm_with_a_list_is_told_of_no_source_and_given_no_translation(
    task, tmp_path, finished
):
    has = given(task, tmp_path, finished)["needs"]
    names = {p.stem for p in (SOLVER / "sources").glob("*.py")} - {"fan"}
    for path, text in has.items():
        said = path.lower().encode() + text.lower()
        assert b"pkidl" not in said and b"board.py" not in said and b"corpus" not in said, path
    guide = has["needs-guide.md"].decode()
    assert guide == (BENCH / "needs-guide.md").read_text()  # the same for every board
    assert not names & set(re.findall(r"[\w-]+", guide))
    assert not re.search(r"held.?back|experiment|retarget|results|trial\b|source", guide)


def test_the_two_guides_are_of_one_length_and_form():
    one, two = ((BENCH / f"{n}-guide.md").read_text() for n in ("source", "needs"))
    assert 0.75 < len(two) / len(one) < 1.33
    asked = [(BENCH / f"prompt-{n}.md").read_text() for n in ("source", "needs")]
    assert 0.75 < len(asked[1]) / len(asked[0]) < 1.33
    for text in ("## The compiler", "## Must and wish", "## Copper", "## Parts, pins, nets"):
        assert text in one and text in two


def test_the_board_with_nothing_finished_is_said_to_have_none(tmp_path, finished):
    text = given("qrp-swr-meter-R", tmp_path, finished)["free"]["TASK.md"].decode()
    assert "There is no finished board of this circuit" in text and "before.kicad_pcb" not in text
    rules = json.loads((tmp_path / "free" / "start.kicad_pro").read_text())
    held = rules["board"]["design_settings"]["rules"]
    assert (held["min_track_width"], held["min_clearance"]) == (0.375, 0.375)


def test_the_start_is_the_old_board_with_the_new_outline(finished):
    was, now = (parse((finished / f"{n}.kicad_pcb").read_text()) for n in ("before", "start"))
    assert not bench._moved(now, "fan-H2") and bench._moved(was, "fan-H2")
    assert circuit(now) == json.loads((bench.source("fan-H2") / "circuit.json").read_text())
    refs = {p["ref"] for p in circuit(now)["parts"]}
    same = bench.differences(was, now, refs, shifted=False)
    assert (same["moved"], same["track"], same["vias"]) == ([], 0, 0)


@pytest.mark.parametrize(("task", "arm", "layout"), [
    ("fan-H2", "pkidl", True), ("fan-H2", "words", True), ("motor-driver", "source", False),
    ("fan-H2", "source", False), ("qrp-swr-meter-R", "free", True),
    ("motor-driver", "needs", False), ("usb-parallel-revised", "needs", True)])  # fmt: skip
def test_no_other_arm_does_these_and_these_arms_no_other(tmp_path, finished, task, arm, layout):
    with pytest.raises(ValueError):
        bench.prepare(task, arm, tmp_path / "work", finished if layout else None)


# The compiler


def image(to: Path, stage: str = "pkidl AS source") -> Path:
    """The folder that a container's compiler is in, by the lines that copy it there."""
    text = (BENCH / "Containerfile").read_text().replace("\\\n", " ")
    said = text.partition(f"FROM {stage}\n")[2].partition("\nFROM ")[0]
    to.mkdir()
    for line in re.findall(r"^COPY (.+)$", said, re.M):
        *froms, there = line.split()
        assert there.startswith("/opt/compile/")
        into = to / there.removeprefix("/opt/compile/")
        for one in froms:
            if (ROOT / one).is_dir():
                shutil.copytree(ROOT / one, into)
                continue
            into.mkdir(exist_ok=True)
            for file in ROOT.glob(one):
                shutil.copy(file, into)
    return to


def run(at: Path, work: Path, tmp: Path, *args: str, **env: str) -> subprocess.CompletedProcess:
    """The compiler in a clean environment: numpy, shapely and pkidl, and nothing else of here.
    Where it has a pkidl of its own there is no other."""
    packages = tmp / "packages"
    if not packages.exists():
        packages.mkdir()
        for name in ("numpy", "shapely"):
            home = Path(str(importlib.import_module(name).__file__)).parent
            for one in home.parent.glob(f"{name}*"):
                (packages / one.name).symlink_to(one)
        if not (at / "pkidl").exists():
            shutil.copytree(ROOT / "src" / "pkidl", packages / "pkidl")
    env = {"PYTHONPATH": str(packages), "TMPDIR": str(tmp), "KICAD_CLI": "none", **env}
    return subprocess.run([sys.executable, "-S", at / "compiler.py", *args], cwd=work, env=env,
                          text=True, capture_output=True)  # fmt: skip


@pytest.fixture
def box(tmp_path) -> tuple[Path, Path]:
    work = tmp_path / "boxed"
    shutil.copytree(SMALL, work)
    return image(tmp_path / "source"), work


def test_the_compilers_container_has_what_it_runs_on_and_no_more(tmp_path):
    has = {p.stem for p in image(tmp_path / "compile").iterdir()}
    needs, todo = set(), ["floorplan"]
    while todo:
        needs.add(name := todo.pop())
        found = re.findall(r"^(?:from|import) (\w+)", (SOLVER / f"{name}.py").read_text(), re.M)
        todo += [m for m in found if (SOLVER / f"{m}.py").is_file() and m not in needs]
    assert has == {*needs, "strength", "compiler"} == {p.stem for p in runner.SOLVER} | {"compiler"}
    # The other has the same, file for file, with what reads a list, and the library beside it.
    other = image(tmp_path / "other", "free AS needs")
    same = {p.name: p.read_bytes() for p in (tmp_path / "compile").iterdir()}
    assert {p.name for p in other.iterdir()} == {*same, "needs.py", "pkidl"}
    assert all((other / name).read_bytes() == text for name, text in same.items())
    library = {p: t for p, t in files(ROOT / "src" / "pkidl").items() if "__pycache__" not in p}
    assert files(other / "pkidl") == library


@pytest.fixture
def lists(tmp_path) -> tuple[Path, Path]:
    work = tmp_path / "work"
    shutil.copytree(SMALL, work)
    return image(tmp_path / "compile", "free AS needs"), work


def test_a_list_of_needs_is_compiled_by_the_same_compiler(lists, tmp_path):
    at, work = lists
    done = run(at, work, tmp_path, "needs.toml", "--places", "-o", "places.kicad_pcb")
    assert done.returncode == 0, done.stdout + done.stderr
    assert "Places for 8 parts. Of " in done.stdout and "0 wishes were given up" in done.stdout
    made = parse((work / "places.kicad_pcb").read_text())
    assert len(find_all(made, "footprint")) == 8 and not find_all(made, "segment")
    assert {"+", "LAMP"} <= {t[1] for t in find_all(made, "gr_text")}
    was = (work / "needs.toml").read_text()
    (work / "needs.toml").write_text(was.replace('at = "left"', 'to = "left"'))
    done = run(at, work, tmp_path, "needs.toml", "--places")
    assert done.returncode == 1
    assert "NO BOARD: the list of needs cannot be read." in done.stdout
    assert "needs.toml:4: [edge] has no to" in done.stdout and "Traceback" not in done.stdout
    far = was.replace("by = 0.5", "by = 15")  # of a board 28 by 20
    (work / "needs.toml").write_text(far)
    done = run(at, work, tmp_path, "needs.toml", "--places")
    line = far[: far.index("[[apart]]")].count("\n") + 1
    assert done.returncode == 1 and "NO BOARD: there is no place for every part." in done.stdout
    assert f"needs.toml:{line}" in done.stdout


def test_each_container_takes_its_own_form_and_not_the_other(box, lists, tmp_path):
    (one, work), (two, _) = box, lists
    for folder, takes, other in ((one, "board.py", "needs.toml"), (two, "needs.toml", "board.py")):
        done = run(folder, work, tmp_path, other, "--places")
        assert done.returncode == 2 and "what is compiled here ends in" in done.stderr
        assert run(folder, work, tmp_path, takes).returncode == 2  # for want of -o


def test_it_finds_places_and_says_what_was_given_up(box, tmp_path):
    at, work = box
    done = run(at, work, tmp_path, "board.py", "--places")
    assert done.returncode == 0, done.stdout + done.stderr
    assert "Places for 8 parts. Of 10 things asked, 0 wishes were given up." in done.stdout
    text = (work / "board.py").read_text()
    # A wish that has no room is given up, and told with its line.
    (work / "board.py").write_text(
        text.replace("within=5 * mm)", "within=0.1 * mm, at_least=9 * mm)")
    )
    done = run(at, work, tmp_path, "board.py", "--places")
    line = next(i for i, a in enumerate(text.splitlines(), 1) if "within=5" in a)
    assert "NO BOARD" in done.stdout or f"board.py:{line}" in done.stdout
    # A must that has none is no board.
    far = text.replace("against=Edge.LEFT, facing=Edge.TOP), ", "at=(90 * mm, 5 * mm)), ").replace(
        '"against", "facing")', '"at")', 1)  # fmt: skip
    (work / "board.py").write_text(far)
    done = run(at, work, tmp_path, "board.py", "--places")
    assert done.returncode == 1 and "NO BOARD: there is no place for every part." in done.stdout
    assert "J1" in done.stdout


def test_a_source_that_does_not_run_is_told_from_its_own_line(box, tmp_path):
    at, work = box
    (work / "board.py").write_text("from pkidl import Board\n\nboard = Board.from_inputs(5)\n")
    done = run(at, work, tmp_path, "board.py", "-o", "finished.kicad_pcb")
    assert done.returncode == 1 and "NO BOARD: the board file did not run" in done.stdout
    assert 'board.py", line 3' in done.stdout and "compiler.py" not in done.stdout
    (work / "board.py").write_text("x = 1\n")
    assert "has no `board`" in run(at, work, tmp_path, "board.py", "--places").stdout
    assert run(at, work, tmp_path, "board.py").returncode == 2
    assert run(at, work, tmp_path, "none.py", "--places").returncode == 2


def test_the_places_are_drawn_and_an_old_board_is_not_left(box, tmp_path):
    at, work = box
    for name in ("places.kicad_pcb", "places.compiled.json"):
        (work / name).write_text("old")
    (work / "helper.py").write_text("NAME = 'LAMP'\n")
    text = (work / "board.py").read_text()
    (work / "board.py").write_text(
        text.replace('"LAMP")', "NAME)").replace(
            "from pkidl", "from helper import NAME\nfrom pkidl"
        )
    )
    done = run(at, work, tmp_path, "board.py", "--places", "-o", "places.kicad_pcb")
    assert done.returncode == 0, done.stdout + done.stderr
    made = parse((work / "places.kicad_pcb").read_text())
    assert not find_all(made, "segment") and len(find_all(made, "footprint")) == 8
    assert "LAMP" in [t[1] for t in find_all(made, "gr_text")]
    assert not (work / "places.compiled.json").exists()
    (work / "board.py").write_text("board = 0 / 0")
    run(at, work, tmp_path, "board.py", "-o", "places.kicad_pcb")
    assert not (work / "places.kicad_pcb").exists()


def fake(router: Path, text: str) -> str:
    router.write_text(f"#!/bin/sh\n{text}\n")
    router.chmod(0o755)
    return str(router)


def test_a_compile_whose_time_runs_out_ends_the_router_and_says_so(box, tmp_path):
    at, work = box
    pid = tmp_path / "pid"
    slow = fake(tmp_path / "slow", f"echo $$ > {pid}; exec sleep 600")
    text = (at / "compiler.py").read_text()
    (at / "compiler.py").write_text(text.replace("LIMIT = 900 ", "LIMIT = 12 "))
    done = run(at, work, tmp_path, "board.py", "-o", "finished.kicad_pcb", FREEROUTING=slow,
               PATH="/usr/bin:/bin")  # fmt: skip
    assert done.returncode == 1 and not (work / "finished.kicad_pcb").exists(), done.stdout
    assert "NO BOARD. The time ran out" in done.stdout
    assert "The router was given 1 floorplans and finished none." in done.stdout
    with pytest.raises(ProcessLookupError):
        importlib.import_module("os").kill(int(pid.read_text()), 0)


@pytest.fixture(scope="module", params=["board.py", "needs.toml"])
def compiled(request, tmp_path_factory) -> Path:
    """The small source compiled, and the small list, where the router is."""
    try:
        router_command()
    except RouterError as e:
        pytest.skip(str(e))
    out = tmp_path_factory.mktemp("compiled")
    shutil.copytree(SMALL, out, dirs_exist_ok=True)
    (out / ("needs.toml" if request.param == "board.py" else "board.py")).unlink()
    cmd = [sys.executable, BENCH / "compiler.py", request.param, "-o", "finished.kicad_pcb"]
    done = subprocess.run(cmd, cwd=out, capture_output=True, text=True)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "KiCad is not here" in done.stdout and "finished.kicad_pcb is written" in done.stdout
    return out


def handed(at: Path) -> str:
    return next(name for name in bench.COMPILED.values() if (at / name).exists())


@pytest.mark.slow
def test_the_same_source_gives_the_same_board(compiled, tmp_path):
    assert json.loads((compiled / "finished.compiled.json").read_text()) == {"best": 1}
    assert "built" not in (compiled / "finished.kicad_pro").read_text()
    again = subprocess.run([sys.executable, BENCH / "compiler.py", handed(compiled), "-o",
                            tmp_path / "again.kicad_pcb", "--again", "finished.compiled.json"],
                           cwd=compiled, env={**importlib.import_module("os").environ,
                                              "PYTHONHASHSEED": "77"})  # fmt: skip
    assert again.returncode == 0
    a, b = compiled / "finished.kicad_pcb", tmp_path / "again.kicad_pcb"
    assert a.read_bytes() == b.read_bytes()


@pytest.mark.slow
def test_a_board_is_held_beside_what_its_source_compiles_to(compiled, tmp_path, monkeypatch):
    monkeypatch.setattr(bench, "source", lambda _: SMALL)
    monkeypatch.setattr(bench, "drc", lambda *_, **__: CLEAN)
    monkeypatch.setitem(bench.TASKS, "small", {
        "rules": {"track": 0.25, "clearance": 0.2, "edge": 0.5}, "brief": "",
        "power": [{"stops": ["J1", "VIN", "J2"], "amps": 1}]})  # fmt: skip
    work, name = tmp_path / "work", handed(compiled)
    shutil.copytree(compiled, work)

    def said(change=lambda _: None) -> dict:
        board = parse((compiled / "finished.kicad_pcb").read_text())
        change(board)
        (work / "finished.kicad_pcb").write_text(dumps(board))
        return bench.check("small", work / "finished.kicad_pcb", tmp_path / "check",
                           by=work / name)  # fmt: skip

    same = {"same": True, "parts": [], "track": 0, "vias": 0, "zones": 0}
    # The inputs are the task's: one that was changed beside the source is not read.
    (work / "mechanical.json").write_text("{}")
    found = said()
    assert found["passes"] and found["rebuilt"] == same, found
    shutil.copy(SMALL / "mechanical.json", work)
    found = said()
    if name == "board.py":
        assert found["language"]["parts"] == 8 and found["language"]["at_a_point"] == 0
    else:
        assert found["needs"]["edge"] == 3 and "language" not in found

    def nudged(board: Node) -> None:
        at(part(board, "C1"), "at")[1] = num(110)

    assert said(nudged)["rebuilt"] == {**same, "same": False, "parts": ["C1"]}
    assert not said(lambda b: b.remove(find(b, "segment")))["rebuilt"]["same"]
    (work / name).write_text("board = 0 / 0")
    found = said()["rebuilt"]
    assert not found["same"]
    assert ("ZeroDivisionError" if name == "board.py" else "cannot be read") in found["why"]
    (work / name).unlink()
    assert said()["rebuilt"] == {"same": False, "why": f"there is no {name}"}


def test_the_guides_source_is_the_one_its_container_is_tried_on():
    guide = (BENCH / "source-guide.md").read_text()
    said = re.search(r"```python\n(.*?)```", guide, re.S)
    assert said is not None and said[1] == (SMALL / "board.py").read_text()
    for name in re.findall(r"board\.(\w+)\(", guide):
        assert callable(getattr(bench.Board, name)), name


# What was handed in


def test_the_list_is_looked_at_whether_or_not_the_board_passes(finished, tmp_path, monkeypatch):
    monkeypatch.setattr(bench, "drc", lambda *_, **__: CLEAN)
    monkeypatch.setattr(bench, "power", lambda *_: [])
    found = bench.check("fan-H2", finished / "start.kicad_pcb", tmp_path / "check")
    points = {p["id"]: p["by"] for p in bench.TASKS["fan-H2"]["points"]}
    assert found["list"].keys() == points.keys() and not found["passes"]
    assert any("off" in why or "outside the outline" in why for why in found["fails"])
    assert found["list"]["reach"] == {"so": None}
    row = runner.row({"ending": "ended"}, found)
    assert row["list"]["reach"] is None and "names" in row["missed"]
    assert "reach" not in row["missed"]
    none = bench.check("fan-H2", tmp_path / "none.kicad_pcb", tmp_path / "check")
    assert none["fails"] == ["no board was written"] and "list" not in none


def test_the_pictures_of_three_boards_have_three_letters(tmp_path, monkeypatch):
    monkeypatch.setattr(bench, "kicad_command", lambda: ["kicad-cli"])
    monkeypatch.setattr(bench.subprocess, "run", lambda *_, **__: None)
    bench.views("fan-H2", [tmp_path / f"{arm}.kicad_pcb" for arm in THREE], tmp_path / "views")
    look = (tmp_path / "views" / "look.md").read_text()
    assert "| A | B | C |" in look and not re.search(r"free|source|needs", look)


def test_the_pictures_say_nothing_of_whose_a_board_is(tmp_path, monkeypatch):
    ran = []
    monkeypatch.setattr(bench, "kicad_command", lambda: ["kicad-cli"])
    monkeypatch.setattr(bench.subprocess, "run", lambda cmd, **_: ran.append(cmd))
    boards = [tmp_path / f"{arm}.kicad_pcb" for arm in ("free", "source")]
    bench.views("fan-H2", boards, tmp_path / "views")
    assert sorted(p.name for p in (tmp_path / "views").iterdir()) == ["A", "B", "brief.md",
                                                                      "look.md"]  # fmt: skip
    assert {Path(cmd[cmd.index("-o") + 1]).name for cmd in ran} == {*bench.VIEWS, *bench.PRINTED}
    look = (tmp_path / "views" / "look.md").read_text()
    said = [p["say"] for p in bench.TASKS["fan-H2"]["points"] if p["by"] == "eye"]
    assert all(one in look for one in said) and "| A | B |" in look
    for name in ("look.md", "brief.md"):
        text = (tmp_path / "views" / name).read_text()
        assert not re.search(r"free|source|pkidl", text)
    assert "43.2 mm wide" in (tmp_path / "views" / "brief.md").read_text()


def test_a_start_is_what_the_source_compiles_to_for_the_board_it_was(tmp_path, monkeypatch):
    def compiled(file, inputs, out, **how):
        assert files(inputs)["mechanical.json"] == (
            bench.source("fan-H2-before") / "mechanical.json").read_bytes()  # fmt: skip
        assert file.read_text() == (SOLVER / "sources" / "fan.py").read_text()
        out.mkdir()
        if how["limit"] <= compiler.LIMIT or fails:
            return {"best": 0, "done": True, "problems": ["no place for U1"]}
        shutil.copy(bench.source("fan-H2-before") / "reference.kicad_pcb", out / "built.kicad_pcb")
        (out / "built.kicad_pro").write_text('{"meta": {"filename": "built.kicad_pro"}}')
        (out / "built.kicad_dru").write_text("(version 1)\n# pkidl's build writes this file\n")
        return {"best": 1, "done": True}

    monkeypatch.setattr(bench.compiler, "run", compiled)
    monkeypatch.setattr(bench, "drc", lambda *_, **__: CLEAN)
    checks = []
    monkeypatch.setattr(bench, "check", lambda task, *_: checks.append(task) or {
        "passes": True, "thin": []})  # fmt: skip
    fails = False
    bench.build("fan-H2", tmp_path / "out")
    assert checks == ["fan-H2-before"]  # by the gates of the board it was
    made = files(tmp_path / "out")
    assert {f"{n}.{k}" for n in ("before", "start") for k in (
        "kicad_pcb", "kicad_pro", "kicad_dru")} <= made.keys()  # fmt: skip
    assert "board.py" not in made and b"pkidl" not in made["before.kicad_dru"]
    assert b"start.kicad_pro" in made["start.kicad_pro"]
    bench.prepare("fan-H2", "free", tmp_path / "work", tmp_path / "out")
    fails = True
    with pytest.raises(SystemExit, match="no place for U1"):
        bench.build("fan-H2", tmp_path / "none")


# The run


ASK = ("--arms", "source,free", "--batch", "retarget")


def test_six_boards_by_two_arms_and_the_pilot_by_its_name(stub):  # noqa: F811
    code, asked = stub.run("retarget", *ASK)
    log = (stub.at / "retarget" / "log.txt").read_text()
    assert code == 0, log
    assert asked.count("agent") == 12
    built = [a.split()[1] for a in asked if a.startswith("build")]
    assert built == [t for t in SIX if t != "qrp-swr-meter-R"]
    for line in asked:
        verb, task, *_ = f"{line} ".split(" ")
        if verb == "check":
            assert "--start" not in line and "--file" not in line
            work = f"--by /runs/{task}-source-1/work/board.py"
            assert (work in line) == (f"{task}-source-1/check" in line)
        if verb == "views":  # the board it was would say whose the one like it is
            assert "--start" not in line
    assert sum(a.startswith("views") for a in asked) == 6
    rows = stub.rows()
    assert {(r["task"], r["arm"]) for r in rows} == {
        (t, a) for t in SIX for a in ("source", "free")
    }
    assert all(sorted(r["order"] for r in rows if r["task"] == t) == [1, 2] for t in SIX)
    assert not any("plan" in r for r in rows)
    ran = (stub.at / "ran").read_text()
    assert "--target source -t board-bench-source" in ran and "bench-words" not in ran
    assert ran.index("compile board.py -o") < ran.index("claude -p Read TASK.md")
    assert "small-source:/small:ro board-bench-source bash" in ran
    assert re.search(
        rf"source-1/work:/work .* board-bench-source timeout {runner.LIMIT} claude", ran
    )
    assert stub.run("retarget", *ASK) == (0, [])
    code, asked = stub.run("fan-H2", "--arms", "source,free", "--batch", "pilot")
    assert code == 0 and asked.count("agent") == 2


def test_three_arms_and_each_hands_in_its_own(stub):  # noqa: F811
    code, asked = stub.run("retarget", "--arms", "source,needs,free", "--batch", "retarget")
    assert code == 0, (stub.at / "retarget" / "log.txt").read_text()
    assert asked.count("agent") == 18
    by = {f"{t}-{a}-1": f"--by /runs/{t}-{a}-1/work/{name}" for t in SIX
          for a, name in bench.COMPILED.items()}  # fmt: skip
    for line in (a for a in asked if a.startswith("check")):
        found = next(at for at in [*by, *(f"{t}-free-1" for t in SIX)] if f"{at}/check" in line)
        assert ("--by" in line) == (found in by) and by.get(found, "") in line
    rows = stub.rows()
    assert {(r["task"], r["arm"]) for r in rows} == {(t, a) for t in SIX for a in THREE}
    assert all(sorted(r["order"] for r in rows if r["task"] == t) == [1, 2, 3] for t in SIX)
    ran = (stub.at / "ran").read_text()
    assert "--target needs -t board-bench-needs" in ran
    # Each is tried on its own form, and has to refuse the other's.
    for mine, other in (("board.py", "needs.toml"), ("needs.toml", "board.py")):
        assert f"compile {mine} -o" in ran and f"! compile {other} --places || exit 1" in ran
    assert "small-source:/small:ro board-bench-needs bash" in ran
    assert re.search(rf"needs-1/work:/work .* board-bench-needs timeout {runner.LIMIT} claude", ran)
    # The third arm is added to a batch that had two, and what was run is not run again.
    code, asked = stub.run("usb2serial-S", *ASK[:1], "source,free", "--batch", "later")
    assert code == 0 and asked.count("agent") == 2
    code, asked = stub.run("usb2serial-S", *ASK[:1], "source,needs,free", "--batch", "later")
    assert code == 0 and asked.count("agent") == 1


def test_a_list_that_was_stopped_is_run_again(stub):  # noqa: F811
    stub.write(attempt=AGENT + '\n{"type": "result", "is_error": true, "result": "Overloaded"}')
    ask = ("fan-H2", "--arms", "needs", "--batch", "pilot")
    assert stub.run(*ask)[0] == 1 and stub.rows() == []
    assert [(r["void"], r["arm"]) for r in stub.rows(void=True)] == [("service", "needs")]
    stub.write(attempt=AGENT + "\n" + END)
    code, asked = stub.run(*ask)
    assert code == 0 and asked.count("agent") == 1
    assert stub.run(*ask) == (0, [])


def test_it_carries_on_where_it_was_stopped(stub):  # noqa: F811
    stub.write(attempt=AGENT + '\n{"type": "result", "is_error": true, "result": "Overloaded"}')
    assert stub.run("usb2serial-S", *ASK)[0] == 1
    assert [r["void"] for r in stub.rows(void=True)] == ["service"] and stub.rows() == []
    stub.write(attempt=AGENT + "\n" + END)
    code, asked = stub.run("usb2serial-S", *ASK)
    assert code == 0 and asked.count("agent") == 2
    assert not any(a.startswith("build") for a in asked)  # the board it was is kept


def test_nothing_runs_from_an_old_board_that_does_not_pass(stub):  # noqa: F811
    stub.write(unfit="SparkFun-H2")
    code, asked = stub.run("retarget", *ASK)
    assert code == 1 and "agent" not in asked
    assert "the board SparkFun-H2 starts from" in (stub.at / "retarget" / "log.txt").read_text()


@pytest.mark.parametrize("asked", [
    ["retarget"], ["fan-H2", "--arms", "pkidl"], ["motor-driver", "--arms", "source"],
    ["retarget", "motor-driver", "--arms", "free"], ["fan-H2-before", "--arms", "free"],
    ["motor-driver", "--arms", "needs"], ["revisions", "--arms", "needs,free"],
    ["fan-H2", "--arms", "needs,words"],
])  # fmt: skip
def test_what_these_arms_do_not_do_is_refused(stub, asked):  # noqa: F811
    assert stub.run(*asked) == (2, []) and (stub.at / "ran").read_text() == ""


def test_what_makes_and_scores_these_is_in_their_fingerprints(stub, monkeypatch):  # noqa: F811
    was = {task: runner.scorer(task) for task in ("fan-H2", "motor-driver")}
    laid = runner.laid_out("fan-H2")
    here = stub.at / "repo"
    (here / "bench").mkdir(parents=True)
    for name in ("bench", "points", "wanted", "targets", "compiler"):
        shutil.copy(BENCH / f"{name}.py", here / "bench")
    monkeypatch.setattr(runner, "ROOT", here)
    assert runner.scorer("fan-H2") == was["fan-H2"]
    (here / "bench" / "wanted.py").write_text("another")
    assert runner.scorer("fan-H2") != was["fan-H2"]
    assert runner.scorer("motor-driver") == was["motor-driver"]
    changed = copy.deepcopy(bench.TASKS["fan-H2"])
    monkeypatch.setitem(runner.TASKS, "fan-H2", {**changed, "source": "rxadc"})
    assert runner.laid_out("fan-H2") != laid
