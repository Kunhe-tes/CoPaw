# -*- coding: utf-8 -*-
"""Read Word body text and tables, or fill literal template fields."""

import argparse
import json
import re
import os
import sys
import tempfile
from copy import deepcopy
from io import BytesIO
from pathlib import Path

from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.oxml.exceptions import XmlchemyError
from docx.oxml.ns import qn
from docx.table import Table, _Cell
from docx.text.paragraph import Paragraph
from docx.text.run import Run

import legacy_doc
from legacy_doc import LegacyDocument

PAGE_BREAK_MARKER = "[分页]"
PLACEHOLDER_TOKEN = re.compile(r"\{\{.*?\}\}", re.DOTALL)


def _iter_sdt_blocks(element, parent):
    for child in element:
        if child.tag == qn("w:sdt"):
            content = child.find(qn("w:sdtContent"))
            if content is not None:
                yield from _iter_sdt_blocks(content, parent)
        elif child.tag == qn("w:p"):
            yield Paragraph(child, parent)
        elif child.tag == qn("w:tbl"):
            yield Table(child, parent)


def _iter_blocks(container):
    element = container._element
    parent = container
    if element.tag == qn("w:document"):
        body = getattr(container, "_body", None)
        if body is not None:
            element = body._element
            parent = body
        else:
            element = element.body
    if element is None:
        return
    yield from _iter_sdt_blocks(element, parent)


def _iter_wrapped_children(element, tag):
    for child in element:
        if child.tag == qn("w:sdt"):
            content = child.find(qn("w:sdtContent"))
            if content is not None:
                yield from _iter_wrapped_children(content, tag)
        elif child.tag == tag:
            yield child


def _table_rows(table):
    return list(_iter_wrapped_children(table._tbl, qn("w:tr")))


def _row_tcs(tr):
    return list(_iter_wrapped_children(tr, qn("w:tc")))


def _table_structure_error(name, exc):
    return ValueError(
        f"DOCX 表格结构无效: {name} 属性无法解析 ({exc})",
    )


def _row_grid_before(tr):
    try:
        return tr.grid_before
    except ValueError as exc:
        raise _table_structure_error("gridBefore", exc) from exc


def _cell_grid_span(tc):
    try:
        return tc.grid_span
    except ValueError as exc:
        raise _table_structure_error("gridSpan", exc) from exc


def _cell_vmerge(tc):
    try:
        return tc.vMerge
    except ValueError as exc:
        raise _table_structure_error("vMerge", exc) from exc


def _tc_grid_offset(tcs, tc):
    offset = 0
    for item in tcs:
        if item is tc:
            return offset
        offset += _cell_grid_span(item)
    return offset


def _row_tc_at_grid_offset(tr, tcs, grid_offset):
    remaining = grid_offset - _row_grid_before(tr)
    for tc in tcs:
        if remaining < 0:
            break
        if remaining == 0:
            return tc
        remaining -= _cell_grid_span(tc)
    return None


def _anchor_tc(rows, row_index, tc, tcs):
    while _cell_vmerge(tc) == "continue":
        grid_offset = (
            _row_grid_before(rows[row_index])
            + _tc_grid_offset(tcs, tc)
        )
        row_index -= 1
        if row_index < 0:
            break
        tr = rows[row_index]
        tcs = _row_tcs(tr)
        above = _row_tc_at_grid_offset(tr, tcs, grid_offset)
        if above is None:
            break
        tc = above
    return tc


def _row_cells(table, rows, row_index):
    tr = rows[row_index]
    tcs = _row_tcs(tr)
    cells = [None] * _row_grid_before(tr)
    for tc in tcs:
        anchor = _anchor_tc(rows, row_index, tc, tcs)
        cell = _Cell(anchor, table)
        for _ in range(_cell_grid_span(anchor)):
            cells.append(cell)
    return cells


def paragraphs(container):
    for block in _iter_blocks(container):
        if isinstance(block, Paragraph):
            yield block
        else:
            rows = _table_rows(block)
            seen = set()
            for row_index in range(len(rows)):
                for cell in _row_cells(block, rows, row_index):
                    if cell is None:
                        continue
                    if cell._tc not in seen:
                        seen.add(cell._tc)
                        yield from paragraphs(cell)


