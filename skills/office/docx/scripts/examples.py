# -*- coding: utf-8 -*-
"""Generate short office examples and a long-table pagination sample."""

import argparse
import sys
from pathlib import Path

from docx.shared import Mm

from report import (
    minutes,
    notice,
    repeat_header,
    report,
    set_fixed_table_widths,
)
from word import save

EXAMPLE_FILES = (
    "简报示例.docx",
    "会议纪要示例.docx",
    "通知示例.docx",
    "长表分页检查.docx",
)


def long_table_sample(path):
    doc = report("季度服务回顾", "运营组 / 2026 年第四季度")
    doc.add_heading("处理情况", 1)
    doc.add_paragraph("下表用于检查长表换页、列宽和重复表头。")
    table = doc.add_table(rows=1, cols=3)
    table.style = "Light Shading Accent 1"
    widths = (Mm(81), Mm(40.5), Mm(40.5))
    for cell, text in zip(
        table.rows[0].cells,
        ("事项", "负责人", "状态"),
    ):
        cell.text = text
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
    set_fixed_table_widths(table, widths)
    repeat_header(table)
    save(doc, path)


def main(output_dir="."):
    target_dir = Path(output_dir)
    if not target_dir.is_dir():
        raise ValueError(f"输出目录不存在: {output_dir}")
    existing = [
        str(target_dir / name)
        for name in EXAMPLE_FILES
        if (target_dir / name).exists()
        or (target_dir / name).is_symlink()
    ]
    if existing:
        raise ValueError(
            "输出文件已存在，不会覆盖；请换用新的输出目录: "
            + "、".join(existing),
        )
    brief = report("项目进展简报", "示例项目 / 第 3 周")
    brief.add_heading("试点已覆盖三个网点", 1)
    brief.add_paragraph(
        "本周已完成现场培训。下一步汇总试用反馈，确认扩大范围的条件。",
    )
    save(brief, target_dir / "简报示例.docx")
    save(
        minutes(
            "产品评审会议纪要",
            "项目组 / 2026年12月18日",
            ["先在三个网点试运行。", "每周复核办结时长。"],
            [("汇总反馈", "王明", "12月25日"), ("确认扩大条件", None, None)],
        ),
        target_dir / "会议纪要示例.docx",
    )
    save(
        notice(
            "试点工作通知",
            "项目组 / 2026年12月18日",
            "三个试点网点",
            "请按统一口径记录业务受理与办结时间，并于每周五提交汇总。",
            "12月20日",
        ),
        target_dir / "通知示例.docx",
    )
    long_table_sample(target_dir / "长表分页检查.docx")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="生成 Word 示例文件")
    parser.add_argument(
        "output_dir",
        nargs="?",
        default=".",
        help="输出目录，必须已存在（默认当前目录）",
    )
    args = parser.parse_args()
    try:
        main(args.output_dir)
    except (ValueError, OSError) as exc:
        print(f"错误: {exc}", file=sys.stderr)
        sys.exit(1)
