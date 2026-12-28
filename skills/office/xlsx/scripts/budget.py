# -*- coding: utf-8 -*-
"""Example of a formatted Excel plan with editable inputs."""

import argparse
import sys
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from sheet import save


def budget(items, period=None):
    if not items:
        raise ValueError("需要至少一行明细")
    book = Workbook()
    sheet = book.active
    sheet.title = "预算"
    sheet.sheet_view.showGridLines = False
    sheet.freeze_panes = "B4"
    for column, width in zip("ABCD", [32, 14, 19, 21]):
        sheet.column_dimensions[column].width = width
    sheet.merge_cells("A1:D1")
    sheet["A1"] = f"费用预算（期间：{period or '____'}）    /    人民币元"
    sheet["A1"].font = Font(
        name="微软雅黑",
        size=16,
        bold=True,
        color="102C43",
    )
    sheet.row_dimensions[1].height = 36
    sheet["A2"] = "蓝色为输入项，金额自动计算"
    sheet.append(["项目", "数量", "单价（元）", "金额（元）"])
    for index, (name, count, price) in enumerate(items, 4):
        sheet.append([name, count, price, f"=B{index}*C{index}"])
        sheet.cell(index, 1).data_type = "s"
    total = sheet.max_row + 1
    sheet.append(["合计", None, None, f"=SUM(D4:D{total - 1})"])
    sheet.auto_filter.ref = f"A3:D{total - 1}"
    for row in sheet.iter_rows(min_row=3):
        index = row[0].row
        sheet.row_dimensions[index].height = 25
        for cell in row:
            emphasis = index in (3, total)
            color = "145A9B" if cell.column < 4 else "102C43"
            background = "F0F6F8" if index % 2 == 0 else "FFFFFF"
            if emphasis:
                background = "102C43" if index == 3 else "007572"
                color = "FFFFFF"
            cell.fill = PatternFill("solid", fgColor=background)
            cell.font = Font(name="微软雅黑", bold=emphasis, color=color)
            cell.alignment = Alignment(
                horizontal="left" if cell.column == 1 else "right",
                vertical="center",
                indent=1,
            )
            if cell.column == 2 and index > 3:
                cell.number_format = "#,##0"
            if cell.column >= 3 and index > 3:
                cell.number_format = '#,##0.00;[Red](#,##0.00);"-"'
    return book


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="在当前目录或指定目录生成预算示例工作簿（不覆盖已有文件）",
    )
    parser.add_argument(
        "--out-dir",
        default=".",
        help="输出目录（默认当前工作目录）",
    )
    args = parser.parse_args(argv)
    output = Path(args.out_dir) / "预算.xlsx"
    try:
        book = budget(
            [("现场培训", 3, 800), ("资料印制", 50, 12)],
            period="2026 年度",
        )
        save(book, output, {"预算": {"D6": "=SUM(D4:D5)"}})
    except (ValueError, OSError) as exc:
        print(f"生成预算示例失败: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
