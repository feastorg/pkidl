"""The floorplan solver of ``experiments/floorplan``, on small boards made here: no router and
no KiCad."""

import importlib
import sys
from pathlib import Path

import pytest

from pkidl import Board, Edge, mm
from pkidl.circuit import Circuit
from pkidl.intent import canonical
from pkidl.sexpr import parse

sys.path.insert(0, str(Path(__file__).parents[1] / "experiments" / "floorplan"))
floor, floorplan, strength = (
    importlib.import_module(n) for n in ("floor", "floorplan", "strength")
)
must = strength.must
STEPS = 400


def _box(name: str, w: float, h: float, *pads: str):
    return parse(
        f'(footprint "{name}" (layer "F.Cu") (property "Reference" "REF**" (at 0 0) '
        f'(layer "F.SilkS")) (fp_rect (start {-w / 2} {-h / 2}) (end {w / 2} {h / 2}) '
        f'(stroke (width 0.05) (type solid)) (fill no) (layer "F.CrtYd")) {" ".join(pads)})'
    )


def _pad(n: int, x: float, y: float = 0) -> str:
    return f'(pad "{n}" smd rect (at {x} {y}) (size 0.6 0.8) (layers "F.Cu"))'


LIBRARY = {
    "X:R": _box("R", 3, 1.6, _pad(1, -1), _pad(2, 1)),
    "X:J": _box("J", 8, 4, _pad(1, -3), _pad(2, 3)),
    "X:U": _box("U", 6, 6, _pad(1, -2.5, -2), _pad(2, 2.5, -2), _pad(3, -2.5, 2), _pad(4, 2.5, 2)),
}


def board(wide: float, high: float, parts: dict[str, tuple[str, dict[str, str]]]) -> Board:
    data = [{"ref": r, "value": "", "footprint": f, "pads": p} for r, (f, p) in parts.items()]
    nets = sorted({net for _, p in parts.values() for net in p.values()})
    out = Board(circuit=Circuit({"parts": data, "nets": nets}), library=dict(LIBRARY),
                extent=(0.0, 0.0, wide, high))  # fmt: skip
    out.rules(track=0.2 * mm, clearance=0.2 * mm)
    return out


def corner(b: Board, plan, ref: str) -> tuple[float, float, float, float]:
    k = floor.prepared(b, canonical(b.statements()))
    k.poses = dict(plan.solution.poses)
    x0, y0, x1, y1 = k._box(ref)
    return x0 / 1e6, y0 / 1e6, x1 / 1e6, y1 / 1e6


TWO = {"J1": ("X:J", {"1": "A", "2": "B"}), "J2": ("X:J", {"1": "A", "2": "C"})}


def searched(b: Board, steps: int = STEPS):
    return floorplan.Planner(b, steps).plan()


def test_a_part_against_an_edge_slides_along_it() -> None:
    b = board(18, 14, TWO)
    j1, j2 = b.parts("J1", "J2")
    b.place(j1, against=Edge.TOP, along=0.25, facing=Edge.TOP)
    b.place(j2, against=Edge.TOP, facing=Edge.TOP)  # pkidl centres it, and it is on J1 there
    assert not b.solve().ok
    plan = floorplan.solve(b, STEPS)
    assert plan.ok and not plan.given
    assert corner(b, plan, "J2")[1] == pytest.approx(corner(b, plan, "J1")[1])


def test_a_wish_gives_way_by_as_little_as_will_do_and_is_told_with_its_line() -> None:
    b = board(20, 10, TWO)
    j1, j2 = b.parts("J1", "J2")
    b.place(j1, at=(5 * mm, 5 * mm), facing=Edge.TOP)
    b.place(j2, at=(17 * mm, 5 * mm), facing=Edge.TOP)  # a millimetre past the right edge
    plan = searched(b)
    assert plan.ok
    (given,) = plan.given
    assert given.refs == ("J2",) and given.short == pytest.approx(1, abs=0.02)
    assert given.line.startswith("test_floorplan.py:") and "left of there" in given.got


def test_what_is_must_stays_and_the_other_gives_way() -> None:
    for firm, loose in (("J1", "J2"), ("J2", "J1")):
        b = board(30, 10, TWO)
        for ref in ("J1", "J2"):
            said = b.place(b[ref], at=(10 * mm, 5 * mm) if ref == "J1" else (15 * mm, 5 * mm),
                           facing=Edge.TOP)  # fmt: skip
            if ref == firm:
                must(said, "at")
        plan = searched(b)
        assert plan.ok and {r for g in plan.given for r in g.refs} == {loose}


def test_musts_that_clash_are_told_and_no_others() -> None:
    b = board(14, 20, {**TWO, "R1": ("X:R", {"1": "A", "2": "B"})})
    j1, j2, r1 = b.parts("J1", "J2", "R1")
    must(b.place(j1, against=Edge.TOP, facing=Edge.TOP), "against", "facing")
    must(b.place(j2, against=Edge.TOP, facing=Edge.TOP), "against", "facing")
    b.place(r1, near=j1.pin(1), within=6 * mm)
    plan = searched(b)
    assert not plan.ok
    (problem,) = plan.solution.problems
    assert set(problem.parts) == {"J1", "J2"}
    assert "within=6 mm" not in str(problem) and str(problem).count("test_floorplan.py:") >= 2


