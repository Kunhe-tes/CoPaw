# -*- coding: utf-8 -*-
"""Inspect slides or fill a page-specific list of text shapes."""

import argparse
import json
import os
import tempfile
from io import BytesIO
from math import cos, radians, sin
from pathlib import Path

from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE
from pptx.exc import InvalidXmlError


def walk(shapes):
    for shape in shapes:
        if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
            yield from walk(shape.shapes)
        else:
            yield shape


def compose(outer, inner):
    """Compose two affine matrices (a, b, c, d, e, f): outer(inner(point))."""
    a1, b1, c1, d1, e1, f1 = outer
    a2, b2, c2, d2, e2, f2 = inner
    return (
        a1 * a2 + b1 * c2,
        a1 * b2 + b1 * d2,
        c1 * a2 + d1 * c2,
        c1 * b2 + d1 * d2,
        a1 * e2 + b1 * f2 + e1,
        c1 * e2 + d1 * f2 + f1,
    )


def rotation_matrix(center_x, center_y, rotation):
    """Rotate clockwise around (center_x, center_y)."""
    angle = radians(rotation)
    cos_angle = cos(angle)
    sin_angle = sin(angle)
    return (
        cos_angle,
        -sin_angle,
        sin_angle,
        cos_angle,
        center_x - cos_angle * center_x + sin_angle * center_y,
        center_y - sin_angle * center_x - cos_angle * center_y,
    )


def attribute_value(element, name):
    """Read an XML attribute, treating missing required attrs as absent."""
    if element is None:
        return None
    try:
        return getattr(element, name, None)
    except InvalidXmlError:
        return None


def number(element, name):
    value = attribute_value(element, name)
    return 0 if value is None else value


def first_number(value, fallback):
    if value is not None:
        return value
    return 0 if fallback is None else fallback


def axis_transform(offset, extent, child_offset, child_extent, flipped):
    if child_extent > 0:
        scale = extent / child_extent
        flip_extent = child_extent
    else:
        scale = 1
        flip_extent = extent
    if flipped:
        return -scale, offset + (child_offset + flip_extent) * scale
    return scale, offset - child_offset * scale


def shape_rotation(shape):
    """Return effective clockwise rotation, including placeholder inheritance."""
    rotation = getattr(shape, "rotation", 0) or 0
    if rotation:
        return rotation
    element = getattr(shape, "_element", None)
    if element is None or getattr(element, "xfrm", None) is not None:
        return 0
    base = getattr(shape, "_base_placeholder", None)
    if base is None:
        return 0
    return shape_rotation(base)


def group_matrix(transform):
    """Map group child coordinates into the group's parent coordinate space."""
    if transform is None:
        return None
    off = getattr(transform, "off", None)
    ext = getattr(transform, "ext", None)
    ch_off = getattr(transform, "chOff", None)
    ch_ext = getattr(transform, "chExt", None)
    off_x = number(off, "x")
    off_y = number(off, "y")
    ch_off_x = number(ch_off, "x")
    ch_off_y = number(ch_off, "y")
    ch_ext_cx = attribute_value(ch_ext, "cx")
    ch_ext_cy = attribute_value(ch_ext, "cy")
    ext_cx = first_number(attribute_value(ext, "cx"), ch_ext_cx)
    ext_cy = first_number(attribute_value(ext, "cy"), ch_ext_cy)
    ch_ext_cx = first_number(ch_ext_cx, ext_cx)
    ch_ext_cy = first_number(ch_ext_cy, ext_cy)
    a, e = axis_transform(
        off_x,
        ext_cx,
        ch_off_x,
        ch_ext_cx,
        getattr(transform, "flipH", False),
    )
    d, f = axis_transform(
        off_y,
        ext_cy,
        ch_off_y,
        ch_ext_cy,
        getattr(transform, "flipV", False),
    )
    matrix = (a, 0, 0, d, e, f)
    # python-pptx exposes rot in degrees; positive values rotate clockwise.
    rotation = getattr(transform, "rot", 0) or 0
    if rotation:
        matrix = compose(
            rotation_matrix(
                off_x + ext_cx / 2,
                off_y + ext_cy / 2,
                rotation,
            ),
            matrix,
        )
    return matrix


