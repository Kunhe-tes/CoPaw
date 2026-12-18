# -*- coding: utf-8 -*-
"""Inspect slides or fill a page-specific list of text shapes."""

import argparse
import json
import os
import tempfile
from io import BytesIO
from pathlib import Path

from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE


def walk(shapes):
    for shape in shapes:
        if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
            yield from walk(shape.shapes)
        else:
            yield shape


def walk_with_geometry(
    shapes,
    scale_x=1,
    scale_y=1,
    offset_x=0,
    offset_y=0,
):
    """Yield leaf shapes with coordinates transformed into slide space."""
    for shape in shapes:
        left = offset_x + shape.left * scale_x
        top = offset_y + shape.top * scale_y
        width = shape.width * scale_x
        height = shape.height * scale_y
        if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
            transform = shape._element.xfrm
            child_width = transform.chExt.cx
            child_height = transform.chExt.cy
            if child_width <= 0 or child_height <= 0:
                raise ValueError("分组形状包含无效的子坐标范围")
            child_scale_x = scale_x * transform.ext.cx / child_width
            child_scale_y = scale_y * transform.ext.cy / child_height
            child_offset_x = (
                offset_x
                + transform.off.x * scale_x
                - transform.chOff.x * child_scale_x
            )
            child_offset_y = (
                offset_y
                + transform.off.y * scale_y
                - transform.chOff.y * child_scale_y
            )
            yield from walk_with_geometry(
                shape.shapes,
                child_scale_x,
                child_scale_y,
                child_offset_x,
                child_offset_y,
            )
        else:
            yield shape, left, top, width, height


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
        shapes = list(walk_with_geometry(slide.shapes))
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
                                "objects": [first.shape_id, second.shape_id],
                            },
                            ensure_ascii=False,
                        ),
                    )


if __name__ == "__main__":
    main()
