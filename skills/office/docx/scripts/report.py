# -*- coding: utf-8 -*-
"""A4 report template. Import from a task script or adapt a copy."""

import sys
from datetime import datetime, timezone

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Mm, Pt, RGBColor, Twips
from word import save


def _clear_template_metadata(doc, title):
    """Replace python-docx template metadata with current document info."""
    now = datetime.now(timezone.utc).replace(microsecond=0)
    props = doc.core_properties
    props.title = title
    props.author = ""
    props.last_modified_by = ""
    props.comments = ""
    props.created = now
    props.modified = now


_EMUS_PER_TWIP = 635
_MAX_TABLE_WIDTH_TWIPS = 22 * 1440


def _width_to_twips(width):
    """Convert an EMU width to twips with exact half-even rounding."""
    if isinstance(width, bool) or not isinstance(width, int):
        raise ValueError(f"列宽必须为正数: {width!r}")
    if width <= 0:
        raise ValueError(f"列宽必须为正数: {width!r}")
    twips, remainder = divmod(width, _EMUS_PER_TWIP)
    if remainder * 2 > _EMUS_PER_TWIP or (
        remainder * 2 == _EMUS_PER_TWIP and twips % 2
    ):
        twips += 1
    if twips <= 0:
        raise ValueError(f"列宽必须为正数: {width!r}")
    if twips > _MAX_TABLE_WIDTH_TWIPS:
        raise ValueError(
            f"列宽超出 Word 上限 {_MAX_TABLE_WIDTH_TWIPS} twips: {width!r}",
        )
    return twips


def set_fixed_table_widths(table, widths):
    """Use fixed table layout with explicit grid and cell widths."""
    widths = list(widths)
    if not widths:
        raise ValueError("列宽不能为空")
    if len(widths) != len(table.columns):
        raise ValueError(
            f"列宽数量与表格列数不一致: {len(widths)} != {len(table.columns)}",
        )
    twips = [_width_to_twips(width) for width in widths]
    total = sum(twips)
    if total > _MAX_TABLE_WIDTH_TWIPS:
        raise ValueError(
            f"列宽总和超出 Word 上限 {_MAX_TABLE_WIDTH_TWIPS} twips: {total}",
        )
    cell_widths = []
    for tr in table._tbl.tr_lst:
        for tc in tr.tc_lst:
            start = tc.grid_offset
            end = start + tc.grid_span
            if start < 0 or end > len(twips):
                raise ValueError(
                    f"表格单元格超出列宽范围: {start}..{end}",
                )
            cell_widths.append((tc, sum(twips[start:end])))
    table.autofit = False
    tbl_pr = table._tbl.tblPr
    tbl_w = tbl_pr.find(qn("w:tblW"))
    if tbl_w is None:
        tbl_w = OxmlElement("w:tblW")
        successors = {
            qn(tag)
            for tag in (
                "w:jc",
                "w:tblCellSpacing",
                "w:tblInd",
                "w:tblBorders",
                "w:shd",
                "w:tblLayout",
                "w:tblCellMar",
                "w:tblLook",
                "w:tblCaption",
                "w:tblDescription",
                "w:tblPrChange",
            )
        }
        for index, child in enumerate(tbl_pr):
            if child.tag in successors:
                tbl_pr.insert(index, tbl_w)
                break
        else:
            tbl_pr.append(tbl_w)
    tbl_w.set(qn("w:type"), "dxa")
    tbl_w.set(qn("w:w"), str(total))
    for column, width in zip(table.columns, twips):
        column.width = Twips(width)
    for tc, width in cell_widths:
        tc.width = Twips(width)


_set_fixed_table_widths = set_fixed_table_widths


def repeat_header(table):
    """Mark the first table row to repeat on every page."""
    if not table.rows:
        raise ValueError("表格没有表头行")
    tr_pr = table.rows[0]._tr.get_or_add_trPr()
    header = tr_pr.find(qn("w:tblHeader"))
    if header is not None:
        header.attrib.pop(qn("w:val"), None)
        return
    header = OxmlElement("w:tblHeader")
    successors = {
        qn(tag)
        for tag in (
            "w:tblCellSpacing",
            "w:jc",
            "w:hidden",
            "w:ins",
            "w:del",
            "w:trPrChange",
        )
    }
    for index, child in enumerate(tr_pr):
        if child.tag in successors:
            tr_pr.insert(index, header)
            break
    else:
        tr_pr.append(header)


