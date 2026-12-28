"""A board as a plain drawing with the names on it that a change is written in: its pads with their
numbers, its parts, and its tracks, red on the front and blue on the back."""

from __future__ import annotations

from html import escape

from copper import NM, Copper
from shapely.geometry import Polygon
from shapely.geometry.base import BaseGeometry

SCALE = 24  # to a millimetre
INKS = {"F.Cu": "#c0392b", "B.Cu": "#2471a3"}


def drawn(c: Copper, called: dict[str, tuple[str, tuple[int, int]]]) -> str:
    """The board *c*, with the vias that strands go by *called* what the writer calls them."""
    x0, y0, x1, y1 = (v / NM * SCALE for v in c.edges.bounds)

    def at(x: float, y: float) -> tuple[float, float]:
        return round(x / NM * SCALE - x0 + SCALE, 1), round(y / NM * SCALE - y0 + SCALE, 1)

    def path(points: list[tuple[float, float]]) -> str:
        return " ".join(f"{x},{y}" for x, y in (at(*p[:2]) for p in points))

    def shape(s: BaseGeometry, fill: str) -> list[str]:
        some = [p for p in getattr(s, "geoms", [s]) if isinstance(p, Polygon)]
        return [f'<polygon points="{path([*p.exterior.coords])}" fill="{fill}"/>' for p in some]

    def text(x: float, y: float, what: str, size: float, ink: str = "black") -> str:
        a, b = at(x, y)
        return (f'<text x="{a}" y="{b + size / 3:.1f}" font-size="{size:.1f}" fill="{ink}" '
                f'text-anchor="middle">{escape(what)}</text>')  # fmt: skip

    wide, tall = x1 - x0 + 2 * SCALE, y1 - y0 + 2 * SCALE
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {wide:.0f} {tall:.0f}" '
           f'width="{wide:.0f}" height="{tall:.0f}" font-family="sans-serif">',
           '<rect width="100%" height="100%" fill="white"/>']  # fmt: skip
    for line in getattr(c.edges, "geoms", [c.edges]):
        out.append(f'<polyline points="{path([*line.coords])}" fill="none" stroke="black"/>')
    for layer in reversed(c.layers):
        for s in (s for s in c.strands if s.layer == layer):
            out.append(f'<polyline points="{path([*s.way])}" fill="none" opacity="0.6" '
                       f'stroke="{INKS.get(layer, "gray")}" '
                       f'stroke-width="{s.width / NM * SCALE:.1f}"/>')  # fmt: skip
    parts: dict[str, list[tuple[int, int]]] = {}
    marks = []
    for n, k in c.corners.items():
        if k.part:
            out += shape(next(iter(k.shapes.values())), "#d5c69a")
            x, y, u, v = next(iter(k.shapes.values())).bounds
            size = min((u - x) / NM * SCALE, (v - y) / NM * SCALE, 0.9 * SCALE) * 0.8
            marks.append(text(*k.at, n.partition(".")[2], max(size, 5)))
            parts.setdefault(k.part, []).append(k.at)
    for via in c.vias:
        out += shape(via.shape, "#9a9a9a")
    for name, (_, (x, y)) in called.items():
        if ":via:" in name:
            out.append(text(x, y - 0.55 * NM, name, 6, "#555"))
    for ref, some in parts.items():
        xs, ys = zip(*some, strict=True)
        middle = sum(xs) / len(xs), sum(ys) / len(ys) - (0.9 * NM if len(some) == 1 else 0)
        marks.append(text(*middle, ref, 0.9 * SCALE, "#1e8449"))
    return "\n".join([*out, *marks, "</svg>"]) + "\n"