def located_paragraphs(container, path=()):
    """Yield (paragraph, location) with 1-based table coordinates."""
    table_number = 0
    for block in _iter_blocks(container):
        if isinstance(block, Paragraph):
            yield block, path
        else:
            table_number += 1
            label = "嵌套表" if path else "表"
            rows = _table_rows(block)
            seen = set()
            for row_number, row_index in enumerate(range(len(rows)), 1):
                cells = _row_cells(block, rows, row_index)
                for column_number, cell in enumerate(cells, 1):
                    if cell is None or cell._tc in seen:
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


def _top_level_tables(document):
    return [
        block for block in _iter_blocks(document) if isinstance(block, Table)
    ]


def content_text(child):
    if child.tag == qn("w:t"):
        return child.text or ""
    return str(child)


def _run_display_text(r):
    parts = []
    for child in r:
        if child.tag == qn("w:t"):
            parts.append(child.text or "")
        elif child.tag == qn("w:tab") or child.tag == qn("w:ptab"):
            parts.append("\t")
        elif child.tag == qn("w:noBreakHyphen"):
            parts.append("-")
        elif child.tag == qn("w:br"):
            kind = child.get(qn("w:type"))
            if kind == "page":
                parts.append(PAGE_BREAK_MARKER)
            elif kind in (None, "textWrapping"):
                parts.append("\n")
        elif child.tag == qn("w:cr"):
            parts.append("\n")
        elif child.tag == qn("w:lastRenderedPageBreak"):
            parts.append(PAGE_BREAK_MARKER)
    return "".join(parts)


def _paragraph_display_parts(parent):
    for child in parent:
        if child.tag == qn("w:r"):
            yield _run_display_text(child)
        elif child.tag == qn("w:hyperlink"):
            for run in child:
                if run.tag == qn("w:r"):
                    yield _run_display_text(run)
        elif child.tag == qn("w:sdt"):
            content = child.find(qn("w:sdtContent"))
            if content is not None:
                yield from _paragraph_display_parts(content)


def _on_off_enabled(element):
    value = element.get(qn("w:val"))
    if value is None:
        return True
    return value.strip().lower() not in ("0", "false", "off")


def _ppr_page_break_before(p_pr):
    if p_pr is None:
        return None
    before = p_pr.find(qn("w:pageBreakBefore"))
    if before is None:
        return None
    return _on_off_enabled(before)


def _style_page_break_before(style_elm, seen):
    while style_elm is not None:
        style_id = style_elm.styleId
        marker = style_id if style_id is not None else style_elm
        if marker in seen:
            break
        seen.add(marker)
        value = _ppr_page_break_before(style_elm.pPr)
        if value is not None:
            return value
        style_elm = style_elm.base_style
    return None


def _style_by_id(styles_elm, style_id):
    if styles_elm is None or style_id is None:
        return None
    for style_elm in styles_elm:
        if style_elm.tag != qn("w:style"):
            continue
        if style_elm.get(qn("w:styleId")) == style_id:
            return style_elm
    return None


def _doc_defaults_page_break_before(styles_elm):
    if styles_elm is None:
        return None
    doc_defaults = styles_elm.find(qn("w:docDefaults"))
    if doc_defaults is None:
        return None
    p_pr_default = doc_defaults.find(qn("w:pPrDefault"))
    if p_pr_default is None:
        return None
    return _ppr_page_break_before(p_pr_default.find(qn("w:pPr")))


def _effective_page_break_before(paragraph):
    p_pr = paragraph._p.pPr
    value = _ppr_page_break_before(p_pr)
    if value is not None:
        return value
    try:
        styles = getattr(paragraph.part, "styles", None)
        styles_elm = styles.element if styles is not None else None
    except Exception:
        return False
    p_style = p_pr.find(qn("w:pStyle")) if p_pr is not None else None
    style_elm = None
    try:
        if p_style is not None:
            style_elm = _style_by_id(
                styles_elm,
                p_style.get(qn("w:val")),
            )
        elif styles is not None:
            default_style = styles.default(WD_STYLE_TYPE.PARAGRAPH)
            if default_style is not None:
                style_elm = getattr(default_style, "_element", None)
    except Exception:
        style_elm = None
    try:
        value = _style_page_break_before(style_elm, set())
    except Exception:
        value = None
    if value is not None:
        return value
    try:
        value = _doc_defaults_page_break_before(styles_elm)
    except Exception:
        value = None
    if value is not None:
        return value
    return False


