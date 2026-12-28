"""One source for every board: what comes of a circuit, an outline and five rules.

``said(board)`` knows no board. It puts connectors on edges, a capacitor on ground by a chip's
supply pin, a crystal by its chip, every other part by one it shares its smallest net with, and
ground on both faces; the solver of ``experiments/floorplan`` places them and Freerouting routes it.
``run`` does so for each corpus board on its own outline and on larger ones, once as two layers and
once with ground and the supplies taken out of the netlist, as though two more layers were planes
for them. That last is kind to four layers: the vias down to the planes are not made.

Whether all is connected is the router's own word; KiCad has not judged it. Nothing here says that
a connector faces out, that a current has its copper or that a person would accept the board.

    python experiments/limits/generic.py run OUT      # an hour or two; OUT holds the boards
    python experiments/limits/generic.py tell OUT     # writes generic.jsonl beside this
"""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "floorplan"), str(HERE.parent / "retarget")]

from pkidl import Board, Edge, mm  # noqa: E402
from pkidl.route import unrouted  # noqa: E402

CORPUS = HERE.parents[1] / "corpus"
SCALES = (1.0, 1.4)  # of each side, so 1 and 1.96 of the area
LAYERS = ("two", "planes")
AT_ONCE, LIMIT, STEPS = 4, 600, 3000
CONNECTOR = re.compile(r"(J|P|CON|BJ|BT)\d+$")
CRYSTAL = re.compile(r"(X|Y)\d+$")
CHIP = re.compile(r"(U|IC|M|ESP)\d+$")
SUPPLY = re.compile(r"(\+|/?\d+V|/?V(CC|DD|EE|IN|OUT|BUS|BAT|PP)$|/.*PWR$|/?3V3)", re.I)


def ground(nets: dict[str, int]) -> str | None:
    named = [n for n in nets if "GND" in n.upper()]
    return max(named, key=lambda n: nets[n], default=None)


def counted(circuit: dict) -> dict[str, int]:
    out: dict[str, int] = {}
    for part in circuit["parts"]:
        for net in part["pads"].values():
            out[net] = out.get(net, 0) + 1
    return out


def said(board: Board, gnd: str | None, supplies: list[str], circuit: dict) -> None:
    """The five rules. *circuit* is the whole netlist, planes and all."""
    if two := [n for n in supplies if n in circuit["left"]]:
        board.rails(*two)
    if gnd in circuit["left"]:
        board.ground(gnd)
    parts = [p for p in circuit["parts"] if p["ref"] not in board.held]
    x0, y0, x1, y1 = board.extent or (0, 0, 0, 0)
    room = {Edge.LEFT: y1 - y0, Edge.RIGHT: y1 - y0, Edge.TOP: x1 - x0, Edge.BOTTOM: x1 - x0}
    long = {p["ref"]: _long(board, p["footprint"]) for p in parts}
    put: set[str] = set()
    for p in sorted(parts, key=lambda p: (-long[p["ref"]], p["ref"])):
        if CONNECTOR.match(p["ref"]):
            edge = max(room, key=lambda e: room[e])
            if room[edge] > long[p["ref"]] + 4:
                board.place(board[p["ref"]], against=edge)
                put.add(p["ref"])
                room[edge] -= long[p["ref"]] + 2
    chips = [p for p in parts if CHIP.match(p["ref"])]
    served: dict[tuple[str, str], int] = {}
    for p in parts:
        nets = set(p["pads"].values())
        if p["ref"][0] == "C" and len(nets) == 2 and gnd in nets:
            (net,) = nets - {gnd}
        elif CRYSTAL.match(p["ref"]):
            net = next((n for n in p["pads"].values() if n != gnd), None)
        else:
            continue
        pins = [(c["ref"], pin) for c in chips for pin, n in c["pads"].items() if n == net]
        if pins and net in circuit["left"]:
            pin = min(pins, key=lambda at: (served.get(at, 0), pins.index(at)))
            served[pin] = served.get(pin, 0) + 1
            board.place(board[p["ref"]], near=board[pin[0]].pin(pin[1]), within=8 * mm)
            put.add(p["ref"])
    # Outward from the biggest part, each by one already spoken of, on the net of fewest pads.
    nets, rest = counted(circuit), [p for p in parts if p["ref"] not in put]
    rest.sort(key=lambda p: (-len(p["pads"]), p["ref"]))
    if rest and len(rest[0]["pads"]) > 4:
        first = rest.pop(0)["ref"]
        board.place(board[first], centre=True)
        put.add(first)
    pads = {p["ref"]: p["pads"] for p in circuit["parts"]}
    while rest:
        ways = [(nets[net], -len(pads[by]), i, by, pin) for i, p in enumerate(rest)
                for net in set(p["pads"].values()) for by in sorted(put)
                for pin, n in pads[by].items() if n == net]  # fmt: skip
        if not ways:
            board.place(board[rest[0]["ref"]], centre=True)
            put.add(rest.pop(0)["ref"])
            continue
        _, _, i, by, _ = min(ways)
        p = rest.pop(i)  # near a part and not its pin, so that this is a wish and not a must
        board.place(board[p["ref"]], near=board[by], within=10 * mm)
        put.add(p["ref"])
    board.rules(track=0.15 * mm, clearance=0.15 * mm)
    if gnd in circuit["left"]:
        board.pour(gnd, layer="B.Cu")
        board.pour(gnd, layer="F.Cu")
    board.route()


