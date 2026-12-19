# -*- coding: utf-8 -*-
"""Inspect a workbook, update cells or append rows to an ordinary range."""

import argparse
import json
import math
import os
import re
import tempfile
from copy import copy
from datetime import date, datetime, time
from io import BytesIO
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.cell.cell import MergedCell
from openpyxl.styles.numbers import is_date_format
from openpyxl.utils import (
    coordinate_to_tuple,
    get_column_letter,
    range_boundaries,
)
from openpyxl.utils.datetime import to_excel

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ISO_DATETIME_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?$",
)


def _formula_references_sheet(formula, sheet_title):
    if not isinstance(formula, str) or "!" not in formula:
        return False
    target = sheet_title.casefold()
    pattern = re.compile(
        r"""(?:(?:'((?:[^']|'')+)')|([^'!,\s()+\-*/^&<>=;{}\[\]]+))!""",
    )
    for match in pattern.finditer(formula):
        quoted, unquoted = match.groups()
        name = quoted.replace("''", "'") if quoted is not None else unquoted
        if name.casefold() == target:
            return True
    return False


def _chart_references_sheet(chart, sheet_title):
    try:
        tree = chart.to_tree()
    except Exception:  # pylint: disable=broad-except
        return None
    if tree is None:
        return None
    if hasattr(tree, "getroot"):
        tree = tree.getroot()
    try:
        elements = tree.iter()
    except AttributeError:
        return None
    for element in elements:
        tag = element.tag if isinstance(element.tag, str) else ""
        if tag == "f" or tag.endswith("}f"):
            if _formula_references_sheet(element.text, sheet_title):
                return True
    return False


def _span_bottom_row(sheet, row_index, row_off_emu, height_emu):
    if height_emu <= 0:
        return row_index + 1
    default_height = sheet.sheet_format.defaultRowHeight
    if not isinstance(default_height, (int, float)) or default_height <= 0:
        default_height = 15.0
    current = row_index
    remaining = row_off_emu + height_emu
    while current < 1048576:
        dimension = sheet.row_dimensions.get(current + 1)
        height_pt = getattr(dimension, "height", None) if dimension else None
        if not isinstance(height_pt, (int, float)) or height_pt <= 0:
            height_pt = default_height
        row_emu = height_pt * 12700.0
        if remaining <= row_emu:
            return current + 1
        remaining -= row_emu
        current += 1
    return None


def _image_bottom_row(sheet, image):
    anchor = getattr(image, "anchor", None)
    if isinstance(anchor, str):
        try:
            row, _ = coordinate_to_tuple(anchor)
        except (ValueError, TypeError):
            return None
        height = getattr(image, "height", None)
        if not isinstance(height, (int, float)) or height <= 0:
            return None
        return _span_bottom_row(sheet, row - 1, 0, int(height) * 9525)
    from_marker = getattr(anchor, "_from", None)
    if from_marker is not None and hasattr(from_marker, "row"):
        to_marker = getattr(anchor, "to", None)
        if to_marker is not None and hasattr(to_marker, "row"):
            try:
                from_row = int(from_marker.row) + 1
                to_row = int(to_marker.row) + (
                    1 if int(getattr(to_marker, "rowOff", 0) or 0) > 0 else 0
                )
                return max(from_row, to_row)
            except (TypeError, ValueError):
                return None
        ext = getattr(anchor, "ext", None)
        height_emu = getattr(ext, "cy", None) if ext is not None else None
        if not isinstance(height_emu, (int, float)) or height_emu <= 0:
            height = getattr(image, "height", None)
            if isinstance(height, (int, float)) and height > 0:
                height_emu = int(height) * 9525
            else:
                return None
        row_index = getattr(from_marker, "row", None)
        row_off = getattr(from_marker, "rowOff", 0) or 0
        if not isinstance(row_index, int) or row_index < 0:
            return None
        return _span_bottom_row(
            sheet,
            row_index,
            int(row_off),
            int(height_emu),
        )
    return None


