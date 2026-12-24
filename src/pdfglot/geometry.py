"""Boxes on the displayed page and the matrices of the PDF format."""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from itertools import product
from typing import Any

from .model import Box, Matrix, Shape

SQUARE = 20  # points, for finding what is close without looking at everything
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


def overlap(a: Box, b: Box) -> Box | None:
    """The part that two boxes have in common. A line has no width or no height."""
    box = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    return box if box[0] <= box[2] and box[1] <= box[3] else None


def centre_in(box: Box, region: Box) -> bool:
    x, y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    return region[0] <= x <= region[2] and region[1] <= y <= region[3]


def clusters(shapes: list[Shape], gap: float) -> list[list[Shape]]:
    """Group shapes that touch each other."""
    groups: dict[int, tuple[Box, list[Shape]]] = {}
    places: dict[tuple[int, int], set[int]] = {}  # which groups are in a square of the page

    def squares(box: Box) -> Iterator[tuple[int, int]]:
        x0, y0, x1, y1 = (int(v // SQUARE) for v in box)
        return product(range(x0, x1 + 1), range(y0, y1 + 1))

    for number, shape in enumerate(shapes):
        box, members = shape.bbox, [shape]
        while True:  # the box grows, so look again until nothing else touches it
            wide = box[0] - gap, box[1] - gap, box[2] + gap, box[3] + gap
            found = set().union(*(places.get(square, ()) for square in squares(wide)))
            near = [n for n in found if touches(groups[n][0], box, gap)]
            whole = union([box, *(groups[n][0] for n in near)])
            if len(near) == 1 and whole == groups[near[0]][0]:  # inside, as usual in drawings
                groups[near[0]][1].extend(members)
                break
            if not near:
                groups[number] = box, members
                for square in squares(box):
                    places.setdefault(square, set()).add(number)
                break
            for n in near:
                old, others = groups.pop(n)
                members += others
                for square in squares(old):
                    places[square].discard(n)
            box = whole
    return [members for _, members in groups.values()]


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