def display_text(paragraph):
    """Paragraph text with visible markers for page breaks."""
    parts = []
    if _effective_page_break_before(paragraph):
        parts.append(PAGE_BREAK_MARKER)
    parts.extend(_paragraph_display_parts(paragraph._p))
    text = "".join(parts)
    while PAGE_BREAK_MARKER * 2 in text:
        text = text.replace(
            PAGE_BREAK_MARKER * 2,
            PAGE_BREAK_MARKER,
        )
    return text


def _paragraph_runs(paragraph):
    runs = []

    def collect(parent):
        for child in parent:
            if child.tag == qn("w:r"):
                runs.append(Run(child, paragraph))
            elif child.tag == qn("w:sdt"):
                content = child.find(qn("w:sdtContent"))
                if content is not None:
                    collect(content)

    collect(paragraph._p)
    return runs


def _paragraph_content_text(paragraph):
    parts = []

    def collect(parent):
        for child in parent:
            if child.tag == qn("w:r"):
                parts.append(child.text)
            elif child.tag == qn("w:hyperlink"):
                parts.append(child.text)
            elif child.tag == qn("w:sdt"):
                content = child.find(qn("w:sdtContent"))
                if content is not None:
                    collect(content)

    collect(paragraph._p)
    return "".join(parts)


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


def normalize_newlines(text):
    """Convert CRLF and lone CR line endings to a single newline."""
    return text.replace("\r\n", "\n").replace("\r", "\n")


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


def _placeholder_tokens(text):
    """Return {{...}} tokens without letting an outer opener absorb a nested one."""
    opener_positions = [
        opener.start() for opener in re.finditer(r"(?=\{\{)", text)
    ]
    tokens = []
    for index, start in enumerate(opener_positions):
        token = PLACEHOLDER_TOKEN.match(text, start)
        if token is None:
            continue
        next_start = (
            opener_positions[index + 1]
            if index + 1 < len(opener_positions)
            else None
        )
        if next_start is not None and next_start < token.end():
            continue
        tokens.append(token)
    return tokens


def validate_match_boundaries(text, matches):
    """Reject keys that match inside or across a {{...}} token partially."""
    tokens = _placeholder_tokens(text)
    for match in matches:
        if match.group().startswith("{{") and match.group().endswith("}}"):
            continue
        for token in tokens:
            if match.end() <= token.start() or match.start() >= token.end():
                continue
            if match.start() <= token.start() and match.end() >= token.end():
                continue
            raise ValueError(
                "字段键必须包含完整的 {{...}} 占位符标记: "
                f"键 {match.group()!r} 匹配到占位符 "
                f"{token.group()!r} 内部，请使用 {token.group()!r} 作为键",
            )


def fill(paragraph, pattern, values, counts):
    runs = _paragraph_runs(paragraph)
    source = "".join(run.text for run in runs)
    paragraph_text = _paragraph_content_text(paragraph)
    if not pattern.search(source) and not pattern.search(paragraph_text):
        return
    if source != paragraph_text:
        raise ValueError("含超链接的段落需要单独处理")
    matches = list(pattern.finditer(source))
    validate_match_boundaries(source, matches)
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
                    normalize_newlines(values[match.group()])
                    if offset <= match.start()
                    else ""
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
    if Path(output).suffix.lower() != ".docx":
        raise ValueError(f"输出文件必须使用 .docx 扩展名: {output}")
    data = BytesIO()
    document.save(data)
    if [_paragraph_content_text(p) for p in paragraphs(Document(data))] != [
        _paragraph_content_text(p) for p in paragraphs(document)
    ]:
        raise ValueError("正文回读不一致")
    publish_new_file(output, data.getvalue())


def _current_umask():
    mask = os.umask(0)
    os.umask(mask)
    return mask


def publish_new_file(output, content):
    """Publish only a complete file and refuse to overwrite an existing path."""
    output = Path(output)
    parent = output.parent
    if not parent.is_dir():
        raise ValueError(f"输出目录不存在: {parent}")
    write_message = (
        f"无法写入输出文件: {output}（目录不可写或权限不足）"
    )
    temporary = None
    try:
        try:
            with tempfile.NamedTemporaryFile(
                dir=parent,
                prefix=f".{output.name}.",
                delete=False,
            ) as target:
                temporary = Path(target.name)
                target.write(content)
                target.flush()
                os.fsync(target.fileno())
            os.chmod(temporary, 0o666 & ~_current_umask())
        except OSError:
            raise ValueError(write_message) from None
        try:
            os.link(temporary, output)
        except FileExistsError:
            raise ValueError(f"输出文件已存在: {output}") from None
        except OSError:
            raise ValueError(write_message) from None
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


