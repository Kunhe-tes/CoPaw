# -*- coding: utf-8 -*-
"""Generate a typed detail ledger and formula-based monthly summary."""

import argparse
import sys
from datetime import date
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill

from sheet import save


def ledger_and_monthly_summary():
    book = Workbook()
    ledger = book.active
    ledger.title = "台账"
    ledger.append(["编号", "日期", "类别", "金额（元）"])
    rows = [
        ("00123", date(2026, 11, 3), "交通", 120),
        ("00124", date(2026, 11, 18), "资料", 80),
        ("00125", date(2026, 12, 2), "交通", 150),
    ]
    for row in rows:
        ledger.append(row)
    ledger.freeze_panes = "A2"
    ledger.auto_filter.ref = "A1:D4"
    ledger.column_dimensions["A"].width = 14
    ledger.column_dimensions["B"].width = 16
    ledger.column_dimensions["C"].width = 18
    ledger.column_dimensions["D"].width = 18
    for cell in ledger[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="102C43")
    for row in range(2, 5):
        ledger.cell(row, 1).number_format = "@"
        ledger.cell(row, 2).number_format = "yyyy-mm-dd"
        ledger.cell(row, 4).number_format = '#,##0.00;[Red](#,##0.00);"-"'

    summary = book.create_sheet("月报")
    summary.append(["月份", "金额（元）"])
    summary.append(
        [
            date(2026, 11, 1),
            '=SUMIFS(台账!$D:$D,台账!$B:$B,">="&A2,台账!$B:$B,"<"&EDATE(A2,1))',
        ],
    )
    summary.append(
        [
            date(2026, 12, 1),
            '=SUMIFS(台账!$D:$D,台账!$B:$B,">="&A3,台账!$B:$B,"<"&EDATE(A3,1))',
        ],
    )
    summary["A2"].number_format = summary["A3"].number_format = "yyyy-mm"
    summary["B2"].number_format = summary["B3"].number_format = (
        '#,##0.00;[Red](#,##0.00);"-"'
    )
    book.calculation.calcMode = "auto"
    book.calculation.fullCalcOnLoad = True
    book.calculation.forceFullCalc = True
    return book


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="在当前目录或指定目录生成示例工作簿（不覆盖已有文件）",
    )
    parser.add_argument(
        "--out-dir",
        default=".",
        help="输出目录（默认当前工作目录）",
    )
    args = parser.parse_args(argv)
    output = Path(args.out_dir) / "台账与月报.xlsx"
    try:
        book = ledger_and_monthly_summary()
        save(
            book,
            output,
            {
                "台账": {"A2": "00123", "D4": 150},
                "月报": {
                    "B2": '=SUMIFS(台账!$D:$D,台账!$B:$B,">="&A2,台账!$B:$B,"<"&EDATE(A2,1))',
                },
            },
        )
    except (OSError, ValueError) as exc:
        print(f"生成示例失败: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
