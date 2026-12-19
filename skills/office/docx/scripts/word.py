# -*- coding: utf-8 -*-
"""Read Word body text and tables, or fill literal template fields."""

import argparse
import json
import re
import os
import tempfile
from copy import deepcopy
from io import BytesIO
from pathlib import Path

from docx import Document
from docx.oxml.ns import qn
from docx.text.paragraph import Paragraph


def paragraphs(container):
    for block in container.iter_inner_content():
        if isinstance(block, Paragraph):
            yield block
        else:
            seen = set()
            for row in block.rows:
                for cell in row.cells:
                    if cell._tc not in seen:
                        seen.add(cell._tc)
                        yield from paragraphs(cell)


def located_paragraphs(container, path=()):
    """Yield (paragraph, location) with 1-based table coordinates."""
    table_number = 0
    for block in container.iter_inner_content():
        if isinstance(block, Paragraph):
            yield block, path
        else:
            table_number += 1
            label = "嵌套表" if path else "表"
            seen = set()
            for row_number, row in enumerate(block.rows, 1):
                for column_number, cell in enumerate(row.cells, 1):
                    if cell._tc in seen:
                        continue
                    seen.add(cell._tc)
                    location = (
                        f"{label}{table_number} "
                        f"第{row_number}行 "
                        f"第{column_number}列"
                    )
                    yield from located_paragraphs(
                        cell,
                        path + (location,),
                    )


def content_text(child):
    if child.tag == qn("w:t"):
        return child.text or ""
    return str(child)


def set_text_content(node, text):
    node.text = text
    space = qn("xml:space")
    if text != text.strip():
        node.set(space, "preserve")
    elif space in node.attrib:
        del node.attrib[space]


def insert_marker(r, marker, offset):
    position = offset
    for child in list(r):
        if child.tag in (qn("w:rPr"), qn("w:lastRenderedPageBreak")):
            continue
        if position == 0:
            child.addprevious(marker)
            return
        text = content_text(child)
        if position < len(text):
            if child.tag != qn("w:t"):
                child.addprevious(marker)
                return
            right = deepcopy(child)
            set_text_content(child, text[:position])
            set_text_content(right, text[position:])
            child.addnext(marker)
            marker.addnext(right)
            return
        position -= len(text)
    r.append(marker)


def set_run_text(run, text, replaced_start, replaced_end):
    """Assign run text while keeping page-break markers at their offsets."""
    r = run._r
    old_text = run.text
    markers = []
    position = 0
    for child in r:
        if child.tag == qn("w:rPr"):
            continue
        if child.tag == qn("w:lastRenderedPageBreak"):
            markers.append((position, child))
            continue
        position += len(content_text(child))
    delta = len(text) - len(old_text)
    insert_length = max(
        0,
        len(text) - replaced_start - (len(old_text) - replaced_end),
    )
    run.text = text
    for offset, marker in markers:
        if offset <= replaced_start:
            new_offset = offset
        elif offset >= replaced_end:
            new_offset = offset + delta
        else:
            new_offset = replaced_start + min(
                offset - replaced_start,
                insert_length,
            )
        insert_marker(r, marker, max(0, min(new_offset, len(text))))


def fill(paragraph, pattern, values, counts):
    runs = paragraph.runs
    source = "".join(run.text for run in runs)
    paragraph_text = paragraph.text
    if not pattern.search(source) and not pattern.search(paragraph_text):
        return
    if source != paragraph_text:
        raise ValueError("含超链接的段落需要单独处理")
    matches = list(pattern.finditer(source))
    run_ranges = []
    offset = 0
    for run in runs:
        end = offset + len(run.text)
        run_ranges.append((run, offset, end))
        offset = end
    touched_runs = {
        id(run)
        for match in matches
        for run, start, end in run_ranges
        if start < match.end() and end > match.start()
    }
    for run, _, _ in run_ranges:
        if id(run) in touched_runs and any(
            child.tag
            not in (qn("w:rPr"), qn("w:t"), qn("w:lastRenderedPageBreak"))
            for child in run._r
        ):
            raise ValueError(
                "占位符所在文本片段包含换行、符号或引用，请调整模板后再替换",
            )
    # Work backwards so original offsets still identify earlier fields.
    for match in reversed(matches):
        offset = 0
        for run in runs:
            end = offset + len(run.text)
            if offset < match.end() and end > match.start() and run.text:
                old_text = run.text
                old_length = len(old_text)
                start_index = min(
                    max(0, match.start() - offset),
                    old_length,
                )
                end_index = min(
                    max(0, match.end() - offset),
                    old_length,
                )
                prefix = old_text[:start_index]
                suffix = old_text[end_index:]
                insert = (
                    values[match.group()] if offset <= match.start() else ""
                )
                set_run_text(
                    run,
                    prefix + insert + suffix,
                    start_index,
                    end_index,
                )
            offset = end
        counts[match.group()] += 1