def transform_box(matrix, left, top, width, height):
    """Return the axis-aligned bounding box of a box after transformation."""
    a, b, c, d, e, f = matrix
    xs = []
    ys = []
    for x, y in (
        (left, top),
        (left + width, top),
        (left, top + height),
        (left + width, top + height),
    ):
        xs.append(a * x + b * y + e)
        ys.append(c * x + d * y + f)
    # EMU coordinates are integers; rounding removes floating-point drift.
    min_x, max_x = round(min(xs)), round(max(xs))
    min_y, max_y = round(min(ys)), round(max(ys))
    return min_x, min_y, max_x - min_x, max_y - min_y


def walk_with_geometry(
    shapes,
    scale_x=1,
    scale_y=1,
    offset_x=0,
    offset_y=0,
):
    """Yield leaf shapes with coordinates transformed into slide space."""
    yield from walk_with_matrix(
        shapes,
        (scale_x, 0, 0, scale_y, offset_x, offset_y),
    )


def walk_with_matrix(shapes, matrix):
    for shape in shapes:
        if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
            child_matrix = group_matrix(getattr(shape._element, "xfrm", None))
            child_matrix = (
                matrix
                if child_matrix is None
                else compose(matrix, child_matrix)
            )
            yield from walk_with_matrix(shape.shapes, child_matrix)
            continue
        left, top = shape.left, shape.top
        width, height = shape.width, shape.height
        if None in (left, top, width, height):
            yield shape, None, None, None, None
            continue
        rotation = shape_rotation(shape)
        shape_matrix = matrix
        if rotation:
            shape_matrix = compose(
                matrix,
                rotation_matrix(
                    left + width / 2,
                    top + height / 2,
                    rotation,
                ),
            )
        yield (shape,) + transform_box(shape_matrix, left, top, width, height)


def contents(deck):
    for page, slide in enumerate(deck.slides, 1):
        for shape, left, top, width, height in walk_with_geometry(
            slide.shapes,
        ):
            if shape.has_text_frame:
                yield {
                    "page": page,
                    "id": shape.shape_id,
                    "name": shape.name,
                    "type": "text",
                    "left": left,
                    "top": top,
                    "width": width,
                    "height": height,
                    "text": shape.text,
                }
            elif shape.has_table:
                yield {
                    "page": page,
                    "id": shape.shape_id,
                    "name": shape.name,
                    "type": "table",
                    "left": left,
                    "top": top,
                    "width": width,
                    "height": height,
                    "text": [
                        [cell.text for cell in row.cells]
                        for row in shape.table.rows
                    ],
                }
            elif shape.has_chart:
                chart = shape.chart
                yield {
                    "page": page,
                    "id": shape.shape_id,
                    "name": shape.name,
                    "type": "chart",
                    "left": left,
                    "top": top,
                    "width": width,
                    "height": height,
                    "categories": [
                        category.label
                        for category in chart.plots[0].categories
                    ],
                    "series": [
                        {"name": series.name, "values": list(series.values)}
                        for series in chart.series
                    ],
                }


def has_text_overlap(first, second, overlap_width, overlap_height):
    return (
        overlap_width > 0
        and overlap_height > 0
        and first.has_text_frame
        and second.has_text_frame
        and bool(first.text.strip())
        and bool(second.text.strip())
    )


