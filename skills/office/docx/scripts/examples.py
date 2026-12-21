# -*- coding: utf-8 -*-
"""Generate short office examples and a long-table pagination sample."""

from docx.shared import Mm

from report import minutes, notice, report
from word import save


def long_table_sample(path):
    doc = report("季度服务回顾", "运营组 / 2026 年第四季度")
    doc.add_heading("处理情况", 1)
    doc.add_paragraph("下表用于检查长表换页、列宽和重复表头。")
    table = doc.add_table(rows=1, cols=3)
    table.style = "Light Shading Accent 1"
    table.autofit = False
    widths = (Mm(81), Mm(40.5), Mm(40.5))
    for column, width in zip(table.columns, widths):
        column.width = width
    for cell, text, width in zip(
        table.rows[0].cells,
        ("事项", "负责人", "状态"),
        widths,
    ):
        cell.text = text
        cell.width = width
    from docx.oxml import OxmlElement

    table.rows[0]._tr.get_or_add_trPr().append(OxmlElement("w:tblHeader"))
    for index in range(1, 41):
        row = table.add_row()
        for cell, text in zip(
            row.cells,
            (
                f"第 {index} 项现场反馈与后续处理说明",
                "待确认" if index % 4 == 0 else "运营组",
                "跟进中",
            ),
        ):
            cell.text = text
        for cell, width in zip(row.cells, widths):
            cell.width = width
    save(doc, path)


def main():
    brief = report("项目进展简报", "示例项目 / 第 3 周")
    brief.add_heading("试点已覆盖三个网点", 1)
    brief.add_paragraph(
        "本周已完成现场培训。下一步汇总试用反馈，确认扩大范围的条件。",
    )
    save(brief, "简报示例.docx")
    save(
        minutes(
            "产品评审会议纪要",
            "项目组 / 2026年12月18日",
            ["先在三个网点试运行。", "每周复核办结时长。"],
            [("汇总反馈", "王明", "12月25日"), ("确认扩大条件", None, None)],
        ),
        "会议纪要示例.docx",
    )
    save(
        notice(
            "试点工作通知",
            "项目组 / 2026年12月18日",
            "三个试点网点",
            "请按统一口径记录业务受理与办结时间，并于每周五提交汇总。",
            "12月20日",
        ),
        "通知示例.docx",
    )
    long_table_sample("长表分页检查.docx")


if __name__ == "__main__":
    main()