def _ranges_above_total_row(sqref, total_row):
    if sqref is None:
        return False
    ranges = getattr(sqref, "ranges", None)
    if ranges is None:
        try:
            from openpyxl.worksheet.cell_range import MultiCellRange

            ranges = MultiCellRange(str(sqref)).ranges
        except Exception:  # pylint: disable=broad-except
            return False
    ranges = list(ranges)
    if not ranges:
        return False
    for cell_range in ranges:
        try:
            max_row = cell_range.max_row
        except (AttributeError, ValueError, TypeError):
            return False
        if max_row is None or max_row >= total_row:
            return False
    return True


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
        for chart in sheet._charts:
            if sheet is target_sheet:
                raise ValueError(
                    f"工作表 {sheet.title} 包含图表，无法确认插入后的系列引用",
                )
            references_target = _chart_references_sheet(
                chart,
                target_sheet.title,
            )
            if references_target is None:
                raise ValueError(
                    f"工作表 {sheet.title} 包含图表，无法复核其引用",
                )
            if references_target:
                raise ValueError(
                    f"工作表 {sheet.title} 的图表引用了待插入行的工作表 "
                    f"{target_sheet.title}，无法确认插入后的系列引用",
                )
    for image in target_sheet._images:
        bottom_row = _image_bottom_row(target_sheet, image)
        if bottom_row is None:
            raise ValueError(
                f"工作表 {target_sheet.title} 包含无法确认位置的图片，"
                "需先复核对象位置",
            )
        if bottom_row >= total_row:
            raise ValueError(
                f"工作表 {target_sheet.title} 的图片位于或跨越待插入行，"
                "无法确认插入后的对象位置",
            )
    for validation in target_sheet.data_validations.dataValidation:
        if not _ranges_above_total_row(
            getattr(validation, "sqref", None),
            total_row,
        ):
            raise ValueError(
                f"工作表 {target_sheet.title} 包含跨越或位于待插入行的"
                "数据验证规则，需先复核引用",
            )
    for conditional in target_sheet.conditional_formatting:
        if not _ranges_above_total_row(
            getattr(conditional, "sqref", None),
            total_row,
        ):
            raise ValueError(
                f"工作表 {target_sheet.title} 包含跨越或位于待插入行的"
                "条件格式规则，需先复核引用",
            )
    if target_sheet.merged_cells.ranges:
        if any(
            cell_range.max_row >= total_row
            for cell_range in target_sheet.merged_cells.ranges
        ):
            raise ValueError("合计行及其下方包含合并单元格，无法安全插入")


def shift_row_dimensions(sheet, start_row, amount):
    if amount <= 0:
        return
    existing = [
        (index, dimension)
        for index, dimension in list(sheet.row_dimensions.items())
        if index >= start_row
    ]
    for index, _ in existing:
        del sheet.row_dimensions[index]
    for index, dimension in sorted(existing, reverse=True):
        cloned = copy(dimension)
        new_index = index + amount
        cloned.index = new_index
        sheet.row_dimensions[new_index] = cloned


def copy_previous_row_height(sheet, source_row, target_row):
    source = sheet.row_dimensions.get(source_row)
    if source is None or source.height is None:
        return
    sheet.row_dimensions[target_row].height = source.height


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


def _parse_date_value(value):
    if not isinstance(value, str) or not _ISO_DATE_RE.fullmatch(value):
        raise ValueError(f"无效日期 {value!r}，需要 YYYY-MM-DD")
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"无效日期 {value!r}，需要 YYYY-MM-DD") from exc


def _parse_datetime_value(value):
    if not isinstance(value, str) or not _ISO_DATETIME_RE.fullmatch(value):
        raise ValueError(
            f"无效日期时间 {value!r}，需要 YYYY-MM-DD HH:MM:SS",
        )
    try:
        return datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(
            f"无效日期时间 {value!r}，需要 YYYY-MM-DD HH:MM:SS",
        ) from exc


def _maybe_convert_iso(value, cell):
    if _ISO_DATE_RE.fullmatch(value):
        try:
            return date.fromisoformat(value)
        except ValueError as exc:
            raise ValueError(f"无效日期 {value!r}") from exc
    if _ISO_DATETIME_RE.fullmatch(value):
        try:
            return datetime.fromisoformat(value)
        except ValueError as exc:
            raise ValueError(f"无效日期时间 {value!r}") from exc
    return None