def _long(board: Board, footprint: str) -> float:
    from pkidl.sexpr import find, find_all

    at = [find(p, "at") for p in find_all(board.library[footprint], "pad")]
    xs, ys = [float(a[1]) for a in at if a], [float(a[2]) for a in at if a]
    return max(max(xs) - min(xs), max(ys) - min(ys)) + 2


def larger(mech: dict, scale: float) -> None:
    """The outline *scale* times as wide and high, and each hole as far from its corner as it was.
    One with a notch, which that way does not close, is simply drawn larger, holes' places too."""
    import retarget

    from pkidl.edge import shape

    was = json.loads(json.dumps(mech))
    retarget.scaled(mech, scale, scale)
    try:
        shape(mech["outline"])
        return
    except ValueError:
        mech.update(was)
    for item in mech["outline"]:
        for k in ("start", "mid", "end", "center"):
            if k in item:
                item[k] = [round(v * scale, 6) for v in item[k]]
    retarget._move_holes(mech, lambda at: (at[0] * (scale - 1), at[1] * (scale - 1)))


def one(name: str, scale: float, layers: str, d: Path) -> None:
    import floorplan

    src = next(CORPUS.glob(f"t*/{name}"))
    inputs = d / "inputs"
    shutil.copytree(src / "footprints", inputs / "footprints", dirs_exist_ok=True)
    mech = json.loads((src / "mechanical.json").read_text())
    if scale != 1:
        larger(mech, scale)
    circuit = json.loads((src / "circuit.json").read_text())
    nets = counted(circuit)
    gnd, supplies = ground(nets), [n for n in nets if SUPPLY.match(n) and nets[n] > 2]
    whole = json.loads(json.dumps(circuit))
    if layers == "planes":
        off = {gnd, *supplies}
        circuit["nets"] = [n for n in circuit["nets"] if n not in off]
        for p in circuit["parts"]:
            p["pads"] = {k: n for k, n in p["pads"].items() if n not in off}
    (inputs / "mechanical.json").write_text(json.dumps(mech))
    (inputs / "circuit.json").write_text(json.dumps(circuit))
    board = Board.from_inputs(inputs)
    said(board, gnd, supplies, whole | {"left": set(circuit["nets"])})
    row = {"board": name, "scale": scale, "layers": layers, "parts": len(circuit["parts"])}

    def keep(built, plan, tried) -> None:
        r = built.routed
        out = {"unmade": r.unmade if r else None, "given": len(plan.given), "tried": len(tried),
               "connections": sum(max(len(net.pins()) - 1, 0) for net in board.nets())}  # fmt: skip
        (d / "row.json").write_text(json.dumps(row | out))

    try:
        keep(*floorplan.build(board, d, steps=STEPS, told=keep))
    except Exception as e:
        why = " ".join(getattr(e, "problems", None) or [f"{type(e).__name__}: {e}"])
        (d / "row.json").write_text(json.dumps(row | {"failed": why[:400]}))


