"""The lettering of a changed board: the names of its parts, and the texts that are on it.

What is written of a label holds. A text by a part that has moved goes along with it, if it is as
near to no other. The name of a part that is new or has moved is placed again, and
so is each name and text that now lies on something of such a part, on a hole or on other lettering.
The rest stays where it was, whether it was well there or not. ``pkidl.silk`` has the rule for
where a name goes.
"""

from __future__ import annotations

import math
from collections.abc import Collection

import numpy as np
from change import Change, Relation
from putin import stands
from shapely.geometry import Polygon

from pkidl import silk
from pkidl.footprint import board_xy
from pkidl.importer import _property
from pkidl.sexpr import Node, find, find_all, num

GAP = 0.2  # millimetres: how far lettering keeps from what is about it
NEAR = 3.0  # millimetres from a part: a text that is its own, if it is by no other
CLOSE = 1.0  # millimetres from its part: a name no further off is taken for that part's
STEP, FAR = 0.25, 8.0  # millimetres: where a label is looked a place for, and how far off
Box = tuple[float, float, float, float]


def lettered(nodes: Node, change: Change, moved: Collection[str], old: Node, inside: Polygon,
             edge: float) -> list[str]:  # fmt: skip
    """Place the lettering of the board *nodes* on which the parts *moved*, new ones among them;
    what there is to tell of it."""
    items = [n for n in nodes if isinstance(n, list)]
    parts = {str(_property(fp, "Reference")): fp for fp in find_all(items, "footprint")}
    texts = [t for t in find_all(items, "gr_text") if _on_silk(t)]
    out, still = [], set(parts) - {*moved}
    for name, (some, _) in change.labels.items():
        things = [t for t in texts if f'"{t[1]}"' == name] if name[0] == '"' else [parts[name]]
        if not things:
            out.append(f"GIVEN UP: label {name}: there is no such text on the board")
        for thing in things:
            still.add(name)
            if not some:
                _hidden(thing)
            elif (why := _said(items, thing, some, parts, inside, edge)) is not None:
                out.append(f"GIVEN UP: label {name}: {'; '.join(r.text for r in some)}: {why}")
                still -= {name} & {*moved}
    _along(texts, parts, moved, old)
    # What lay on nothing of what is new or was moved, and does now.
    new = [parts[r] for r in moved if r in parts]
    vias = {str(find(v, "at")) for v in find_all(old, "via")}
    new += [v for v in find_all(items, "via") if str(find(v, "at")) not in vias]
    there = [*silk._obstacles(new, include_references=False), *silk._via_holes(new)]
    for t in texts:
        if f'"{t[1]}"' in change.labels or not _over(t, there):
            continue
        said = _said(items, t, [], parts, inside, edge)
        out.append(f"the text {t[1]} {'has no room but there' if said else 'is put beside that'}: "
                   "something new is where it was")  # fmt: skip
    lost = {r for r in still if r in parts and r not in change.labels and _over(parts[r], there)}
    # The rule does not keep off the names that stay: they are shown to it as texts.
    stay = [["gr_text", str(prop[2]), ["at", *board_xy(parts[r], *map(float, at[1:3])), *at[3:]],
             *(n for n in prop if isinstance(n, list) and n[0] in ("layer", "effects"))]
            for r in sorted(still - lost) if r in parts and _on_silk(parts[r])
            for prop in [_text(parts[r])] for at in [find(prop, "at")] if at]  # fmt: skip
    gone = silk.place_references([*items, *stay], inside, gap=GAP, edge=edge, legible=True,
                                 keep=frozenset(still - lost))  # fmt: skip
    # One with no room where it is nearest to its own part may still have some close to that.
    for ref, on in sorted(gone.items()):
        layer = find(_text(parts[ref]), "layer")
        assert layer is not None
        layer[1] = f"{on[0]}.SilkS"
        if _said(items, parts[ref], [], parts, inside, edge) is not None:
            layer[1] = on
            out.append(f"the name of {ref} has no room on the silkscreen, and is on {on}")
    return out


def _along(texts: list[Node], parts: dict[str, Node], moved: Collection[str], old: Node) -> None:
    """Move each text of the board that was by a part as that has moved, if it did not turn."""
    was = {str(_property(fp, "Reference")): fp for fp in find_all(old, "footprint")}
    bodies = {r: b for r, fp in was.items() if (b := silk._body(fp)) is not None}
    for t in texts:
        box = _box(t)[1]
        ref = min(bodies, key=lambda r: (silk._off(box, bodies[r]), r), default="")
        if ref not in moved or ref not in parts or silk._off(box, bodies[ref]) > NEAR:
            continue
        a, b, at = (find(n, "at") for n in (was[ref], parts[ref], t))
        assert a is not None and b is not None and at is not None
        if a[3:] == b[3:]:
            at[1:3] = [num(round(float(at[k]) + float(b[k]) - float(a[k]), 6)) for k in (1, 2)]