def _new_list_number_num_id(doc):
    """Create a fresh numbering instance for List Number starting at 1."""
    numbering = doc.part.numbering_part.element
    style = doc.styles["List Number"]
    style_num_pr = style.element.pPr.numPr
    style_num_id = style_num_pr.numId.val if style_num_pr is not None else None
    abstract_id = None
    if style_num_id is not None:
        for num in numbering.findall(qn("w:num")):
            if num.get(qn("w:numId")) == str(style_num_id):
                abstract = num.find(qn("w:abstractNumId"))
                if abstract is not None:
                    abstract_id = abstract.get(qn("w:val"))
                break
    if abstract_id is None:
        raise ValueError("模板缺少 List Number 编号定义")
    used_ids = [
        int(num.get(qn("w:numId")))
        for num in numbering.findall(qn("w:num"))
        if (num.get(qn("w:numId")) or "").isdigit()
    ]
    num_id = max(used_ids, default=0) + 1
    num = OxmlElement("w:num")
    num.set(qn("w:numId"), str(num_id))
    abstract = OxmlElement("w:abstractNumId")
    abstract.set(qn("w:val"), abstract_id)
    num.append(abstract)
    override = OxmlElement("w:lvlOverride")
    override.set(qn("w:ilvl"), "0")
    start = OxmlElement("w:startOverride")
    start.set(qn("w:val"), "1")
    override.append(start)
    num.append(override)
    cleanup = numbering.find(qn("w:numIdMacAtCleanup"))
    if cleanup is not None:
        cleanup.addprevious(num)
    else:
        numbering.append(num)
    return num_id


def numbered_list(doc, items):
    """Add a numbered list whose numbering restarts at 1."""
    num_id = _new_list_number_num_id(doc)
    result = []
    for item in items:
        paragraph = doc.add_paragraph(item, style="List Number")
        num_pr = paragraph._p.get_or_add_pPr().get_or_add_numPr()
        num_pr.get_or_add_ilvl().val = 0
        num_pr.get_or_add_numId().val = num_id
        result.append(paragraph)
    return result


add_numbered_list = numbered_list


def report(title, context):
    doc = Document()
    _clear_template_metadata(doc, title)
    page = doc.sections[0]
    page.page_width, page.page_height = Mm(210), Mm(297)
    page.left_margin = page.right_margin = Mm(24)
    page.top_margin = page.bottom_margin = Mm(22)
    for name, size, color in [
        ("Normal", 11, "253849"),
        ("Title", 25, "122D45"),
        ("Heading 1", 16, "006F70"),
        ("Heading 2", 13, "122D45"),
    ]:
        style = doc.styles[name]
        style.font.name = "Calibri"
        rFonts = style.element.rPr.rFonts
        rFonts.set(qn("w:eastAsia"), "微软雅黑")
        for attribute in (
            "w:asciiTheme",
            "w:hAnsiTheme",
            "w:eastAsiaTheme",
            "w:cstheme",
        ):
            if qn(attribute) in rFonts.attrib:
                del rFonts.attrib[qn(attribute)]
        style.font.size = Pt(size)
        style.font.color.rgb = RGBColor.from_string(color)
        style.paragraph_format.line_spacing = 1.35
        style.paragraph_format.space_after = Pt(7)
        style.paragraph_format.keep_with_next = name != "Normal"
    page.header.paragraphs[0].text = context
    doc.add_heading(title, 0)
    return doc


def minutes(title, context, decisions, actions):
    """Build a meeting record with native numbered decisions and action table."""
    doc = report(title, context)
    doc.add_heading("会议结论", 1)
    doc.add_paragraph("按以下决定执行。未明确的负责人或日期标为待确认。")
    doc.add_heading("决定", 1)
    numbered_list(doc, decisions)
    doc.add_heading("行动项", 1)
    table = doc.add_table(rows=1, cols=3)
    table.style = "Light Shading Accent 1"
    for cell, value in zip(table.rows[0].cells, ("事项", "负责人", "日期")):
        cell.text = value
    for action, owner, due_date in actions:
        for cell, value in zip(
            table.add_row().cells,
            (action, owner or "待确认", due_date or "待确认"),
        ):
            cell.text = value
    set_fixed_table_widths(table, (Mm(90), Mm(36), Mm(36)))
    repeat_header(table)
    return doc


def notice(title, context, audience, body, effective_date):
    doc = report(title, context)
    doc.add_paragraph(f"通知对象：{audience}")
    doc.add_heading("通知内容", 1)
    doc.add_paragraph(body)
    doc.add_paragraph(f"生效日期：{effective_date or '待确认'}")
    return doc


def main(output="会议纪要.docx"):
    doc = minutes(
        "产品评审会议纪要",
        "项目组 / 2026年12月18日",
        ["先在三个网点试运行。", "每周复核办结时长和未完成事项。"],
        [("汇总反馈", "王明", "12月25日"), ("确认扩大条件", None, None)],
    )
    save(doc, output)
    return output


if __name__ == "__main__":
    if len(sys.argv) > 2:
        print("用法: python report.py [输出.docx]", file=sys.stderr)
        sys.exit(2)
    target = sys.argv[1] if len(sys.argv) == 2 else "会议纪要.docx"
    try:
        main(target)
    except (ValueError, OSError) as exc:
        print(f"错误: {exc}", file=sys.stderr)
        sys.exit(1)
