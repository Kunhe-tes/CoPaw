# -*- coding: utf-8 -*-
"""Inspect a workbook, update cells or append rows to an ordinary range."""

import argparse
import json
import os
import re
import tempfile
from copy import copy
from io import BytesIO
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.cell.cell import MergedCell
from openpyxl.utils import (
    coordinate_to_tuple,
    get_column_letter,
    range_boundaries,
)


def validate_total_row_insertion(book, target_sheet, total_row):
    target_name = target_sheet.title.casefold()
    cell_reference = re.compile(r"(?<![A-Z0-9_])\$?[A-Z]{1,3}\$?(\d+)", re.I)
    for sheet in book.worksheets:
        for cell in sheet._cells.values():
            formula = cell.value
            if cell.data_type != "f" or not isinstance(formula, str):
                continue
            if sheet is not target_sheet:
                if target_name in formula.casefold() and "!" in formula:
                    raise ValueError(
                        f"{sheet.title}!{cell.coordinate} 引用了待插入行的工作表，无法安全调整",
                    )
                continue
            if cell.row > total_row:
                raise ValueError(
                    f"合计行下方存在公式 {cell.coordinate}，插入会改变其引用",
                )
            if cell.row < total_row:
                if "!" in formula or any(
                    int(row) >= total_row
                    for row in cell_reference.findall(formula)
                ):
                    raise ValueError(
                        f"{cell.coordinate} 引用了待插入行或其他工作表，无法安全调整",
                    )

    for defined_name in book.defined_names.values():
        formula = getattr(defined_name, "attr_text", None)
        if (
            isinstance(formula, str)
            and target_name in formula.casefold()
            and "!" in formula
        ):
            raise ValueError("工作簿定义名称引用了目标工作表，请先复核引用")
    if target_sheet.defined_names:
        raise ValueError("目标工作表包含局部定义名称，需先复核引用")

    for sheet in book.worksheets:
        if sheet._charts:
            raise ValueError(
                f"工作表 {sheet.title} 包含图表，无法确认插入后的系列引用",
            )
        if sheet._images:
            raise ValueError(
                f"工作表 {sheet.title} 包含图片，无法确认插入后的对象位置",
            )
        if sheet.data_validations.dataValidation:
            raise ValueError(
                f"工作表 {sheet.title} 包含数据验证规则，需先复核引用",
            )
        if len(sheet.conditional_formatting):
            raise ValueError(
                f"工作表 {sheet.title} 包含条件格式规则，需先复核引用",
            )
    if target_sheet.merged_cells.ranges:
        if any(
            cell_range.max_row >= total_row
            for cell_range in target_sheet.merged_cells.ranges
        ):
            raise ValueError("合计行及其下方包含合并单元格，无法安全插入")


def extend_auto_filter(sheet, last_data_row):
    if not sheet.auto_filter.ref:
        return
    try:
        min_col, min_row, max_col, max_row = range_boundaries(
            sheet.auto_filter.ref,
        )
    except ValueError as exc:
        raise ValueError("自动筛选范围不是单个矩形，无法安全扩展") from exc
    if not all((min_col, min_row, max_col, max_row)):
        raise ValueError("自动筛选范围无效，无法安全扩展")
    sheet.auto_filter.ref = (
        f"{get_column_letter(min_col)}{min_row}:"
        f"{get_column_letter(max_col)}{max(max_row, last_data_row)}"
    )


def inspect(path, book, sheet, area):
    print(
        json.dumps(
            {s.title: s.dimensions for s in book.worksheets},
            ensure_ascii=False,
        ),
    )
    left, top, right, bottom = range_boundaries(area)
    if not all((left, top, right, bottom)) or not (
        1 <= left <= right <= 16384
        and 1 <= top <= bottom <= 1048576
        and (right - left + 1) * (bottom - top + 1) <= 500
    ):
        raise ValueError("请指定最多 500 个单元格的矩形区域")
    cached = load_workbook(path, data_only=True)[sheet.title]
    print(sheet.title, area)
    for row in sheet.iter_rows(
        min_row=top,
        max_row=bottom,
        min_col=left,
        max_col=right,
    ):
        for cell in row:
            if cell.value is None:
                continue
            item = {"cell": cell.coordinate, "value": cell.value}
            if cell.data_type == "f":
                item["saved_cache"] = cached[cell.coordinate].value
            print(json.dumps(item, default=str, ensure_ascii=False))


