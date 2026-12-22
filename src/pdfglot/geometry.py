"""Boxes on the displayed page and the matrices of the PDF format."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from .model import Box, Matrix, Shape

IDENTITY: Matrix = (1, 0, 0, 1, 0, 0)


def union(boxes: Iterable[Box]) -> Box:
    boxes = list(boxes)
    return (
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    )


def rounded(box: Box) -> Box:
    return tuple(round(v) for v in box)


def touches(a: Box, b: Box, gap: float = 0) -> bool:
    return a[0] - gap <= b[2] and b[0] - gap <= a[2] and a[1] - gap <= b[3] and b[1] - gap <= a[3]


def centre_in(box: Box, region: Box) -> bool:
    x, y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    return region[0] <= x <= region[2] and region[1] <= y <= region[3]


def clusters(shapes: list[Shape], gap: float) -> list[list[Shape]]:
    """Group shapes that touch each other."""
    groups: list[tuple[Box, list[Shape]]] = []
    for shape in shapes:
        box, members = shape.bbox, [shape]
        while True:  # the box grows, so look again until nothing else touches it
            near = [g for g in groups if touches(g[0], box, gap)]
            if not near:
                break
            groups = [g for g in groups if g not in near]
            box = union([box, *(g[0] for g in near)])
            members += [m for g in near for m in g[1]]
        groups.append((box, members))
    return [members for _, members in groups]


def bounds(points: list[tuple[float, float]]) -> Box:
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def multiply(m: Matrix, n: Matrix) -> Matrix:
    """Apply ``m`` first, then ``n``."""
    a, b, c, d, e, f = m
    g, h, i, j, k, n5 = n
    return (
        a * g + b * i,
        a * h + b * j,
        c * g + d * i,
        c * h + d * j,
        e * g + f * i + k,
        e * h + f * j + n5,
    )


def inverse(m: Matrix) -> Matrix:
    a, b, c, d, e, f = m
    det = a * d - b * c
    return (
        d / det,
        -b / det,
        -c / det,
        a / det,
        (c * f - d * e) / det,
        (b * e - a * f) / det,
    )


def to_display(x: float, y: float, m: Matrix, view: Matrix, height: float) -> tuple[float, float]:
    """Where a point ends up on the displayed page, origin at the top left."""
    x, y = multiply((1, 0, 0, 1, x, y), multiply(m, view))[4:]
    return x, height - y


def upright_view(box: Iterable[Any], turn: int) -> Matrix:
    """From the coordinates of a page to the displayed page, which may be turned."""
    x0, y0, x1, y1 = (float(v) for v in box)
    return {
        0: (1, 0, 0, 1, -x0, -y0),
        90: (0, -1, 1, 0, -y0, x1),
        180: (-1, 0, 0, -1, x1, y1),
        270: (0, 1, -1, 0, y1, -x0),
    }[turn % 360]