def target_paragraphs(
    document,
    table_index=None,
    row_index=None,
    column_index=None,
):
    if table_index is None:
        yield from paragraphs(document)
        return
    tables = _top_level_tables(document)
    if not 1 <= table_index <= len(tables):
        raise ValueError(
            f"表格编号越界: {table_index}（共 {len(tables)} 个顶层表格）",
        )
    table = tables[table_index - 1]
    rows = _table_rows(table)
    row_numbers = range(len(rows)) if row_index is None else [row_index - 1]
    seen = set()
    for row_number in row_numbers:
        if not 0 <= row_number < len(rows):
            raise ValueError(
                f"行号越界: {row_number + 1}（表 {table_index} 共 {len(rows)} 行）",
            )
        cells = _row_cells(table, rows, row_number)
        columns = (
            range(len(cells)) if column_index is None else [column_index - 1]
        )
        for column_number in columns:
            if not 0 <= column_number < len(cells):
                raise ValueError(
                    f"列号越界: {column_number + 1}"
                    f"（表 {table_index} 第 {row_number + 1} 行共 "
                    f"{len(cells)} 列）",
                )
            cell = cells[column_number]
            if cell is None:
                continue
            if cell._tc in seen:
                continue
            seen.add(cell._tc)
            yield from paragraphs(cell)


def _paragraph_style_name(paragraph):
    try:
        style = paragraph.style
        if style is None:
            return "Normal"
        name = style.name
    except Exception:
        return "Normal"
    return name if isinstance(name, str) else "Normal"


def show_paragraphs(document, args):
    """Print read-mode paragraphs, optionally scoped to a table."""
    if isinstance(document, LegacyDocument):
        if (
            args.table is not None
            or args.row is not None
            or args.column is not None
        ):
            raise ValueError("旧版 .doc 不支持表格范围定位")
        paragraphs = document.paragraphs
        if args.start > len(paragraphs):
            print(f"已到末尾（共 {len(paragraphs)} 段）", file=sys.stderr)
            return
        lines = []
        for index, text in enumerate(paragraphs, 1):
            if index >= args.start + args.limit:
                lines.append(f"下一段 {index}")
                break
            if index >= args.start:
                lines.append(
                    f"{index} legacy {json.dumps(text, ensure_ascii=False)}"
                )
        if lines:
            print("\n".join(lines))
        return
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
    located = [
        (p, path)
        for p, path in located_paragraphs(document)
        if allowed is None or p._p in allowed
    ]
    if args.start > len(located):
        print(f"已到末尾（共 {len(located)} 段）", file=sys.stderr)
        return
    lines = []
    for index, (p, path) in enumerate(located, 1):
        if index >= args.start + args.limit:
            lines.append(f"下一段 {index}")
            break
        if index >= args.start:
            fields = [str(index), _paragraph_style_name(p)]
            if path:
                fields.append(f"[{' > '.join(path)}]")
            fields.append(
                json.dumps(display_text(p), ensure_ascii=False),
            )
            lines.append(" ".join(fields))
    if lines:
        print("\n".join(lines))


def load_document(input_name, legacy_rejection=None):
    input_path = Path(input_name)
    if input_path.is_dir():
        raise ValueError(
            f"输入路径是目录，仅支持 .docx 或 .doc 文件: {input_name}",
        )
    try:
        input_resolved = input_path.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        if input_path.is_symlink():
            raise ValueError(
                f"输入文件符号链接无法解析（可能已损坏或循环）: "
                f"{input_name}",
            ) from exc
        raise ValueError(f"输入文件不存在: {input_name}") from exc
    if not input_resolved.is_file():
        raise ValueError(f"输入路径不是文件: {input_name}")
    input_suffix = input_path.suffix.lower()
    resolved_suffix = input_resolved.suffix.lower()
    if input_suffix not in (".docx", ".doc") or resolved_suffix not in (
        ".docx",
        ".doc",
    ):
        raise ValueError(f"仅支持 .docx 或 .doc 文件: {input_name}")
    if input_suffix != resolved_suffix:
        input_abspath = Path(os.path.abspath(input_name))
        input_target = (
            f"（实际文件 {input_resolved}）"
            if input_resolved != input_abspath
            else ""
        )
        raise ValueError(
            f"输入文件后缀与实际目标不一致: {input_name}{input_target}",
        )
    if resolved_suffix == ".doc":
        if legacy_rejection:
            legacy_doc.require_legacy_doc(input_resolved)
            raise ValueError(legacy_rejection)
        return legacy_doc.load_legacy_document(input_resolved)
    if legacy_doc.detect_container(input_resolved) == "ole2":
        raise ValueError(
            f"输入文件实际为 OLE2 二进制文档（可能是旧版 .doc 或加密文件），"
            f"无法作为 .docx 读取: {input_name}",
        )
    try:
        document = Document(input_resolved)
        body = getattr(document._element, "body", None)
    except Exception as exc:
        raise ValueError(f"无法读取 DOCX 文件: {input_name} ({exc})") from exc
    if body is None:
        raise ValueError(
            f"无法读取 DOCX 文件: {input_name}（缺少 w:body 正文）",
        )
    return document


