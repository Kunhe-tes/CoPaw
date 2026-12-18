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


def contents(deck):
    for page, slide in enumerate(deck.slides, 1):
        for shape in walk(slide.shapes):
            if shape.has_text_frame:
                yield {
                    "page": page,
                    "id": shape.shape_id,
                    "name": shape.name,
                    "type": "text",
                    "left": shape.left,
                    "top": shape.top,
                    "width": shape.width,
                    "height": shape.height,
                    "text": shape.text,
                }
            elif shape.has_table:
                yield {
                    "page": page,
                    "id": shape.shape_id,
                    "name": shape.name,
                    "type": "table",
                    "left": shape.left,
                    "top": shape.top,
                    "width": shape.width,
                    "height": shape.height,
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
                    "left": shape.left,
                    "top": shape.top,
                    "width": shape.width,
                    "height": shape.height,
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
        shapes = [
            shape
            for shape in walk(slide.shapes)
            if shape.width and shape.height
        ]
        for shape in shapes:
            if (
                shape.left < 0
                or shape.top < 0
                or shape.left + shape.width > deck.slide_width
                or shape.top + shape.height > deck.slide_height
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
                overlap_width = min(
                    first.left + first.width,
                    second.left + second.width,
                ) - max(first.left, second.left)
                overlap_height = min(
                    first.top + first.height,
                    second.top + second.height,
                ) - max(first.top, second.top)
                if has_text_overlap(
                    first,
                    second,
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