def save(document, output):
    data = BytesIO()
    document.save(data)
    if [p.text for p in paragraphs(Document(data))] != [
        p.text for p in paragraphs(document)
    ]:
        raise ValueError("正文回读不一致")
    publish_new_file(output, data.getvalue())


def publish_new_file(output, content):
    """Publish only a complete file and refuse to overwrite an existing path."""
    output = Path(output)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=output.parent,
            prefix=f".{output.name}.",
            delete=False,
        ) as target:
            temporary = Path(target.name)
            target.write(content)
            target.flush()
            os.fsync(target.fileno())
        os.link(temporary, output)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def target_paragraphs(
    document,
    table_index=None,
    row_index=None,
    column_index=None,
):
    if table_index is None:
        yield from paragraphs(document)
        return
    if not 1 <= table_index <= len(document.tables):
        raise ValueError(f"表格编号越界: {table_index}")
    table = document.tables[table_index - 1]
    rows = range(len(table.rows)) if row_index is None else [row_index - 1]
    for row_number in rows:
        if not 0 <= row_number < len(table.rows):
            raise ValueError(f"行号越界: {row_number + 1}")
        row = table.rows[row_number]
        columns = (
            range(len(row.cells))
            if column_index is None
            else [column_index - 1]
        )
        for column_number in columns:
            if not 0 <= column_number < len(row.cells):
                raise ValueError(f"列号越界: {column_number + 1}")
            yield from paragraphs(row.cells[column_number])


def show_paragraphs(document, args):
    """Print read-mode paragraphs, optionally scoped to a table."""
    allowed = None
    if args.table is not None:
        allowed = {
            p._p
            for p in target_paragraphs(
                document,
                args.table,
                args.row,
                args.column,
            )
        }
    located = (
        (p, path)
        for p, path in located_paragraphs(document)
        if allowed is None or p._p in allowed
    )
    for index, (p, path) in enumerate(located, 1):
        if index >= args.start + args.limit:
            print("下一段", index)
            break
        if index >= args.start:
            fields = [index, p.style.name]
            if path:
                fields.append(f"[{' > '.join(path)}]")
            fields.append(json.dumps(p.text, ensure_ascii=False))
            print(*fields)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("input")
    parser.add_argument("--fields", type=Path)
    parser.add_argument("--out")
    parser.add_argument("--start", type=int, default=1)
    parser.add_argument("--limit", type=int, default=80)
    parser.add_argument(
        "--table",
        type=int,
        help="指定表格，编号从 1 开始（读取时过滤，编辑时限定）",
    )
    parser.add_argument(
        "--row",
        type=int,
        help="与 --table 一起使用，行号从 1 开始",
    )
    parser.add_argument(
        "--column",
        type=int,
        help="与 --table 一起使用，列号从 1 开始",
    )
    parser.add_argument(
        "--expected-count",
        type=int,
        help="要求标记命中次数与此值一致",
    )
    args = parser.parse_args()
    if (
        args.row is not None or args.column is not None
    ) and args.table is None:
        parser.error("--row 和 --column 需要同时指定 --table")
    document = Document(args.input)
    if not args.fields and not args.out:
        try:
            show_paragraphs(document, args)
        except ValueError as exc:
            parser.error(str(exc))
        return
    if not args.fields or not args.out:
        parser.error("请同时提供 --fields 和 --out")
    values = json.loads(args.fields.read_text(encoding="utf-8"))
    if (
        not isinstance(values, dict)
        or not values
        or not all(
            key and isinstance(value, str) for key, value in values.items()
        )
    ):
        parser.error("需要非空的占位符到文本的映射")
    counts = dict.fromkeys(values, 0)
    pattern = re.compile(
        "|".join(map(re.escape, sorted(values, key=len, reverse=True))),
    )
    try:
        for p in target_paragraphs(
            document,
            args.table,
            args.row,
            args.column,
        ):
            fill(p, pattern, values, counts)
        expected_count = args.expected_count
        if expected_count is None and args.table is not None:
            expected_count = 1
        if expected_count is not None and any(
            count != expected_count for count in counts.values()
        ):
            raise ValueError(
                f"命中次数不符合要求，期望 {expected_count}，实际 {counts}",
            )
        missing = [key for key, count in counts.items() if not count]
        if missing:
            raise ValueError(f"未找到 {missing}")
        save(document, args.out)
    except (ValueError, FileExistsError, OSError) as exc:
        parser.error(str(exc))
    print(args.out, counts)


if __name__ == "__main__":
    main()