def start(job: tuple[str, float, str], out: Path) -> None:
    name, scale, layers = job
    d = out / f"{name}-{scale}-{layers}"
    if (d / "row.json").exists():
        return
    d.mkdir(parents=True, exist_ok=True)
    began = time.monotonic()
    with (d / "log").open("w") as log:
        p = subprocess.Popen([sys.executable, __file__, "one", name, str(scale), layers, str(d)],
                             stdout=log, stderr=subprocess.STDOUT, start_new_session=True,
                             env={**os.environ, "OMP_NUM_THREADS": "1"})  # fmt: skip
        try:
            p.wait(LIMIT)
        except subprocess.TimeoutExpired:
            os.killpg(p.pid, signal.SIGKILL)
            p.wait()
    file = d / "row.json"
    if file.exists():
        row = json.loads(file.read_text())
    else:  # out of time, in the router's tidying up or before it: what it had left by then
        logs = [unrouted(log.read_text()) for log in d.glob("try-*/freerouting*.log")]
        left = [n for n in logs if n is not None]
        row = {"board": name, "scale": scale, "layers": layers, "failed": "no time"}
        row |= {"unmade": min(left), "late": True} if left else {}
    file.write_text(json.dumps(row | {"seconds": round(time.monotonic() - began)}))
    print(file.read_text(), flush=True)


def apart(built: Path, name: str) -> tuple[float, float]:
    """How far the parts of a board on its own outline are from where its designer had them, in
    the middle, and how long its shortest wiring is over the designer's. Of the board as it is and
    turned by half, whichever is nearer."""
    import numpy as np
    from measure import read, tree

    src = next(CORPUS.glob(f"t*/{name}"))
    theirs = {p.ref: p for p in read(src)[0]}
    mine = {p.ref: p for p in read(src, built)[0]}
    x0, y0, x1, y1 = read(src)[1].bounds
    both = sorted(set(theirs) & set(mine))
    a, b = (np.array([side[r].at for r in both]) for side in (theirs, mine))
    off = [np.median(np.hypot(*(a - at).T)) for at in (b, np.array([x0 + x1, y0 + y1]) - b)]
    wires = []
    for side in (mine, theirs):
        pads: dict[str, list] = {}
        for r in both:
            for xy, n in zip(side[r].pads + side[r].at, side[r].nets, strict=True):
                pads.setdefault(n, []).append(xy)
        wires.append(sum(tree(np.array(v)) for v in pads.values()))
    return round(float(min(off)), 1), round(wires[0] / wires[1], 2)


def main() -> None:
    if sys.argv[1] == "one":
        return one(sys.argv[2], float(sys.argv[3]), sys.argv[4], Path(sys.argv[5]))
    out = Path(sys.argv[2])
    names = [p.name for p in sorted(CORPUS.glob("t*/*"))]
    jobs = [(n, s, k) for s in SCALES for k in LAYERS for n in names]
    if sys.argv[1] == "run":
        with ThreadPoolExecutor(AT_ONCE) as pool:
            list(pool.map(lambda job: start(job, out), jobs))
    rows = [json.loads((out / f"{n}-{s}-{k}" / "row.json").read_text()) for n, s, k in jobs]
    for r in rows:
        built = out / f"{r['board']}-{r['scale']}-{r['layers']}" / "built.kicad_pcb"
        if (r["scale"], r["layers"], r.get("unmade")) == (1.0, "two", 0) and built.exists():
            r["apart"], r["wiring"] = apart(built, r["board"])
            print(f"{r['board'][:26]:26} parts {r['apart']} mm from the designer's, wiring "
                  f"{r['wiring']} of it")  # fmt: skip
    (HERE / "generic.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    for s in SCALES:
        for k in LAYERS:
            these = [r for r in rows if (r["scale"], r["layers"]) == (s, k)]
            done = [r["board"][:12] for r in these if r.get("unmade") == 0]
            print(f"{s} {k}: {len(done)} of {len(these)} connected", *done)


if __name__ == "__main__":
    main()
