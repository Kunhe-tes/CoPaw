# -*- coding: utf-8 -*-
"""A4 report template. Import from a task script or adapt a copy."""

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Mm, Pt, RGBColor
from word import save


def report(title, context):
    doc = Document()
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
    for decision in decisions:
        doc.add_paragraph(decision, style="List Number")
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
    table.rows[0]._tr.get_or_add_trPr().append(OxmlElement("w:tblHeader"))
    return doc


def notice(title, context, audience, body, effective_date):
    doc = report(title, context)
    doc.add_paragraph(f"通知对象：{audience}")
    doc.add_heading("通知内容", 1)
    doc.add_paragraph(body)
    doc.add_paragraph(f"生效日期：{effective_date or '待确认'}")
    return doc


if __name__ == "__main__":
    doc = minutes(
        "产品评审会议纪要",
        "项目组 / 2026年12月18日",
        ["先在三个网点试运行。", "每周复核办结时长和未完成事项。"],
        [("汇总反馈", "王明", "12月25日"), ("确认扩大条件", None, None)],
    )
    save(doc, "会议纪要.docx")