def save(book, output, changes):
    book.calculation.calcMode = "auto"
    book.calculation.fullCalcOnLoad = True
    book.calculation.forceFullCalc = True
    data = BytesIO()
    book.save(data)
    check = load_workbook(data)
    if (
        check.sheetnames != book.sheetnames
        or not check.calculation.fullCalcOnLoad
    ):
        raise ValueError("工作表或重算设置回读失败")
    for title, cells in changes.items():
        for address, value in cells.items():
            if check[title][address].value != value:
                raise ValueError(f"回读不一致 {title}!{address}")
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
    print(output, "打开时重算", {k: list(v) for k, v in changes.items()})


def edit(book, sheet, path, append):  # pylint: disable=too-many-statements
    values = json.loads(path.read_text(encoding="utf-8"))
    if append:
        if (
            not isinstance(values, list)
            or not values
            or not all(isinstance(row, list) and row for row in values)
        ):
            raise ValueError("需要非空的二维数组")
        if sheet.tables:
            raise ValueError("工作表包含结构化表格，请先确认表范围和公式引用")
        content_rows = [
            row_number
            for row_number in range(1, sheet.max_row + 1)
            if any(cell.value is not None for cell in sheet[row_number])
        ]
        last_content_row = max(content_rows, default=0)
        total_rows = []
        for row_number in range(1, sheet.max_row + 1):
            row_values = [cell.value for cell in sheet[row_number]]
            sum_formulas = [
                value
                for value in row_values
                if isinstance(value, str) and value.upper().startswith("=SUM(")
            ]
            has_simple_sum = bool(sum_formulas) and all(
                re.fullmatch(
                    r"=SUM\(\$?[A-Z]+\$?\d+:\$?[A-Z]+\$?\d+\)",
                    value,
                    re.I,
                )
                for value in sum_formulas
            )
            first_value = row_values[0] if row_values else None
            total_label = isinstance(first_value, str) and any(
                marker in first_value.strip().lower()
                for marker in ("合计", "总计", "total", "subtotal")
            )
            if sum_formulas and not total_label:
                raise ValueError(
                    f"第 {row_number} 行有 SUM 公式但未识别到合计标签",
                )
            if total_label and not has_simple_sum:
                raise ValueError(
                    f"第 {row_number} 行合计公式不是可安全扩展的简单 SUM",
                )
            if total_label and has_simple_sum:
                total_rows.append(row_number)
        if len(total_rows) > 1:
            raise ValueError("发现多个可能的合计行，无法安全追加")
        total_row = total_rows[0] if total_rows else None
        start = total_row or last_content_row + 1
        if total_row is None and any(
            cell.value is not None or cell.has_style
            for row_number in range(last_content_row + 1, sheet.max_row + 1)
            for cell in sheet[row_number]
        ):
            raise ValueError("明细末尾存在空行样式或其他对象，请先确认明细区")
        if total_row is not None:
            for column in range(1, sheet.max_column + 1):
                formula = sheet.cell(total_row, column).value
                if (
                    isinstance(formula, str)
                    and formula.startswith("=")
                    and not re.fullmatch(
                        r"=SUM\(\$?[A-Z]+\$?\d+:\$?[A-Z]+\$?\d+\)",
                        formula,
                        re.I,
                    )
                ):
                    raise ValueError(
                        f"合计行包含需人工复核的公式 {sheet.cell(total_row, column).coordinate}",
                    )
            from openpyxl.formula.translate import Translator

            summary_formulas = {
                column: sheet.cell(total_row, column).value
                for column in range(1, sheet.max_column + 1)
                if isinstance(sheet.cell(total_row, column).value, str)
                and sheet.cell(total_row, column).value.startswith("=")
            }
            validate_total_row_insertion(book, sheet, total_row)
            sheet.insert_rows(total_row, amount=len(values))
            extend_auto_filter(sheet, start + len(values) - 1)
            for offset in range(len(values)):
                for column in range(1, sheet.max_column + 1):
                    source = sheet.cell(total_row - 1, column)
                    target = sheet.cell(total_row + offset, column)
                    if source.has_style:
                        target._style = copy(source._style)
                    if source.value is not None:
                        target.value = (
                            Translator(
                                source.value,
                                origin=source.coordinate,
                            ).translate_formula(target.coordinate)
                            if isinstance(source.value, str)
                            and source.value.startswith("=")
                            else None
                        )
            moved_total = total_row + len(values)
            for column, formula in summary_formulas.items():
                cell = sheet.cell(moved_total, column)
                if formula.upper().startswith("=SUM("):
                    match = re.fullmatch(
                        r"=SUM\((\$?[A-Z]+\$?\d+):(\$?[A-Z]+\$?\d+)\)",
                        formula,
                        re.I,
                    )
                    start_ref, end_ref = match.groups()
                    end_col = re.match(r"\$?[A-Z]+", end_ref, re.I).group()
                    end_row = int(re.search(r"\d+", end_ref).group())
                    if end_row != total_row - 1:
                        raise ValueError(
                            f"合計公式未覆蓋現有末行 {cell.coordinate}",
                        )
                    cell.value = (
                        f"=SUM({start_ref}:{end_col}{moved_total - 1})"
                    )
                else:
                    cell.value = Translator(
                        formula,
                        origin=cell.coordinate,
                    ).translate_formula(cell.coordinate)
        previous_row = start - 1
        if total_row is None:
            extend_auto_filter(sheet, start + len(values) - 1)
        if previous_row >= 1:
            for offset in range(len(values)):
                for column in range(1, sheet.max_column + 1):
                    source = sheet.cell(previous_row, column)
                    target = sheet.cell(start + offset, column)
                    if source.has_style:
                        target._style = copy(source._style)
                    if source.number_format:
                        target.number_format = source.number_format
                    if isinstance(
                        source.value,
                        str,
                    ) and source.value.startswith("="):
                        from openpyxl.formula.translate import Translator

                        target.value = Translator(
                            source.value,
                            origin=source.coordinate,
                        ).translate_formula(target.coordinate)
        values = {
            sheet.cell(r, c).coordinate: value
            for r, row in enumerate(values, start)
            for c, value in enumerate(row, 1)
        }
    if not isinstance(values, dict) or not values:
        raise ValueError("请指定单元格和值")
    changes = {}
    for key, value in values.items():
        row, column = coordinate_to_tuple(key)
        if column > 16384:
            raise ValueError(key)
        cell = sheet.cell(row, column)
        if isinstance(cell, MergedCell):
            raise ValueError(
                f"目标 {sheet.title}!{key} 位于合并单元格的非首格",
            )
        if cell.coordinate in changes or cell.coordinate != key.upper():
            raise ValueError(f"无效或重复坐标 {key}")
        if isinstance(value, dict) and set(value) == {"formula"}:
            value = value["formula"]
            if (
                not isinstance(value, str)
                or not value.startswith("=")
                or len(value) < 2
            ):
                raise ValueError("公式需要以 = 开头")
            cell.value = value
        else:
            cell.value = None if value == "" else value
            if isinstance(cell.value, str):
                cell.data_type = "s"
        changes[cell.coordinate] = None if value == "" else value
    return changes


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("input")
    parser.add_argument("--sheet")
    parser.add_argument("--area", default="A1:J20")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--set", type=Path)
    mode.add_argument("--append", type=Path)
    parser.add_argument("--out")
    args = parser.parse_args()
    try:
        book = load_workbook(args.input)
        if args.set or args.append:
            if not args.sheet or not args.out:
                parser.error("编辑需要 --sheet 和 --out")
            changes = edit(
                book,
                book[args.sheet],
                args.set or args.append,
                bool(args.append),
            )
            save(book, args.out, {args.sheet: changes})
        elif args.out:
            parser.error("请指定 --set 或 --append")
        else:
            inspect(
                args.input,
                book,
                book[args.sheet] if args.sheet else book.worksheets[0],
                args.area,
            )
    except (ValueError, FileExistsError, OSError, KeyError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