def test_a_part_goes_as_near_the_pin_it_serves_as_is_said_whatever_gives_way() -> None:
    parts = {"U1": ("X:U", {"1": "A", "2": "B", "3": "C", "4": "D"}), "J1": TWO["J1"],
             "R1": ("X:R", {"1": "A", "2": "B"})}  # fmt: skip
    b = board(16, 12, parts)
    u, j, r = b.parts("U1", "J1", "R1")
    b.place(u, at=(3.1 * mm, 5 * mm), facing=Edge.TOP)
    b.place(j, at=(4.1 * mm, 9.9 * mm), facing=Edge.TOP)
    b.place(r, near=u.pin(1), within=2 * mm)
    plan = searched(b)
    assert plan.ok and all(g.refs != ("R1", "U1") for g in plan.given)


def test_what_serves_a_pin_is_must_by_itself() -> None:
    b = board(16, 12, {**TWO, "R1": ("X:R", {"1": "A", "2": "D"})})
    j1, j2, r1 = b.parts("J1", "J2", "R1")
    firm = strength.firm
    assert "near" in firm(b.circuit, b.place(r1, near=j1.pin(1), within=2 * mm))
    assert "near" not in firm(b.circuit, b.place(r1, near=j1.pin(2), within=2 * mm))  # not its net
    assert "near" not in firm(b.circuit, b.place(r1, near=j1, within=3 * mm))
    b.annotate(j2, sides={"mouth": Edge.TOP})
    assert {"against", "facing"} <= firm(b.circuit, b.place(j2, against=Edge.LEFT, outward="mouth"))
    with pytest.raises(ValueError):
        must(b.place(j2, against=Edge.LEFT), "nearness")


def test_a_point_held_to_another_part_moves_with_it() -> None:
    b = board(20, 10, TWO)
    j1, j2 = b.parts("J1", "J2")
    b.place(j1, at=(6 * mm, 5 * mm), facing=Edge.TOP)
    must(b.place(j2, at=(16 * mm, 5 * mm), facing=Edge.TOP), "at", to=j1)
    b2 = board(19, 10, TWO)
    j1, j2 = b2.parts("J1", "J2")
    b2.place(j1, at=(6 * mm, 5 * mm), facing=Edge.TOP)
    must(b2.place(j2, at=(16 * mm, 5 * mm), facing=Edge.TOP), "at", to=j1)
    for one in (b, b2):
        poses = searched(one).solution.poses
        assert (poses["J2"].x.nm - poses["J1"].x.nm, poses["J2"].y.nm - poses["J1"].y.nm) == (
            10_000_000, 0)  # fmt: skip


def test_a_row_too_long_for_its_edge_stands_on_end_or_closes_up() -> None:
    parts = {f"J{n}": ("X:J", {"1": f"A{n}", "2": "B"}) for n in range(1, 5)}
    b = board(24, 14, parts)
    b.row(b.parts("J1..J4"), along=Edge.TOP)
    assert not b.solve().ok
    plan = searched(b)
    assert plan.ok and all(g.line for g in plan.given)
    boxes = [corner(b, plan, f"J{n}") for n in range(1, 5)]
    assert all(one[2] <= two[0] + 1e-6 for one, two in zip(boxes, boxes[1:], strict=False))


def test_the_same_source_gives_the_same_places() -> None:
    def places():
        b = board(18, 12, {**TWO, "R1": ("X:R", {"1": "A", "2": "B"})})
        j1, j2, r1 = b.parts("J1", "J2", "R1")
        b.place(j1, at=(9 * mm, 6 * mm))
        b.place(j2, at=(9 * mm, 6 * mm))
        b.place(r1, near=j1, within=5 * mm)
        return searched(b)

    one, two = places(), places()
    assert one.solution.poses == two.solution.poses and one.given == two.given


def test_pkidl_judges_every_place() -> None:
    b = board(18, 12, TWO)
    j1, j2 = b.parts("J1", "J2")
    b.place(j1, at=(9 * mm, 6 * mm))
    b.place(j2, at=(9 * mm, 6 * mm))
    planner = floorplan.Planner(b, STEPS)
    assert planner.floor is not None
    on_top = {"J1": (9_000_000, 6_000_000, 0), "J2": (9_000_000, 6_000_000, 0)}
    assert planner.floor.clashes(on_top) == [("J1", "J2")]
    assert not floorplan._solution(planner.floor, on_top, []).ok


def test_the_marked_sources_differ_from_the_corpus_by_marks_alone() -> None:
    """Every line but the import and ``must()`` is as it was: the marks taken off, the two read
    alike, but for where a call is broken into lines."""
    import ast

    class Bare(ast.NodeTransformer):
        def visit_Call(self, node: ast.Call) -> ast.AST:
            self.generic_visit(node)
            named = isinstance(node.func, ast.Name) and node.func.id == "must"
            return node.args[0] if named else node

        def visit_ImportFrom(self, node: ast.ImportFrom) -> ast.AST | None:
            return None if node.module == "strength" else node

    root = Path(__file__).parents[1]
    new = {"usb2serial", "qrp-swr-meter", "rxadc"}  # written here, for boards that had none
    folder = root / "experiments" / "floorplan" / "sources"
    sources = sorted(f for f in folder.glob("*.py") if f.stem not in new)
    assert len(sources) == 10
    for file in sources:
        found = [*root.glob(f"corpus/*/{file.stem}_*/board.py"),
                 *root.glob(f"bench/revisions/{file.stem}-revised/board.py")]  # fmt: skip
        assert len(found) == 1
        bare = Bare().visit(ast.parse(file.read_text()))
        assert ast.dump(bare) == ast.dump(ast.parse(found[0].read_text())), file.stem