def save(deck, output):
    data = BytesIO()
    deck.save(data)
    check = Presentation(data)
    if len(check.slides) != len(deck.slides) or list(contents(check)) != list(
        contents(deck),
    ):
        raise ValueError("幻灯片回读不一致")
    output = Path(output)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=output.parent,
            prefix=f".{output.name}.",
            delete=False,
        ) as target:
            temporary = Path(target.name)
            target.write(data.getvalue())
            target.flush()
            os.fsync(target.fileno())
        os.link(temporary, output)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def replace(deck, edits):
    if not isinstance(edits, list) or not edits:
        raise ValueError("请提供非空修改列表")
    targets = set()
    for edit in edits:
        page, number = edit["page"], edit["id"]
        if not 1 <= page <= len(deck.slides) or (page, number) in targets:
            raise ValueError("页码越界或重复目标")
        targets.add((page, number))
        shapes = walk(deck.slides[page - 1].shapes)
        matches = [
            s for s in shapes if s.shape_id == number and s.has_text_frame
        ]
        if len(matches) != 1 or matches[0].text != edit["before"]:
            raise ValueError(f"核对第 {page} 页的文本框 {number} 及原文")
        shape = matches[0]
        paragraphs = shape.text_frame.paragraphs
        if len(paragraphs) != 1 or "\n" in edit["after"]:
            raise ValueError("仅支持单段文本框")
        p = paragraphs[0]
        if "".join(run.text for run in p.runs) != shape.text:
            raise ValueError("文本包含特殊域或换行")
        runs = p.runs or (p.add_run(),)
        runs[0].text = edit["after"]
        for run in runs[1:]:
            run.text = ""


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("input")
    parser.add_argument("--edits", type=Path)
    parser.add_argument("--out")
    parser.add_argument("--page", type=int)
    args = parser.parse_args()
    deck = Presentation(args.input)
    if args.edits or args.out:
        if not args.edits or not args.out:
            parser.error("请同时提供 --edits 和 --out")
        try:
            replace(deck, json.loads(args.edits.read_text(encoding="utf-8")))
            save(deck, args.out)
        except (
            ValueError,
            FileExistsError,
            OSError,
            KeyError,
            TypeError,
        ) as exc:
            parser.error(str(exc))
        print(args.out, len(deck.slides), "页")
        return
    print(
        len(deck.slides),
        "页，以下为页码、对象 ID、名称、类型、几何位置和内容",
    )
    for row in contents(deck):
        if args.page is None or row["page"] == args.page:
            print(json.dumps(row, ensure_ascii=False))
    for page_number, slide in enumerate(deck.slides, 1):
        if args.page is not None and page_number != args.page:
            continue
        shapes = [
            item
            for item in walk_with_geometry(slide.shapes)
            if None not in item[1:]
        ]
        for shape, left, top, width, height in shapes:
            if (
                left < 0
                or top < 0
                or left + width > deck.slide_width
                or top + height > deck.slide_height
            ):
                print(
                    json.dumps(
                        {
                            "warning": "对象超出幻灯片画布",
                            "page": page_number,
                            "object": shape.shape_id,
                        },
                        ensure_ascii=False,
                    ),
                )
        for index, first in enumerate(shapes):
            for second in shapes[index + 1 :]:
                (
                    first_shape,
                    first_left,
                    first_top,
                    first_width,
                    first_height,
                ) = first
                (
                    second_shape,
                    second_left,
                    second_top,
                    second_width,
                    second_height,
                ) = second
                overlap_width = min(
                    first_left + first_width,
                    second_left + second_width,
                ) - max(first_left, second_left)
                overlap_height = min(
                    first_top + first_height,
                    second_top + second_height,
                ) - max(first_top, second_top)
                if has_text_overlap(
                    first_shape,
                    second_shape,
                    overlap_width,
                    overlap_height,
                ):
                    print(
                        json.dumps(
                            {
                                "warning": "文本对象几何重叠，请检查是否有意叠放",
                                "page": page_number,
                                "objects": [
                                    first_shape.shape_id,
                                    second_shape.shape_id,
                                ],
                            },
                            ensure_ascii=False,
                        ),
                    )


if __name__ == "__main__":
    main()