def _text(thing: Node) -> Node:
    """The text of a part's name, or a text of the board."""
    if thing[0] == "gr_text":
        return thing
    prop = silk.reference(thing)
    assert prop is not None
    return prop


def _on_silk(thing: Node) -> bool:
    layer = find(_text(thing), "layer")
    return layer is not None and str(layer[1]).endswith("SilkS") and not find(_text(thing), "hide")


def _hidden(thing: Node) -> None:
    text = _text(thing)
    layer = find(text, "layer")
    assert layer is not None
    layer[1] = str(layer[1]).replace("SilkS", "Fab")


def _box(thing: Node, at: tuple[float, float] | None = None) -> tuple[str, Box]:
    """The side that the text of *thing* is on, and the room it takes, where it is or *at* a
    place."""
    text = _text(thing)
    here, layer = find(text, "at"), find(text, "layer")
    assert here is not None and layer is not None
    size = find(find(find(text, "effects") or [], "font") or [], "size")
    x, y = float(here[1]), float(here[2])
    at = at or ((x, y) if thing[0] == "gr_text" else board_xy(thing, x, y))
    said = str(text[1] if thing[0] == "gr_text" else text[2])
    angle = float(here[3]) if len(here) > 3 else 0.0
    side, high = str(layer[1])[0], float(size[1]) if size else 1.0
    how = [str(j) for j in (find(find(text, "effects") or [], "justify") or [])[1:]]
    end = next((j for j in how if j in ("left", "right")), "")
    if end:  # its place is that of one of its ends
        return side, silk.line_box(said, at, high, 0.15, angle, end, "mirror" in how)
    return side, silk.multiline_box(said, at, high, 0.15, angle)


def _over(thing: Node, some: list[tuple[str, Box]]) -> bool:
    if not _on_silk(thing):
        return False
    side, box = _box(thing)
    return any(on == side and silk._overlap(box, b) for on, b in some)


def _said(items: list[Node], thing: Node, some: list[Relation], parts: dict[str, Node],
          inside: Polygon, edge: float) -> str | None:  # fmt: skip
    """Put the text of *thing* where *some* has it, or else as near as can be to where it is. If
    there is no such place, why."""
    side, here = _box(thing)
    there = silk._obstacles([i for i in items if i is not thing], include_references=False)
    there += silk._via_holes(items) + [
        _box(fp) for fp in parts.values() if fp is not thing and _on_silk(fp)]  # fmt: skip
    there += [(silk._face(fp), b) for fp in parts.values() if (b := silk._body(fp)) is not None]
    near = [b for on, b in there if on == side]
    to = []
    for r in some:
        for n in r.what:
            ref, _, pad = n.partition(".")
            fp = parts[ref]
            if pad:
                x, y = silk._pins(fp)[pad.partition("~")[0]]
                to.append((r, (x, y, x, y)))
            elif (body := silk._body(fp)) is not None:
                to.append((r, body))
    if not some and thing[0] == "footprint" and (body := silk._body(thing)) is not None:
        to.append((Relation("near", (), within=CLOSE), body))
    x0, y0, x1, y1 = to[0][1] if to else here
    own = find(thing, "at")
    middle = ((x0 + x1) / 2, (y0 + y1) / 2)
    if not to and own is not None and thing[0] == "gr_text":
        middle = float(own[1]), float(own[2])
    reach = max(x1 - x0, y1 - y0) / 2 + FAR
    steps = np.arange(-reach, reach, STEP)
    ok = silk._inside(inside, edge)
    for x, y in sorted(((middle[0] + a, middle[1] + b) for a in steps for b in steps),
                       key=lambda p: (math.dist(p, middle), p)):  # fmt: skip
        box = _box(thing, (x, y))[1]
        if ok(box) and not any(silk._overlap(silk._grow(box, GAP), b) for b in near) and all(
            silk._off(box, b) <= (r.within or FAR) if r.how == "near" else stands(r.how, box, [b])
            for r, b in to):  # fmt: skip
            at = find(_text(thing), "at")
            assert at is not None
            p = (round(x, 3), round(y, 3)) if thing[0] == "gr_text" else silk._local(thing, x, y)
            at[1], at[2] = num(p[0]), num(p[1])
            return None
    return "there is no clear place for it"