def load_fields(fields_path):
    try:
        fields_text = fields_path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise ValueError(
            f"无法读取字段文件: {fields_path} ({exc.strerror or exc})",
        ) from exc
    except UnicodeDecodeError as exc:
        raise ValueError(f"字段文件不是 UTF-8 编码: {fields_path}") from exc
    try:
        values = json.loads(fields_text)
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"字段文件不是有效的 JSON: {fields_path} "
            f"(第 {exc.lineno} 行第 {exc.colno} 列: {exc.msg})",
        ) from exc
    if (
        not isinstance(values, dict)
        or not values
        or not all(
            key and isinstance(value, str) for key, value in values.items()
        )
    ):
        raise ValueError("需要非空的占位符到文本的映射")
    return values


def main():  # pylint: disable=too-many-statements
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
    if args.start < 1:
        parser.error("--start 必须大于等于 1")
    if args.limit < 1:
        parser.error("--limit 必须大于等于 1")
    if (
        args.row is not None or args.column is not None
    ) and args.table is None:
        parser.error("--row 和 --column 需要同时指定 --table")
    legacy_rejection = None
    if (
        args.table is not None
        or args.row is not None
        or args.column is not None
    ):
        legacy_rejection = "旧版 .doc 不支持表格范围定位"
    elif args.fields or args.out:
        legacy_rejection = (
            "旧版 .doc 仅支持读取，不支持编辑或另存；"
            "请另存为 .docx 后重试"
        )
    try:
        document = load_document(
            args.input,
            legacy_rejection=legacy_rejection,
        )
    except ValueError as exc:
        parser.error(str(exc))
    if isinstance(document, LegacyDocument):
        if (
            args.table is not None
            or args.row is not None
            or args.column is not None
        ):
            parser.error("旧版 .doc 不支持表格范围定位")
        if args.fields or args.out:
            parser.error(
                "旧版 .doc 仅支持读取，不支持编辑或另存；"
                "请另存为 .docx 后重试",
            )
    if not args.fields and not args.out:
        try:
            show_paragraphs(document, args)
        except ValueError as exc:
            parser.error(str(exc))
        except XmlchemyError as exc:
            parser.error(
                f"无法读取 DOCX 文件: {args.input}"
                f"（文档结构无效: {exc}）",
            )
        return
    if not args.fields or not args.out:
        parser.error("请同时提供 --fields 和 --out")
    try:
        values = load_fields(args.fields)
    except ValueError as exc:
        parser.error(str(exc))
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
        missing = [key for key, count in counts.items() if not count]
        if missing:
            if args.table is not None:
                scope = f"表{args.table}"
                if args.row is not None:
                    scope += f" 第{args.row}行"
                if args.column is not None:
                    scope += f" 第{args.column}列"
                raise ValueError(
                    f"在所选范围（{scope}）内未找到占位符: {missing}。"
                    "请核对 --table/--row/--column，或去掉范围参数后重试",
                )
            raise ValueError(f"未找到占位符: {missing}")
        if expected_count is not None and any(
            count != expected_count for count in counts.values()
        ):
            hint = ""
            if args.table is not None and args.expected_count is None:
                hint = (
                    "（按 --table 范围填表时默认 --expected-count=1，"
                    "可用 --expected-count 调整）"
                )
            raise ValueError(
                f"命中次数不符合要求，期望 {expected_count}，"
                f"实际 {counts}{hint}",
            )
        save(document, args.out)
    except (ValueError, FileExistsError, OSError) as exc:
        parser.error(str(exc))
    except XmlchemyError as exc:
        parser.error(
            f"无法编辑 DOCX 文件: {args.input}"
            f"（文档结构无效: {exc}）",
        )
    print(args.out, counts)


if __name__ == "__main__":
    main()