def apply_cell_value(cell, value):
    if isinstance(value, dict):
        keys = set(value)
        if keys == {"formula"}:
            formula = value["formula"]
            if (
                not isinstance(formula, str)
                or not formula.startswith("=")
                or len(formula) < 2
            ):
                raise ValueError("公式需要以 = 开头")
            cell.value = formula
            return formula
        if keys == {"date"}:
            parsed = _parse_date_value(value["date"])
            cell.value = parsed
            return parsed
        if keys == {"datetime"}:
            parsed = _parse_datetime_value(value["datetime"])
            cell.value = parsed
            return parsed
        if keys == {"text"}:
            text = value["text"]
            if not isinstance(text, str):
                raise ValueError("text 需要字符串")
            cell.value = text
            cell.data_type = "s"
            return text
        raise ValueError(f"不支持的单元格值对象 {value!r}")
    if value is None or value == "":
        cell.value = None
        return None
    if isinstance(value, str) and is_date_format(cell.number_format):
        converted = _maybe_convert_iso(value, cell)
        if converted is not None:
            cell.value = converted
            return converted
    cell.value = value
    if isinstance(value, str):
        cell.data_type = "s"
    return value


def _serial_for_loaded(value, epoch=None):
    if isinstance(value, (datetime, date, time)):
        if epoch is None:
            return to_excel(value)
        return to_excel(value, epoch=epoch)
    return None


def _values_match(expected, actual, epoch=None):
    if expected is None:
        return actual is None
    if actual is None:
        return False
    if isinstance(expected, bool) or isinstance(actual, bool):
        return (
            isinstance(expected, bool)
            and isinstance(actual, bool)
            and expected == actual
        )
    if isinstance(expected, (int, float)) and isinstance(
        actual,
        (datetime, date, time),
    ):
        try:
            serial = _serial_for_loaded(actual, epoch)
        except Exception:  # pylint: disable=broad-except
            return False
        if serial is None:
            return False
        return math.isclose(
            float(expected),
            float(serial),
            rel_tol=1e-9,
            abs_tol=1e-9,
        )
    if isinstance(expected, datetime):
        if isinstance(actual, datetime):
            if expected.tzinfo is None and actual.tzinfo is None:
                return abs((expected - actual).total_seconds()) <= 0.001
            return expected == actual
        if isinstance(actual, date):
            return expected.date() == actual and expected.time() == time(0)
        return False
    if isinstance(expected, date):
        if isinstance(actual, datetime):
            return actual.time() == time(0) and expected == actual.date()
        if isinstance(actual, date):
            return expected == actual
        return False
    if isinstance(expected, time):
        if isinstance(actual, time):
            try:
                return math.isclose(
                    float(_serial_for_loaded(expected)),
                    float(_serial_for_loaded(actual)),
                    rel_tol=1e-9,
                    abs_tol=1e-9,
                )
            except Exception:  # pylint: disable=broad-except
                return expected == actual
        return False
    return expected == actual


def inspect(path, book, sheet, area):
    print(
        json.dumps(
            {s.title: s.dimensions for s in book.worksheets},
            ensure_ascii=False,
        ),
    )
    calculation = book.calculation
    print(
        json.dumps(
            {
                "calculation": {
                    "calcMode": getattr(calculation, "calcMode", None),
                    "fullCalcOnLoad": getattr(
                        calculation,
                        "fullCalcOnLoad",
                        None,
                    ),
                    "forceFullCalc": getattr(
                        calculation,
                        "forceFullCalc",
                        None,
                    ),
                },
            },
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
            item = {
                "cell": cell.coordinate,
                "value": cell.value,
                "data_type": cell.data_type,
                "number_format": cell.number_format,
            }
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
            if not _values_match(
                value,
                check[title][address].value,
                check.epoch,
            ):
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
            shift_row_dimensions(sheet, total_row, len(values))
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
                            f"合计公式未覆盖现有末行 {cell.coordinate}",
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
                copy_previous_row_height(
                    sheet,
                    previous_row,
                    start + offset,
                )
        values = {
            sheet.cell(r, c).coordinate: value
            for r, row in enumerate(values, start)
            for c, value in enumerate(row, 1)
        }
    if not isinstance(values, dict) or not values:
        raise ValueError("请指定单元格和值")
    changes = {}
    for key, value in values.items():
        try:
            row, column = coordinate_to_tuple(key)
        except (ValueError, TypeError) as exc:
            raise ValueError(f"无效坐标 {key}") from exc
        if row < 1 or row > 1048576 or column < 1 or column > 16384:
            raise ValueError(f"无效坐标 {key}")
        cell = sheet.cell(row, column)
        if isinstance(cell, MergedCell):
            raise ValueError(
                f"目标 {sheet.title}!{key} 位于合并单元格的非首格",
            )
        if cell.coordinate in changes or cell.coordinate != key.upper():
            raise ValueError(f"无效或重复坐标 {key}")
        changes[cell.coordinate] = apply_cell_value(cell, value)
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
